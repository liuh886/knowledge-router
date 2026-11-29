# 可替换检索与本地文献证据层

0.2.2：研究卡片新增共享 `evidence`，契约见 [evidence_contract.md](evidence_contract.md)。
它与 Vault/Context/Git 适配器共用路径身份、原件版本、原生定位和独立状态；原有 doc/chunk ID
及卡片字段保持。`research expand` 校验当前 chunk，读取相邻原生单元和明确的坐标上下文；
`query` 显式选择库并与其他适配器按排名融合。研究方法继续只依赖证据，不依赖后端分数。

文献发现、上下文核验、反例、五类证据评价和综合写作不依赖检索产品。
后端负责候选召回和自身排序；不定义文献身份、不替换原件、不认证主张。

## 所有权

| 层 | 实现 | 职责 |
| --- | --- | --- |
| 原件 | 明确授权的本地文件 | 人拥有的来源，只读 |
| 解析投影 | research_sources.py | 版本化 JSON/Markdown、原生 locator、源哈希 |
| 片段目录 | research_index.py / EvidenceCatalog | doc_id、版本、chunk_id、原生位置、字符范围、片段哈希 |
| 检索契约 | research_contract.py | SearchBackend -> SearchBatch -> SearchCandidate |
| 后端适配 | research_backends.py | 当前 SQLite FTS / QMD BM25；产品命令、URI、返回格式 |
| 证据核验 | research_retrieval.py | 候选 -> 核验投影/片段 -> 当前源状态 -> 统一证据卡 |
| 研究逻辑 | research_tools.py 与研究协议 | 发现、证据评价、比较与综合；判断由研究者明确给出 |

片段目录目前用标准库 SQLite 存储，FTS 是其中一种检索投影。其他后端可读取目录片段建立本地向量索引
或显式关系图，只需返回同一套 chunk_id；更换召回引擎不改变研究协议与引用。
这不会取代已有 Vault EvidenceRecord 的类型/身份语义，也不要求把文献副本写进 Vault。

## 引用身份

- doc_id 沿用来源路径身份，尚不是 DOI 或跨移动文献实体身份。
- chunk_id 绑定分片规则版本、doc_id、完整 source_sha256、原生 locator、字符范围、片段哈希。
  相同解析内容重建索引或更换后端，ID 不变。来源改变产生新 ID；旧 ID 不静默改绑到新文本。
- 后端的摘要、图谱说明或相似度不是引文。统一 resolver 从核验过的投影生成原文与上下文。
- 旧镜像/索引保留为历史投影；当前读取对已替换 chunk_id 明确报 superseded，要求重新核验。

## 接口

`SearchBackend.search(queries, catalog, limit) -> SearchBatch`。
候选只需 canonical chunk_id、该后端的 score 和非权威 metadata；总数不明保持 null，达到候选上限披露 truncated。
分数不跨引擎直接比较；metadata 不得覆盖源路径、哈希、定位或引文。

`discover_evidence`、`EvidenceResolver` 和研究评价不解析 QMD URI、不拼接其命令、不依赖其分数范围。
合法语义/图谱候选即使不含原始检索词，也进入同一来源核验链，不被字符串二次过滤。
测试替代适配器已验证此点；实际部署后端只有 SQLite FTS 与 QMD，未部署真实向量/图谱引擎。
新增后端只需实现适配并在命令组装处注册，不改发现/核验/综合方法，不自动下载模型或上传资料。

## 持久化和维护

mirror 同步后增量更新持久 chunk/FTS 索引。源哈希未变不重解析，索引仅处理新增/变化文献与停用记录；
无变化复用 generation。`research index --mirror-dir DIR` 为既有 schema 1 镜像补建/刷新索引，
`--rebuild` 从已核验的解析投影重建，不重新解析原件，引用身份保持稳定。

索引 generation 绑定活动 manifest 和分片规则；查询前验证索引字节哈希与内部代信息。
缺失、损坏或与 manifest 不符时拒绝当作空结果，提示显式修复。新代构建完成后才切换指针；
构建期间 manifest 改变则拒绝激活。mirror 与显式 index/rebuild 共用每库 `.research.lock`，
从读取 manifest 前一直持有到索引指针发布完成；跨进程竞争者等待（默认最多120秒），超时明确失败。
进程退出后操作系统释放锁。中断若已更新 manifest 而索引未完成，查询明确拒绝旧索引；
重试 mirror 或显式 index 可修复，不能把旧索引视为空结果。
索引可重建，不保存人工研究判断为“真值”，也不代替原件、研究稿或需备份的控制记录。

## 查询与新鲜度

查询读持久索引，核验有界候选；只加载命中文献的投影并复核原件哈希。
同次查询的多个命中共享文献核验，不遍历全部镜像/哈希全部原件。
完整性验证仍读取索引字节，命中文献仍有哈希 I/O，不承诺零读取或跨查询跳过核验。

search 的 `freshness_scope=returned_sources_only` 只指已返回来源；
index status 的 `manifest_snapshot` 只说明索引对应维护快照。
新文献/新内容需显式 mirror 同步；零召回不证明当前原始目录没有相关内容。
不增加后台监视、全盘索引或定时扫描，真实文献库只在明确授权后接入。

返回通用 chunk_id、doc_id、源路径/版本、原生定位、字符范围、片段哈希、原文、上下文、
relation=null、索引代与后端诊断。`research extract <chunk_id> --mirror-dir DIR` 支持后续会话复用。
total_hits 计已核验候选片段；全库候选数、候选截断、显示截断、读取失败分别披露，不冒充全库文献总数。

QMD 适配器将其文件/行位置映射到当前片段；旧版本或不属于该库的命中不能成为可信引用。
当前 auto 在明确 collection 时调用 QMD，否则用 SQLite；QMD 失败会披露诊断并回退 SQLite。
旧 CLI 的 qmd_candidate 仅为客户端兼容，不属于研究契约、不用于研究决策。
