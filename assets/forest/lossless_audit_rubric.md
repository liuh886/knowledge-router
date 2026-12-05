# Forest Lossless Audit Rubric（森林入林独立无损审查标尺）

> 本标尺专供**未参与起草的独立只读审核者（Independent Read-Only Auditor Subagent 或人工复核者）**使用，在重要长文档入林、多源综合批次或历史传统笔记目录迁移落盘后执行，输出可复现的五维 `Pass / Warn / Fail` 裁定。
> 关联规范：[references/forest_protocol.md](../../references/forest_protocol.md) · [voice_calibration.md](voice_calibration.md) · [style_qa_checklist.md](style_qa_checklist.md) · [multi_source_synthesis_sop.md](multi_source_synthesis_sop.md)

---

## 1. 为什么需要独立只读审查（Why Independent Read-Only Audit Matters）

起草者（Drafter）在将原始资料提炼成自然专栏风树叶时，优化目标天然偏向**流畅度、克制感与篇幅压缩**。这种优化非常容易引入三类静默失真：

- **隐性丢数与改口径**：把带前提的实验指标四舍五入或写成普适结论，遗漏单位、样本量或时间窗口；
- **边界与反例扁平化**：为了行文顺滑，把原文里的适用条件、失效场景或另一份来源的反方证据顺手抹平；
- **外置与闭环脱节**：正文写着“完整参数见附表”，但 `200_Area/<Tree>/_资料/` 没落地对应文件，或忘了同步 `_MOC.md` 与外部 `kr forest ledger`。

**审核者操作铁律（严格只读）**：

1. **绝不修改任何文件**：不改动 Vault 枝干、`_资料/`、`_MOC.md`，更不触碰外部原始资料。
2. **三方交叉核验**：只对照三组客观证据下判断——（a）原始输入资料及多源覆盖矩阵、（b）落盘后的 `200_Area/<Tree>/<Branch>.md` 与 `_资料/`、（c）实测 CLI 输出（`kr forest check --vault <name> --json`、`kr forest ledger list/find --json`）。
3. **证据驱动裁定**：每条 `Warn` 或 `Fail` 必须指出具体原件位置、落盘树叶（`<Tree>/<Branch>#<Leaf>`）与可执行的定点修复动作，不做泛泛点评。

---

## 2. 五维审查标尺（5 Audit Dimensions: Pass / Warn / Fail）

### 维度 1：数值与技术保真度（Quantitative & Technical Fidelity）

**核验内容**：关键数值、单位与量纲、临界阈值、数学公式、模型/协议/算法名、人名/机构名、日期/版本口径、外部 URL 与配图路径。

- **`Pass`**：所有关键数字、单位、公式、专有名词、版本/时间口径及重要外链与原件逐项核对无误；定性概括忠实于原文限定条件（如 P99、特定量化位宽、样本区间）。
- **`Warn`**：个别非核心数字做了合乎常识的量级概括（如将“28.7%”写作“近三成”），未改变结论方向，且精确底表已在 `_资料/` 完整留存。
- **`Fail`**：出现任一幻觉数字、数值/单位/数量级错误、公式符号抄错、技术实体或协议名张冠李戴、重要 URL/配图丢失，或把原文的“上限/估计值/特定测试值”改写成无条件绝对值。

### 维度 2：边界条件与反例保留（Boundary & Counter-Example Preservation）

**核验内容**：原资料中的适用前提、已知局限、失败模式（failure modes）、反例，以及多源批次中的冲突证据与分歧条件。

- **`Pass`**：原文的关键前提、适用边界、失败条件与反方证据均以自然中文织入对应树叶，没有在压缩中被削平；多源冲突已按 [multi_source_synthesis_sop.md](multi_source_synthesis_sop.md) 交代分歧根源（假设、窗口、规模或条件）。
- **`Warn`**：主干适用边界已写清，但某个次要局限或弱反例被过度压扁，补入 1 句条件说明即可恢复完整度。
- **`Fail`**：把“仅在特定前提下成立”的经验总结成放之四海而皆准的定论；静默删掉了原文明确强调的风险、失败案例或对立证据；或在正文贴了丑陋的 `[conflict]` 标签/机械模板页脚。

### 维度 3：重资产外置与原件完整度（Asset & Raw-Material Offload Completeness）

**核验内容**：正文为保证流畅度而省略的重型数据表、原图、长代码/完整配置、原始逐字稿或原 PDF，是否已在 `200_Area/<Tree>/_资料/` 完整落地并有效链接；外部原件是否保持只读未动。

- **`Pass`**：所有有意省略的重资产均已通过 `kr forest attach` 完整存放在 `200_Area/<Tree>/_资料/`，正文中的 `[[_资料/...]]` 链接全部指向真实文件且语义一一对应；外部原始资料未被移动、改写或删除。
- **`Warn`**：重资产已在 `_资料/` 就位，但正文遗漏了引用链接或附件命名不够清晰；或有一张中等参数表暂留正文但未触发字数/版面红线。
- **`Fail`**：正文省略了关键大表、图示、完整配置或原文对照，但 `_资料/` 中缺失该附件；存在指向 `_资料/` 的断链；或外部原始资料被修改、移动、删除。

### 维度 4：结构与专栏声线无退化（Structure & Voice Non-Regression）

**核验内容**：实测 `kr forest check --vault <name> --json`，并逐叶抽检 [style_qa_checklist.md](style_qa_checklist.md) 与 [voice_calibration.md](voice_calibration.md)。

- **`Pass`**：
  - `kr forest check --json` 在目标范围内零 `oversized_leaf`、零 `empty_leaf`、零 `orphaned_parent_prose`、零 `skipped_heading_level`、零 `duplicate_heading`、零 `wall_of_text`、零 `bullet_dump`（且目标大树 `unmigrated_note_count = 0`）；
  - 正文保持短句短段与单句节奏停顿，无超过 260 字文字墙、无密集加粗要点堆砌、`short` 树叶零项目符号、无抽象报告腔或自媒体煽情腔、无跨叶重复复述。
- **`Warn`**：零硬结构错误，但触发 `deep_heavy_branch` 提示，或个别段落略紧、偶见“第一/第二”教科书过渡，微调分段与措辞即可。
- **`Fail`**：`kr forest check --json` 报出任一 `oversized_leaf`、`empty_leaf`、`orphaned_parent_prose`、`skipped_heading_level`、`wall_of_text` 或 `bullet_dump`；或出现明显文字墙、满屏加粗要点清单、严重抽象报告腔、重复造叶。

### 维度 5：闭环同步与外部溯源完整度（Closure & Traceability）

**核验内容**：`200_Area/<Tree>/_MOC.md`、`200_Area/_Forest_MOC.md`、外部 `kr forest ledger` 记录及跨文档 `[[...]]` wikilink 有效性。

- **`Pass`**：
  - 已运行 `kr forest moc sync --vault <name>`，且 `kr forest check --json` 零 `moc_drift`；
  - 外部 `kr forest ledger` 已为本批每份已吸收资料记录准确的 `source_sha256`、`tree/branch` 与 `leaf_ids`，且未将路径/哈希等溯源元数据塞入书架正文；
  - 所有 `[[...]]` 与 `[[Branch#Leaf]]` 链接均可解析、零断链（传统目录清零退役场景下，已完成对应 Context scope 同步清理）。
- **`Warn`**：两级 `_MOC.md` 与外部 `ledger` 主体已同步，但个别辅助字段（如 `archive_path` 或某条次要 `leaf_ids`）待补齐。
- **`Fail`**：存在 `moc_drift` 未同步；外部 `kr forest ledger` 缺漏本批来源，或 `source_sha256` / `leaf_ids` 与实际落盘不一致；存在断链 wikilink；或把原始文件路径、哈希杂讯写进了书架正文。

---

## 3. 总裁定门槛（Overall Verdict Rules）

- **`APPROVED`（通过）**：5 个维度全部为 `Pass`，或至多存在 1–2 项非阻塞 `Warn`（均不影响事实保真、结构健康与闭环溯源）。历史目录迁移场景下，唯有拿到 `APPROVED` 且完成 Vault 外 SHA-256 冷备与用户确认后，方可清退旧稿。
- **`CHANGES REQUIRED`（需修订）**：存在任一 `Fail`，或存在 3 项及以上 `Warn`。起草者按 `Required Fix` 完成定点修复后，重新提交受影响维度复核。

---

## 4. 精简审查输出模板（Compact Audit Output Template）

独立只读审核者统一按下面格式回传裁定，保证结论高信噪比、可追溯、可直接派发修复：

```markdown
## Forest Lossless Audit Report

- **Audit Scope**: `<Single Long Doc / Multi-Source Batch / Legacy Directory Migration>`
- **Sources Audited**: `<S1: filename (sha256前8位), S2: ...>`
- **Target Forest Scope**: `200_Area/<Tree>/<Branch>.md`（及 `200_Area/<Tree>/_资料/`）
- **CLI Snapshot**: `kr forest check --vault <name> --json` → `warnings=<N>, oversized=<N>, empty=<N>, moc_drift=<N>, unmigrated=<N>`
- **Overall Verdict**: `APPROVED` / `CHANGES REQUIRED`

| Dimension | Status | Evidence / Gap | Required Fix |
| --- | --- | --- | --- |
| 1. Quantitative & Technical Fidelity | `Pass` / `Warn` / `Fail` | `<对照原件抽检的关键数字/公式/术语/URL 核验结果与具体偏差>` | `<无 / 明确指出需修正的树叶与原件精确数值>` |
| 2. Boundary & Counter-Example Preservation | `Pass` / `Warn` / `Fail` | `<原件适用前提、失败模式、冲突证据是否被保留>` | `<无 / 在 <Branch>#<Leaf> 补清具体前提或反例>` |
| 3. Asset & Raw-Material Offload Completeness | `Pass` / `Warn` / `Fail` | `<_资料/ 附件清单、[[_资料/...]] 链接及外部原件只读状态>` | `<无 / 通过 kr forest attach 补挂缺失资产并修复链接>` |
| 4. Structure & Voice Non-Regression | `Pass` / `Warn` / `Fail` | `<kr forest check --json 发现项 + 专栏风/短段/反堆砌抽检结果>` | `<无 / 拆分 oversized_leaf、清理父标题孤立正文或改写文字墙>` |
| 5. Closure & Traceability | `Pass` / `Warn` / `Fail` | `<_MOC.md 同步状态、ledger source_sha256/leaf_ids 与断链检查>` | `<无 / 运行 kr forest moc sync 或补录 kr forest ledger record>` |

### 抽检核验锚点（Spot-Check Evidence，3–5 条）
- `[OK / GAP]` `<原件 S1 p.12 指标 X = 42ms>` → `<Tree>/<Branch>#<Leaf>`
- `[OK / GAP]` `<原件 S2 边界条件 Y>` → `<Tree>/<Branch>#<Leaf>`
- `[OK / GAP]` `<附件 [[_资料/table_1.xlsx]]>` → `200_Area/<Tree>/_资料/table_1.xlsx`
```
