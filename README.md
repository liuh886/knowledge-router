# KnowledgeRouter (`kr`)

面向本地 Markdown / Obsidian Vault 的证据与 Context 维护工具。保留原有目录，
为 Agent 提供带出处的检索、显式状态、知识页和可恢复的受控记录。

当前建设重点是[基础数据与证据服务](docs/data-layer-contract.zh.md)：身份、来源、时间、引用、版本关系与可解释诊断。Context 是可选资料视图，知识页和领域工作流是可选应用；研究综合、业务判断与语义冲突解释由调用方负责。已有功能保留兼容。

不依赖 Context 的只读开发盘点：`python scripts/data_inventory.py --vault-root <path> --limit 10`。JSON 包含完整路径/哈希清单和有限候选；只提取简单顶层标量，不验证完整 YAML，不写来源、索引或注册表。请将私有输出保存在 Vault 外。

**0.3.0 · Python 3.11+ · 核心无运行时第三方依赖 · Windows 写入内核。**
读取不要求 Obsidian 或 Ductor 运行。追加、全文编辑依赖 Windows 排他句柄；其他平台拒绝这些操作。

### Forest Content Container (`200_Area` Context Engineering)

把 `200_Area` 渐进组织为面向表达与输出的书 / Wiki 式结构：单篇笔记声明 `type: branch` 即纳入森林，支持 `##`–`######` 章节大纲，末端小节为适合 30 秒口播（120–250 字自然区间）的原子树叶：

```bash
kr forest trees --vault personal --json
kr forest check --vault personal --json
kr forest add-branch <tree> <branch> --vault personal --body @chapter.md --json
kr forest search "关键词" --vault personal --json
kr forest assemble --vault personal --leaf "<tree>/<branch>#<heading>" --format markdown
kr query "主题" --vault personal --forest --lib papers --json
```

详见 [设计契约](docs/forest-content-container-design.zh.md) 与 [协作规范](references/forest_protocol.md)。

## 本地文献研究

KnowledgeRouter 已完整吸收原 literature-research 的 Quick/Deep 研究方法、证据评价、五类工具和三份模板。
统一使用 `kr research attach|list|mirror|search|extract|synthesize|office`，详见
[研究协议](references/research_protocol.md)与[吸收记录](docs/literature-absorption-2026-11-01.zh.md)。
先查明确范围，再按需解析；镜像位于 Vault 外的显式目录。PDF 解析可选 PyMuPDF，Office 用 OfficeCLI，
扫描 OCR 可选本地 Xberg/Tesseract，QMD 仅可选 BM25 候选，不自动下载模型或上传文件。
工具验证来源与位置；研究者评价支持/反证关系，稿件命中不等于事实已经核实。

面向使用者的场景、完整流程与命令示例见 [PRD：Research 如何使用](docs/PRD.md)。

文献库接入持久注册表与分片证据层：使用 `kr research attach <mirror_dir> --name <name> [--sources <path...>]`
持久化登记文献库与授权源目录，`kr research list` 列出已登记库。登记后，日常查询与维护（`search`、`mirror`、
`index`、`extract`、`synthesize`、`office verify`）无需重复指定 `--mirror-dir`，单一库时自动匹配，多库时
通过 `--lib <name>` 切换。镜像同步后增量更新索引；日常查询只检索候选并核验命中来源，返回跨会话可复用的
chunk_id、源版本与原生位置。QMD 与 SQLite FTS 通过同一后端接口接入，更换召回引擎不改研究流程。
用 `research index --status` 查看索引，`research extract <chunk_id>` 展开证据。详见[检索契约](references/research_retrieval_contract.md)。

## 架构

0.2.2 提供[共享证据契约](references/evidence_contract.md)：旧检索字段保留，每条来源新增
`evidence`，统一路径身份、原件/解析版本、原生位置和独立状态。来源当前、解析完整、语义支持
分别表达；索引未复核原件时明确 `unverified`。

```bash
kr query "主题问题" --vault personal --lib papers --budget-tokens 4000 --json
kr evidence expand --record-file query.json --evidence-id EVIDENCE_ID --json
kr research expand CHUNK_ID --lib papers --before 1 --after 1 --json
```

共享查询显式选择已登记来源，按各路排名融合；失败、候选范围、显示/预算省略分别披露。
展开校验来源版本，返回相邻原生单元和可定位上下文。库名/ID 与证据 ID 使用实际查询结果。

```mermaid
flowchart TD
    CLI[kr / Agent / Ductor bridge] --> APP[应用服务]
    APP --> PROFILE[可选记忆工作流：年度流、人物、分诊]
    APP --> READ[证据与 Context：索引、状态、知识页、复查]
    APP --> MUT[统一提交与索引刷新]
    MUT --> BROKER[冻结计划、权限、CAS、恢复日志]
    BROKER --> VAULT[用户 Markdown]
    READ --> VAULT
```

- **来源**：用户 Markdown 是原始内容；Context 定义、冻结计划、回执与变更日志是外部持久控制记录。
  两者都需要备份；FTS 索引与关系图是可重建投影。
- **检索**：SQLite FTS5、中文二元词、规则别名扩展；每条证据带路径、行号、SHA-256 和过期标识。
  只读来源支持硬链接笔记；写入目标与控制记录继续拒绝硬链接，保护共享 inode。
- **Context**：有用途、范围和生命周期的上下文，支持一个事件关联多处、显式状态、冲突和跟进。
- **知识维护**：版本化知识页、来源依赖、预算读取、主张展开和复查议程。正文由人或 Agent 编写，工具核验依据。
- **六切片工作流**：Focus、Idea、Memo、Todo、Contact、Ownly 目录模板，是可选工作流。
  Ownly 当前通过 Markdown 索引与目录兼容接入；不包含专用财务计算或自动日历同步。

设计与迁移依据：[DESIGN.md](DESIGN.md)、[ADR-001](docs/decisions/001-unified-memory-workflows.zh.md)、
[当前开发计划](docs/development-plan.zh.md)。

## 安装与接入

```bash
pip install -e .
kr --help
# 源码方式也可直接使用，无需安装
python scripts/knowledge_router.py --help

# 接入已有 Vault；默认只读，不改原文
kr attach "/path/to/vault" --name personal
kr search "项目主题" --vault personal --json
kr brief "项目主题" --vault personal --budget-tokens 1500 --json
```

`--budget-tokens` 是明确披露的字符估算，不是真实模型分词器。`brief` 预算包含完整 JSON
（引用、元数据和 Markdown），放不下的来源会省略并计数，无法容纳元数据时明确报错。

## 可选六切片工作流

```bash
# 显式初始化模板；已有文件跳过、链接路径拒绝；默认写入策略为 off
kr scaffold "/path/to/vault" --name personal

# 显式启用追加/创建，再进行记录
kr attach "/path/to/vault" --name personal --write-policy append-create
kr inbox append idea "一个值得保留的想法" --vault personal
kr inbox append memo "接口已确认" --vault personal --idempotency-key meeting-001
kr inbox append todo "讨论模型评估" --vault personal
kr contact append "联系人姓名或别名" "已确认下一次沟通安排" --vault personal
kr contact show "联系人姓名" --vault personal
```

模板目录：`000_Inbox/{FOCUS,idea.YYYY,memo.YYYY,todo.YYYY}.md`、`100_Project/`、
`200_Area/Biography/`、`300_Resources/305_Contact/`、`WYQD/`、`400_Archives/`。
运行时命令要求目标父目录已存在；使用 scaffold 显式初始化。

记录严格保留已有文件的字节前缀、BOM 和换行。若目标月份或 Log 已不是末节，在文件末尾
追加同名章节。只分诊新捕获的待办，不顺带改写历史任务。联系人同名或别名冲突时拒绝写入，
可传入精确的 Vault 相对路径（包括 `.md`）消歧。

`inbox append` 和 `contact append` 是明确的提交操作；增加 `--preview` 可只生成冻结计划。
成功返回时索引已刷新；若内容已写入但索引失败，返回 `applied_pending_index`、plan id 和退出码 2。
重试原计划或同一 `--idempotency-key`，不会重复写入；不同请求不能复用同一键。

## 全文分诊与旧缓冲导入

```bash
# 先预览历史任务的拟议改动
kr triage todo --vault personal --json

# 全文编辑采用独立策略；append-create 不授权这种修改
kr attach "/path/to/vault" --name personal --write-policy reviewed-edit
# 将预览返回的 plan id 代入；提交时重新核对原文
kr capture --plan-id PLAN_ID --commit --vault personal --json

# 显式导入旧 Quick_Capture.md，原缓冲保留；重复执行按持久记录去重
kr inbox drain --vault personal --json
```

全文编辑计划包含完整 before/after，持有排他句柄校验并写入。它不提供跨崩溃的原子可见性：
部分写入会标记 `NEEDS_RECONCILIATION`，保留计划中的原文供核对恢复，拒绝盲目重试。
详见[安全契约](references/safety_contract.md)。
旧 `migrate_daily_logs.py` 仅保留只读分析，自动重写和搬移原始日记的入口已停用。

## Context 与知识页

```bash
kr contexts discover --vault personal --json
kr contexts register --definitions examples/contexts.json --vault personal --json
kr contexts brief CONTEXT_ID --query "当前有哪些证据？" --vault personal --json
kr contexts compile CONTEXT_ID --vault personal --json
kr contexts page publish CONTEXT_ID --content-file draft.md --vault personal
kr contexts get CONTEXT_ID --budget-tokens 1200 --vault personal --json
kr contexts review --vault personal --no-record --json
```

Context 定义和草稿格式分别见 [Context 协议](references/context_protocol.md)与
[知识页协议](references/knowledge_pages.md)。`contexts get` 的预算目前核算主张文本，
并披露省略数；完整输出预算由通用 `brief` 提供。维护策略、调度和远端通知必须显式接入，
命令可用不代表生产流程已启用。

## 外部状态与 Agent 接入

状态默认存于 `~/.knowledge-router/vaults`，可用 `KNOWLEDGE_ROUTER_STATE_ROOT` 覆盖；
主目录未建立且旧 Ductor 注册表存在时兼容 `~/.ductor/vaults`。状态与来源必须位于不同目录。

Agent 按 [SKILL.md](SKILL.md) 调用 CLI。可选 Ductor 桥接位于 `integrations/ductor/knowledge_router.py`；
它只转发明确参数，不证明宿主已经加载检索钩子或启用了调度。

## 从 0.1 迁移

- 无须搬移笔记或重建 Context。旧 schema 2 冻结计划仍可读取、提交与幂等重放。
- Python 最低版本调整为 3.11；scaffold 默认保持 `off`。
- `append-create` 的权限不扩大；历史任务全文修改显式使用 `reviewed-edit`。
- 内部 Python 写入助手迁入 `memory_service`，调用必须提供 `VaultRegistry` 与 `VaultConfig`。
  稳定公开接口为 CLI 和包的 `main` / `__version__`；内部模块不作为独立 Python SDK 发布。
  `triage_engine` 仅承担分析与查询，不再提供未登记 Vault 的直接写入助手。
- 备份需包含 `workflow.*.json`、冻结计划和变更日志；这些不是可丢弃缓存。

## 开发验证

```bash
python -m pip install -e . pytest ruff
python -m ruff check scripts tests integrations
python -m pytest
```

CI 覆盖 Windows Python 3.11 / 3.12 / 3.13。实测结果及适用范围记录在 [EVALUATE.md](EVALUATE.md)。

0.2.1 增加研究库跨进程同步锁、知识页编写依据快照和可校验运行发布。
`contexts page basis` 在写作前冻结来源，publish 的 `--expected-source-snapshot` 校验该依据；
旧调用仍可发布，读取时明确 `basis_unverified`。
`--runtime-info` 查看执行版本指纹；安装入口通过活动快照运行，源码调用保留开发模式。
构建、启用与回退见[本机运行发布](docs/runtime-releases.zh.md)。

评测报告 schema 2 明确区分文档命中率与 `required_paths` 必需证据覆盖；旧 `recall_at_k`
字段作为命中率兼容别名保留。传 `--vault` 的 warm 查询计时包含命中来源哈希复核，
不含 CLI 启动或 Agent 回答；未传时标记为纯索引查询。

[MIT License](LICENSE)

### Personal capture and domain maintenance

`streams append todo|memo|idea|biography|investment TEXT --vault NAME` shares the
frozen broker/index boundary. `streams list` discloses the optional profile's existing
parent directories; `streams check` reports bounded, read-only domain review candidates.
Biography/Investment inputs remain unreviewed; recording never posts a trade or verifies
a credential. See [personal workflow design](docs/personal-contexts-2026-10-25.zh.md).
