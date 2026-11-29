# Forest Content Container Protocol (`200_Area` 森林协作规范)

> 核心张力：**研究做长，表达做短；内部做体系，外部做原子；创作做实验，思想做积累。**

## 1. 五条底层原则

1. **课题驱动**：不追求孤立的爆款，而是持续建设课题。
2. **体系化研究**：每一个思想都有自己的知识坐标（森林 → 树 → 枝干 → 树叶）。
3. **原子化传播**：每次只表达一个念头，优先严格控制在 30 秒以内（最长不超过 1 分钟上限）。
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
2. **自然成篇与 30 秒诊断规则**：
   - 默认语速基准为 `300 字/分钟`（`30 秒 ≈ 150 中文字`，`1 分钟 ≈ 300 中文字`）。
   - **基于直觉和感受自然写作，篇幅落在 `120–250` 中文字之间**：一句话能点透的短洞察就干脆收住，需要展开机理与例子的知识点就自然铺开，**允许各片树叶长短错落，严禁为了迎合某个固定数字而机械凑字或削足适履**。
   - 当某片树叶进入 `30s–60s`（`acceptable`，151–300 字）或 `>60s`（`oversized`，>300 字）时，`kr forest check` 仅作体检提示：前者可自然保留或按需微调，后者优先检查是否混入了多个认知增量。
3. **翻书可读、单拆可讲**：顺着枝干读像一章结构清晰的 Wiki/书页；单独抽出一片 `##` 树叶，脱离上下文也能让听众立刻听懂。

## 4. 四条标准工作流

### 流 A：长研究 → 章节树叶（Research → Leaf）
1. 用 `kr research search / extract / synthesize` 完成外部文献查证与对照，原文与镜像留在外部研究库。
2. 将研究洞察按领域知识脉络组织进对应枝干（`type: branch`），每片 `##` 树叶控制在 ≤30s。
3. 用 `kr forest add-leaf <tree> <branch> --heading "..." --body "..." --vault <id> --preview` 预览后提交。

### 流 B：日常对话 / Inbox → 树叶（Idea/Memo → Leaf）
1. 用 `kr forest trees` / `kr forest branches` 找到归属的课题树与章节枝干（缺枝干时用 `add-branch` 新建 `type: branch` 章节）。
2. 将成熟知识点追加到对应枝干；`000_Inbox/idea|memo` 原始流保持原样。

### 流 C：历史存量笔记 → 渐进改造为 `type: branch` 章节
1. 只读读取旧目录（如 `200_Area/224_Lifebook/`、`218_Professional/`、`233_Tech_note/`）中的长文或零散摘录。
2. 在同一目录下优先用 `kr forest add-branch <tree> <branch> --body @draft.md --vault <id> --preview` 一次事务创建完整 `type: branch` 章节（内含多级大纲与 120–250 字树叶），避免多次 `add-leaf` 重复全库建索引；**严禁**在未获授权下擅自改写未标 `type: branch` 的历史原文件。

### 流 D：知识点检索 → 即时拼装 → 创作实验
1. 用 `kr forest search "<query>" --vault <id>` 或 `kr query "<query>" --vault <id> --forest` 跨章节检索树叶。
2. 用 `kr forest assemble --vault <id> --leaf "<tree>/<branch>#<heading>" ...` 即时输出有序口播/文章骨架与精确总讲述时长（**仅输出到 stdout，绝不落盘**），由 Agent 补充过渡句交付创作，并将真实表达后的复盘沉淀回知识体系。

## 5. 安全边界提醒

- 全部写入支持 `--preview` 与 `--idempotency-key`。
- `replace-leaf` 与 `split-leaf` 虽在 `append-create` 下获准作用于**已核验的 `type: branch` 笔记**，仍强制经过 `capture_broker` 持锁双验（确认文件属 `200_Area/<Tree>/<Branch>.md` 且替换前后均保持 `type: branch`）、Schema 3 原文备份、`expected_sha256` CAS 与 Windows 排他写保护；未迁移旧笔记、`Biography/`、`Investment/` 始终禁止原地覆盖。
