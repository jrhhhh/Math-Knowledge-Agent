<div align="center">
  <img src="frontend/brand-logo.png" alt="Math Agent Logo" width="84" />
  <h1>Math Agent</h1>
  <p><strong>面向严肃数学学习、原版教材伴读与证明训练的本地研究型 AI 工作台</strong></p>
  <p>连接原版 PDF 教材 · 受控符号计算 · 知识图谱 · 定向练习与间隔复习 · Obsidian 知识库</p>

  <p>
    <img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12" />
    <img src="https://img.shields.io/badge/FastAPI-0.110+-009688?logo=fastapi&logoColor=white" alt="FastAPI" />
    <img src="https://img.shields.io/badge/SQLAlchemy-2.0-D71F00?logo=sqlalchemy&logoColor=white" alt="SQLAlchemy 2.0" />
    <img src="https://img.shields.io/badge/Pydantic-v2-E92063?logo=pydantic&logoColor=white" alt="Pydantic v2" />
    <img src="https://img.shields.io/badge/SQLite-Local--First-003B57?logo=sqlite&logoColor=white" alt="SQLite" />
    <img src="https://img.shields.io/badge/DeepSeek-OpenAI%20SDK-4D6BFE" alt="DeepSeek API" />
    <img src="https://img.shields.io/badge/SymPy%20%26%20NumPy-Scientific-3B5526?logo=sympy&logoColor=white" alt="SymPy and NumPy" />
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
| **后端与数据架构** | `Python 3.12`、`FastAPI`、`SQLAlchemy 2.0`、`Pydantic v2`、`SQLite`、`Uvicorn`、`SSE (StreamingResponse)` | 模块化 REST + 流式 API 设计；`schema_versions` 无损增量数据库迁移（v13）；本地 `SQLite` 多实体关系建模与管理接口 `X-Admin-Key` 鉴权 |
| **AI Agent 与大模型工程** | `OpenAI Python SDK`、`DeepSeek API`（主备双模型容灾）、`RAG 检索增强`、受控白名单 Agent 规划器、`Prompt Engineering`、`Circuit Breaker`、持久化重试队列 | 流式 `reasoning` 深度思考链与断连取消；主备模型降级与本地兜底；5 栏结构化记忆与上下文钉选；LaTeX 安全的标记分段输出与 JSON 修复重试；单并发指数退避重试队列 |
| **符号计算与文档解析** | `SymPy`、`NumPy`、`pypdf`、自研精确有理数与多项式微积分/恒等式引擎、`Lean` 定理模板核验、`multiprocessing`、`SHA-256` | 受限范围精确求导/定积分/全系数恒等式判定（禁止执行任意代码）；子进程隔离执行科学计算；PDF 逐页提取、扫描页空页检测与原文内容哈希快照校验 |
| **前端交互与数据可视化** | `JavaScript (ES6+ Modules)`、`HTML5`、`CSS3`（Custom Properties / Grid / Flexbox）、`SVG` 星系图谱引擎、`Mozilla PDF.js`、`MathJax 3`、`Fetch ReadableStream`、`AbortController`、`ResizeObserver`、`ARIA` | 零构建工具桌面级交互工作台；`Blue Liquid Glass` 浅色冰川 / 深海蓝玻双主题设计系统；分层星系图谱与右侧停靠检查器抽屉；移动端响应式底部抽屉与无障碍支持 |
| **自动化测试与 AI 评测** | `Python unittest`（239+ 单元测试）、`Node.js Test Runner (node:test)`、`Playwright (Headless Chromium)`、`Bash Smoke Test` | 隔离测试库（`MATH_AGENT_DB_PATH`）全量契约与回归测试；浏览器 E2E 冒烟检查 MathJax 渲染与核心交互；内置 54 道人工审核基准题集与四维一致性评测脚本 |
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
| **数学对话工作台** | `学习` | 支持「讲解题目 / 给我提示 / 检查解答」三模式；SSE 流式阶段进度条与可折叠深度思考推理链；行内编辑重发、重新生成与真流式取消；**5 栏结构化记忆锚点**、概念/教材/笔记三合一**钉选弹窗**、未校对草稿开关与上下文预算条；内置精确微积分、恒等式、有限反例搜索与登记 Lean 模板预检。 |
| **教材伴读工作台** | `教材伴读` | `PDF.js` 原页对照阅读（目录/书签/缩放/文字层选择），切书隔离并自动恢复进度；右栏升级为 **`伴读对话 / 练习草稿` 双分页 + `宽栏` 专注切换**；支持跨页多词全文检索与**跨页参考篮**（最多 12 段）；**LaTeX 安全的练习草稿生成**与实时公式预览；支持将错误回答「标记为已纠正」并排除出后续上下文与图谱输入。 |
| **宇宙级知识图谱** | `图谱` | 支持「学科 → 主题 → 局部网络」逐层星系钻取、AI 主题细分与全屏缩放探索；点击节点打开**右侧停靠检查器抽屉**（移动端自动切为底部抽屉），提供 `概览 / 出处 / 路径与练习 / 关系编辑` 四分页；支持**节点选中锁定高亮**、前进后退面包屑、**双概念固定对比**、直接修改/反转/删除关系，以及 **`＋ 加入对话上下文`**（不覆盖草稿）。 |
| **数学交互实验室** | `实验` | 数学分析覆盖导数切线、黎曼积分、级数部分和与可旋转三维二元曲面；高等代数覆盖矩阵变换、线性方程组、二次型、SVD 与分解迭代。所有计算由后端 `SymPy` / `NumPy` 实时执行，支持带着当前实验参数一键回到对话继续提问。 |
| **定向练习与间隔复习** | `练习` | 支持按知识点、难度、题数与训练目标（理解定义 / 辨析反例 / 练习证明）生成辅助习题草稿并收藏至习题本；打通**作答记录 → 模型结构辅助检查 → 人工审核（首错步骤/错误类型/反馈）→ 修订重交 → `1/3/7/14/30` 天间隔复习队列**，侧栏实时显示待复习徽章。 |
| **笔记资料与导出** | `笔记资料` | 学习笔记保留保存时的原始回答与证据快照，支持课程/关键词/收藏/归档筛选与 Markdown 导出；教材资料页提供**审核进度条、筛选分页校对队列、批量批准/拒绝（自动跳过空扫描页）与修订记录恢复**；支持将已保存图谱与笔记一键打包导出 Obsidian ZIP。 |

---

## 系统架构与项目目录

```mermaid
flowchart TB
    User["用户 · 桌面端 / 移动端"] --> FE["零构建前端工作台<br/>HTML5 · CSS3 Liquid Glass · ES6+ · PDF.js · MathJax 3 · SVG"]
    FE -->|"REST JSON / SSE"| API["FastAPI + Uvicorn + Pydantic v2"]
    API --> Core["AI Agent 与上下文引擎<br/>RAG · 5 栏记忆 · 证明审查 · 受控白名单规划"]
    Core --> Math["受控计算与校验<br/>SymPy · NumPy · 精确多项式 · Lean 模板"]
    Core --> LLM["DeepSeek / 备模容灾<br/>熔断器 · 指数退避重试队列 · 本地降级"]
    API --> DB["SQLAlchemy 2.0 + SQLite<br/>schema_versions v13 + 本地 PDF 原稿"]
    API --> Mon["Prometheus / Grafana / 轮转日志"]
```

```text
Math-Agent/
├── frontend/                     # 零构建前端工作台（HTML5 / CSS3 / ES6+ Modules）
│   ├── index.html                # 主入口与六大工作区骨架
│   ├── design-*.css / *.js       # Blue Liquid Glass 双主题系统与交互增强
│   ├── app.js                    # 对话、记忆锚点、钉选上下文与图谱停靠检查器
│   ├── course-reader.js          # PDF.js 教材伴读、跨页参考篮与练习草稿双分页
│   ├── graph-*.js                # 静态 SVG 与分层星系图谱引擎
│   ├── math-lab*.js              # 数学分析与高等代数交互实验
│   ├── practice.js / review.js   # 定向练习作答、人工审核与间隔复习队列
│   ├── textbooks.js / notes.js   # 教材批量校对队列、笔记与 Obsidian 导出
│   └── tests/                    # Node.js 前端单元测试（node:test）
├── backend/
│   ├── app/
│   │   ├── main.py               # FastAPI 应用装配与启动恢复
│   │   ├── migrations.py         # SQLite 无损增量迁移（SCHEMA_VERSION = 13）
│   │   ├── api/                  # 20 个模块化 REST / SSE 路由文件
│   │   ├── ai/                   # Agent 规划器、RAG、熔断器、重试队列与精确工具
│   │   └── models/               # 37 个 SQLAlchemy 2.0 数据模型文件
│   ├── tests/                    # 239+ Python 单元测试（unittest）
│   └── Dockerfile                # 后端容器构建文件
├── scripts/                      # 冒烟测试、Playwright E2E、备份恢复与评测脚本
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

### 3. 可选：导入示例教材与章节练习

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
# 后端全量单元测试（239+ 用例）
cd backend
rm -f /tmp/math-agent-unittest.db
MATH_AGENT_DB_PATH=/tmp/math-agent-unittest.db MATH_AGENT_DISABLE_RETRY_WORKER=1 \
  ./.venv/bin/python -m unittest discover -s tests -q

# 前端语法检查与单元测试（项目根目录）
cd ..
node --check frontend/app.js frontend/course-reader.js frontend/graph-renderer.js \
  frontend/graph-galaxy.js frontend/graph-explorer.js frontend/practice.js frontend/review.js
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

### 下一步演进方向
- [ ] **今日学习仪表盘**：聚合待复习题目、未校对高频章节、最近未完成推导与薄弱前置知识点。
- [ ] **通用 SymPy 符号引擎扩展**：在现有多项式受控工具之外，安全拓展一般初等函数求导、积分、极限与矩阵化简。
- [ ] **混合检索与重排**：在关键词检索基础上引入 BM25 + 向量召回与重排，提升长教材跨章命中率。
- [ ] **后端路由模块进一步拆分**：将 `backend/app/api/ai.py` 按问答、图谱候选、证明审查与监控运维解耦，提升可维护性。

---

## Author

**jrhhhh** · [GitHub Repository](https://github.com/jrhhhh/Math-Knowledge-Agent)
