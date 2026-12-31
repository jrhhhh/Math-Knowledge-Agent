<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="frontend/brand-logo-dark-squircle.png" />
    <source media="(prefers-color-scheme: light)" srcset="frontend/brand-logo-squircle.png" />
    <img src="frontend/brand-logo-squircle.png" alt="Math Agent Logo" width="84" />
  </picture>
  <h1>Math Agent</h1>
  <p><strong>面向严肃数学学习、原版教材伴读与证明训练的本地研究型 AI 工作台</strong></p>
  <p>连接原版 PDF 教材 · 受控符号计算 · 知识图谱 · 定向练习与间隔复习 · Obsidian 知识库</p>

  <p>
    <a href="https://github.com/jrhhhh/Math-Knowledge-Agent/actions/workflows/ci.yml"><img src="https://github.com/jrhhhh/Math-Knowledge-Agent/actions/workflows/ci.yml/badge.svg" alt="Math Agent CI" /></a>
    <img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12" />
    <img src="https://img.shields.io/badge/FastAPI-0.110+-009688?logo=fastapi&logoColor=white" alt="FastAPI" />
    <img src="https://img.shields.io/badge/SQLAlchemy-2.0-D71F00?logo=sqlalchemy&logoColor=white" alt="SQLAlchemy 2.0" />
    <img src="https://img.shields.io/badge/Pydantic-v2-E92063?logo=pydantic&logoColor=white" alt="Pydantic v2" />
    <img src="https://img.shields.io/badge/SQLite-Local--First-003B57?logo=sqlite&logoColor=white" alt="SQLite" />
    <img src="https://img.shields.io/badge/DeepSeek-OpenAI%20SDK-4D6BFE" alt="DeepSeek API" />
    <img src="https://img.shields.io/badge/SymPy%20%26%20NumPy-Scientific-3B5526?logo=sympy&logoColor=white" alt="SymPy and NumPy" />
    <img src="https://img.shields.io/badge/Lean%204.19%20%26%20Mathlib%204-Formal%20Review-5B4CF5" alt="Lean 4.19 and Mathlib 4" />
  </p>
  <p>
    <img src="https://img.shields.io/badge/JavaScript-ES6+%20Zero--Build-F7DF1E?logo=javascript&logoColor=black" alt="JavaScript ES6+" />
    <img src="https://img.shields.io/badge/CSS3-Liquid%20Glass%20UI-1572B6?logo=css3&logoColor=white" alt="CSS3 Liquid Glass" />
    <img src="https://img.shields.io/badge/MathJax-3-1E40AF" alt="MathJax 3" />
    <img src="https://img.shields.io/badge/PDF.js-Reader-DC2626" alt="PDF.js" />
    <img src="https://img.shields.io/badge/Playwright-E2E-2EAD33?logo=playwright&logoColor=white" alt="Playwright" />
    <img src="https://img.shields.io/badge/Docker%20Compose-Monitoring-2496ED?logo=docker&logoColor=white" alt="Docker Compose" />
    <img src="https://img.shields.io/badge/Prometheus%20%26%20Grafana-Observability-E6522C?logo=prometheus&logoColor=white" alt="Prometheus and Grafana" />
    <img src="https://img.shields.io/badge/GitHub%20Actions-CI-2088FF?logo=githubactions&logoColor=white" alt="GitHub Actions CI" />
  </p>

  <p>
    <a href="#界面实拍预览">界面预览</a> ·
    <a href="#为什么选择-math-agent">核心理念</a> ·
    <a href="#技术栈与工程能力全景">技术栈总览</a> ·
    <a href="#学习与知识沉淀闭环">学习闭环</a> ·
    <a href="#六大核心工作区">核心工作区</a> ·
    <a href="#快速开始">快速开始</a> ·
    <a href="#测试验证与监控部署">测试与监控</a> ·
    <a href="#专题文档索引">专题文档</a>
  </p>
</div>

---

## 界面实拍预览

| 数学对话与 SymPy 锁定分步推导（浅色冰川） | 宇宙级知识图谱与停靠检查器 |
| :---: | :---: |
| ![数学对话与 SymPy 锁定分步推导](docs/screenshots/study-sympy.png) | ![知识图谱与停靠检查器](docs/screenshots/graph-inspector.png) |
| *SymPy 0.01s 精确验算 + 划词引用追问 + 5 栏记忆锚点 + Markdown 导出* | *分层星系钻取 + 一键返回全图 + 右侧 4 Tab 检查器（概览 / 出处 / 路径 / 关系编辑）* |

| 数学分析 3D 参数实验室（浅色冰川） | 深海蓝玻深色主题（双主题自适应图标与 SVG） |
| :---: | :---: |
| ![数学分析三维参数实验](docs/screenshots/math-lab-3d.png) | ![深海蓝玻深色主题数学实验室](docs/screenshots/dark-studio.png) |
| *SymPy 符号解析 + 可旋转三维曲面与实时偏导/定义域校验* | *深海蓝玻双主题自适应 Logo + 语义化 SVG 坐标轴/网格配色* |

---

## 为什么选择 Math Agent？

通用 AI 聊天工具擅长快速生成流畅文本，却容易在严肃数学学习中暴露四个痛点：**幻觉公式难溯源、长推导丢失前提、把“回答写得全”误判成“证明已正确”、以及知识无法沉淀为可复习体系**。Math Agent 围绕“可核验、可溯源、可长期积累”重新设计了完整工作台：

- **证据严格分级**：明确区分「已审核教材出处 `[S#]`」、「受控精确计算证据」、「模型推导讲解」与「人工审核掌握度」；系统始终标注“完整度 ≠ 数学正确率”，未审核作答绝不自动计入掌握。
- **长链路推导不丢前提**：内置 **5 栏结构化对话记忆**（定义与假设 / 符号约定 / 已证引理 / 待解疑问 / 已否定路径）与 **12k–14k 动态字符预算**，并支持将知识点、教材片段、学习笔记显式钉选为本轮上下文。
- **原版 PDF 页码级溯源生长**：伴读讨论、个人笔记与候选知识图谱均保留 PDF 页码与 `SHA-256` 原文快照；图谱候选需经校验与审核后幂等入库，已纠正回答可标记撤回并自动排除出后续上下文。
- **本地优先与知识主权（Local-First）**：所有对话、教材、图谱与练习记录均保存在本地 SQLite；支持一键将已保存的知识图谱与笔记打包为双向链接 Markdown ZIP 导入 Obsidian。

---

## 技术栈与工程能力全景

> 本表汇总项目**实际落地使用**的技术栈与工程实践，便于快速了解系统实现深度与技术选型。

| 技术领域 | 使用工具与框架 | 项目工程落地与实践 |
| --- | --- | --- |
| **后端与数据架构** | `Python 3.12`、`FastAPI`、`SQLAlchemy 2.0`、`Pydantic v2`、`SQLite (WAL)`、`Uvicorn`、`SSE (StreamingResponse)` | 模块化 REST + SSE 路由（`ai.py` 已按问答/图谱/工具/运维/检索解耦）；`schema_versions` 无损增量迁移（**v14**）；SQLite **WAL 模式**、遥测存储统计与清理维护（`GET /maintenance/storage-stats`、`POST /maintenance/cleanup-telemetry`）；统一 `utcnow_naive()` 零弃用警告；`X-Admin-Key` 鉴权 |
| **AI Agent 与大模型工程** | `OpenAI Python SDK`、`DeepSeek API`（主备容灾 + 深度思考动态超时）、`RAG 检索增强`、混合 Agent 规划器、`Prompt Engineering`、`Circuit Breaker`、零 Key 本地视觉/OCR | **SymPy 锁定结论 + DeepSeek 分步推导**双模式协同；本地别名/CJK bi-gram 粗排（`<16ms`）+ 语义缓存；5 栏结构化记忆、`agent_claims` 可撤回命题依赖账本；**零 `.env` PDF 框选视觉伴读与公式 OCR**（远程视觉 → Ollama 自动探测 → macOS Apple Vision 分行 + `rapid-latex-ocr` ONNX + DeepSeek 讲解桥接） |
| **符号计算与形式化核验** | `SymPy 1.14`、`NumPy`、`Lean 4.19 + Mathlib 4`（常驻 LSP）、`SQLite FTS5`、`pypdf`、AST 白名单引擎、`multiprocessing`、`SHA-256` | SymPy 暖进程池（带超时保护）覆盖 12 类操作（含多元分析、Lagrange KKT 与表达式等价性）+ 12 条精选反例库；**Lean 4 锁定签名分步形式化 Review（L1–L4）**：常驻 `lean --server` LSP 暖进程（热编辑 **~0.2s**）、实时 `$/lean/plainGoal` Infoview 与 `hover`、**L4 三级无剧透苏格拉底提示（含内核 `exact?` 探测）**、**38 个已验证锁定模板（14 Init + 24 Mathlib 4.19，含 Egorov/测度论）**、离线 **163,270 条 Mathlib FTS5 引理索引**、反捷径检测、实数/整数反例联动与 `#print axioms` / 元编程护栏 |
| **前端交互与数据可视化** | `JavaScript (ES6+ Modules)`、`HTML5`、`CSS3`、`Markdown + LaTeX + GFM 表格`、`SVG` 星系图谱、`PDF.js`、`MathJax 3.2.2（离线内置）` | 零构建模块化桌面工作台（新增 **今日学习仪表盘** `today-dashboard.js` 与 `lean-studio.js` 实时 Infoview / L1-L3 苏格拉底提示 / Mathlib 检索 / 错因画像 / 导入与一键批量锁定签名向导；`frontend/vendor/mathjax/` 全离线零外网 CDN）；`Blue Liquid Glass` 双主题与自适应 Logo |
| **自动化测试与 AI 评测** | `Python unittest`（**289 个**零警告单元测试）、`Node.js Test Runner (node:test)`、`Playwright (Headless Chromium)`、`GitHub Actions Lean 4.19 CI` | `-W error::DeprecationWarning:app` 严格零警告门禁；GitHub Actions 自动缓存并安装 `Lean 4.19` 实跑 14 个 `Init` 模板与 LSP 协议回归，本地隔离测试库覆盖全部 38/38 模板、L4 无剧透契约、今日学习仪表盘与本地 OCR；Playwright E2E 冒烟验证离线 MathJax 与核心交互 |
| **DevOps、容器化与可观测性** | `Git`、`GitHub Actions CI/CD`、`Docker`、`Docker Compose`、`Prometheus`、`PromQL / promtool`、`Grafana Dashboard`、`Bash` 运维脚本、`Rotating Logging` | 每次 push/PR 自动执行编译、单测、备份/恢复演练、告警规则校验与 Playwright 冒烟；容器化监控栈抓取 `/ai/metrics`；在线热备、`PRAGMA integrity_check` 与两阶段完整性修复 |

---

## 学习与知识沉淀闭环

```mermaid
flowchart LR
    A["导入 PDF 教材<br/>与批量校对队列"] --> B["原文对照伴读<br/>跨页检索 / 参考篮"]
    B --> C["多轮深度追问<br/>记忆锚点 / 证明审查 / 受控计算"]
    C --> D["待审核候选图谱<br/>与证据快照笔记"]
    D --> E["定向生成习题<br/>人工核对入库"]
    E --> F["作答提交 / 辅助检查<br/>人工审核首错与修订"]
    F --> G["1/3/7/14/30 天<br/>间隔重测与掌握度更新"]
    G --> H["导出 Obsidian<br/>双向链接 Markdown 仓库"]
```

---

## 六大核心工作区

| 工作区 | 导航入口 | 核心能力与交互亮点 |
| --- | --- | --- |
| **数学对话与证明审查** | `学习` | 「讲解题目 / 给我提示 / 检查解答」三模式；SSE 流式进度条与可折叠深度思考链；**受控 SymPy 符号验算（含多元分析/Lagrange KKT/等价性检查）**与**「锁定结论 + DeepSeek 分步推导」**协同；内置 **Lean 4 锁定签名分步形式化 Review**（35 个模板、实时光标 Infoview Goal/Hover、Mathlib 4.19 中文引理检索、可撤回命题依赖账本、反捷径告警与实数/整数反例联动）；5 栏结构化记忆锚点、上下文钉选与整段对话导出 Markdown。 |
| **教材伴读工作台** | `教材` | `PDF.js` 原页对照阅读（目录/书签/缩放/文字层选择），切书隔离并自动恢复进度；支持**在原 PDF 上框选图/公式**（零 Key 自动走 macOS Vision + `rapid-latex-ocr` 本地公式 OCR 或 Ollama 视觉伴读，一键回填本页校对）；并打通 **`起草 Lean 签名并入题库`** / **`→ Lean 证明题`** 直通桥；右栏提供 **`伴读对话 / 练习草稿` 双分页 + `宽栏` 切换**、原地 SymPy 验算、跨页参考篮（最多 12 段）与已纠正回答撤回隔离。 |
| **宇宙级知识图谱** | `图谱` | 支持「学科 → 主题 → 局部网络」逐层星系钻取、AI 主题细分与全屏缩放探索；点击节点打开**右侧停靠检查器抽屉**（移动端自动切为底部抽屉），提供 `概览 / 出处 / 路径与练习 / 关系编辑` 四分页；支持**节点选中锁定高亮**、前进后退面包屑、**双概念固定对比**、直接修改/反转/删除关系，以及 **`＋ 加入对话上下文`**（不覆盖草稿）。 |
| **数学交互实验室** | `实验` | 数学分析覆盖导数切线、黎曼积分、级数部分和与可旋转三维二元曲面；高等代数覆盖矩阵变换、线性方程组、二次型、SVD 与分解迭代。所有计算由后端 `SymPy` / `NumPy` 实时执行，支持带着当前实验参数一键回到对话继续提问。 |
| **定向练习与间隔复习** | `练习` | 支持按知识点、难度、题数与训练目标生成辅助习题草稿并收藏至习题本；**深度集成 Lean 4 锁定签名练习**（`从 Lean 模板导入题` 一键导入 35 个已验证模板、`批量起草签名` 向导、`Lean ✓` 徽章、直接 Lean 预检与骨架生成、修订步骤 Diff 与分步中文回译）；打通**作答记录 → Lean / 模型辅助检查 → 人工审核 → 修订重交 → `1/3/7/14/30` 天间隔复习队列**（自然语言形式化草稿最高仅标 `formal_draft_verified`，绝不自动覆盖人工正确性）。 |
| **笔记与教材校对** | `笔记` | 学习笔记保留原始回答与证据快照，支持课程/关键词/收藏/归档筛选与 Markdown 导出；教材资料页提供**审核进度条、页码区间筛选与批量选择（含 Shift 连选）、单页一键 OCR 清洗与撤销、批量 OCR 清洗（Unicode / LaTeX 双模式）、快捷键校对与最近校对活动追溯**；支持一键打包导出 Obsidian ZIP。 |

---

## 系统架构与项目目录

```mermaid
flowchart TB
    User["用户 · 桌面端 / 移动端"] --> FE["零构建前端工作台<br/>HTML5 · CSS3 Liquid Glass · ES6+ · PDF.js · MathJax 3 · SVG"]
    FE -->|"REST JSON / SSE"| API["FastAPI + Uvicorn + Pydantic v2"]
    API --> Core["AI Agent 与上下文引擎<br/>RAG · 5 栏记忆 · 证明审查 · 受控白名单规划"]
    Core --> Math["受控计算与形式化核验<br/>SymPy · NumPy · Lean 4.19 LSP + Mathlib 4"]
    Core --> LLM["DeepSeek / 备模容灾 / 本地 OCR<br/>熔断器 · 重试队列 · Vision + ONNX OCR"]
    API --> DB["SQLAlchemy 2.0 + SQLite (WAL)<br/>schema_versions v14 + 本地 PDF 原稿"]
    API --> Mon["Prometheus / Grafana / 轮转日志"]
```

```text
Math-Agent/
├── frontend/                     # 零构建前端工作台（HTML5 / CSS3 / ES6+ Modules）
│   ├── index.html                # 主入口与六大工作区骨架
│   ├── vendor/mathjax/           # 离线内置 MathJax 3.2.2（零外网 CDN 依赖）
│   ├── design-*.css / *.js       # Blue Liquid Glass 双主题系统与交互增强
│   ├── markdown-math.js          # 统一 Markdown + LaTeX + GFM 表格 + 可复制代码块渲染器
│   ├── today-dashboard.js        # 今日学习仪表盘（待复习、待校对章节、未完推导、薄弱前置与 Lean 画像）
│   ├── lean-studio.js            # Mini Lean Studio（实时 LSP Infoview、L1-L3 苏格拉底提示、Mathlib 检索、步骤 Diff、向导弹窗）
│   ├── app.js / chat-context.js  # 对话流、记忆锚点、命题依赖账本、上下文钉选与 Markdown 导出
│   ├── graph-inspector.js        # 知识图谱右侧停靠 4 Tab 检查器抽屉与关系编辑
│   ├── management-panels.js      # 按需懒加载与可见性门控的运维管理面板（含 LSP/索引/存储状态）
│   ├── course-reader.js          # PDF.js 教材伴读、框选视觉/OCR 回填、原地 SymPy 与 → Lean 直通桥
│   ├── graph-*.js                # 静态 SVG 与分层星系图谱引擎
│   ├── math-lab*.js              # 数学分析与高等代数交互实验
│   ├── practice.js / review.js   # 定向练习、Lean 分步 Review、人工审核与间隔复习队列
│   ├── textbooks.js / notes.js   # 教材页码区间批量校对、OCR 清洗、笔记与 Obsidian 导出
│   └── tests/                    # Node.js 前端单元测试（node:test）
├── backend/
│   ├── requirements-ocr.txt      # 可选零 Key 本地公式 OCR 依赖（rapid-latex-ocr 等）
│   ├── app/
│   │   ├── main.py               # FastAPI 应用装配与启动恢复
│   │   ├── migrations.py         # SQLite 无损增量迁移（SCHEMA_VERSION = 14）
│   │   ├── database.py           # SQLite WAL / busy_timeout / synchronous 连接调优
│   │   ├── core/time_utils.py    # 统一 naive-UTC 时间工具（零 DeprecationWarning）
│   │   ├── api/                  # 模块化 REST / SSE 路由（ai / ai_tools / problems / course_reader / maintenance 等）
│   │   ├── ai/                   # lean_lsp / lean_check / lean_review / lean_tutor / mathlib_index / lean_counterexample / local_vision / counterexamples / symbolic_math
│   │   └── models/               # SQLAlchemy 2.0 数据模型（含 formal_statement / lean_review_json 等字段）
│   ├── tests/                    # 289 个 Python 单元测试（unittest，严格零警告）
│   └── Dockerfile                # 后端容器构建文件
├── scripts/                      # setup_mathlib.sh、冒烟测试、Playwright E2E、备份恢复与评测脚本
├── data/                         # 第 1 章 54 题人工审核基准题集
├── docs/                         # 架构、运维 API 速查、Hardy 教材审计与专题文档
├── .github/workflows/ci.yml      # GitHub Actions 自动化 CI 流水线
└── docker-compose.monitoring.yml # 可选 Prometheus + Grafana 监控栈
```

---

## 快速开始

### 环境要求
- **Python 3.11+**（CI 使用 `3.12`）
- **Node.js 18+**（仅运行前端单测与 Playwright 冒烟时需要；日常使用前端无需构建）

### 1. 安装后端依赖并配置环境变量

```bash
git clone https://github.com/jrhhhh/Math-Knowledge-Agent.git
cd Math-Knowledge-Agent/backend
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
```

创建 `backend/.env` 并填入模型密钥（更多可选项见 [运维配置与 API 速查](docs/operations-and-api.md)）：

```env
DEEPSEEK_API_KEY=your_api_key_here
# 可选覆盖：
# DEEPSEEK_BASE_URL=https://api.deepseek.com
# DEEPSEEK_MODEL=deepseek-flash
# DEEPSEEK_TIMEOUT_SECONDS=20
```

### 2. 启动前后端服务

终端 1 —— 启动后端 API（默认 `http://127.0.0.1:8000`，交互式 OpenAPI 文档位于 `/docs`）：

```bash
cd Math-Knowledge-Agent/backend
./.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

终端 2 —— 启动零构建前端静态服务：

```bash
cd Math-Knowledge-Agent/frontend
python3 -m http.server 5500
```

浏览器访问：`http://127.0.0.1:5500/index.html`

### 3. 可选：一键解锁零 `.env` Mathlib 4 与本地公式 OCR

无需在 `.env` 中配置额外视觉 Key 或 Mathlib 路径，运行一次即可自动发现并开箱即用：

```bash
# 预编译 Mathlib 4 (v4.19.0) 缓存至 ~/.math-agent/lean-mathlib（解锁 21 个 Mathlib 模板与 LSP）
./scripts/setup_mathlib.sh

# 安装可选本地公式 OCR 依赖（解锁 PDF 框选公式转 LaTeX；纯几何图可配合本机 Ollama 视觉模型自动探测）
cd backend && ./.venv/bin/python -m pip install -r requirements-ocr.txt
```

### 4. 可选：导入示例教材与章节练习

```bash
# 导入人工核对的教材页码片段（原始 PDF 不会进入 Git）
python3 scripts/import_pdf_pages.py <PDF路径> --pages 14-16 --title "教材标题" --course "课程名" --chapter "第1章" --review-status approved

# 幂等导入第 1 章 4 道证明方法审核练习
PYTHONPATH=backend backend/.venv/bin/python scripts/seed_chapter1.py
```

---

## 测试验证与监控部署

为避免测试数据污染个人本地知识库，运行后端测试时建议指定临时 SQLite 路径：

```bash
# 后端全量单元测试（289 用例，严格零 app DeprecationWarning）
cd backend
rm -f /tmp/math-agent-unittest.db
MATH_AGENT_DB_PATH=/tmp/math-agent-unittest.db MATH_AGENT_DISABLE_RETRY_WORKER=1 \
  ./.venv/bin/python -W error::DeprecationWarning:app -m unittest discover -s tests -q

# 前端全量语法检查与单元测试（项目根目录）
cd ..
for f in frontend/*.js; do node --check "$f" || exit 1; done
node --test frontend/tests/*.cjs

# 前后端无写入接口冒烟检查
WEB_URL=http://127.0.0.1:5500 ./scripts/smoke_test.sh

# Playwright 浏览器 E2E 冒烟检查（需先启动前后端并连接测试库）
npm install --no-save playwright && npx playwright install chromium
node scripts/browser_smoke.mjs
```

### 工程可靠性与监控栈（可选）

- **高可用与降级**：支持主备双模型切换、熔断器、流式断连取消、持久化后台重试队列与本地结构降级。
- **备份与自愈**：提供 [backup_db.sh](scripts/backup_db.sh)、恢复演练与两阶段数据完整性修复（详见 [运维配置与 API 速查](docs/operations-and-api.md)）。
- **一键监控部署**（含 Prometheus `9090`、Grafana `3000` 及默认告警规则 [prometheus-alerts.yml](prometheus-alerts.yml)）：

```bash
docker compose -f docker-compose.monitoring.yml up --build
```

> 隐私说明：本地 SQLite 数据库（`*.db`）、环境变量（`.env`）、上传的私人教材 PDF（`backend/uploads/`）、评测运行快照与浏览器验收截图均已通过 `.gitignore` 排除，不会提交至代码仓库。

---

## 专题文档索引

| 类别 | 文档 | 内容简介 |
| --- | --- | --- |
| **架构与运维** | [系统架构](docs/architecture.md) · [运维配置与 API 速查](docs/operations-and-api.md) | 真实分层架构、完整环境变量、API 路由速查、备份恢复与基准评测命令 |
| **产品设计** | [产品设计](docs/product.md) · [学习工作台升级验收](docs/product-upgrade-validation.md) | 核心用户场景、功能边界与验收证据 |
| **核心模块** | [知识点学习工作台](docs/concept-workbench.md) · [辅助习题生成](docs/concept-exercises.md) · [图谱性能记录](docs/graph-performance.md) | 局部网络钻取、工作台联动与性能实测数据 |
| **数学实验** | [实验清单与接口](docs/math-lab-exploration.md) · [级数与曲面说明](docs/series-surface-lab.md) | 数学分析与高等代数实验参数、数值范围与边界 |
| **教材伴读实测** | [教材伴读交付记录](docs/textbook-companion-validation.md) · [可行性分析](docs/textbook-copilot-feasibility.md) | 原页快照、撤回隔离与伴读 API 验收 |
| **Hardy 逐节审计** | [逐节实测记录](docs/hardy-product-audit.md) · [237 节进度清单](docs/hardy-section-inventory.json) · [第 1 章习题索引](docs/hardy-chapter1-exercises.json) | 使用 *A Course of Pure Mathematics*（第三版）验证真实伴读与图谱工作流 |
| **演进路线** | [Agent 演进路线](docs/agent-evolution-roadmap.md) | 受控工具、证据校验与长期评测规划 |

### 演进里程碑与下一步方向
- [x] **通用 SymPy 受控符号引擎与锁定分步推导**：已上线 AST 白名单 SymPy 工具集（极限/高阶导数/积分/泰勒展开/矩阵特征值/线性方程组/ODE/方程求解 + 代数回代自检），支持「SymPy 锁定结论 + DeepSeek 分步推导」与教材伴读原地验算。
- [x] **前后端核心结构解耦与零警告治理**：`backend/app/api/ai.py` 已拆分为 6 个高内聚模块，前端 `app.js` 拆出 `chat-context.js` / `graph-inspector.js` / `management-panels.js` 与共享 `markdown-math.js`；全部 `datetime.utcnow()` 弃用警告清零。
- [x] **教材校对与检索提速**：1,060 概念库本地检索优化至 `<16ms`；教材校对支持页码区间批量审核、Shift 连选、可回滚 OCR 数学符号一键清洗与活动进度追溯。
- [x] **Lean 4 锁定签名分步形式化 Review（L1–L4）**：上线常驻 `lean --server` LSP 暖进程、实时光标 Infoview（Goal / Hover）、38 个已验证锁定模板（14 Init + 24 Mathlib 4.19，含 Egorov/测度论）、离线 163k 条 Mathlib FTS5 引理索引、L4 三级无剧透苏格拉底提示（含 `exact?` 内核探测）与错因画像推题、反捷径检测、实数/整数反例联动、题库一键批量锁定签名向导及 GitHub Actions Lean 4.19 CI。
- [x] **今日学习仪表盘**：独立侧栏 `今日` 工作区按需聚合待复习题目、未校对高频教材章节、未完作答与最近推导、薄弱前置知识点及 Lean 证明画像，零干扰对话与其他板块，支持一键直达对应学习环节。
- [x] **零 `.env` 本地公式 OCR 与 P0/P2 工程加固**：上线 SQLite WAL 与遥测清理维护、离线内置 MathJax 3.2.2、SymPy 多元分析/Lagrange KKT/等价性与超时隔离、12 条精选反例库、可撤回命题依赖账本，以及 PDF 框选视觉伴读/本地 OCR（macOS Vision + `rapid-latex-ocr` + Ollama 自动探测）。
- [ ] **混合检索与语义重排**：在本地词汇/bi-gram 粗排基础上引入 BM25 + 轻量本地向量召回，进一步提升超长教材跨章命中率。

---

## Author

**jrhhhh** · [GitHub Repository](https://github.com/jrhhhh/Math-Knowledge-Agent)
