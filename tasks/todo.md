# 森林内容容器（200_Area Forest）实施与重构记录

> 设计契约：[`docs/forest-content-container-design.zh.md`](file:///D:/Documents/GitHub/knowledge-router/docs/forest-content-container-design.zh.md)  
> 经验规则：[`tasks/lessons.md`](file:///D:/Documents/GitHub/knowledge-router/tasks/lessons.md)

## 0.5.0 Slide ↔ Leaf 双向同构引擎（2026-12-07：Phase 1–3 原生 PPTX 按页解析 + 媒体抽提 + `assemble --format slides`）

- [x] 0.5-W1-A（原生零依赖 PPTX 引擎）：新建 `scripts/forest_pptx.py` 与 `tests/test_forest_pptx.py`（`zipfile` + `ElementTree` 按展示顺序解析每页 Title/Subtitle/Body/Tables/Speaker Notes/Media/Charts、四类页面角色分诊与续页识别、Zip-bomb/XXE 安全防护、按页抽提媒体至 `_资料/`）
- [x] 0.5-W1-B（PPTX 入林 SOP 与协议层）：新建去私有化 `assets/forest/pptx_intake_sop.md`（成套优先、消化为专栏风天然作 Speaker Notes、视觉重页抽图）；更新 `references/forest_protocol.md` 与 `SKILL.md`
- [x] 0.5-W2（服务、CLI 接线与 0.5.0 升级）：`forest ingest` 原生直连 `forest_pptx`；新增 `kr forest extract-media`；扩展 `kr forest assemble --format slides` 双向出稿蓝图；升级至 `0.5.0` 并补齐 E2E CLI 测试
- [x] 0.5-W3（独立 QA + 全量回归 + 激活 0.5.0 运行版 + 实盘验证）：独立只读 Staff QA 首轮拦下多图累计解压配额与 `_PptxSecurityError` 上抛 2 处安全阻断 → 修复并补 4 项安全/批处理回归测试 → 复审签发 `APPROVED`；全仓回归 **733 passed / 0 failed**；提交 `0.5.0`、构建校验激活运行版并实测 `assemble --format slides`

#### Review（0.5.0 Slide ↔ Leaf 双向同构引擎验收总结 · 2026-12-07）
- **Phase 1–3 全部落地**：新建零依赖原生 PPTX 解析与媒体抽提引擎 [`scripts/forest_pptx.py`](file:///D:/Documents/GitHub/knowledge-router/scripts/forest_pptx.py)（按 `p:sldIdLst` 展示顺序解析每页 Title/Subtitle/Body/Tables/Speaker Notes/Media/Charts，支持 5 类角色分诊与续页检测，内置 Zip-bomb 单项/累计配额与 XXE 防护）、去私有化 [`assets/forest/pptx_intake_sop.md`](file:///D:/Documents/GitHub/knowledge-router/assets/forest/pptx_intake_sop.md)、`kr forest extract-media` 按页抽图去重入 `_资料/` 及 `kr forest assemble --format slides` 双向出稿蓝图。
- **质量与发布**：独立只读 Staff QA 签发 `APPROVED`，`compileall` + `ruff` + 全仓库 `pytest` 零失败，冻结运行版 `0.5.0` 已校验激活并经真实 `zhihaol` 树叶双向出稿实测通过。

---

## 0.4.0 多源收口与分诊层升级（2026-12-05：Phase D — `kr forest scan` + Dropzone SOP + `02_RESEARCH` 首发扫描）

- [x] D-W1-A（扫描分诊引擎）：新建 `scripts/forest_scan.py` 与 `tests/test_forest_scan.py`（纯元数据零下载扫描、四桶分诊、Windows 云占位/符号链接防护、外置 `ledger` 对账与可选 `--hash-local`、同尺寸副本检测、按目录战役汇总）
- [x] D-W1-B（Dropzone SOP 与协议层）：新建 `assets/forest/dropzone_scan_sop.md`（100% 通用去私有化）；更新 `references/forest_protocol.md` 与 `SKILL.md` 将 `kr forest scan` 升为多源前置分诊入口
- [x] D-W2（服务、CLI 接线与 0.4.0 收口）：集成至 `scripts/forest_service.py` 与 `scripts/forest_commands.py`；补齐端到端 CLI 测试；升级版本号至 `0.4.0`
- [x] D-W3（独立 QA + 全量回归 + 冻结运行版激活）：独立只读 QA 审查全量 Diff（首轮拦下 Windows Cloud Files 重解析点与 SOP 状态名 2 项阻断 → 修复并补 7 项回归测试 → 复审签发 `APPROVED`）；全仓回归 **677 passed / 0 failed**；构建/校验/激活 `0.4.0` 冻结运行版（`0.4.0-923081b8fb210579b6c8`）并提交 Git 基线
- [x] D-W4（实盘首扫与蓝图）：使用 `0.4.0` 实测零下载扫描外部研究目录与 Dropzone 收件箱，验证四桶分诊、同尺寸副本识别与多根聚合，产出首批外部资料一屏入林蓝图待用户拍板

#### Review（0.4.0 Phase D 验收总结 · 2026-12-05）
- **新增能力**：落地 `kr forest scan`（[`scripts/forest_scan.py`](file:///D:/Documents/GitHub/knowledge-router/scripts/forest_scan.py)、`scripts/forest_service.py`、`scripts/forest_commands.py`）与去私有化 [`assets/forest/dropzone_scan_sop.md`](file:///D:/Documents/GitHub/knowledge-router/assets/forest/dropzone_scan_sop.md)，实现零下载元数据四桶分诊（`forest_ready` / `research_candidate` / `needs_export` / `skip_non_knowledge`）、Windows Cloud Files (`IO_REPARSE_TAG_CLOUD*`) 与占位文件安全防护、只读 SQLite `ledger` 对账与可选 `--hash-local`、同尺寸副本提示及按目录战役聚合。
- **质量与发布**：新增 52 项引擎与 E2E CLI 测试（全仓 **677 passed**，较 0.3.1 净增 52 项，`ruff` + `compileall` 零问题）；独立 Staff QA 复审签发 `APPROVED`；冻结运行版 `0.4.0-923081b8fb210579b6c8` 已校验激活并经真实多源云盘 + Dropzone 实测通过。

---

## 2026-12-05 Forest 收口战役（Phase A–C：基线收口 + `210_Academic` 迁入 + 4 根 D/C 枝干翻新）

> 范围边界：严格排除工作与项目目录（`230_Market`、`232_new_business`、`234_Qatar`）及健康/游记运营区（`221_Sound_Body`），均原位不动。

- [x] Phase A-1：验证 0.3.1 全量 `ruff` + `pytest`（625 passed）并提交干净 Git 基线（`d358404`）
- [x] Phase A-2：归位误放日志 `20261203_D盘清理与归档记录.md` 至 `200_Area/独立创造与个人系统/_资料/`，全林 5 树恢复 `0 unmigrated`
- [x] Phase B-1：`210_Academic`（12 篇）只读测绘、全库入链排查与入林蓝图审核
- [x] Phase B-2：按蓝图将 `210_Academic` 知识精炼落林、Vault 外 SHA-256 冷备、独立只读无损 Diff 审查与退役收口
- [x] Phase C-1：并行翻新 4 根 D/C 级历史枝干（`Lifebook` 2 根 15 叶 + `能源转型与地球物理` 2 根 9 叶）至全 A 级
- [x] Phase C-2：独立只读 QA Subagent 对 Phase B 与 Phase C 全部改动执行无损 Diff 与声线验收（3 组独立 QA 全部签发 `APPROVED`）
- [x] Phase C-3：同步 6 份 `_MOC.md`、更新 `_迁移验收/` 记录、执行 `kr sync --full`（2,075 篇）并复跑 `kr forest check` & `kr forest audit`

#### Review（收口战役验收总结 · 2026-12-05）
- **基线与健康度跃升**：0.3.1 代码以干净基线 `d358404` 提交（625 passed）；全林从 `5 树 / 40 枝 / 250 叶 / 均分 91.7（A=33, B=3, C=3, D=1）` 提升至 **`5 树 / 41 枝 / 261 叶 / 均分 96.8（A=38, B=3, C=0, D=0）`**，`warnings = 0`、`unmigrated = 0`、`redundancy_pairs = 0`，全部 6 份 `_MOC.md` 均为 `[up_to_date]`。
- **`210_Academic` 无损退役**：12 篇旧稿全部在 Vault 外完成 SHA-256 核验冷备（`C:/Users/ZOZN109/.codex/backups/forest-retire-210-20261205/manifest_sha256.json`）并经独立五维无损 QA 签发 `APPROVED` 后移入回收站；11 篇吸收记录已写入 `kr forest ledger`；受保护资历层 `Biography/` 与工作/项目目录（`230_Market`、`232_new_business`、`234_Qatar`）、健康游记区（`221_Sound_Body`）零触碰。
- **4 根历史低分枝干全满分翻新**：`把自己当作方法`（12→100）、`《小王子》寓言`（68→100）、`CCS 地下监测`（60→100）、`海洋混叠采集`（60→100）均通过前后快照逐段字节级 + 资产/公式/URL/原句 100% 保真 QA 审查。

---

## 0.3.1 Forest 收录 / 整理 / 内化引擎升级（2026-12-03：PM 主导，Subagent 并行落地）

### Wave 1：并行构建（零文件重叠）
- [x] W1-A（资产与协议层）：新建 `assets/forest/{voice_calibration,intake_blueprint_template,style_qa_checklist}.md`；重构 `SKILL.md` 将 Forest 收录升为一级主入口；去私有化并统一 `references/forest_protocol.md` 口径；更新 `references/routing_protocol.md`（Forest 优先）与 `references/safety_contract.md`（`_MOC.md` 同步白名单）
- [x] W1-B（内核与安全写层）：升级 `scripts/forest_parser.py`（`orphaned_parent_prose` / `skipped_heading_level` / `wall_of_text` / `bullet_dump` 校验 + `build_insert_leaf` + `build_batch_append_leaves`）；修复 `scripts/capture_broker.py`（`_MOC.md` 受控替换白名单 + 瞬时开文件失败不锁死 `idempotency_key`）；增强 `scripts/secure_io.py` 新建文件重试；让 `scripts/route_engine.py` 感知 Forest 并避免写裸笔记；补齐单元测试（86 passed）
- [x] W1-C（收录引擎新模块）：新建 `scripts/forest_intake.py` 与 `tests/test_forest_intake.py`（多格式抽提与 GB18030/PDF/Office/HTML 兼容、长文档自动切块、复杂 PDF 的 MinerU 交接提示、路由与重叠推荐 `suggest`、外置 SQLite 溯源去重台账 `ingest_ledger`、`<Tree>/_资料/` 安全附件归档 `attach`；12 passed, ruff clean）

### Wave 2：服务与 CLI 集成（Phase 2）
- [x] W2-D（服务与 CLI 接线）：集成至 `scripts/forest_service.py` 与 `scripts/forest_commands.py`（新增 `kr forest ingest / suggest / attach / ledger / moc sync / add-leaves`、`add-leaf --under/--after`、升级 `forest check`）；编写端到端 CLI 测试 `tests/test_forest_cli_upgrade.py`（44 passed, ruff clean）

### Wave 3：复利闭环升级（Phase 3）
- [x] W3-A（多源综合与保真验收资产）：新建 `assets/forest/multi_source_synthesis_sop.md`（多材料聚类与冲突表达规范）与 `assets/forest/lossless_audit_rubric.md`（独立只读事实保真 Diff 验收标尺）（零泄漏、16 条链接全部有效）
- [x] W3-B（多源入林与全库翻新体检引擎）：扩展 `kr forest ingest` 支持多文件/目录输入及跨源聚类预处理；新增 `kr forest audit [--tree] [--json]`（跨枝近似重复叶子检测、单枝可读性/结构/薄枝评分、优先翻新队列）；更新协议与 CLI 测试（51 passed, ruff clean）

### Wave 4：PM 全面验收、效果检查与发布
- [x] W4-1：独立 QA Subagent 审查全量 Diff（首轮精准发现 4 个 Blocker + 6 个加固项 → W4-Fix 一次性修复并补齐防回归单测 → 复核签发最终 `APPROVED`，5 项门禁全过）
- [x] W4-2：运行 `compileall` + `ruff` + 全仓库 `pytest` 全量回归（**625 passed / 0 failed**，较 0.3.0 基线净增 43 项用例，零回归）
- [x] W4-3：对真实库 `zhihaol` 执行纯只读效果验收（`forest check` / `forest audit` / `forest ingest` / `forest suggest` / `forest moc sync --preview` / `forest assemble`），新校验成功检出旧版遗漏的 4 处 `orphaned_parent_prose` 与 41 处 `wall_of_text`/`bullet_dump`
- [x] W4-4：端到端沙盒演练（隔离 `tmp_path` 跑通 UTF-8 MD + GB18030 TXT + HTML 多源入林→`_资料/`归档与去重→建枝/定向插叶/批量落叶→`check`→`moc sync` 幂等→`ledger` 去重识别→`audit` 满分 A→`assemble` 拼装闭环，100% 通过）
- [x] W4-5：构建、校验并激活新本地冻结运行版（`0.3.0-4f6dcc48b3bbebbbaecb`，指纹 `4f6dcc48b3bbebbbaecbeaa6d1c8b057c9ead10665a077de1928e772cac8ee4b`），并通过全局 `kr --runtime-info` 与 `kr forest audit` 实测验证

#### Review（PM 验收总结 · 2026-12-04）
- **核心改进达成**：`knowledge-router` 完成了从“读端取证工具”到“任意资料 → 结构化 Forest 收录/整理/内化闭环引擎”的升级（Phase 1 + 2 + 3 全部落地），在保持零第三方强依赖与 fail-closed 安全契约的前提下，补齐了多格式/长文档/多源批量抽提（`ingest`）、路由与重叠推荐（`suggest`）、外置无侵入溯源去重台账（`ledger`）、`_资料/` 安全归档（`attach`）、中段插叶与单次事务批量落叶（`add-leaf --under/--after`、`add-leaves`）、非破坏性目录同步（`moc sync`）、可读性与结构防线（`check`）以及全库评分与翻新队列（`audit`）。
- **真实库效果对比**：此前旧版 `kr forest check` 在 `zhihaol`（5 树 / 40 枝 / 247 叶）上报告 `0 warning / 0 info`；升级后首次实测即精准识别出 **4 处父标题正文静默丢失风险**（`AI与组织变革` 3 处、`AI产业权力与技术治理` 1 处 190 字正文）及 **41 处早期迁移枝干的文字墙/清单体堆砌**，全库均分 `89.7`（`A=31, B=4, C=3, D=2`）；而按新专栏风写作的 `LLM Agent` 枝干获得满分 A，且 `forest suggest --file` 将原稿精准命中第一大树、第一枝干及全部 5 片重叠树叶。
- **独立 QA 价值**：独立 Staff QA 审查拦截了 2 处 Windows NTFS 特有安全边界隐患（`EXCLUDED_TREE_DIRS` 大小写绕过、`validate_relative_path` 反斜杠绕过）、CLI 参数/提示词不一致与批量落叶父正文保护漏洞，均已彻底闭环并写入回归测试。

---

## 0.3.0 工程收口（2026-11-29：批量迁移提速 + 路线图收敛 + 基线提交）
- [x] C.1 `kr forest add-branch --body <text|@file|->` 支持单事务整章创建（含前导 YAML 防护、解析与时长体检汇总元数据及单元测试）
- [x] C.2 收敛权威文档：更新 [`docs/development-plan.zh.md`](file:///D:/Documents/GitHub/knowledge-router/docs/development-plan.zh.md)（确立 Forest 为 P0 主线、合流 Batch C、冻结 `KR-N4`/`KR-N5`）、[`references/safety_contract.md`](file:///D:/Documents/GitHub/knowledge-router/references/safety_contract.md)（追认 `type: branch` 作用域契约）、[`TASKS.md`](file:///D:/Documents/GitHub/knowledge-router/TASKS.md)、[`README.md`](file:///D:/Documents/GitHub/knowledge-router/README.md)
- [x] C.3 升级版本号至 `0.3.0`（`pyproject.toml`、`scripts/__init__.py`、`scripts/knowledge_router.py`、`tests/test_packaging.py`）
- [x] C.4 运行全量回归（`ruff` + `compileall` + `pytest`：**582 passed**），清理提交本地 `0.3.0` Git 基线并激活 `0.3.0` 冻结运行版

## 规则简化重构（2026-11-28：去掉 `_tree.md`，改用 `type: branch` + 书/Wiki 视角 + 枝干层次化）
- [x] R.7 支持枝干内部多级标题层次（`##`–`######`）：更新 `forest_parser.py` / `forest_service.py` / `forest_commands.py`（增加 `--level`），父级标题作为 `section_path` 章节骨架，仅末端标题小节计为树叶，移除 `nested_heading` 告警并兼容扁平 `##` 枝干
- [x] R.1 简化 `scripts/forest_parser.py` / `scripts/forest_service.py` / `scripts/forest_commands.py`：移除 `_tree.md` 依赖，以单篇笔记 Frontmatter `type: branch` 自动识别森林枝干与所在课题树，并统计同目录下 `unmigrated_note_count` 支持逐篇渐进迁移
- [x] R.2 更新 `scripts/capture_broker.py`：持 `FileLock` 实时双验目标文件及替换载荷均为 `200_Area/<Tree>/<Branch>.md` 且声明 `type: branch`（严格排除 `Biography`/`Investment`/未迁移旧笔记/`_` 前缀文件）
- [x] R.3 重写并完善 `tests/test_forest_read.py`、`tests/test_forest_mutations.py`、`tests/test_forest_query.py`（覆盖混合目录渐进迁移、未迁移旧笔记隔离、`type: branch` 剥离拦截）
- [x] R.4 记录 [`tasks/lessons.md`](file:///D:/Documents/GitHub/knowledge-router/tasks/lessons.md)，同步更新 `docs/forest-content-container-design.zh.md`、`references/forest_protocol.md`、`SKILL.md`、`DESIGN.md`、`docs/README.md`
- [x] R.5 运行 `ruff` + `compileall` + 全量 `pytest`（**580 passed**），并重新构建/激活本地冻结运行版（`0.2.2-7c742bee9302631c058e`，指纹 `7c742bee9302631c058ec209a82078670c6a89f78f58acc255d2c4d42504b26e`）
- [x] R.6 在不改动 `200_Area` 任何文件的前提下，只读将 `224_Lifebook/约会与不确定性减少理论（Uncertainty Reduction Theory, URT）.md` 提炼为一份“书/Wiki 章节 + ≤30s 知识点”示范稿并经 `forest_parser` 实测全部 7 片均为 `optimal`（`18.0s–20.3s`，总计 `133.1s`）

## Phase 0–3（初版实现归档）
- [x] Phase 0–3.3：完成初版森林解析、检索、SRP 时长体检、即时拼装、受控读写、Broker 作用域校验、共享查询集成与 580 项全量回归
- [x] 3.4（历史试点）：曾以初版 `_tree.md` 规则在 `200_Area/Communication_Lab` 执行首次试点，待用户按新规则自行决定保留或清理

---

## 历史已完成计划归档（Research Registry）
- 已完成 `kr research attach|list` 与免 `--mirror-dir` 持久化配置（524 passed）。
