# Forest Dropzone & Multi-Directory Scan SOP（多源测绘与投递口操作规范）

> 核心原则：**零下载先分诊，分层不混堆。**  
> 面对存量网盘、零散本地文档目录或日常收件箱时，永远先用 `kr forest scan` 做只读元数据测绘，严禁直接把整个网盘或混杂目录无脑灌进 Forest。  
> 本 SOP 衔接 [references/forest_protocol.md](../../references/forest_protocol.md) 第 0 步（扫），配套使用：
> - 多源综合与主题聚类 SOP：[multi_source_synthesis_sop.md](multi_source_synthesis_sop.md)
> - 一屏入林蓝图：[intake_blueprint_template.md](intake_blueprint_template.md)
> - 声线标尺：[voice_calibration.md](voice_calibration.md)
> - 六项质检清单：[style_qa_checklist.md](style_qa_checklist.md)

---

## 1. 三层边界（严禁混堆）

`kr forest scan` 只读目录项、`stat` 元数据与扩展名（绝不读取云盘占位文件内容，绝不触发云端下载），目的是在动手前先把海量外部资料稳妥分流到三层各自归属的位置：

1. **Tier 1 · 知识森林书架层（`200_Area/<Tree>/`）**  
   只承接高复利思想、跨项目机理、决策框架与方法论（`type: branch` 枝干与树叶），以及被章节直接引用的随书底表/原图（`<Tree>/_资料/`）。
2. **Tier 2 · Research 原件证据库（`kr research attach`）**  
   承接 PDF 报告、论文集、行业白皮书与大型 Office 材料：原位建可查证 chunk 索引，按需检索与核验出处，**不把整份原件硬拆进书架**。
3. **Tier 3 · 原位冷存与忽略区**  
   原始数据包、代码仓、图片/音视频素材、未导出的云端快捷方式、缓存与临时锁文件，全部保持原位不动，不进 Forest 也不进 Research。

---

## 2. 四桶分诊动作表（Four-Bucket Triage）

`kr forest scan` 将扫描到的每个文件归入 4 个桶，并叠加外部 `ledger` 去重状态（单条 `ledger_status`：`new` / `digested_path` / `digested_exact_hash` / `changed_since_digest` / `possible_name_match`；汇总 `ledger_counts`：`new` / `digested` / `changed_since_digest` / `possible_name_match`）：

| 分诊桶（Bucket） | 典型文件类型 | 推荐动作 | 禁止事项 |
| --- | --- | --- | --- |
| `forest_ready` | `.md` / `.txt` / `.html` 及小型 Office（`<= 5MB` 的 `.docx/.pptx/.xlsx`） | 按主题子目录走 `kr forest ingest` → `suggest` → 一屏蓝图确认 → 拆炼落林 → `ledger record` | 严禁“一文件一枝干”机械堆砌，严禁跳过一屏蓝图直接落盘 |
| `research_candidate` | `.pdf` 与大型 Office 报告（`> 5MB`） | 优先 `kr research attach <source_dir> --name <lib_name>` 原位建可查证索引；仅当确需提炼跨项目通用机理时，按需走 `kr forest ingest`（扫描版/复杂公式先转 `MinerU`） | 严禁把整库 PDF 批量转成平行读书笔记塞进 `200_Area/` |
| `needs_export` | `.gdoc` / `.gslides` / `.gsheet` 等云端指针文件，及旧版 `.doc` / `.wps` | 跳过自动拉取；仅挑高价值条目由用户手动导出为 `.docx` / `.md` 后再投递 | 严禁强行读取云端指针文件或脚本暴力触发全盘下载 |
| `skip_non_knowledge` | 数据包（`.csv/.parquet/.zip`）、图片、音视频、构建缓存、临时锁文件（`~$*`） | 默认排除、保持原位不动；需抽查核对时附加 `--include-skipped` | 严禁硬吞二进制/数据包污染索引与上下文窗口 |

> **去重与哈希提示**：云盘按需同步目录默认不计算文件内容哈希（仅做路径/元数据比对，避免触发下载）；纯本地目录可显式附加 `--hash-local` 计算本地文件 SHA-256，与 `ingest_ledger` 做精确去重。

---

## 3. 两条标准工作流

### 流 1 · 存量目录战役制（Campaign Sweep）

适用于多年积累的存量云盘、归档盘或本地多主题资料库：**化整为零，每次只打一场聚焦战役**。

1. **全景只读测绘**：对顶层目录运行 `kr forest scan "<source_dir>" --vault <vault_name>`，用 `--exclude-dir` 排除代码库、原始数据集、媒体包等噪音目录。
2. **按目录分诊表选定单场战役**：查看输出中的目录级汇总，优先挑选 **`new_actionable_count` 高且主题高度集中** 的 1 个子目录作为本轮目标（绝不同时混扫 5–10 个无关专题）。
3. **按桶分流执行**：
   - 若该子目录以重型 PDF / 研报为主 → 先 `kr research attach` 原位纳管，再视需要挑 1–3 份核心报告提炼通用机理；
   - 若该子目录以 `forest_ready` 文档为主 → 移交 [multi_source_synthesis_sop.md](multi_source_synthesis_sop.md) 做批量 `ingest`、主题聚类与一屏蓝图确认。
4. **跨会话去重与断点续推**：本场战役落林后立即 `kr forest ledger record` 登记来源哈希；下次再扫同一存量目录时，已吸收文件自动记账跳过，持续推进不返工。

### 流 2 · 增量投递口飞轮（Dropzone Flywheel）

适用于日常持续收集的新文章、下载报告、会议纪要与导出稿：**收口集中、周期消化、定期清箱**。

1. **固定 1–2 个物理收件箱**：例如云盘固定收件目录 `<dropzone_dir>` 与 Vault 内 `000_Inbox/`；日常零散资料统一投入，不再到处散放。
2. **定期只读扫描**：每周或积攒 5–15 份资料时执行 `kr forest scan "<dropzone_dir>" --vault <vault_name>`（纯本地目录可加 `--hash-local`）。
3. **聚类与一屏蓝图确认**：将本批 `new` 状态的 `forest_ready` 条目送入 `kr forest ingest` + `kr forest suggest`，按 [intake_blueprint_template.md](intake_blueprint_template.md) 输出合并蓝图，等用户拍板后写盘。
4. **三路分流并归档清箱**：
   - 长期复利认知 → 落入 `200_Area/<Tree>/` 并执行 `kr forest check` → `moc sync` → `ledger record`；
   - 大部头报告/PDF → 归入对应 `research` 库目录或按需外置 `<Tree>/_资料/`；
   - 已吸收原件 → 由用户确认后移入外部归档目录完成清箱（`kr` 始终只读外部目录，绝不自动移动或删除原文件）。

---

## 4. 常用命令速查（CLI Quick Reference）

> 以下 `kr` 等价于 `python scripts/knowledge_router.py`。

```bash
# 基础只读测绘（零下载、四桶分诊 + ledger 状态 + 目录级战役汇总）
kr forest scan "<source_dir>" --vault <vault_name>

# 排除代码仓、数据集与归档包（可重复传参）
kr forest scan "<source_dir>" --vault <vault_name> --exclude-dir .git --exclude-dir datasets --exclude-dir raw_media

# 限制扫描目录深度，先俯瞰顶层专题分布
kr forest scan "<source_dir>" --vault <vault_name> --max-depth 2

# 扫描多个投递口，并对纯本地目录开启 SHA-256 精确去重
kr forest scan "<dropzone_dir>" "<local_notes_dir>" --vault <vault_name> --hash-local

# 抽查被默认排除的非知识类文件（如排查误判扩展名）
kr forest scan "<dropzone_dir>" --vault <vault_name> --include-skipped

# 输出结构化 JSON 供脚本或 Agent 编排下一步战役
kr forest scan "<source_dir>" --vault <vault_name> --json
```
