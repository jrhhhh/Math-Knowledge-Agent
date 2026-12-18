# Math Knowledge Agent

一个面向数学学习的 AI Agent 系统。

目标是构建一个能够：

- 保存数学题目与解答
- 建立知识点之间的网络关系
- 自动分析题目涉及的数学概念
- 辅助理解定义、定理与证明过程

的智能数学学习助手。


## 近期功能与入口

| 入口 | 可以做什么 |
| --- | --- |
| 图谱 | 从学科进入主题和局部知识网络，通过面包屑返回。也可搜索已保存的知识点、打开关系网络和知识卡片。[图谱交互与性能记录](docs/graph-performance.md) |
| 知识卡片 → 进入学习工作台 | 查看知识说明、关联知识、教材片段、笔记和最近讨论。显式选用教材片段后，可把问题及上下文填入学习对话，或预填习题目标和笔记草稿。[工作台使用与实测](docs/concept-workbench.md) |
| 实验 | 数学分析包含导数、积分、级数和二元函数实验。高等代数包含矩阵变换、方程组、二次型、SVD 和矩阵迭代。计算由本地后端执行，有限采样图和数值近似用于观察。[实验清单与接口](docs/math-lab-exploration.md) · [级数与曲面说明](docs/series-surface-lab.md) |
| 图谱／学习笔记 → 导出到 Obsidian | 选择知识图谱、学习笔记或两者，下载 Markdown ZIP。[打开导出的 Obsidian 仓库](#在-obsidian-浏览知识库) |

## Project Status

Current Version: v0.6

已完成：

- [x] FastAPI 后端框架
- [x] SQLite 数据库存储
- [x] SQLAlchemy ORM
- [x] 数学知识点模型（Concept）
- [x] 数学题目模型（Problem）
- [x] 题目创建与查询 API
- [x] AI 数学问答与证明辅助
- [x] 知识图谱关系检索
- [x] AI 按问题生成相关知识图谱
- [x] 根据当前完整聊天上下文生成相关知识图谱
- [x] 候选图谱校验、缓存与幂等入库
- [x] AI 图谱快速校验与服务异常时的本地结构校验降级
- [x] 知识点别名归一化
- [x] 产品化前端展示页


正在开发：

- [x] Problem 与 Concept 知识关联
- [x] 数学知识图谱
- [x] AI 自动提取知识点
- [x] 智能证明分析
- [x] 分步证明分析
- [x] 证明审查服务异常时的本地结构审查降级
- [x] 历史对话恢复回答、证据、Agent 过程与反馈上下文
- [ ] 个性化学习路径

### Hardy 数学分析教材伴读进度

正在使用 Hardy 的 *A Course of Pure Mathematics*（第三版）逐小节验证教材伴读与知识图谱工作流。截至 2026-10-19，[小节进度清单](docs/hardy-section-inventory.json)收录原书 237 节；按用户确认的“实变量一元微积分”范围，166 节（含 §164 中的实值部分）已有保存的图谱记录。实数构造、复变量、多元等内容按清单单独标明，不计入该目标。保存状态不等于所有公式、关系和数学结论均经语义验证；若模型服务降级为本地结构检查，会明确标注。章节边界、核页过程、证据缺口及产品问题见[逐节实测记录](docs/hardy-product-audit.md)，第一章综合练习另见[逐题索引](docs/hardy-chapter1-exercises.json)。

教材伴读现在允许将已纠正的回答从后续问答与图谱输入中排除。新生成的教材图谱须逐节点、逐关系绑定原 PDF 页码和原文摘录，未完成审核时不能保存；审核时可移除无法确认的关系。图谱候选支持取消与恢复，阅读失败提供分阶段提示和重试入口。旧版已保存候选不会自动补齐原页证据，仍需单独复核。伴读对话和知识库数据保存在本地 SQLite 数据库，不随代码提交上传。


## Architecture

当前架构：
Math-Agent
Backend
- `GET /ai/health`：查看 DeepSeek 调用成功率、重试次数和最近失败原因
后台重试队列采用单并发和 1.5 秒最小请求间隔，降低触发 DeepSeek 限流的概率；用户当前请求使用高优先级，失败任务重新触发使用普通优先级。
前端 `/ask` 请求支持手动取消，并设置 90 秒客户端超时；后端调用仍有独立超时保护。答案缓存绑定知识库版本，候选图谱保存后会自动失效旧缓存。
缓存管理接口：`GET /ai/cache` 查看命中率，`DELETE /ai/cache` 清空全部答案缓存，`DELETE /ai/cache/{question}` 仅失效指定问题。
AI 错误响应包含 `error_code`：`timeout`、`rate_limit`、`network`、`server_error`、`invalid_response` 或 `unknown`，便于前端展示针对性提示和后续监控。
`/ai/health` 还返回平均响应耗时、平均首 token 耗时，以及 `primary_model_configured`、`primary_model`、`primary_base_url`、`primary_timeout_seconds`、`request_budget_seconds`、`model_circuit` 和 `providers`，用于区分密钥未配置、供应商网络错误、模型错误和熔断状态；不会返回任何 API 密钥。`providers.primary/backup` 会记录最近成功或失败时间及最后错误。
前端知识图谱区域会展示这些指标，并每 30 秒自动刷新。
首 token 超过 3 秒或平均响应超过 20 秒时，监控面板会显示慢请求告警。
每次问答响应都包含 `request_id`，后端耗时日志使用同一 ID，便于端到端排查。
`GET /ai/tasks/{request_id}` 可查询问答实时状态和最终日志；状态包括 `queued`、`retrieving`、`generating`、`degraded`、`succeeded`、`failed`、`cancelled`，适合前端在流式连接中断后恢复展示。状态和最终结果快照同时持久化到 `ai_task_statuses`，后端重启或页面刷新后仍可查询阶段，并恢复答案、知识点和知识图谱。
`GET /ai/tasks?status=...&offset=...&limit=...` 支持任务历史分页；管理员可调用 `POST /ai/tasks/cleanup?older_than_days=30` 清理保留期以前的已结束任务，不会删除进行中的任务。
SQLite 默认固定存储在 `backend/math_agent.db`，不再随启动目录变化；如需存到其他持久化卷，可在启动后端和执行备份脚本前设置 `MATH_AGENT_DB_PATH=/absolute/path/math-agent.db`。应用、备份、恢复演练会使用同一个数据库路径。
`GET /ai/requests/{request_id}` 可查询本地请求成功记录、耗时和错误信息；`GET /ai/requests` 支持按 `status`、`since`、`until` 筛选最近日志，`GET /ai/requests/export` 可导出 CSV（最多 5000 条），便于分析慢请求趋势。

可选备用模型：设置 `MATH_AGENT_BACKUP_API_KEY`、`MATH_AGENT_BACKUP_BASE_URL` 和可选的 `MATH_AGENT_BACKUP_MODEL`（OpenAI 兼容接口）。主模型失败后会优先切换备用模型，再进入本地兜底；是否配置可通过 `/ai/health` 的 `backup_model_configured` 查看。
主模型可通过 `DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL`、`DEEPSEEK_MODEL` 和 `DEEPSEEK_TIMEOUT_SECONDS` 配置；其中后三项分别默认为 `https://api.deepseek.com`、`deepseek-flash`（当前对应 DeepSeek-V4.1-Flash-1017）和 `20` 秒。修改环境变量后需重启后端进程。
单次问答总生成预算默认是 85 秒，可通过 `MATH_AGENT_REQUEST_BUDGET_SECONDS` 调整；主模型、备用模型和延长生成会共享这段预算，超出后自动进入本地兜底。`/ask` 返回 `generation_elapsed_seconds` 和 `degradation` 便于定位降级过程。
流式 `/ai/ask-stream` 在客户端断开后会设置取消信号，并在检索、生成和入库前检查；正在进行的供应商网络调用无法被 SDK 强制打断，但返回后不会继续写入答案记录，数据库会话会等工作线程结束后再关闭。
管理写操作可设置 `MATH_AGENT_ADMIN_KEY`；配置后，答案复核和审计归档接口必须携带请求头 `X-Admin-Key: <密钥>`，未配置时保持本地开发兼容。
可选安全告警 Webhook：设置 `MATH_AGENT_ALERT_WEBHOOK` 后，管理员携带 Bearer token 调用 `POST /ai/security-alerts/notify` 才会发送当前高危告警；系统不会在后台自动向外部地址发送数据。
日志默认写入 `backend/math_agent.log`，单文件 5 MB、保留 3 个轮转文件；可通过 `MATH_AGENT_LOG_FILE` 和 `MATH_AGENT_LOG_LEVEL` 调整路径与级别。安全事件仍同步写入 SQLite。
本地模板变更可通过 `GET /local-templates/{template_id}/events` 查询审计记录。
匿名样本默认不自动删除，可由管理员调用 `DELETE /local-templates/samples?retention_days=90` 清理过期哈希样本。

启动前后端后，可运行 `./scripts/smoke_test.sh` 做无写入回归检查；也可通过 `API_URL`、`WEB_URL` 环境变量指定服务地址。

GitHub Actions 会在 push 和 pull request 时自动执行编译、后端测试、前端语法检查和 smoke test。
后端契约测试通过 `MATH_AGENT_DISABLE_RETRY_WORKER=1` 禁止启动真实重试线程，避免测试退出时等待供应商任务；生产启动不设置该变量，仍会恢复持久化的后台任务。
可选监控部署：`docker compose -f docker-compose.monitoring.yml up --build` 会启动后端、Prometheus（9090）和 Grafana（3000）；Prometheus 抓取 `/ai/metrics` 并加载告警规则，Grafana 自动加载 Dashboard，本地直接运行方式不受影响。
数据库备份：执行 `./scripts/backup_db.sh` 使用 SQLite 在线备份生成 `backups/math_agent-时间.db`，默认保留 14 天（可用 `MATH_AGENT_BACKUP_RETENTION_DAYS` 调整）；可用 `./scripts/check_backup.sh backups/xxx.db` 做无写入完整性检查。恢复前请停止后端，执行 `./scripts/restore_db.sh backups/xxx.db`，脚本会先执行 `PRAGMA integrity_check`。可用 cron 每日执行，例如 `0 3 * * * cd /path/to/Math-Agent && ./scripts/backup_db.sh >> /tmp/math-agent-backup.log 2>&1`。
启动迁移会在 `schema_versions` 表记录当前版本，并以增量方式补齐旧数据库字段；不会重建或删除已有数据。
只读数据巡检接口：`GET /maintenance/integrity` 检查孤立题目关联、孤立关系端点、重复关系和重复概念名称，不会自动修改数据。
修复前预览接口：`GET /maintenance/integrity/repair-preview` 列出可疑记录和建议动作，仍然只读。
管理员先调用 `POST /maintenance/integrity/repair/prepare` 获取 10 分钟一次性确认令牌，再调用 `POST /maintenance/integrity/repair` 并携带令牌和同一组记录 ID；接口会先生成 `math_agent-before-repair-时间.db` 备份，再执行精确删除。
可用 `./scripts/rehearse_restore.sh backups/xxx.db` 做恢复演练；它只恢复到临时目录并检查关键表，不会覆盖生产数据库。
无人值守任务可执行 `./scripts/backup_and_alert.sh`：成功时完成备份、完整性检查和恢复演练；失败时写入日志并在配置 `MATH_AGENT_ALERT_WEBHOOK` 时发送告警。
该脚本同时写入 `backups/backup-status.json`（可用 `MATH_AGENT_BACKUP_STATUS_FILE` 调整），后端可通过 `GET /maintenance/backup-status` 区分自动任务状态。
运维控制台也提供管理员保护的 `POST /maintenance/backup` 手动备份和 `GET /maintenance/backups` 备份列表接口；网页不会直接执行恢复。
Prometheus 指标还包含备份成功/失败次数及最后备份时间戳，可据此配置备份失败或长期未备份告警。
CI 会同时模拟无效数据库路径，验证自动备份失败状态文件能够生成并返回失败码。
CI 启动服务后还会抓取 `/ai/metrics`，检查关键指标和备份告警规则名称存在。
管理员也可调用 `POST /maintenance/backup-alert/notify` 将已记录的备份失败发送到 `MATH_AGENT_ALERT_WEBHOOK`。
默认告警规则已包含 `MathAgentBackupFailed`（1 小时内备份失败）和 `MathAgentBackupStale`（超过 24 小时未备份）。
CI 还会使用无头 Chromium 检查公式测试页的 MathJax 实际渲染结果。
- `POST /ai/retry-queue`：将失败的相关图谱请求加入后台重试队列
- `GET /ai/retry-queue/{job_id}`：查询后台重试任务状态和结果
- `GET /ai/retry-queue`：查看最近后台重试任务
- `POST /ai/retry-queue/{job_id}/retry`：重新触发已结束的失败或成功任务
- `POST /ai/retry-queue/{job_id}/cancel`：取消尚未结束的后台重试任务
重试任务持久化在 SQLite；服务重启时会自动恢复 queued、running 和 retrying 状态的任务。
重试间隔采用指数退避，默认从 1.5 秒开始并封顶 30 秒，可通过 `MATH_AGENT_RETRY_BACKOFF_MAX_SECONDS` 调整；达到最大尝试次数后任务进入 `failed`，可通过任务详情或重试队列重新触发。
`GET /ai/retry-alerts` 还返回最近窗口的每小时失败趋势和当前进程中主/备用模型的成功、失败及失败率；前端告警面板会同步展示这些统计。
`GET /ai/ops-dashboard?window_minutes=60` 汇总窗口内回答数量、平均质量、平均耗时、来源分布、供应商失败率和整体健康状态，前端运营总览每 30 秒刷新。
`GET /ai/ops-dashboard/export?window_minutes=60` 导出同一窗口的 CSV；前端支持 1 小时、6 小时、24 小时和 7 天范围切换。
│
├── FastAPI
│
├── SQLAlchemy
│
├── SQLite
│
├── Models
│   ├── Concept
│   └── Problem
│
└── API
    ├── Concepts
    └── Problems


未来目标：
             LLM
              |
              |
    Problem ---- Knowledge Graph
              |
              |
         Concepts
              |
              |
      Learning Assistant


## Features

### Problem Management

支持保存：

- 题目标题
- 题目内容
- 解答过程
- 难度等级
- 创建时间


### Knowledge Management

当前支持：

- 定义、定理、性质和方法分类
- prerequisite、uses、supports、property_of 等关系
- 关系方向与冲突校验
- 知识网络可视化

### Frontend

`frontend/` 是一个无需构建工具的产品展示界面，包含：

- 数学问题输入与 AI 回答
- AI 回答与对话消息支持 Markdown 标题、列表、代码片段及行内/独立数学公式；MathJax 完成编译后显示排版结果，加载或编译失败时可展开查看原始内容；反引号包裹的常见数学表达式也会转换为公式
- 相关知识点展示
- 知识图谱可视化
- 分步证明审查与错误定位
- MathJax 数学公式排版
- 可持续追问的会话工作台：保存消息、自动压缩旧上下文并恢复历史对话
- 响应式布局与移动端适配
- motion-first 视觉层：滚动进度、指针响应背景轨迹、渐进式内容揭示和 reduced-motion 兼容
- 知识点检索集中在「图谱」页；「笔记与资料」提供学习笔记和教材资料
- 知识图谱节点知识卡片：点击节点打开可拖动浮层，不会跳转到对话区域
- 对话历史只展示已有消息的对话；空对话不会出现在历史列表
- 切换历史对话时恢复最近回答的教材出处、受控验证证据、Agent 过程、相关概念、图谱和反馈上下文
- 工作台提供独立的“运行 Agent 步骤”入口，可直接观察受限 Agent 的多步轨迹、工具证据与失败原因，不必触发完整问答生成

### AI API

- `POST /ai/ask`：数学问答、知识点检索和历史题推荐
- `/ai/ask` 可选 `agent_mode=true`：先执行受限工具预检，再将工具证据交给回答生成；默认关闭以保持旧客户端行为
- `POST /conversations`、`GET /conversations`：创建及查询本地持久化对话
- `GET/PATCH/DELETE /conversations/{conversation_id}`：恢复、命名或删除对话
- `POST /conversations/{conversation_id}/messages/stream`：按会话上下文流式生成下一轮数学回答
- `POST /ai/proof-analyze`：分步检查证明、缺失条件和逻辑错误；外部模型不可用时返回 `review_source=local_rule_fallback` 的本地结构审查，不会将其表述为数学正确性验证
- `POST /ai/tools/exact-arithmetic`：在受限整数与有理数表达式范围内执行可复现的精确计算；自然语言中的常见算式会自动提取，且不执行任意代码
- `POST /ai/tools/exact-calculus`：对次数不超过 12 的单变量多项式做精确求导或有理数边界定积分；不支持变量分母、超越函数或任意代码
- `POST /ai/tools/polynomial-identity`：比较有理数系数单变量多项式的全部系数，返回恒等性及差多项式；不使用有限点代入推断恒等。独立 Agent 支持“验证多项式恒等式 (x+1)^2 = x²+2x+1”。
- `GET /ai/tools/capabilities`：探测 Lean、SageMath、SymPy、OSQP 和 CVXPY 的运行时可用性；可用不等于结论已验证
- `POST /ai/tools/lean-check`：仅验证登记的固定 Lean theorem 模板，并返回 `formally_verified` 或明确失败状态
- `POST /ai/tools/counterexample-search`：在给定整数区间逐点搜索等式反例；未找到反例不等于证明恒等成立
- `POST /ai/agent/plan`：在受限动作白名单内规划下一步行动；规划器只选择动作，不直接执行工具
- `POST /ai/agent/step`：规划并执行一个白名单动作；当前接入知识检索、待验证证明草稿、精确计算、有限反例搜索、登记 Lean 模板检查、证明审查与一次修订闭环，并能明确请求补充条件
- `POST /ai/agent/run`：运行最多 8 步的受控智能体循环；证明任务按检索、草拟、审查推进，计算和反例任务按工具证据停止，保存每步行动、证据和终止状态
- `POST /ai/agent/{request_id}/resume`：补充等待澄清任务列出的缺失参数，继续同一任务并保留历史步骤及剩余预算；数据库原子认领避免重复恢复。页面支持补充参数表单与刷新后读取待补充任务，不支持运行中任务自动续跑。
- `GET/POST /ai/tasks/{request_id}/claims`：读取或创建未验证命题及同任务依赖；`POST /ai/tasks/{request_id}/claims/{claim_id}/retract` 撤回前提并将依赖结论、任务标记为待复核，保留历史工具证据。当前不自动提取命题，也不将用户声明视为数学证明。

本批验收：后端 153 项测试通过；真实浏览器测试了多项式求导、定积分、恒等式检查以及刷新后补充积分上下限继续原任务。精确工具只覆盖声明的多项式范围，三角函数等输入会明确报告范围不足。执行时间预算仅在动作之间检查，不是正在执行调用的硬超时；证明模型超时、一般函数与矩阵工具、完整人工评测仍属后续工作，详见 [优化路线](docs/agent-evolution-roadmap.md)。

- `GET /ai/answers/{answer_id}/evidence`：读取回答关联的结构检查和教材来源证据；结构检查不会被解释为数学正确性
- `GET /ai/tasks/{request_id}/events`：读取问答任务的追加式状态事件和终止前行动轨迹；任务同时保存目标、终止原因和证据摘要
- `GET/POST/PATCH /ai/tasks/{request_id}/subgoals`：读取、创建或更新任务子目标，保存状态、依赖关系和来源
- `GET /ai/tasks/{request_id}/verification-reports`：读取任务的独立验证报告
- `GET /ai/tasks/{request_id}/failed-paths`：读取任务失败动作及原因
- `POST /ai/related-graph`：由 AI 根据问题或完整聊天上下文生成候选知识图谱；相同输入 24 小时内复用缓存
- `GET /ai/graph-candidates`：分页查看候选图谱，可按状态筛选
- `GET /ai/graph-candidates/stats`：查看各审核状态的候选数量
- `POST /ai/graph-candidates/batch-validate`：批量执行候选图谱校验，单条失败不影响其他记录
- `POST /ai/graph-candidates/batch-save-preview`：预览批量保存将新增、替换和跳过的内容
- `POST /ai/graph-candidates/batch-save`：批量幂等保存已通过校验的候选图谱
- `GET /ai/graph-candidates/{candidate_id}`：查看候选图谱及校验状态
- `GET /ai/graph-candidates/{candidate_id}/events`：查看候选图谱生成、编辑、校验和保存时间线
- `PUT /ai/graph-candidates/{candidate_id}`：审核者修改候选图谱；修改后自动回到 `pending`
- `POST /ai/graph-candidates/{candidate_id}/validate`：执行格式和数学语义校验
- `POST /ai/graph-candidates/{candidate_id}/save`：将通过校验的概念和关系幂等写入知识库
- `GET /concepts/graph`：获取知识图谱节点和关系
- `POST /concepts/`：创建知识点；相同名称和领域会幂等复用已有记录，避免重复节点
- `GET /concepts/search?q=...&limit=12`：查询已持久化的知识点，不触发模型生成
- `GET /concepts/{concept_id}/network`：加载指定知识点及其直接关联网络
- `POST /concepts/{concept_id}/aliases`：为已有知识点添加别名
- `GET /concepts/{concept_id}/learning-path`：按前置关系生成“基础 → 当前目标”的学习路径，并检测关系环
- `GET /concepts/learning-progress`：读取本地学习档案的掌握状态、完成比例和下一步建议
- `POST /knowledge/documents`：导入带课程、章节、来源地址和页码片段的可审核知识文档
- `GET /knowledge/documents`：按课程查看已导入文档
- `GET /knowledge/chunks/search`：按课程、章节、片段类型和关键词分页检索原文片段
- `GET /knowledge/concepts/{concept_id}/sources`：查看知识点关联的真实教材片段和页码

可用 `python3 scripts/import_pdf_pages.py <PDF> --pages 14-16 --title ... --course ... --chapter ... --review-status approved` 导入经过人工核对的页码。导入脚本只保存选定片段和绝对来源路径，不会把原始 PDF 提交到仓库；未人工核对的内容应使用默认 `draft` 状态。

首个章节的人工审核练习可用 `PYTHONPATH=backend backend/.venv/bin/python scripts/seed_chapter1.py` 幂等导入；它会创建 4 道证明方法练习，并将每道题关联到第 16 页的教材片段。
- `PUT /concepts/{concept_id}/learning-progress`：持久化单个知识点的 `learning` / `completed` 状态
- `POST /problems/{problem_id}/attempts`：记录学生作答；新作答默认是 `unverified`，不会直接计入掌握
- `GET /problems/{problem_id}/attempts`：读取该题的作答与重测历史
- `PUT /problems/attempts/{attempt_id}/review`：由审核流程写入 `correct` / `partially_correct` / `incorrect`、错误类型和针对性反馈

独立 Agent 入口可直接处理如“求定积分 `x²`，`x` 从 0 到 1”或“求导 `x³ + 2x`”的单变量多项式微积分题。定积分输出精确有理数值和原函数，求导输出精确导函数；这属于受限符号计算证据，不等于形式化证明，也不覆盖一般函数、极限或不定积分。

练习审核不会把所有提交都当成掌握证据：只有 `correct` 且 `independent=yes` 的作答会自动将关联知识点置为 `completed`；提示后完成或部分正确会保持 `learning`，错误作答会返回关联前置知识点作为补救建议。未审核的作答始终保持 `unverified`。

`/ai/ask` 已采用本地知识点优先检索，并使用知识点综合分数排序历史题，减少不必要的 LLM 调用。回答上的“完整度”只表示条件、推理、结论和公式等结构信号是否齐全；在建立人工审核题集和数学正确性评估器前，界面会明确标注“数学正确性未验证”，不会把完整度伪装成正确率。

仓库中的 `data/answer_benchmark.chapter1.json` 是第 1 章的人工审核基准题集，目前包含 54 道覆盖直接证明、逆反命题、反证法、归纳法、反例、缺失条件、连续追问、错误诊断和引用的代表案例。运行 `python3 scripts/validate_answer_benchmark.py` 可检查题目 ID、评分维度和审核标签结构；该脚本只验证基准数据完整性，不会把模型互评冒充数学证明。

人工审核结果应单独保存为 JSON（每条记录包含 `id` 和 `labels.conclusion/conditions/reasoning/citations`），可运行 `python3 scripts/benchmark_report.py --results path/to/review-results.json` 生成覆盖率和四个维度的一致率。未提供人工结果时，脚本只报告题目数量，不输出任何“正确率”。

要对正在运行的本地服务生成可复现的原始回答基线，可执行 `python3 scripts/run_answer_benchmark.py --limit 5` 先跑 5 道题，完整运行时省略 `--limit`。默认请求 `/ai/ask`；增加 `--mode agent-run` 可采集受控多步循环结果。结果写入被 Git 忽略的 `evaluation/runs/<UTC时间>/`，包含基准文件 SHA-256、运行配置、逐题原始响应和耗时；该脚本不自动判定数学正确性，需另行人工审核。

会话工作台会把每一轮用户问题、AI 回答与相关知识点写入 SQLite。每次新提问时，后端结合最近 8 条消息和压缩后的早期摘要构建上下文；因此可直接追问“继续第二步”或“换一种证明”，同时避免把无上限的完整历史持续发送给模型。现有 `/ai/ask` 接口仍保留，方便旧客户端继续使用。

图谱面板中的“查询已有知识点”可以直接检索 SQLite 中已经保存的知识网络；选择结果后会加载该节点及其关系，不会再次调用 AI。问答反馈也已收紧为与回答面板一致的轻量控件，避免占用大块屏幕空间。

相关图谱的典型流程：

```text
问题 → AI 生成候选图谱 → 代码校验 → AI 语义校验 → 显式保存 → 知识库复用
```

前端点击“根据本次对话生成图谱”时，会按时间顺序收集当前聊天框中的全部用户消息和 AI 回复，并将尚未发送的输入框草稿一并作为上下文提交给 `/ai/related-graph`。因此图谱可以综合整段讨论中的定义、追问、例子和推导，而不再只依赖最后一条问题；空对话仍会提示先输入数学问题或知识点。

当当前内容属于已保存对话时，图谱接口会根据 `conversation_id` 从后端读取原始消息（包括未被 MathJax 改写的 LaTeX），并在候选记录中保存 `conversation_id` 与 `source_message_ids`。这为后续显示逐条证据和关系审核提供稳定来源。

候选图谱还会在 `graph_evidence` 中记录节点和关系的来源类型、消息 ID、证据摘录及审核状态。直接出现在对话中的内容标为 `conversation`；模型根据上下文推断但没有直接文字依据的内容标为 `ai_inferred`，两者不会混在一起展示。

浏览器冒烟测试会先复用同名测试知识点，不会在每次运行时重复创建；CI 服务使用临时 SQLite 数据库，测试数据不会写入个人本地知识库。

候选图谱中的新概念在保存前只作为临时节点展示；保存时会按标准名称和别名去重，并按关系优先级处理冲突。已有数据库不会被首次启动或生成操作删除。

候选图谱校验采用短 JSON prompt，只要求 AI 判断明确的数学关系错误，限制输出长度以缩短响应时间。若 AI 返回空响应或服务端截断，系统会执行本地结构校验（节点、边端点、关系类型和自环）；结构合法时以 `fallback_local` 标记完成校验并继续幂等入库，明显非法的图谱仍会被拒绝。校验失败原因和降级模式会写入候选图谱审计事件。

知识图谱中的节点可点击或使用键盘 Enter/空格打开可拖动的概念卡片。卡片会显示定义、关联知识、证据来源和推荐学习顺序；点击节点不会自动滚动或跳转到对话区域。学习状态只由审核后的独立作答证据更新，状态保存在 SQLite 的 `concept_learning_progress` 表中，重启后端或重新打开页面仍会保留。

“知识库”入口提供本地知识点检索。可按关键词和概念、定理、性质、方法筛选结果；打开知识点后可以加载已有关系网络，或将“请结合知识点继续讲解”的请求带入当前聊天输入框。该面板复用 `/concepts/search` 和 `/concepts/{concept_id}/network`，不会因为搜索而调用模型生成新内容。

启动前端展示页：

```bash
cd frontend
python3 -m http.server 5500
```

浏览器打开：`http://127.0.0.1:5500`

同时启动后端：

```bash
cd backend
./.venv/bin/python -m uvicorn app.main:app --reload
```


## Tech Stack

Backend:

- Python
- FastAPI
- SQLAlchemy
- SQLite


Development:

- Git
- GitHub
- VS Code


## Installation

Clone repository:

```bash
git clone https://github.com/jrhhhh/Math-Knowledge-Agent.git
cd Math-Knowledge-Agent/backend
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
```

在 `backend/.env` 配置 `DEEPSEEK_API_KEY`，然后启动后端：

```bash
./.venv/bin/python -m uvicorn app.main:app --reload
```

接口文档位于 [localhost:8000/docs](http://127.0.0.1:8000/docs)。

前端另开一个终端启动：

```bash
cd frontend
python3 -m http.server 5500
```

访问：`http://127.0.0.1:5500/index.html`

## Verification

从项目根目录运行前端测试，再进入后端目录检查图谱和数学实验：

```bash
node --test frontend/tests/*.cjs
cd backend
./.venv/bin/python -m unittest tests.test_graph_workflow tests.test_graph_navigation tests.test_math_lab_explore tests.test_math_lab_extra -v
```

运行浏览器冒烟测试（需先启动前后端，并安装 Playwright）：

```bash
npm install --no-save playwright
npx playwright install chromium
node scripts/browser_smoke.mjs
```

浏览器冒烟脚本覆盖 MathJax、对话历史、知识卡片和部分数学实验。脚本会通过 API 写入测试数据，请连接测试数据库。

## Roadmap
Phase 1: Backend Foundation
- Database
- API
- Data Models
Phase 2: Knowledge Graph
- Concept relationships
- Problem knowledge mapping
Phase 3: AI Agent
- Automatic problem understanding
- Knowledge extraction
- Proof explanation
- Learning recommendation
Author
jrhhhh

---


## 学习工作台升级（2026-10-11）

已增加讲解/提示/检查解答分区、逐步来源与工具依据、作答修订与间隔复习、知识路径、笔记、教材 PDF 导入与校对、数学交互实验和可追溯学习统计。图谱支持展开到宇宙视图、拖动、缩放与显示全部；站点保持蓝白液态玻璃主题，统一图标、卡片和响应式布局。实验区所有下拉框的箭头统一向内留出 18px。

“笔记”页默认选择“全部笔记”，同时列出当前与已归档的笔记，并标出收藏、归档状态及总数/筛选结果数。可按课程、关键词和状态筛选；“收藏”也包含已归档的收藏笔记。笔记原有的编辑、归档恢复、导出 Markdown 和返回教材原页入口继续可用。

“知识库”中的教材校对区优先展示 PDF 原页：原页排在校对控件前，并占满阅读区宽度；原页高度随视口扩大，文字提取与审核控件移至下方。内嵌 PDF 会请求收起导航侧栏，实际显示仍取决于浏览器内置 PDF 阅读器；仍可使用“打开原稿”在独立标签页阅读。

完整验收证据、运行命令与能力边界见 [产品升级交付记录](docs/product-upgrade-validation.md)。教材伴读的技术路线见 [可行性分析](docs/textbook-copilot-feasibility.md)，该分析本身不表示伴读功能已经交付。浏览器截图、验收数据库和上传的教材属于本地资料，不进入版本库。


## 教材伴读（2026-10-11）

导航栏新增独立“教材伴读”栏目，复用现有课程资料、模型服务、笔记与练习数据。桌面提供 PDF 原页与对话双栏，可拖动调整宽度；手机切换阅读与对话。PDF.js 支持连续阅读、原 PDF 目录、页码、缩放、书签和文字层选择。

每轮可针对当前页、选段或连续 1–10 页提问，支持解释、补全推理、举例/反例、只给提示与连续追问。回答流式显示，可停止生成；引用可返回原页。阅读位置、缩放、栏宽、书签与教材讨论保存在后端，切书隔离，刷新恢复。

讲解可保存到原有笔记，保留使用时的教材内容版本，并从笔记返回原页。生成练习先成为草稿，人工核对题目和参考解答后才能加入练习；不会自动授予正确性或掌握状态。

无文字层页面需通过“本页文字与校对”补录；数学 OCR、自动章节结构和前置知识检索属于后续增强。原 PDF 目录的定位错误不会被当作正文页码纠正。使用前需在后端配置现有模型服务；已上传 PDF 不进入 Git。阅读数据备份应同时覆盖 SQLite 与 `backend/uploads/textbooks/`。

操作、接口、测试与实际验收边界见 [教材伴读交付记录](docs/textbook-companion-validation.md)。菜单栏的阅读器样式已隔离，手机八个入口采用两行布局。

教材伴读支持“生成知识图谱”：根据当前教材讨论生成可审核的候选图谱，保留 PDF 页码、讨论出处与来源版本，知识卡片可返回原教材讨论。学习页的“生成本次对话图谱”按钮位于发送按钮旁。生成不等于数学验证，入库继续使用现有校验流程。

### Hardy 数学分析教材逐节图谱试跑（更新于 2026-10-14）

已通过教材伴读按原书小节生成并保存 §1–§17 的知识图谱候选，逐页核对同页章节边界；§9 包含大小关系、相反数、模和 Examples IV，§10 覆盖实数加法与减法构造及 Examples V，§11–§12 分别覆盖实数乘除法和 √2 的构造。§13 候选 #23 覆盖 PDF 第38–39页（书内第22–23页）；§14 候选 #24 覆盖 PDF 第40页 §14 标题至第42页 §15 标题前，包含 Examples VIII 1–12。§15 候选 #27 覆盖 PDF 第42–45页（书内第26–29页），记录连续统、根式方程和 π，确认本节范围没有 Examples IX；§16 候选 #28 覆盖 PDF 第45–46页（书内第29–30页），记录连续实变量、变量值域及数值/非数值变量，确认范围内没有 Examples XVII；§17 候选 #29 覆盖 PDF 第46–48页（书内第30–32页），记录实数分割、端点存在证明、Dedekind 定理、连续统的 closed 性质及区间分割，确认范围内没有 Examples XVIII。§15–§17 的 AI 语义服务均返回空响应，实际使用本地结构校验。OCR 公式、具体教材证据和数学正确性仍需逐项人工审核。逐节页码、候选编号、人工修订和未完成项记录在 [Hardy 逐节清单](docs/hardy-section-inventory.json) 与 [产品审计记录](docs/hardy-product-audit.md)。§8 的候选已保存，但图谱生成来源范围漏记了 PDF 第32页开头的 §8 末句，清单中标为需补齐来源后再算完整。候选保存和结构校验均不代表数学结论已获完整证明。教材 PDF、运行数据库和浏览器截图保留在本地，不提交到仓库。

### 在 Obsidian 浏览知识库

在图谱或「笔记与资料 → 学习笔记」中点击「导出到 Obsidian」，选择要打包的内容并下载 ZIP。将 ZIP 解压到独立文件夹，在 Obsidian 中选择「打开本地仓库」并选中该文件夹，再打开「知识库索引」。

导出的是当前已保存的知识图谱和学习笔记快照。知识点页面保留关系方向，可以在 Obsidian 用反向链接和关系图浏览。学习笔记包含收藏、归档和来源快照。修改 Obsidian 里的 Markdown 不会回写 Math-Agent。重新导出时可解压到新的文件夹，保留自己的编辑。当前导出包用于在 Obsidian 中浏览，Math-Agent 工作台内显示的是自身的知识图谱。

浏览器验收覆盖 1440px 和 390px 下的导出入口、内容选择、失败重试和下载。实际 ZIP 已解包核对索引链接、同名知识点链接、公式原文和来源快照。Obsidian 客户端内的公式渲染和关系图尚未实测。
