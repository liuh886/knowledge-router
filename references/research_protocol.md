# KnowledgeRouter 文献研究工作流

这是 KR 内的研究方法与执行约定。原 literature-research 的 Quick/Deep 模式、八阶段研究法、
反例检索、证据关系评价、稿件深化与五类工具均在此统一维护，不再加载另一个 skill。
Agent 负责研究判断；程序检查来源、定位、完整性并整理已明确标注的判断。

## 选用模式

- **Quick**：单一参数、具体条款、事实出处。先在明确范围即时关键词检索，阅读原件上下文，
  返回原话/数据、限定条件、精确位置与未知。使用 `assets/research/template_quick_research.md`。
- **Deep**：综述、论文审稿、机制比较、政策/行业报告对照、假说压力测试。
  走下述完整研究链，使用 deep 模板和证据矩阵；不要求简单查询也做整套研究。
- “找已有笔记”仍使用 KR search/brief；研究不强制注册 Context。

## 八阶段研究法

1. **问题拆解**：明确命题、变量关系、比较对象、时间/管辖区/模型边界。
   对复杂问题生成中英术语、同义表达和相关概念。相关概念不是等义词；不得将碳税、45Q 税收抵免
   或其他补贴混成一个制度。可选 `assets/research/ccus_concepts.json` 只是召回辅助，扩展词会披露。
2. **资料发现**：即时关键词优先。fd 缩小授权范围，rg 查文本、rga 查 PDF/DOCX；
   已有 KR Markdown 证据先复用。多轮研究才对显式文件/目录创建外部镜像。
   已有镜像先查询持久片段索引。QMD 只是可替换的 BM25 召回后端，SQLite FTS 为本地基线；
   研究方法、证据核验和综合只依赖[统一检索契约](research_retrieval_contract.md)。不自动建立 collection、
   调用 query/vsearch/embed、下载向量模型或上传材料。
3. **原件定位**：PDF physical_page 是文件中的实际第几页；printed_page 仅在人确认印刷标号后填入研究稿，
   工具默认未知。PDF page label 另存，不自动当成印刷页码。Word 使用原生段落路径，PPT 使用 slide/shape，
   Excel 使用 sheet/cell。找不到指定页、身份歧义或缺原件时明确失败，不退到第一页、不猜同名文献。
4. **上下文精读**：阅读命题前后段落与限定语；数字论断核对图表、表头、脚注、样本、单位和不确定区间。
   文本抽取结果不能代替查看图表。扫描/OCR 是转写，逐字引文须回看原图；附件存在不表示已经读过。
5. **跨文献比较**：按机制、假设、数据、方法、样本/地区、时间、适用边界比较。
   区分真正矛盾与研究对象/情境不同；支持项数量不等于独立共识，重复引用同一来源不算多份证据。
6. **证据评价**：使用 `research_evidence.md` 的五类关系，并为每个评价给出理由与边界。
   检索命中默认未评估。文件/哈希/引文校验成功不证明结论受支持。
7. **反例与新命题**：对中心假说主动寻找反例、无效结果与竞争解释。
   记录搜索过的范围、词与未发现之处；不能为了凑反例而编造材料，也不能把“未找到”当作不存在。
   提炼可证伪的机制命题，明确区分文献陈述、图表事实和 Agent 推断。
8. **写作与交接**：指出具体稿件节点的逻辑断点、过度泛化及最小修改建议。
   证据比较和研究稿默认是外部派生产物；研究结果进入 Vault 必须复用既有 broker。
   Office 直接修改只在用户明确请求后按 OfficeCLI 规范执行，先核查当前节点/源哈希，备份并验证。
   不生成含虚构引文的可执行修改指令，不宣称 open/save 等于事务性备份。

## 统一命令

下文 `kr` 表示 `python <KR主源>/scripts/knowledge_router.py`，也可用已安装稳定 launcher；
不需要另行安装命令别名。所有文件/目录参数使用绝对路径。

```text
kr research attach <Vault外的专用镜像目录> --name <文献库名> [--sources <授权文件或目录...>]
kr research list
kr research mirror [--sources <授权文件或目录...>] [--mirror-dir <目录> | --lib <文献库名>] [--limit 50]
kr research search "问题/关键词" [--mirror-dir <同一目录> | --lib <文献库名>] [-n 10] [--terms-file <概念JSON>]
kr research index [--mirror-dir <目录> | --lib <文献库名>] [--status | --rebuild]
kr research extract <search返回的chunk_id> [--mirror-dir <目录> | --lib <文献库名>]
kr research expand <chunk_id> [--mirror-dir <目录> | --lib <文献库名>] [--before 1 --after 1 --max-chars 6000]
kr research extract <精确doc_id或文件名> [--mirror-dir <目录> | --lib <文献库名>] [--page 15 | --locator /body/p[2]] [--keyword 关键词]
kr research synthesize --claim "核心命题" --evidence-file <证据卡数组JSON> [--mirror-dir <目录> | --lib <文献库名>] [--markdown]
kr research office inspect <稿件.docx|pptx|xlsx>
kr research office verify <稿件.docx> [--mirror-dir <目录> | --lib <文献库名>] [--limit 15]
```

PDF 文本由可选 PyMuPDF 按物理页抽取；Office 由 OfficeCLI JSON 获取真实 DOM。
这些程序缺失时显式报错，不把空结果当作成功。HTML 用本地解析器，不获取网络资源；
Markdown/文本严格 UTF-8 解码。镜像保存带 locator 的 Markdown 与逐单元 JSON，两者均校验哈希。

扫描 PDF/图片须显式 `mirror --ocr --xberg <本地Xberg原生exe>`，仅 Tesseract 后端，
无远端 URI/LLM；PDF 对无文本页局部 OCR。需要本地 eng/chi_sim 数据，
OCR 输出标为 `ocr_transcription`。没有 OCR 的空页给出 partial_extractions，退出码 2。
可用已部署的 local-search/xberg-local MCP 先对少数材料按需解析；不要擅自扩大其白名单。
MinerU 等需要上传的解析模式不适用本次本地-only约束。

若启用 QMD：`search --backend qmd --collection <明确授权集合> --qmd-command-json '["<node原生程序>","<qmd的bin/qmd>"]'`，
也可用 `KR_RESEARCH_QMD_COMMAND` 提供 argv。只运行 search，不读管道 stdin；
shell wrapper 被拒绝，以免把检索词当成命令。用 `--backend sqlite` 切换不改研究步骤。
后端候选/摘要不直接作为证据，统一 resolver 核验命中单元与原件哈希，不遍历无关文献。

## 版本、范围和保存

- 必须明确 sources；禁止以用户主目录或整盘为 sources。不会自动探测研究库、扫描私人目录或建立定时任务。
- mirror-dir 是专门的外部派生目录，不能在源树、已登记 Vault、Obsidian Vault 或 KR 控制状态中。
  创建目录仅限已有父目录下一层；所有原件只读。不同来源路径有不同 doc_id，字节相同不自动合并。
- 增量每次复算源哈希，不凭 mtime/size 跳过。更新镜像时再次核查原件；旧版本保留，manifest 只选择当前版。
  再次 mirror 已授权来源会停用已经消失的文献，不删除历史版本。原件变更会在 search/extract 中显示 changed/missing。
- 上述全源检查属于显式维护。日常 query 读持久索引、核验有界命中，跨会话复用 chunk_id。
  新文件/内容需 mirror 同步，零命中只表示该索引快照未召回，不代表原始目录整体已核验。
- manifest、JSON 与 Markdown 摘录损坏不会被静默忽略或重置；有限范围/读取失败与空结果分开报告。
  `--limit` 截断有计数并退出 2。默认单文件 50 MiB、候选上限 10000；大型库先缩小范围。
- 镜像是可重建投影，不是第二份人工笔记库。它不覆盖 KR 已有 Markdown 索引，也不把 PDF 摘录伪装成
  当前仅支持 vault/repository 的 EvidenceRecord。跨域引用用研究卡的 source_path/hash/locator。
- 同一镜像的构建应串行调用；不要并发更新同一 manifest。源文档只做边读边核查，不宣称文件系统原子快照。
- 旧 literature-research 的镜像/collection 不自动迁移或删除；旧格式 manifest 会被拒绝。
  后续使用时根据明确授权原件重新构建，不能从旧的未核验引文补造证据。
- 原生解析器升级后用 --force 重新构建；若修改本模块的投影结构，升级 schema/recipe 版本并验收。
  本地工具链的安装与版本指南继续使用 `C:/Users/ZOZN109/local-retrieval/README.md`（仅本机存在时）。

研究知识页可按 KR 既有机制发布，但当前 knowledge page 的 `[src:]` 只接受 Vault 中真实笔记：
外部 PDF/镜像不能直接当成已支持的引用类型。需要入库时先经 broker 创建带完整原件溯源的笔记，
或在外部保留研究报告；不要为满足格式伪造一篇 Vault 笔记。来源变更会触发复查，不能自动重写研究结论。
