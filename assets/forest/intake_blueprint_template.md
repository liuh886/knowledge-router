# Forest Pre-Write Intake Blueprint（入林前确认蓝图）

> **强制闸门**：在向 `200_Area/<Tree>/` 写入或改写任何 Forest 枝干之前，必须先向用户呈现下面这份**一屏蓝图**并获得明确确认。确认后再执行 `kr forest attach` / `add-branch` / `add-leaf` / `add-leaves` / `replace-leaf`。

---

## 1. 资料清单与去重状态（Source Manifest）

| 字段 | 内容 |
| --- | --- |
| **来源文件 / 标识** | `<filename or source label>`（外部原件保持只读，不移动不修改） |
| **类型与编码** | `<.md / .txt / .pdf / .docx / .html>` · `<UTF-8 / GB18030 / ...>` · `<N> chunks` |
| **Ledger 去重状态** | `New` / `Duplicate（已入林，见 <Tree>/<Branch>）` / `v2 Update（增量更新）` |
| **解析备注** | `<正常提取 / 扫描版或复杂公式 PDF：建议先经 MinerU 转 Markdown 再入林 / 含图表需外置>` |

---

## 2. 落位决策（Target Placement）

- **目标大树（Tree）**：`200_Area/<Tree>/`
- **目标枝干（Branch）**：`<Branch>.md`（或新拟章节名）
- **操作类型（Action）**：
  - [ ] 修订既有树叶（`replace-leaf`：与现有观点重叠或升级为 v2）
  - [ ] 追加到既有枝干（`add-leaf --under` / `add-leaves`：80–90% 默认首选）
  - [ ] 新建枝干（`add-branch`：已确认可支撑 **≥ 3 片实质树叶**）
  - [ ] 提议新建大树（`init-tree`：已确认可支撑 **≥ 3 根独立枝干**）

---

## 3. 拟写入树叶大纲（Proposed Leaf Outline）

| Section Path | Leaf Heading | Est. Band | Core Point / Angle | Overlap or Conflict with Existing Leaf |
| --- | --- | --- | --- | --- |
| `一、核心机制` | `<树叶标题 1>` | `short` | `<一句话点明本叶唯一认知增量>` | `无 / 与 <Branch#Leaf> 互补` |
| `一、核心机制` | `<树叶标题 2>` | `medium` | `<问题 → 机制 → 权衡>` | `与 <Branch#Leaf> 边界有冲突，拟在正文并置说明` |
| `二、工程落地` | `<树叶标题 3>` | `deep` | `<关键推导 / 完整流程>` | `无` |

---

## 4. 随书资料外置与非森林分流（Companion Offloads & Stream Splits）

- **外置至 `200_Area/<Tree>/_资料/`**（经 `kr forest attach` 只读复制）：
  - `<原始长表 / 原图 / 完整配置 / 原 PDF 文件名>` → 正文以 `[[_资料/<文件名>]]` 引用
- **分流至非森林层**（如本资料包含非复利内容）：
  - 可执行待办 / 行动项 → `kr streams append todo`
  - 原始会议流水 / 高频时序台账 → 保留在对应运营区或 `000_Inbox`，仅抽通用规律入林

---

## 5. 待拍板问题（Open Decisions，最多 1–3 条）

1. `<若有歧义：例如某张重型表是否需要外置、某篇冲突观点是合并修订还是单开对照叶；无歧义则写“无，确认后直接落盘”。>`
