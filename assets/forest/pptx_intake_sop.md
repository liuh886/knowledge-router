# Forest PPTX Slide-Aware Intake & Bidirectional Deck SOP（PPT 按页入林与双向出稿规范）

> 核心原则：**Slide ↔ Leaf 双向同构——一页高质量幻灯片天然对应一片树叶；读起来像书章，讲出口即逐字稿。**  
> 本 SOP 衔接 [references/forest_protocol.md](../../references/forest_protocol.md) 第 2 节与第 5 节（流 D），配套使用：
> - 声线标尺：[voice_calibration.md](voice_calibration.md)
> - 一屏入林蓝图：[intake_blueprint_template.md](intake_blueprint_template.md)
> - 六项质检清单：[style_qa_checklist.md](style_qa_checklist.md)

---

## 1. 核心理念：Slide ↔ Leaf 双向同构

Forest 与 PPT 并非“把文章压扁成提纲”的单向损耗关系，而是同一套结构化思想的两种投影：

| 维度 | 正向吸收（PPT → Forest 知识森林） | 反向产出（Forest → Slide Deck 蓝图） |
| --- | --- | --- |
| 章节骨架 | `Section / Divider` 过渡页 → 枝干内父标题 `##` | 跨章节选叶组合 → 自动编排逻辑页序与总讲演时长 |
| 知识单元 | `Content Slide` 实质内容页 → 末端树叶 `###`（无分节短稿可用 `##`） | `kr forest assemble --leaf ... --format slides` 1:1 投影为单页蓝图 |
| 标题映射 | `Slide Title` → 去编号的结论型 Leaf Heading | Leaf Heading → 页顶 **Action Title** |
| 正文与备注 | `Body + Tables + Speaker Notes` → 自然流畅的专栏短段正文 | 树叶正文 → 精炼页内要点 + 逐字 **Speaker Notes** |
| 视觉资产 | PPT 原图 / 架构图 / 关键图表 → `200_Area/<Tree>/_资料/` | 正文 `![[_资料/...]]` 引用 → 页内配图槽位提示 |

> 反向出稿命令 `kr forest assemble --format slides` 仅将 Slide Deck 蓝图输出至 `stdout`，**绝不落盘修改 Vault**，可直接用于演讲排练或交由下游幻灯片引擎渲染。

---

## 2. 页面角色分诊表（`kr forest ingest <deck.pptx>` 自动输出）

对 `.pptx` 运行 `kr forest ingest <deck.pptx>` 时，解析器会按页输出结构化 `slides[]`（含页码、标题、正文、表格、已有 `Speaker Notes` 与嵌入媒体计数），并将每页自动分诊为 4 类角色：

| 页面角色（Role） | 典型页面形态 | 标准入林动作 | 禁止事项 |
| --- | --- | --- | --- |
| `title_cover` / `boilerplate` | 封面、目录、议程、致谢、Q&A、免责声明、版权尾页 | 仅提炼元数据（标题/作者/时间）用于蓝图与 `ledger`，**跳过不入叶** | 严禁把封面、目录或“Thank You”页写成空叶或水叶 |
| `section_divider` | 纯章节标题页、大纲过渡页 | 转为枝干内的父标题 `##` 骨架，统领后续 `###` 实质叶 | 严禁写成空叶、薄叶，或在父标题下留孤立正文 |
| `content` | 实质观点页、案例页、对比表页、架构推演页 | 默认 **1:1 映射**为候选叶子；若遇 `(续)`、同题续页或因版面被硬拆的连续页，**N:1 合并**为一片完整树叶 | 严禁机械照搬分页把同一论点拆成两片半残叶 |
| `visual_heavy` | 字少图多、纯架构图 / 流程图 / 数据看板页 | 先运行 `kr forest extract-media <deck.pptx> --tree <Tree> --slide N` 提取原图入 `<Tree>/_资料/`，正文以 `![[_资料/...]]` 挂链，并提示补充机制/结论解读 | 严禁硬塞只有标题没有洞察的空文字叶，严禁丢弃核心架构原图 |

---

## 3. 声线与备注转化纪律（严禁 `bullet_dump`）

1. **拒绝要点照搬**：PPT 页内文字往往是高度压缩的碎片要点，直接照抄入林会立刻触发 `bullet_dump`，既丧失书章可读性，也无法作为口语化讲稿复用。
2. **三源合一重写**：综合该页的**页内要点 + 表格关键指标 + 已有 `Speaker Notes`**，严格按 [voice_calibration.md](voice_calibration.md) 改写为短句短段专栏文——单线因果递进、每段 1–2 个高杠杆数字点睛、原始大表外置 `_资料/`。
3. **写完即能讲**：落盘后的每片树叶须天然满足“顺着读是一章书，拿起来念就是一段高质量 Speaker Notes”；长度自然落入 `short <= 60s` / `medium 60–120s` / `deep 120–300s`，单页信息超载时按逻辑转折自然拆两叶，不造 `> 300s` 巨型叶。

---

## 4. 落位策略（成套优先，过杂则拆）

在输出 [一屏入林蓝图](intake_blueprint_template.md) 前，先按 PPT 的主题内聚度与既有书架重叠度定落位：

- **路径 A · 成套保留为独立枝干（优先）**  
  适用于结构完整、主题高度内聚的专题汇报、课程讲义或技术方案 PPT（剔除封面与过渡页后包含 **≥ 3 页实质内容**）：直接 `add-branch` 新建独立枝干，沿用 PPT 的 `section_divider` 骨架作 `##`，实质页转成 `###` 树叶，完整保留原稿叙事主线。
- **路径 B · 拆散汇入既有大树 / 枝干**  
  适用于多议题拼盘周会 PPT，或与现有枝干高度重叠的 v2 迭代稿：按页/按子题运行 `kr forest suggest`，将新证据与新模块用 `add-leaf --under "<Section>"` 挂载到对应旧枝，对已有论点的升级直接 `replace-leaf` 原地迭代，避免平行造重章。
- **页级精准溯源**：无论走路径 A 还是路径 B，落盘后均在外部 `ledger` 中以 `--locator pptx:slide:N` 记录来源页码（合并页可重复传多个 `--locator`），正文保持干净无侵入。

---

## 5. 标准五步命令速查（CLI Quick Reference）

> 以下 `kr` 等价于 `python scripts/knowledge_router.py`。

```bash
# 1. 按页解析 PPTX（输出 slides[]、页面角色分诊、表格、Speaker Notes 与媒体统计）
kr forest ingest "<deck.pptx>" --vault <vault_name> --json

# 2. 路由寻树寻枝与查重（随后输出一屏蓝图，经用户拍板后再写盘）
kr forest suggest --file "<deck.pptx>" --vault <vault_name>

# 3. 提取高价值原图/架构图至 200_Area/<Tree>/_资料/（只读提取，不改原 PPTX）
kr forest extract-media "<deck.pptx>" --tree <Tree> --slide 4 --vault <vault_name>

# 4. 原子落盘（成套新枝用 add-branch；批量/定向追叶用 add-leaves 或 add-leaf --under）
kr forest add-branch <Tree> <Branch> --body @draft.md --vault <vault_name> --preview
kr forest add-leaves <Tree> <Branch> --spec @leaves.json --vault <vault_name>

# 5. 结构体检、目录同步与页级外部记账闭环
kr forest check --vault <vault_name> --json
kr forest moc sync --vault <vault_name>
kr forest ledger record --vault <vault_name> --tree <Tree> --branch <Branch> \
  --source "<deck.pptx>" --locator pptx:slide:3 --locator pptx:slide:4

# 反向出稿：跨章选叶 1:1 投影为 Slide Deck 蓝图（stdout 输出，绝不落盘）
kr forest assemble --vault <vault_name> \
  --leaf "<Tree>/<Branch>#<LeafHeading1>" \
  --leaf "<Tree>/<Branch>#<LeafHeading2>" \
  --format slides
```
