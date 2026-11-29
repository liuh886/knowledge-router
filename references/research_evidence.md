# 研究证据与判断

## 五种关系

| relation | 研究含义 | 必须说明 |
| --- | --- | --- |
| DIRECT_SUPPORT | 原文直接支持当前精确定义的命题 | 对应论断、方法/数据与适用边界 |
| INDIRECT_SUPPORT | 支持部分链条、类比或相关性 | 仍需跨越的推理步骤，不能写成已证因果 |
| CONTRADICTORY_EVIDENCE | 在可比条件下挑战命题 | 冲突的具体变量、数据/条文与可比条件 |
| COMPETING_EXPLANATION | 对同一现象给出不同机制 | 替代假设及区分两种解释所需的观测 |
| EVIDENCE_GAP | 当前检索范围尚缺必要证据 | 搜过哪里、缺什么、下一步如何核查 |

程序提取时 relation=null，矩阵显示 UNASSESSED；它是“尚未评价”的操作状态，不是第六类证据。
评价由 Agent/研究者给出，必须填 relation_reason。默认不标支持，不自动生成关系或共识。

## 证据卡

`research extract` 返回 doc_id、source_path、source_sha256、source_status、stale、locator、
locator_kind、physical_page、printed_page、extraction_kind、verbatim_quote、context_window、
line_start/end/scope、quote_truncated、referenced_figures、warnings。PDF page label 保存在原生镜像 JSON。
年份未知为 null，不从任意数字、文件 mtime 或默认年份推测出版时间。

提取结果可保存为 JSON，研究者加入：

```json
{
  "relation": "INDIRECT_SUPPORT",
  "relation_reason": "只论证机制中的一个步骤，尚不能证明总体效果",
  "boundary": "填写原文实际成立的地区、时期、样本和模型条件"
}
```

以上字段应附加到实际 extract 卡，而非作为独立虚构来源。把卡组成 JSON 数组交给 synthesize。
无来源的 EVIDENCE_GAP 卡还须 search_scope；它不是一条逐字引文。

synthesize 核对来源当前哈希、卡片身份、locator 与引文是否存在于该单元，拒绝过期或编造引文。
它仅整理研究者提供的关系，不验证语义支持强度，不产生理论结论。实际文献数按来源身份去重，
证据项数另计。多篇报告转引同一研究的独立性仍由研究者检查。

## 来源审查

法律/法定合同用于确定法律文本及适用范围；实证研究用于评价经验命题；机构、工程和行业报告
可提供数据与假设，但须核查来源、资助利益、测量/模型边界。同行评审或机构名称不自动认证中立性。
媒体、百科、既往 AI 摘要可做发现线索，不能伪装成原始实验或原始条文。
文档类别、权威性、出版年和有效性未知时保留未知，目录名仅为线索。

明确区分原文、图表数据、研究者推断。用完整文件哈希和真实位置引用：
`源路径 + source_sha256 + PDF物理页/Office DOM/源文本行`；印刷页未知时说明未知。
OCR 是转写；在看原图之前不认证逐字准确。图表引用编号被检测到，不表示图表已阅读。

SUPPORT_VERIFIED 不能由词命中产生。`research office verify` 仅提供带节点的
CANDIDATE_UNREVIEWED / EVIDENCE_GAP 台账，后续阅读证据、决定关系和修改均是独立工作。
未发现反例只表示当前范围没有发现，不能写成“没有反例/因果链已完整”。
