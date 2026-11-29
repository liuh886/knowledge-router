# KnowledgeRouter 产品需求说明（PRD）

本文从用户任务描述产品能力。本次先补齐 **Research 的场景、操作流程和验收结果**，以当前已实现的 0.2.2 为基线；开发顺序仍以 [开发计划](development-plan.zh.md) 为准，接口细节见对应协议。下面的自然语言请求交给 Agent 执行，终端命令用于明确的工具操作。

**1. Research 帮用户完成什么**

Research 把用户明确选择的本地文献变成可重复检索、定位原文、比较证据和复查版本的研究资料库。用户保留 PDF、Word、Excel、PPT、Markdown 等原件；Agent 组织研究过程、阅读证据并撰写结论，工具核验来源、位置和版本。

典型流程：**选择资料 → 登记研究库 → 同步解析与索引 → 检索 → 提取和展开 → 评价关系 → 形成矩阵或研究稿 → 来源变化后复核**。研究库可以独立使用，接入 Vault 或登记 Context 都不是前置条件。[S01–S04、S07]

| 场景 | 可以怎样向 Agent 提问 | Research 的使用方式 | 应交付什么 |
| --- | --- | --- | --- |
| 查一个事实、数字或条件 | “从已登记的 ccus 库找出运输成本的出处，同时给出单位和适用条件。” | Quick：search → extract → expand | 原文、限定条件、源路径、SHA256、原生位置与未知 |
| 围绕问题做文献综述 | “比较运输距离与成本关系，找支持、反证和竞争解释。” | Deep：拆问题、多轮检索、精读、评价、synthesize | 证据矩阵、研究者判断、适用边界和证据缺口 |
| 比较数份政策或行业报告 | “对比这几份报告的假设、地区、年份和数据口径。” | 将选定材料放入同一研究库，逐项抽取和比较 | 同维度比较表；解释可比性，保留未知 |
| 辅助检查 Word 稿件 | “检查这份稿件哪些段落有候选依据，哪些还缺证据。” | office inspect / office verify → 阅读候选原文 | Word 段落节点、候选证据与待评估事项 |
| 看清 Excel 数字的上下文 | “这个金额对应哪一列、哪一行，单位在哪里？” | search / query → expand | 单元格原文、同列第1行和同行A列等坐标上下文候选 |
| 阅读 PDF/PPT 的前后语境 | “展开这条命中，查看前后页或相邻原生节点。” | research expand | 各单元独立的物理页/Office节点定位及原文 |
| 将笔记与外部文献一起查 | “把已有项目笔记和 papers 库的资料放在一起查证。” | query，显式选择 Vault、研究库或 Git 项目资料 | 统一证据记录、各来源范围、新鲜度与读取问题 |
| 处理更新后的材料 | “原件换版了，刷新这个库，再重新核对先前引用。” | mirror → 新 search / extract → 重新评价 | 当前版本证据；旧引用明确过期，不自动认可旧结论 |

这些场景中的综述、比较和语义判断由 Agent/研究者完成。`research synthesize` 校验并呈现已提供的证据卡与关系，检索命中不会自动成为“支持”，Word 候选命中也不会自动成为“已核实”。[S02、S03]

**2. 第一次使用：建立一个研究库**

以下是 PowerShell 示例。将路径和大写 ID 替换为实际值；示例中的源目录、镜像父目录和输出目录须事先存在。源目录 `D:/ResearchSources/CCUS` 与镜像目录 `D:/ResearchMirrors/CCUS` 是分离的目录树，镜像应位于 Vault、来源目录和 KR 控制状态之外。

```powershell
kr research attach "D:/ResearchMirrors/CCUS" --name ccus --sources "D:/ResearchSources/CCUS" --backend sqlite --json
kr research list --json
kr research mirror --lib ccus --json
kr research index --lib ccus --status --json
```

`attach` 保存库名、镜像目录、选定来源和默认后端；**首次解析和建索引由 `mirror` 完成**。登记后日常使用 `--lib ccus`，无需重复输入长路径。单一库可自动匹配，多库应显式指定库名。SQLite 是无需 QMD 的本地基线，检索后端不改变研究步骤。[S01、S04]

只处理一次的选定文件，也可使用显式镜像目录：

```powershell
kr research mirror --sources "D:/ResearchSources/report.pdf" --mirror-dir "D:/ResearchMirrors/one-report" --json
kr research search "研究关键词" --mirror-dir "D:/ResearchMirrors/one-report" --json
```

预期结果：资料被解析为带位置与哈希的外部投影及索引，原件内容保持不变；解析问题与未完成部分明确列出。

**3. Quick：检索、取原文、展开上下文**

```powershell
kr research search "运输成本" --lib ccus -n 10 --json
kr research extract CHUNK_ID --lib ccus --json
kr research expand CHUNK_ID --lib ccus --before 1 --after 1 --max-chars 6000 --json
```

从 search 返回的实际 `chunk_id` 中选择相关命中，再替换 `CHUNK_ID`。排名用于发现候选，阅读原文后才能决定它是否回答问题。

| 操作 | 作用 | 阅读结果时注意 |
| --- | --- | --- |
| search | 从持久索引找候选，并核查命中来源 | 零命中描述该索引快照；不是证明整个实时目录没有资料 |
| extract | 重开精确片段或指定位置的证据卡 | 原件变化/缺失会披露；原文、哈希、位置与关系状态分别表达 |
| expand | 在当前版本上展开相邻原生单元 | 来源变化或 chunk 已被替代时拒绝，需要先同步并重新查证 |

已知精确文档身份和位置时，可以直接定位：

```powershell
kr research extract DOC_ID --lib ccus --page 15 --json
kr research extract DOC_ID --lib ccus --locator "/body/p[2]" --json
kr research extract DOC_ID --lib ccus --locator "/Sheet1/B2" --json
```

PDF 的 `--page` 是文件物理页。Word、Excel、PPT 使用实际 Office 节点；示例节点须替换为 inspect/search 返回的节点。找不到页或节点会明确失败，不回退到别的位置。印刷页码和出版年未知时保留未知。[S01、S04]

`expand` 的 `--before/after` 为0–3个原生单元；`--max-chars` 限制返回上下文单元的引文字符总数，不是整个 JSON。Excel 的第1行/A列被标为坐标上下文候选，需要结合实际表结构判断其是否为表头、行标或单位。[S05、S06]

**4. Deep：比较支持、反证、竞争解释和缺口**

以“运输距离如何影响成本”为例，Agent 应先界定比较对象、成本口径、距离、年份和地区，再分别检索：

```powershell
kr research search "CO2 transport cost distance" --lib ccus -n 10 --json
kr research search "运输距离 规模利用率" --lib ccus -n 10 --json
kr research search "transport cost sensitivity uncertainty" --lib ccus -n 10 --json
```

这些是检索策略示例，不能保证材料中存在支持或反例。对实际命中执行 extract/expand，精读方法、样本、表头、单位和限制条件，再给证据卡标注关系：

| relation | 使用条件 |
| --- | --- |
| `DIRECT_SUPPORT` | 阅读后认为原文直接支持这个精确定义的命题 |
| `INDIRECT_SUPPORT` | 只支持部分链条、类比或相关性，仍有推理步骤 |
| `CONTRADICTORY_EVIDENCE` | 在可比较条件下挑战该命题 |
| `COMPETING_EXPLANATION` | 对同一现象提出其他机制 |
| `EVIDENCE_GAP` | 记录当前范围缺少什么依据，以及搜过哪里 |

默认 `relation=null`，表示未评价。填写关系时须给出实际的 `relation_reason`，并记录边界。支持项数量不等于独立共识，转引同一研究的多份报告也不能自动视作多份独立证据。[S02、S03]

将真实 extract 卡保存为数组，再生成矩阵。下面保留默认“未评价”，演示完整输入形状；完成精读后由 Agent/研究者在该文件中填写实际关系、理由与边界：

```powershell
$card = kr research extract CHUNK_ID --lib ccus --json | Out-String | ConvertFrom-Json
$cardsJson = ConvertTo-Json -InputObject @($card) -Depth 50
[System.IO.File]::WriteAllText("D:/ResearchOutputs/evidence.json", $cardsJson, [System.Text.UTF8Encoding]::new($false))
kr research synthesize --claim "运输距离如何影响成本" --evidence-file "D:/ResearchOutputs/evidence.json" --lib ccus --markdown
```

多条卡片组成同一个 JSON 数组。矩阵工具会核对来源身份、当前版本、位置和引文，呈现研究者的评价；未评价卡仍显示未评价。矩阵输入使用 `research extract` 的完整研究卡。跨报告比较可在同一研究库内完成，跨库资料可先通过共享 query 查证，再由 Agent 整理研究稿。

Quick/Deep 是 Agent 的工作方式；当前 CLI 没有一个自动完成整套综述的 `research deep` 命令。可使用现有 [Quick 模板](../assets/research/template_quick_research.md)、[Deep 模板](../assets/research/template_deep_research.md)和[证据矩阵模板](../assets/research/template_evidence_matrix.md)组织输出。

**5. 辅助 Word 审稿与 Office 查证**

```powershell
kr research office inspect "D:/ResearchDrafts/paper.docx" --json
kr research office verify "D:/ResearchDrafts/paper.docx" --lib ccus --limit 15 --json
kr research office inspect "D:/ResearchSources/slides.pptx" --json
kr research office inspect "D:/ResearchSources/data.xlsx" --json
```

inspect 返回 OfficeCLI 读取的原生节点。verify 当前针对 DOCX，按段落提供 `CANDIDATE_UNREVIEWED` 或 `EVIDENCE_GAP` 及候选材料。`--limit 15` 是本次检查的段落上限，省略数会披露；候选发现仍需后续阅读与判断。这里不会修改稿件，也不会因词命中认证“论断受支持”。图表和 OCR 的准确解读需要原图/版式复核。[S01、S02]

**6. 混合检索笔记、项目与多个文献库**

```powershell
kr query "运输成本" --vault VAULT_NAME --lib ccus --budget-tokens 4000 --json
kr query "研究问题" --lib ccus --lib REPORTS_LIBRARY --json
kr query "项目问题" --vault VAULT_NAME --projects --json
```

共享 query 返回统一证据记录，可直接保存为 `query.json` 后按实际 `evidence_id` 展开：

```powershell
kr evidence expand --record-file "D:/ResearchOutputs/query.json" --evidence-id EVIDENCE_ID --json
```

Vault、Git 项目目录和库名需已登记；这里只选择已登记来源。研究库可独立查询，Context 可按需用 `--context CONTEXT_ID` 限定 Vault 视图。完整 JSON 预算包含出处、元数据和换行，整条省略的证据会计数。各路按排名融合，不能把不同后端分数当成同一种概率。[S05]

**7. 新资料、换版、扫描件与索引维护**

| 情况 | 应怎样操作 |
| --- | --- |
| 已选目录新增文件，或原件换版 | 再运行 `research mirror --lib ccus`，随后重新 search/extract/评价 |
| 想查看索引维护快照 | `research index --lib ccus --status`；该状态不代表已核查整个实时目录 |
| 解析投影还在，但索引缺失/损坏 | 显式 `research index --lib ccus --rebuild`；它重建投影索引，不重新解析原件 |
| 解析器升级，需要重新解析原件 | `research mirror --lib ccus --force` |
| 扫描 PDF 或图片需要 OCR | 显式 `research mirror --lib ccus --ocr`；需可用的本地 Xberg/Tesseract及语言数据 |
| OCR或其他工具未自动发现 | 按实际安装传 `--xberg` / `--officecli` 的本地可执行程序路径 |

库内 source-status 为 current 只说明原件字节与引用版本相符；它可以同时有解析不完整或尚未评价的关系。来源变化后，旧结论需要重新复核，工具不会自动改写研究判断。[S04–S06]

**8. Research 功能的验收口径**

- 接入与查询范围明确，原件只读；独立研究不要求创建 Vault/Context。
- 引用包含原文件路径、完整 SHA256 和正确的物理页/Office节点/源文本行，位置种类不混用。
- 来源当前、解析完整、引用可定位和语义支持分别表达；未知不补造。
- 能从命中重开片段，并在有界上下文中检查限定条件；过期/伪造/越界引用明确失败。
- 部分解析、读取失败、候选截断和显示/预算省略可辨，未命中不被解释为没有反例。
- 研究稿、矩阵与镜像保存在外部明确位置；研究成果进入 Vault 时沿用既有受控记录流程。

**依据与文档范围。** 上述为已实现能力的用法说明，命令参数已对照活动0.2.2的帮助与实现。编号 S01–S07 的原文件绝对路径、SHA256和原始行号见 [PRD 依据清单](PRD.sources.json)。长期开发承诺与执行状态分别维护在 [开发计划](development-plan.zh.md)和 [TASKS](../TASKS.md)；Research 方法细节见 [研究协议](../references/research_protocol.md)与[证据评价](../references/research_evidence.md)。
