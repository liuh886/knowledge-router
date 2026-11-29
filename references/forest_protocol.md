# Forest Content Container Protocol (`200_Area` 森林协作规范)

> 核心张力：**研究做长，表达做短；内部做体系，外部做原子；创作做实验，思想做积累。**

## 1. 五条底层原则

1. **课题驱动**：不追求孤立的爆款，而是持续建设课题。
2. **体系化研究**：每一个思想都有自己的知识坐标（森林 → 树 → 枝干 → 树叶）。
3. **原子化传播**：按表达载体选用三档树叶粒度——默认 `short`（≤60s / ≤300 字，120–250 字自然切片为主）、微模块 `medium`（60–120s / 300–600 字）与深度推演 `deep`（120–300s / 600–1500 字）；超过 300s 触发 `oversized` 告警。
4. **实操驱动迭代**：不闭门设计，依靠真实创作与传播反馈改进。
5. **思想资产复利**：所有创作都能沉淀、关联、重组和再利用。

## 2. 书 / 个人 Wiki 式结构契约（Frontmatter `type: branch`）

- **森林**：`200_Area/`。
- **树**：`200_Area/<TreeName>/`（代表一本书或一个领域 Wiki）；凡目录下至少包含一篇 `type: branch` 笔记即自动识别为森林课题树（排除 `Biography/`、`Investment/`）。
- **枝干**：目录内 Frontmatter 声明 `type: branch` 的 `.md` 笔记（排除 `_` 前缀控制文件），对应书的一个章节或 Wiki 词条，**允许自由使用 `##`–`######` 组织多级目录大纲**；未加 `type: branch` 的历史旧笔记完全隔离、保持只读不改，支持逐篇渐进迁移。
- **树叶**：枝干中**每一个末端标题小节**（即其下不再包含更深层子标题的 `##`–`######` 小节，跳过代码块内标题）。上级父标题自然作为章节坐标（`section_path`），只有末端小节才作为树叶参与时长测算、检索与拼装；树叶内部自由表达、无强制模板。

## 3. 树叶的单一职责原则（SRP）检查清单

KR 只做体检提示（`kr forest check`），不阻塞写入；Agent 在整理知识章节或拆解树叶前必须执行 SRP 自检：

1. **单一认知增量**：这片树叶是否只讲清楚**一个**知识点？出现“其次 / 另外 / 一方面…另一方面…”时优先拆分。
2. **三档粒度分级与自然写作规则**：
   - 默认语速基准为 `300 字/分钟`（`30 秒 ≈ 150 中文字`，`1 分钟 ≈ 300 中文字`）。
   - **三档分类（零正文语法污染，按时长自动归类）**：
     - `short`（`<= 60s`）：默认原子表达主干（推荐自然落在 **120–250 中文字**，简单洞察利落收住，有案例则自然展开，**严禁机械凑字或削足适履**）；
     - `medium`（`60s < t <= 120s`，约 300–600 字）：微模块（观点 + 完整案例 / 对比论证 / 实操阶段打法）；
     - `deep`（`120s < t <= 300s`，约 600–1500 字）：深度专题（数学推导、复杂架构拆解、长视频/播客深讲段落）。
   - **护栏诊断**：超过 `300s` 触发 `oversized_leaf`（warning）；单个枝干内 `deep` 占比 >50%（且至少 2 叶）时触发非阻塞 `deep_heavy_branch`（info），提示复核是否未充分切片。可用 `kr forest leaves/search --band short|medium|deep` 按场景精准检索。
3. **翻书可读、单拆可讲**：顺着枝干读像一章结构清晰的 Wiki/书页；单独抽出一片 `##` 树叶，脱离上下文也能让听众立刻听懂。

## 4. 四条标准工作流

### 流 A：长研究 → 章节树叶（Research → Leaf）
1. 用 `kr research search / extract / synthesize` 完成外部文献查证与对照，原文与镜像留在外部研究库。
2. 将研究洞察按领域知识脉络组织进对应枝干（`type: branch`），每片 `##` 树叶控制在 ≤30s。
3. 用 `kr forest add-leaf <tree> <branch> --heading "..." --body "..." --vault <id> --preview` 预览后提交。

### 流 B：日常对话 / Inbox → 树叶（Idea/Memo → Leaf）
1. 用 `kr forest trees` / `kr forest branches` 找到归属的课题树与章节枝干（缺枝干时用 `add-branch` 新建 `type: branch` 章节）。
2. 将成熟知识点追加到对应枝干；`000_Inbox/idea|memo` 原始流保持原样。

### 流 C：历史存量笔记 → 目录级批量迁入、独立遗漏审查与 `_archived/` 封存
1. 按目录完成测绘分桶（迁入 `type: branch` / 保留原位 / 直接归档）与全库入链排查，经用户一次确认目录蓝图后批量生成。
2. 用 `kr forest add-branch <tree> <branch> --body @draft.md --vault <id> --preview` 一次事务创建完整 `type: branch` 章节（内含多级大纲与按 `short`/`medium`/`deep` 分档组织的树叶），避免多次 `add-leaf` 重复全库建索引；**严禁**擅自直接删改未标 `type: branch` 的历史原文件。
3. **两级书籍总目录维护**：目录落盘后自动新建或刷新 `200_Area/<Tree>/_MOC.md`（按知识分卷组织全部 Branch + 原位伴随笔记 + 跨树链接）及森林总图 `200_Area/_Forest_MOC.md`（`_` 前缀保证在 Obsidian 置顶且不被扫描器误计为枝干/未迁移文件）。
4. **独立无损审查（Lossless Diff Audit）**：严禁“运动员兼裁判”。迁移完成后必须派出独立只读审查员（未参与起草的新 Subagent）逐篇对照旧文与新 Branch，在 `200_Area/<Tree>/_archived/_review.md` 中明示：A 桶是否完整吸收、**具体遗漏了哪些配图/白板/公式/URL/案例细节**，以及 C 桶弃用文件残留了哪些参考链接或素材。
5. 迁移完成的旧笔记先做 Vault 外冷备份，再就近封存进 `200_Area/<Tree>/_archived/` 供用户结合 `_review.md` 审阅确认，获准后再统一删除封存旧笔记并更新外部入链。

### 流 D：知识点检索 → 即时拼装 → 创作实验
1. 用 `kr forest search "<query>" --vault <id>` 或 `kr query "<query>" --vault <id> --forest` 跨章节检索树叶。
2. 用 `kr forest assemble --vault <id> --leaf "<tree>/<branch>#<heading>" ...` 即时输出有序口播/文章骨架与精确总讲述时长（**仅输出到 stdout，绝不落盘**），由 Agent 补充过渡句交付创作，并将真实表达后的复盘沉淀回知识体系。

## 5. 安全边界提醒

- 全部写入支持 `--preview` 与 `--idempotency-key`。
- `replace-leaf` 与 `split-leaf` 虽在 `append-create` 下获准作用于**已核验的 `type: branch` 笔记**，仍强制经过 `capture_broker` 持锁双验（确认文件属 `200_Area/<Tree>/<Branch>.md` 且替换前后均保持 `type: branch`）、Schema 3 原文备份、`expected_sha256` CAS 与 Windows 排他写保护；未迁移旧笔记、`Biography/`、`Investment/` 始终禁止原地覆盖。
