# 森林内容容器（200_Area Forest）：设计与架构契约

> 状态：已按 2026-11-28 规则校准重构（取消 `_tree.md`，改用单篇笔记 Frontmatter `type: branch`；采用“书 / 个人 Wiki”知识组织模型）。  
> 定位：以**传播与表达**为目的的课题知识容器契约，与 `KnowledgeRouter` 基础数据层（[data-layer-contract.zh.md](data-layer-contract.zh.md)）及个人记录系统（`200_Area/Personal_System.md`）正交共存。

---

## 一、顶层理念、五条底层原则与“书 / Wiki”组织隐喻

### 1.1 为什么“森林”不存原始资料，而存“像书一样可读、像卡片一样可讲”的知识点

互联网与外部文献库（`kr research`）已经存储了海量知识；个人目录最容易退化成“只进不出、越堆越长的资料仓库”。  
`200_Area` 下的**森林（Forest）**采用**翻书 / 个人 Wiki** 的双重视角：

- **合起来读，像翻一本书或 Wiki**：树是领域/书名，枝干（`type: branch`）是书中章节或词条页，按知识逻辑顺序把概念、机制、方法、反例串联成完整坐标。
- **拆开来用，每片树叶是 30 秒原子表达积木**：每个 `##` 小节刚好承载一个独立知识点（单一认知增量），30 秒内能对人讲清楚，既方便自己复习，也随时能抽选拼装对外输出。

> **研究做长，表达做短；内部做体系，外部做原子；创作做实验，思想做积累。**

### 1.2 五条底层原则

1. **课题驱动**：不追求孤立的爆款，而是持续建设课题。
2. **体系化研究**：每一个思想都有自己的知识坐标（森林 → 树 → 枝干 → 树叶）。
3. **原子化传播**：按表达载体选用三档树叶粒度——`short`（≤60s，120–250 字为主）、`medium`（60–120s）、`deep`（120–300s），超过 300s 触发 `oversized` 告警。
4. **实操驱动迭代**：不闭门设计，依靠真实创作与传播反馈改进。
5. **思想资产复利**：所有创作都能沉淀、关联、重组和再利用。

### 1.3 树叶的单一职责原则（Single Responsibility Principle, SRP）与三档尺寸模型

- **定义**：**一片树叶 = 一个独立的认知增量（Single Cognitive Increment）或一个完整专题模块**。
- **核心启发式**：**日常观点切片无法讲清楚时，优先怀疑还没有被拆解到足够小的粒度；遇到数学推导、工程实战或长讲段落等高内聚内容，可自然选用 `medium` 或 `deep` 档承接，不必削足适履。**
- **三档尺寸分级（`cjk=300_cpm, en=150_wpm`）**：
  - `<= 60s`（`short`，≤300 字，推荐 120–250 字）：默认原子表达主干，适合口播、短视频、社交媒体单帖；
  - `60s < t <= 120s`（`medium`，300–600 字）：微模块，适合观点 + 完整案例、对比论证或实操阶段打法；
  - `120s < t <= 300s`（`deep`，600–1500 字）：深度专题模块，适合算法直觉推导、系统架构拆解与深讲段落；
  - `> 300s`（`oversized`，>1500 字）：超长告警（`warning`），建议拆分为多片独立知识点；
  - **反退化护栏**：单枝干内（>=2 叶）`deep` 占比 >50% 时发出非阻塞 `deep_heavy_branch`（`info`）提醒确认并非偷懒未切片。

---

## 二、已锁定决策总览

| 维度 | 已锁定方案 | 关键约束 |
| --- | --- | --- |
| **存量共存与渐进迁移** | **单篇 Frontmatter 渐进升级** | 取消 `_tree.md`；仅 Frontmatter 声明 `type: branch` 的笔记纳入森林，未改造旧笔记、`Biography/`、`Investment/` 完全隔离且保持只读不改。支持在现有课题目录（如 `224_Lifebook`）内逐篇改造。 |
| **物理层级** | **“书/Wiki”四层映射（枝干支持大纲层次）** | 森林（`200_Area/`）→ 树（含至少一篇 `type: branch` 的一级子目录）→ 枝干（`type: branch` `.md` 文件，允许 `##`–`######` 章节层次）→ 树叶（枝干内每一个末端小节，即其下无更深子标题的表达单元）。 |
| **树叶内部格式** | **纯自由表达（零结构约定）** | `## <标题>` 下自由写作，无强制槽位或溯源尾行语法；自然书写的 `[[wikilinks]]` 保持兼容。 |
| **尺寸限制执行** | **纯体检只提示不拦截** | 手写与 KR 写入均不阻断；`kr forest check` 报告超长/粒度提示/结构异常。 |
| **生长（写入）侧** | **多源生长 + KR 受控写入** | 支持研究提炼、对话/`idea` 提炼、旧笔记拆叶升级及 Obsidian 手写；KR 提供 `init-tree` / `add-branch` / `add-leaf` / `replace-leaf` / `split-leaf`。 |
| **消费（输出）侧** | **树叶级检索 + 纯即时拼装** | `kr forest search/leaves` 精确返回树叶；`kr forest assemble` 仅向 stdout 输出 JSON/Markdown（含总时长），**不落盘持久化**。 |
| **Broker 写权限** | **仅对已标 `type: branch` 的笔记开放叶级替换** | 全局 `zhihaol` 保持 `append-create`；`capture_broker.py` 持锁实测目标文件属 `200_Area/<Tree>/<Branch>.md` 且替换前后均保持 `type: branch` 后才放行 `replace_existing`。 |
| **架构集成度** | **独立 `kr forest` + 共享证据 + Agent 协议** | 独立 `forest_*` 模块，对齐 `evidence_contract.py` / `evidence_expand.py` / `query_service.py`，沉淀 `references/forest_protocol.md`。 |

---

## 三、数据模型与物理结构契约

### 3.1 四层物理映射与渐变共存机制

```text
D:\Documents\zhihaol\200_Area\                  <-- 森林（Forest Root）
├── Biography\                                  <-- [系统排除] 成果审核域（即使含 type: branch 也排除）
├── Investment\                                 <-- [系统排除] 投资记账域（即使含 type: branch 也排除）
├── Personal_System.md                          <-- [排除] 顶层系统文档
└── 224_Lifebook\                               <-- [森林树] 只要含 >=1 篇 type: branch 即自动识别为树
    ├── legacy_long_note.md                     <-- [隔离] 未改造旧笔记（无 type: branch，只读不碰）
    ├── 人际沟通与不确定性.md                     <-- [枝干] YAML frontmatter 含 type: branch（像书的一章）
    └── _scratch.md                             <-- [排除] _ 前缀控制/草稿文件不纳入扫描
```

1. **树（Tree）识别规则**：
   - `200_Area/` 下的一级普通子目录（排除 `Biography`、`Investment`、`.` 或 `_` 开头目录及符号链接/重解析点）。
   - 无需任何目录标记文件：只要该目录下存在至少 1 篇有效 `type: branch` 枝干笔记，即自然成为森林中的一棵树，并同时统计 `unmigrated_note_count`（同目录下尚未升级的普通 `.md` 数量），清晰反映迁移进度。
2. **枝干（Branch）判定规则**：
   - 树目录下的直接 `.md` 普通文件（不递归子目录，排除 `_` 或 `.` 开头文件）。
   - YAML frontmatter 必须声明 `type: branch`（`title`、`description`、`tags`、`created` 均为可选推荐字段）。
   - 首个二级及更深标题（`##`–`######`）之前的正文视为**章节导语（Branch Preamble）**，不作为树叶统计。
3. **树叶（Leaf）判定规则**：
   - 枝干内允许自由使用 `##`–`######` 组织多级大纲结构（跳过 fenced code block 内的标题）。
   - **每一个末端标题小节（即其后不再紧跟更深层级子标题的小节）即是一片树叶**；上级父标题自然形成树叶的章节坐标 `section_path`（例如 `("一、核心理论", "1.2 机制拆解")`），父标题本身只作结构分组，不重复计为树叶。
   - 不再限制或告警嵌套子标题（移除 `nested_heading`），只要每个末端树叶保持适中篇幅即可。

### 3.2 树叶逻辑地址、口语时长估算与诊断码

- **逻辑地址**：`<TreeName>/<BranchStem>#<LeafHeading>`（同枝干重名标题自动用 `~2`、`~3` 消歧并报 `duplicate_heading`）。
- **物理定位**：绑定 `(relative_path, line_start, line_end, leaf_sha256, file_sha256)`，与 `NativeLocator('source_lines', 'source', line_start, line_end)` 完全一致。
- **口语时长估算**：剥离注释/图片/URL/代码围栏/Markdown 符号（保留链接显示文字与 `[[wikilink|别名]]`），默认按 `cjk=300_cpm`（即 30 秒 ≈ 150 中文字，1 分钟 ≈ 300 中文字）、`en=150_wpm` 含标题折算，结果中显式披露 `speaking_rate_basis`。写作上以直觉和表达完整度为准，推荐单叶自然落在 **120–250 中文字**区间（允许长短错落，不做机械定长）。
- **诊断码**：`oversized_leaf`（`>300s`，warning）、`deep_heavy_branch`（单枝干 `deep` 占比 >50%，info 反退化提醒）、`empty_leaf`（warning）、`duplicate_heading`（warning）。全部体检绝不阻塞写入。
- **目录级封存与独立审查**：批量迁移完成的旧笔记经冷备份后移入就近封存目录 `200_Area/<Tree>/_archived/`（`_` 前缀目录自动被扫描器忽略），由独立只读审查员完成旧文 vs 新 Branch 遗漏比对并写入 `_review.md`，待用户审阅确认后再执行删除与入链重定向。
- **两级 `_MOC` 书目结构索引**：每棵课题树维护 `200_Area/<Tree>/_MOC.md`（按主题分卷编排 Branch、原位伴随文档与跨树联动），顶层维护 `200_Area/_Forest_MOC.md` 总图；`_` 前缀确保 Obsidian 顶部置顶且对 `kr forest` 零污染。

---

## 四、KnowledgeRouter 系统架构、CLI 契约与 Broker 安全边界

### 4.1 模块边界

| 模块 | 层级 | 职责 |
| --- | --- | --- |
| `scripts/forest_parser.py` | 纯领域解析层 | Frontmatter `type: branch` 判定、`##` 树叶行号解析、口语净字数与时长估算、SRP 诊断、纯字节级追加/替换/拆分构造（零 I/O） |
| `scripts/forest_service.py` | 森林应用服务层 | 扫描森林、树/枝干/树叶查询、关键词检索、`EvidenceEnvelope` 适配、纯 stdout 即时拼装、`init_tree` 及经 `memory_service._execute` 的受控写入 |
| `scripts/forest_commands.py` | 薄 CLI 分发层 | 挂载 `kr forest` 全部读写子命令 |
| `scripts/capture_broker.py` | 写入安全内核 | 在 `commit_capture_plan` 持锁临界区实时双验 `type: branch` 作用域 |
| `scripts/query_service.py` | 共享查询应用 | 支持显式 `forest` / `tree` 范围接入 RRF 融合与 `evidence expand` |

### 4.2 CLI 命令：`kr forest`

- **只读与拼装**：`trees`、`branches`、`leaves`、`search`、`check`、`assemble`（仅 stdout JSON/Markdown，绝不写盘）。
- **受控写入（全部支持 `--preview` 与 `--idempotency-key`）**：
  - `init-tree <name>`：在 `200_Area/` 下安全创建空课题目录（不生成额外标记文件，拒绝覆盖已有目录、`Biography`、`Investment`）。
  - `add-branch <tree> <branch> [--body <text|@file|->]`：在已有或新建目录单事务创建带 `type: branch` 的新章节 `.md`（传入 `--body` 时一次写入完整章节与多级树叶，仅触发一次索引刷新，消除逐叶迁移瓶颈）。
  - `add-leaf <tree> <branch> [--level 2..6]`：向已标 `type: branch` 笔记末尾追加末端树叶（拒绝写入未迁移旧笔记）。
  - `replace-leaf <leaf_id>` / `split-leaf <leaf_id>`：走 Schema 3 `replace_existing`（带 `original_base64` 原文备份、CAS 与 Windows 排他写保护）。

### 4.3 Broker 安全边界（`capture_broker.py`）

在 `write_policy == "append-create"` 下，`commit_capture_plan` 持有 `FileLock` 后实时校验 `_is_verified_forest_branch(root, plan.relative_path)` 与 `is_forest_branch(plan.payload)`：
1. 路径必须严格为 `200_Area/<TreeName>/<BranchName>.md`（三段路径，排除 `Biography`/`Investment`、`_` 或 `.` 开头文件/目录、嵌套子目录、符号链接）。
2. 通过 `secure_read_bytes` 实时读取磁盘原文件，确认其 YAML frontmatter 当前为 `type: branch`。
3. 替换后的 `plan.payload` 也必须保留 `type: branch`，防止一次替换把普通笔记变成无保护目标或剥离声明。
4. 所有未标 `type: branch` 的历史笔记、`Biography/`、`Investment/`、`000_Inbox/`、`WYQD/` 以及 `write_policy == "off"` 均 **100% 禁止 `replace_existing`**。
