# 运维配置与 API 接口速查

本文档汇总 Math Agent 的环境变量、核心 API 路由、数据库备份与恢复演练、完整性修复以及人工审核基准评测流程，供本地部署、CI 维护与接口联调使用。

> 返回主说明：[README.md](../README.md) · 系统架构：[architecture.md](architecture.md)

---

## 1. 环境变量配置参考

在 `backend/.env` 中配置（**切勿提交真实密钥到 Git**），修改后需重启后端进程。

| 分类 | 环境变量 | 默认值 / 说明 |
| --- | --- | --- |
| **主模型** | `DEEPSEEK_API_KEY` | 必填。DeepSeek API 密钥（如 `your_api_key_here`） |
| | `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` |
| | `DEEPSEEK_MODEL` | `deepseek-flash` |
| | `DEEPSEEK_TIMEOUT_SECONDS` | `20`（单次调用超时秒数） |
| **备用模型（可选）** | `MATH_AGENT_BACKUP_API_KEY` | OpenAI 兼容接口密钥；主模型失败后优先切换备用模型，再进入本地兜底 |
| | `MATH_AGENT_BACKUP_BASE_URL` | 备用模型 Base URL |
| | `MATH_AGENT_BACKUP_MODEL` | 备用模型名称（是否生效见 `GET /ai/health` 的 `backup_model_configured`） |
| **预算与重试** | `MATH_AGENT_REQUEST_BUDGET_SECONDS` | `85`（主模型、备用模型与延长生成共享单次总预算） |
| | `MATH_AGENT_RETRY_BACKOFF_MAX_SECONDS` | `30`（后台重试队列指数退避上限，默认自 `1.5s` 起） |
| | `MATH_AGENT_DISABLE_RETRY_WORKER` | 设为 `1` 可在单元测试中禁用后台重试线程；生产启动保持不设置 |
| **视觉与本地 OCR（可选）** | `MATH_AGENT_VISION_API_KEY` / `BASE_URL` / `MODEL` | 可选远程视觉模型；未配置时自动探测本机 Ollama 视觉模型（`127.0.0.1:11434`），否则走零 Key 本地 OCR（macOS Vision + `rapid-latex-ocr` + DeepSeek） |
| | `MATH_AGENT_PRIMARY_SUPPORTS_VISION` | 设为 `1` 时直接复用主模型作为视觉模型 |
| **Lean 4 与 Mathlib（可选）** | `MATH_AGENT_LEAN_PROJECT` | 可选；留空自动发现 `~/.math-agent/lean-mathlib`，设为 `none`/`disabled` 可显式关闭 Mathlib |
| | `MATH_AGENT_LEAN_LSP` | 默认 `1`（启用常驻 `lean --server` 暖进程）；设为 `0` 退回 CLI |
| | `MATH_AGENT_LEAN_LSP_MAX_DOCS` | 默认 `1`（控制常驻 Mathlib worker 数量，避免低内存机器交换抖动） |
| | `MATH_AGENT_MATHLIB_INDEX_PATH` | 默认 `~/.math-agent/mathlib_index_v419.sqlite`（离线 Mathlib FTS5 引理索引路径） |
| **存储与日志** | `MATH_AGENT_DB_PATH` | `backend/math_agent.db`（可设为绝对路径，应用/备份/恢复脚本共用） |
| | `MATH_AGENT_SQLITE_FOREIGN_KEYS` | 默认关闭（兼容既有孤儿修复语义）；设为 `1` 可显式启用 `PRAGMA foreign_keys=ON` |
| | `MATH_AGENT_LOG_FILE` | `backend/math_agent.log`（单文件 `5 MB`，保留 `3` 个轮转文件） |
| | `MATH_AGENT_LOG_LEVEL` | `INFO` |
| | `MATH_AGENT_BACKUP_RETENTION_DAYS` | `14`（备份脚本默认保留天数） |
| | `MATH_AGENT_BACKUP_STATUS_FILE` | `backups/backup-status.json` |
| **安全与告警** | `MATH_AGENT_ADMIN_KEY` | 可选。配置后，答案复核、审计归档等写接口需携带 `X-Admin-Key: <密钥>` |
| | `MATH_AGENT_ALERT_WEBHOOK` | 可选。仅在管理员显式调用通知接口或自动备份失败脚本时发送告警，不会后台静默外发 |

---

## 2. 核心 API 路由速查

完整 OpenAPI 交互文档位于启动后的 `http://127.0.0.1:8000/docs`。

### 2.1 会话与上下文记忆

| 方法与路径 | 说明 |
| --- | --- |
| `POST /conversations` / `GET /conversations` | 创建及查询已有消息的持久化对话列表 |
| `GET/PATCH/DELETE /conversations/{conversation_id}` | 恢复历史消息与上下文快照、重命名或删除对话 |
| `POST /conversations/{conversation_id}/messages/stream` | SSE 流式生成回答，支持 `deep_thinking`、`retry_user_message_id`、`edit_message_id` 及客户端断连取消 |
| `GET/PUT /conversations/{conversation_id}/context` | 读取或保存钉选概念/教材片段/笔记、未校对草稿开关及 5 栏可编辑记忆锚点 |
| `POST /conversations/{conversation_id}/summary/refresh` | 根据当前消息重新提取 5 栏结构化记忆锚点与早期摘要 |

### 2.2 问答、证明审查与受控 Agent

| 方法与路径 | 说明 |
| --- | --- |
| `POST /ai/ask` / `POST /ai/ask-stream` | 数学问答、知识点检索与历史题召回；可选 `agent_mode=true` 先执行受控工具预检 |
| `POST /ai/proof-analyze` | 分步证明审查、缺失条件与逻辑错误定位；模型异常时降级返回 `review_source=local_rule_fallback` |
| `POST /ai/tools/exact-arithmetic` | 受限整数与有理数表达式精确计算（不执行任意代码） |
| `POST /ai/tools/exact-calculus` | 对次数不超过 12 的单变量多项式做精确求导或有理数边界定积分 |
| `POST /ai/tools/polynomial-identity` | 比较有理数系数单变量多项式的全部系数，返回恒等性与差多项式 |
| `POST /ai/tools/symbolic` | 受限 AST 白名单 SymPy 引擎（支持 `limit`/`symbolic_differentiate`/`indefinite_integral`/`definite_integral`/`series`/`matrix_analysis`/`solve_linear_system`/`solve_ode`/`solve_equation`/`multivariate_analysis`/`lagrange_kkt`/`check_equivalence`，暖进程带超时隔离） |
| `POST /ai/tools/counterexample-catalog` | 检索 12 条内置经典反例库（支持领域过滤与关键词匹配） |
| `POST /ai/tools/counterexample-search` | 在给定整数区间逐点搜索等式反例（未找到不代表证明恒等成立） |
| `POST /ai/tools/lean-check` | 仅验证登记的固定 Lean theorem 模板，返回 `formally_verified` 或失败状态 |
| `GET /ai/tools/lean-templates` | 列出 38 个已验证锁定签名模板（14 个纯 `Init` + 24 个 `Mathlib 4.19`） |
| `POST /ai/tools/lean-review` | 锁定签名分步形式化 Review（支持直接 Lean / 自然语言自动形式化、反捷径检测、中文诊断与实数/整数反例联动） |
| `POST /ai/tools/lean-draft-signature` | AI 起草待锁定 `theorem ... := by` 签名头（含最小 Mathlib 导入推荐、语法预检与中文回译，绝不自动锁定） |
| `POST /ai/tools/lean-skeleton` | 确定性生成分步 `have step_k` Lean 4 证明骨架 |
| `POST /ai/tools/lean-goal` / `POST /ai/tools/lean-hover` | 通过常驻 Lean 4 LSP 查询任意行/列精确 Goal State 与引理类型文档 |
| `POST /ai/tools/lean-hint` | L4 三级无剧透苏格拉底提示（L1 零剧透思路方向、L2 策略与 `exact?`/Mathlib 引理线索、L3 当前步最小补丁并记录 `hint_level`） |
| `GET /ai/tools/mathlib-search` / `POST /ai/tools/mathlib-index/build` | 查询或重建本机离线 Mathlib 4.19 SQLite FTS5 引理索引（支持中文术语检索） |
| `GET /ai/tools/capabilities` | 探测 Lean、LSP、Mathlib 工作区/索引、SageMath、SymPy、OSQP 与 CVXPY 运行时可用性 |
| `POST /ai/agent/plan` / `step` / `run` | 在受限白名单动作内规划、单步执行或运行多步受控智能体循环 |
| `POST /ai/agent/{request_id}/resume` | 补充缺失参数并原子认领恢复等待澄清的任务，保留历史步骤与预算 |
| `GET/POST /ai/tasks/{request_id}/claims` | 读取或创建未验证命题及依赖；支持 `.../retract` 撤回前提并标记待复核 |
| `GET/POST/PATCH /ai/tasks/{request_id}/subgoals` | 管理任务子目标、状态与依赖关系 |
| `GET /ai/tasks/{request_id}/events` / `verification-reports` / `failed-paths` | 读取追加式任务事件、独立验证报告与失败路径 |

### 2.3 教材伴读与批量校对

| 方法与路径 | 说明 |
| --- | --- |
| `GET/PUT /course-reader/books/{id}/state` | 读取/保存当前页码、缩放比例、分栏宽度、印刷页偏移与书签（按书隔离） |
| `GET/POST /course-reader/books/{id}/conversations` | 查询或新建教材专属伴读讨论 |
| `POST /course-reader/books/{id}/conversations/{cid}/messages/stream` | SSE 流式伴读提问，支持 `explain/reason/example/hint/quiz`、跨页参考篮 `extra_chunk_ids`、`deep_thinking`、重试与编辑 |
| `POST /course-reader/books/{id}/conversations/{cid}/messages/{mid}/supersede` | 将已纠正回答标为撤回，保留审计记录但排除出后续问答与图谱输入 |
| `POST /course-reader/books/{id}/conversations/{cid}/graph` | 基于已完成且未撤回的教材讨论生成带原页快照的候选知识图谱 |
| `POST /course-reader/books/{id}/visual-assist` | PDF 框选区域视觉伴读或 `ocr_latex` 公式识别（自动回退：远程视觉 → Ollama 本地视觉 → 零 Key 本地 OCR + DeepSeek 讲解） |
| `POST /course-reader/books/{id}/pages/{page}/apply-ocr` | 将 OCR 识别并人工核对后的 LaTeX/文本回填至指定页校对片段 |
| `GET /course-reader/books/{id}/search` | 书内多词 AND 全文搜索，支持审核状态筛选与上下文摘录 |
| `GET /course-reader/books/{id}/drafts` | 列出练习草稿（支持 `POST .../drafts/{did}/approve` 人工核对后加入题库） |
| `POST /course-reader/books/{id}/messages/{mid}/note` | 将伴读回答存为个人笔记，保留使用时的教材内容哈希快照 |
| `GET /textbooks/{id}/review-summary` | 返回整本教材的已审核/待校对/不采用/空扫描页统计 |
| `GET /textbooks/{id}/chunks` | 分页筛选教材片段队列（状态、关键词、仅空扫描页） |
| `POST /textbooks/{id}/chunks/batch-review` | 批量审核教材片段（自动跳过空扫描页并写入 `ChunkRevision` 修订记录） |

### 2.4 知识图谱、学习闭环与导出

| 方法与路径 | 说明 |
| --- | --- |
| `GET /concepts/graph` / `GET /concepts/search` | 获取全图节点与边，或按关键词与类型检索本地知识点（不触发 LLM） |
| `POST /concepts/` / `POST /concepts/{id}/aliases` | 幂等创建知识点与管理别名归一化 |
| `GET /concepts/{id}/network` / `relations` / `learning-path` | 查询直接网络、带 `relation_id` 与方向的关系列表，以及无环检测的前置学习路径 |
| `PATCH/DELETE /concepts/relations/{relation_id}` | 直接修改关系类型、权重、反转方向或删除无依据关系 |
| `GET /concepts/learning-progress` / `PUT /concepts/{id}/learning-progress` | 查询与持久化概念掌握进度 |
| `POST /ai/related-graph` | 基于问题或完整对话生成候选知识图谱（24 小时缓存与证据记录） |
| `GET /ai/graph-candidates` / `stats` / `{id}` / `{id}/events` | 候选图谱分页筛选、统计、详情与审计时间线 |
| `PUT /ai/graph-candidates/{id}` / `POST .../validate` / `save` | 编辑、校验（含模型异常时 `fallback_local` 结构降级）与幂等入库 |
| `POST /ai/graph-candidates/batch-validate` / `batch-save-preview` / `batch-save` | 批量校验、保存预览与批量幂等入库 |
| `PUT /problems/{id}/formal-statement` | 保存、校验语法并锁定/解锁题目的 Lean 4 定理签名头 |
| `POST /problems/from-lean-template` | 将内置 35 个锁定模板之一一键导入习题本并锁定（默认去重） |
| `POST /problems/formalize-candidates` | 只读扫描未锁定题目并匹配内置模板（可选 AI 起草草案），绝不自动锁定 |
| `POST /problems/{id}/attempts` / `GET /problems/{id}/attempts` | 提交作答（默认 `unverified`）与查询修订历史 |
| `GET /problems/{id}/hints` | 读取已审核的分级提示 |
| `POST /problems/attempts/{id}/analyze` / `PUT .../review` | 保存模型结构辅助检查，或人工写入正确性、首错步骤、错误类型与反馈 |
| `POST /problems/attempts/{id}/lean-review` | 在锁定签名下对作答执行分步 Lean 4 Review（仅直接 Lean 且通过公理审计可按需自动确认，自然语言草稿最高 `formal_draft_verified`） |
| `GET /learning/reviews` | 查询 `1 / 3 / 7 / 14 / 30` 天间隔复习队列与错题档案统计 |
| `GET /learning/lean-analytics` | 聚合历史 Lean 分步核验错因分布、高频卡壳环节建议与已掌握策略统计 |
| `GET /learning/today-dashboard` | 今日学习仪表盘：单次本地聚合到期复习题、待校对高频教材章节、未完作答/最近推导、薄弱前置知识点与 Lean 画像 |
| `GET /knowledge/documents` / `chunks/search` / `concepts/{id}/sources` | 导入文档进度、片段检索与概念绑定教材出处 |
| `GET/POST/PUT /notes` / `GET /notes/{id}/export` | 学习笔记 CRUD 与单篇 Markdown 导出 |
| `POST /obsidian/export` | 将已保存的知识图谱与学习笔记打包为双向链接 Markdown ZIP |

### 2.5 健康监控、任务审计与缓存

| 方法与路径 | 说明 |
| --- | --- |
| `GET /ai/health` | 主备模型配置状态、调用成功率、平均耗时、平均首 token 耗时与熔断器状态（不暴露密钥） |
| `GET /ai/metrics` | Prometheus 格式指标（请求计数、耗时、备份状态与时间戳等） |
| `GET /ai/ops-dashboard` / `export` | 按时间窗口汇总回答数、质量、耗时、来源分布、失败率及 CSV 导出 |
| `GET /ai/tasks` / `GET /ai/tasks/{request_id}` / `POST /ai/tasks/cleanup` | 分页任务历史、流式中断后恢复任务状态/快照、清理过期已结束任务 |
| `GET /ai/requests` / `{request_id}` / `export` | 本地请求成功记录、耗时与 CSV 导出（最多 5000 条） |
| `POST/GET /ai/retry-queue` / `retry` / `cancel` | 后台单并发（最小间隔 `1.5s`、指数退避）持久化重试队列管理 |
| `GET /ai/retry-alerts` | 最近窗口每小时失败趋势与供应商失败率 |
| `GET /ai/cache` / `DELETE /ai/cache` / `DELETE /ai/cache/{question}` | 查看缓存命中率、清空或按问题失效绑定知识库版本的答案缓存 |
| `GET /ai/answers/{answer_id}/evidence` | 读取回答关联的结构检查与教材出处证据 |
| `GET /local-templates/{template_id}/events` / `DELETE /local-templates/samples` | 本地模板变更审计与过期匿名哈希样本清理 |
| `POST /ai/security-alerts/notify` / `POST /maintenance/backup-alert/notify` | 管理员显式触发安全或备份失败 Webhook 通知 |

---

## 3. 数据库备份、恢复演练与完整性自愈

- **默认存储位置**：SQLite 默认位于 `backend/math_agent.db`，启动时通过 `schema_versions` 表执行无损增量迁移；教材原稿位于 `backend/uploads/textbooks/`，**备份时需同时覆盖两者**。
- **常用运维脚本**：
  - 在线热备：`./scripts/backup_db.sh`（生成 `backups/math_agent-时间.db`，默认保留 14 天）
  - 完整性检查：`./scripts/check_backup.sh backups/xxx.db`（无写入 `PRAGMA integrity_check`）
  - 隔离恢复演练：`./scripts/rehearse_restore.sh backups/xxx.db`（仅恢复至临时目录检查关键表，不覆盖生产库）
  - 正式恢复（先停后端）：`./scripts/restore_db.sh backups/xxx.db`
  - 无人值守任务：`./scripts/backup_and_alert.sh`（联动写入 `backup-status.json` 并在失败时发送 Webhook；可配 cron 每日运行：`0 3 * * * cd /path/to/Math-Agent && ./scripts/backup_db.sh >> /tmp/math-agent-backup.log 2>&1`）
- **运维接口**：`GET /maintenance/backup-status`、`GET /maintenance/backups`、`POST /maintenance/backup`、`GET /maintenance/storage-stats`、`POST /maintenance/cleanup-telemetry`（管理员保护，支持安全清理历史遥测并执行 `wal_checkpoint(TRUNCATE)` / 可选 `VACUUM`；网页不直接执行恢复）。
- **两阶段数据完整性修复**：
  1. 只读巡检：`GET /maintenance/integrity` 与 `GET /maintenance/integrity/repair-preview`
  2. 申请 10 分钟一次性确认令牌：`POST /maintenance/integrity/repair/prepare`
  3. 携带令牌与同一组记录 ID 执行：`POST /maintenance/integrity/repair`（执行前自动生成 `math_agent-before-repair-时间.db` 备份）
- **Prometheus 默认告警规则**（[prometheus-alerts.yml](../prometheus-alerts.yml)）：包含 `MathAgentBackupFailed`、`MathAgentBackupStale`、`MathAgentAutomatedBackupFailed`。

---

## 4. 人工审核基准评测流程

仓库内置第 1 章人工审核基准题集 `data/answer_benchmark.chapter1.json`（54 道覆盖直接证明、逆反命题、反证法、归纳法、反例、缺失条件、连续追问、错误诊断与引用的代表案例）。

```bash
# 1. 校验基准题集结构与字段完整性
python3 scripts/validate_answer_benchmark.py

# 2. 对运行中的本地服务采集原始回答基线（默认 /ai/ask；加 --mode agent-run 采集受控多步循环）
python3 scripts/run_answer_benchmark.py --limit 5

# 3. 结合单独保存的人工审核 JSON 生成覆盖率与四维一致率报告（conclusion/conditions/reasoning/citations）
python3 scripts/benchmark_report.py --results path/to/review-results.json
```

运行结果输出至被 `.gitignore` 忽略的 `evaluation/runs/<UTC时间>/`，包含基准文件 SHA-256、运行配置、逐题原始响应与耗时；未提供人工审核结果时，脚本绝不伪造“正确率”。

---

## 5. 可选 Obsidian 仓库导出说明

在「图谱」或「笔记资料 → 学习笔记」点击 **导出到 Obsidian**，选择知识图谱、学习笔记或两者后下载 ZIP；解压至独立目录并在 Obsidian 中选择「打开本地仓库」，打开「知识库索引」即可通过反向链接与关系图浏览。导出内容为当前快照，Obsidian 内的本地编辑不会回写 Math Agent。
