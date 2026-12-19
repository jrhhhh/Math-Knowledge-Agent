# System Architecture

本文档描述 **Math Agent** 当前实际运行的技术架构（Local-First、零构建前端、FastAPI + SQLite 后端与受控 AI Agent 层）。早期规划中的 Next.js / PostgreSQL / Neo4j / Qdrant 等仅作远期演进参考，不代表当前依赖。

> 返回主说明：[README.md](../README.md) · 运维与接口速查：[operations-and-api.md](operations-and-api.md)

---

## 1. 总体分层架构

```mermaid
flowchart TB
    User["用户（桌面端 / 移动端浏览器）"] --> FE["Frontend Layer · 零构建 Web 工作台<br/>HTML5 · CSS3 Liquid Glass · Vanilla ES6+ · PDF.js · MathJax 3"]
    FE -->|"REST JSON / SSE 流式"| API["API Layer · FastAPI + Uvicorn + Pydantic v2"]
    API --> Agent["AI & Controlled Math Layer<br/>RAG 检索 · 5 栏结构化记忆 · 受控白名单 Agent · 证明审查"]
    Agent --> Tools["受控计算与校验工具<br/>SymPy · NumPy · 精确多项式/微积分 · Lean 模板 · multiprocessing"]
    Agent --> LLM["模型调度与容灾<br/>DeepSeek API · 可选 OpenAI 兼容备模 · 熔断器 · 持久化重试队列"]
    API --> DB["Storage Layer · SQLAlchemy 2.0 + SQLite<br/>schema_versions 增量迁移 (v13) · 本地 PDF 原稿存储"]
    API --> Obs["Observability · Prometheus / Grafana / Rotating Logs"]
```

---

## 2. Frontend Layer（零构建桌面级交互工作台）

- **技术栈**：`HTML5`、`Modern CSS3`（CSS Custom Properties、Grid/Flexbox、`Blue Liquid Glass` 浅色冰川 / 深海蓝玻双主题设计系统）、`Vanilla JavaScript (ES6+ Modules)`。
- **核心渲染与交互组件**：
  - `SVG` 静态与分层星系知识图谱引擎（`graph-renderer.js` / `graph-taxonomy.js` / `graph-galaxy.js` / `graph-explorer.js`）
  - `Mozilla PDF.js` 连续原页阅读、书签与文字层选取（`course-reader.js`）
  - `MathJax 3` 行内/块级公式排版与源码降级预览
  - 原生 `Fetch ReadableStream` + `AbortController` 实现 SSE 流式输出、阶段进度条与断连取消
  - `ResizeObserver` 动态布局、`ARIA` 键盘可达性、移动端自适应底部抽屉
- **职责范围**：数学对话、教材伴读（`伴读对话 / 练习草稿` 双分页与 `宽栏` 切换）、知识图谱右侧停靠检查器抽屉（面包屑/双概念对比/关系编辑）、数学交互实验室、定向练习与间隔复习队列、学习笔记与 Obsidian 导出。

---

## 3. Backend Layer

- **技术栈**：`Python 3.12`、`FastAPI`、`Uvicorn`、`SQLAlchemy 2.0`、`Pydantic v2`、`pypdf`。
- **核心模块（`backend/app/`）**：
  - `api/`：模块化路由（`ai.py`、`conversations.py`、`course_reader.py`、`concepts.py`、`knowledge.py`、`textbooks.py`、`problems.py`、`problem_attempts.py`、`learning.py`、`notes.py`、`obsidian.py`、`math_lab*.py`、`maintenance.py` 等）。
  - `main.py` / `migrations.py`：服务装配、CORS 配置、日志初始化、后台重试任务恢复以及基于 `schema_versions` 表的无损增量 SQLite 迁移（当前 `SCHEMA_VERSION = 13`）。
  - `security.py` / `logging_config.py`：管理员写操作 `X-Admin-Key` 保护、安全事件入库、5 MB 轮转日志。

---

## 4. AI Agent & Controlled Math Layer（`backend/app/ai/`）

- **检索与上下文引擎**：
  - 本地知识点与别名优先检索（`concept_matcher.py`）+ 已审核教材片段 RAG（默认严格只取 `approved`，显式开启后可带入标明 OCR 风险的未校对草稿）+ 个人学习笔记参考。
  - **5 栏结构化对话记忆**：自动提取并允许用户手动编辑 `定义与假设 / 符号约定 / 已证引理 / 待解疑问 / 已否定路径`，配合动态字符预算与概念/教材/笔记钉选槽位（`conversations.context_json`）。
- **受控白名单 Agent（`agent_controller.py`）**：
  - 规划器仅在显式白名单动作中选择下一步，支持待澄清参数暂停与数据库原子认领恢复（`resume`），保存每步轨迹、证据与失败路径。
- **精确计算与验证工具**：
  - `exact_math.py` / `exact_calculus.py`：受限有理数与单变量多项式精确求导、定积分及全系数恒等式判定（不执行任意代码）。
  - `lean_check.py` / `tool_capabilities.py`：登记的固定 Lean 定理模板检查与 SymPy/NumPy/OSQP/CVXPY 可用性探测。
  - `formula_validator.py`：公式定界符修复；伴读练习草稿采用 `<<<TITLE>>> / <<<CONTENT>>> / <<<SOLUTION>>> / <<<END>>>` 标记分段输出，避免 LaTeX 反斜杠破坏 JSON 转义，并兼容修复旧版 JSON。
  - `math_lab*.py`：使用 `SymPy` / `NumPy` 与 `multiprocessing` 子进程隔离执行数学分析与高等代数实验计算。
- **高可用与降级**：
  - `circuit_breaker.py`：模型熔断保护与主备双模型切换。
  - `retry_queue.py`：持久化 SQLite、单并发、最小间隔 `1.5s`、指数退避的后台重试队列。
  - `local_fallback.py`：外部模型不可用时的确定性本地兜底、图谱结构校验降级（`fallback_local`）与证明结构审查降级（`local_rule_fallback`）。
  - `answer_quality.py`：输出结构完整度信号（显式标注不等于数学正确率）。

---

## 5. Data & Evidence Model（`SQLite`）

采用本地单文件 `SQLite`（默认 `backend/math_agent.db`，支持 `MATH_AGENT_DB_PATH` 覆盖）搭配 `SHA-256` 原文快照校验，核心数据表分组如下：

| 数据域 | 关键模型（`backend/app/models/`） | 核心约束 |
| --- | --- | --- |
| 对话与记忆 | `Conversation`, `ConversationMessage`, `MessageConcept` | `context_json` 保存 5 栏锚点与钉选资源；支持编辑/重试截断 |
| 教材与伴读 | `KnowledgeDocument`, `KnowledgeChunk`, `ChunkRevision`, `CourseReadingState`, `CourseConversation`, `CourseMessage`, `CourseExerciseDraft` | 切书隔离、原页内容哈希快照、已纠正回答撤回排除、批量审核修订审计 |
| 知识图谱与证据 | `Concept`, `ConceptAlias`, `ConceptRelation`, `GraphCandidate`, `GraphCandidateEvent`, `GraphEvidence` | 节点幂等去重、候选图谱审核与原页证据绑定、直接关系可编辑 |
| 练习与掌握度 | `Problem`, `ProblemConcept`, `ProblemHint`, `ProblemSource`, `ProblemAttempt`, `ConceptExerciseDraft`, `ConceptLearningProgress` | 新作答默认 `unverified`，仅人工审核后的无提示独立正确作答更新稳定掌握度与 `1/3/7/14/30` 天复习节奏 |
| 笔记与运维 | `StudyNote`, `AnswerRecord`, `AnswerEvidence`, `AnswerReview`, `AITaskStatus`, `AIRequestLog`, `AIRetryJob`, `SecurityEvent`, `LearningVisit` | 笔记保留原始回答与证据快照；任务状态与日志支持中断恢复与监控统计 |
