# 文献研究完整吸收记录

用户于 2026-11-01 明确要求将 literature-research 的工具与方法全部吸收进 KnowledgeRouter。
唯一实现主源为本仓库；不继续维护独立 literature-research 技能或另一个研究服务。
原技能版本 1.1.0，署名 Antigravity Research Team；原文件与哈希保留在本地归档中。

## 归属

| 原资源/能力 | KR 中的归属 |
| --- | --- |
| 独立 SKILL、Quick/Deep 模式 | KR SKILL 的研究入口，references/research_protocol.md |
| 八阶段研究法、双语概念、反例检索、机制比较、写作深化 | references/research_protocol.md |
| 五类证据、来源审查、引文与推断分离 | references/research_evidence.md |
| literature_mirror.py | research_sources.py / `research mirror` |
| literature_search.py | research_tools.py / `research search` |
| evidence_extract.py | research_sources.py / `research extract` |
| cross_synthesis.py | research_tools.py / `research synthesize` |
| office_bridge.py | research_sources.py + research_tools.py / `research office inspect|verify` |
| 三份输出模板 | assets/research/template_{quick_research,deep_research,evidence_matrix}.md |
| CCUS 概念词表 | assets/research/ccus_concepts.json，显式选择，区别相关概念与等义词 |
| 新工具 CLI 参数/调度 | research_commands.py，接入既有 knowledge_router.py |

脚本数量由五份独立实现收敛为三份职责模块，复用现有安全来源读取、备份、CLI 和外部状态约定。
原生解析能力仍来自本地 OfficeCLI/PyMuPDF/Xberg，QMD 为可选 BM25 候选，不复制另一套模型服务。
MarkItDown 的通用转换备选继续复用现有本地工具链；不为转换文本伪造 Office 节点或物理页码。

## 同时修正

- QMD 当前数组返回值得到支持；后端不可用给出诊断后保留本地关键词结果。
  只请求明确 collection 的 search，不启动 embedding、重排、网络上传或自动 collection 注册。
- 内容哈希取代 mtime/size 跳过；源身份和字节版本分开，避免同内容来源被当作同一文献。
  旧版本投影保留，当前 manifest 指向新版本；源删除会停用检索而不是删除历史材料。
- 页码/关键词/文件身份不匹配时明确失败，不静默退回第一页或第一个同名文件。
  印刷页码与出版年未知为 null，PDF page label 不认证印刷标号。
- DOCX 不再用“每五个段落一页”推算页数，PPT/XLSX 使用真实原生节点；
  OfficeCLI 读取 JSON，不再解析未经验证的 --compact 文本形状。
- extract 校验原件当前字节和镜像两类产物哈希，不把“镜像里的字符串”宣称成已经语义核实的原文。
  OCR 为转写，空页未 OCR 明确报告不完整。
- 不再默认 DIRECT_SUPPORT、不再用命中计数自动称为共识，不在无证据输入时注入预设 GCCSI 引文。
  synthesize 要求真实卡片，已分类关系须理由，核对当前来源和引文；语义判断仍由研究者负责。
- Word 审稿只返回 CANDIDATE_UNREVIEWED/EVIDENCE_GAP，不凭关键词自动 SUPPORT_VERIFIED，
  不生成包含虚构参考文献的可执行修改命令。
- 模板加入 KR 管理；源检查点备份允许 assets 中的 Markdown/JSON，因此模板与词表可一起恢复。

## 本次边界

没有修改真实 Vault、Context 注册、写入策略或原有文献库。没有扫描、迁移或删除旧镜像，
也没有将旧格式 manifest 或示例引文自动变成新证据。研究镜像只针对显式授权 sources，
输出在外部专用目录，不与已有 Vault 笔记索引混为一体。未来新工具升级须按方法规范重建/验收。

原始技能及哈希、迁移前 KR 文件、测试轨迹、工具联测结果和退休目录归档位于：
`C:/Users/ZOZN109/.codex/backups/literature-absorption-20261101/`。
这些归档不在活动 skill 根目录中，不构成第二份维护主源。
Gemini 的整个 skills 目录符号链接到 Codex skills，因此原先看似两份的文献技能实际为一个物理目录；
归档 Codex 原目录即同步退休该共享视图，不声称存在第二份 Gemini 原目录归档。

## 验证记录

实施前完整基线 461 项通过。新增行为测试覆盖同 mtime/size 修改、来源变更/删除、镜像篡改、
身份歧义、缺页不回退、未知印刷页、QMD 数组、不可用后端诊断、关系评估与假引文拒绝、
Office 候选不认证支持、注册/Obsidian Vault 外部输出约束、模板检查点恢复，以及实际 OfficeCLI 三格式。
真实本地工具联测以 6 份合成材料验证 PDF/DOCX/PPTX/XLSX/PNG/Markdown、OCR、QMD 与来源字节不变。
完整最终测试结果与启用/退休状态记录在 EVALUATE.md，原始 XML/JSON 在上述归档目录。
