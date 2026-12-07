# Forest Content Container Protocol (`200_Area` 知识森林消化、扩展与转化规范)

> 核心张力：**研究做长，表达做短；内部做体系，外部做原子；创作做实验，思想做积累。**  
> 本协议为 `knowledge-router` 唯一权威的“任意资料入林 → 结构扩展 → 传统笔记转化”操作宪章。写前校准、多源综合与质检配套资产见：
> - 声线标尺：[assets/forest/voice_calibration.md](../assets/forest/voice_calibration.md)
> - 一屏入林蓝图：[assets/forest/intake_blueprint_template.md](../assets/forest/intake_blueprint_template.md)
> - 六项质检清单：[assets/forest/style_qa_checklist.md](../assets/forest/style_qa_checklist.md)
> - 多源综合与主题聚类 SOP：[assets/forest/multi_source_synthesis_sop.md](../assets/forest/multi_source_synthesis_sop.md)
> - 多源测绘与投递口 SOP：[assets/forest/dropzone_scan_sop.md](../assets/forest/dropzone_scan_sop.md)
> - PPT 按页入林与双向出稿 SOP：[assets/forest/pptx_intake_sop.md](../assets/forest/pptx_intake_sop.md)
> - 无损审查与翻新评分细则：[assets/forest/lossless_audit_rubric.md](../assets/forest/lossless_audit_rubric.md)

---

## 1. 收敛契约：“2 容器 · 3 粒度 · 1 目录”（纯主题大树模式）

1. **只保留 2 类内容容器**
   - **书架层（`200_Area/<Tree>/` 纯主题大树，`type: branch`）**：代表长期领域书或个人 Wiki（如 `200_Area/<领域树>/`，例：`领域A`、`工程方法`、`个人系统`）。**树 = 书，枝（`type: branch`）= 章，末端 `##`–`######` 小节 = 树叶（Leaf）**；大树目录内保持 `unmigrated_note_count = 0`。
   - **随书资料层（`200_Area/<Tree>/_资料/` 与树内 `_` 前缀辅助页）**：承接被章节引用的原图、重型数据表、完整命令/脚本、原始附件、外发草稿、研究锚点及 `_选题池.md`。`_` 前缀天然被 `kr forest` 枝干扫描忽略，**资料随书同行，绝不污染书架正文**。
   - **运营数据层隔离（非森林层）**：`Biography/`、`Investment/`、`000_Inbox/` 与高频时序台账（日常台账、周月报、项目追踪、联系人清单）保持原位维护，严禁硬拆进主题大树（最多抽 1–2 条跨周期通用原则入林）。
2. **只按 3 档自然粒度切叶（无正文语法污染，默认语速 `300 中文字/分`、`150 英文词/分`，含标题）**
   - `short`（`<= 60s`，上限 `<= 300 字`，建议 **120–280 字**）：日常主干——单一锋利观点、机理或对照点；纯短段成文，不机械凑字。
   - `medium`（`60–120s`，`300–600 字`，建议 **300–550 字**）：微模块——问题 → 机制 → 权衡/解法或完整案例。
   - `deep`（`120–300s`，`600–1500 字`，建议 **600–1300 字**）：深度推演——数学推导、长架构拆解、多步工程流程；单枝干内 `deep` 占比保持 `<= 50%`（否则报 `deep_heavy_branch` info）。
   - **唯一硬红线**：不写空小节（`empty`），不写 `> 300s`（`> 1500 字`）的巨型树叶（`oversized_leaf` warning）；树叶内部遵循**单一职责原则（SRP）**，顺着读像一章书，单拆也能独立听懂。
3. **表达风格标尺（自然流畅的网络专栏风）**
   - 严格以 [assets/forest/voice_calibration.md](../assets/forest/voice_calibration.md) 为准：短句短段配单句停顿、事实场景开篇、单线递进零重复、每段 1–2 个高杠杆数字点睛、重表外置 `_资料/`；既禁抽象官话/论文摘要腔，也禁自媒体煽情与密集加粗要点堆砌。
4. **只维护 1 套两级目录**
   - 每棵树顶置 `200_Area/<Tree>/_MOC.md`（分卷导读与 `_资料/` 入口），森林顶层顶置 `200_Area/_Forest_MOC.md`（跨树知识主线）。写盘后通过 `kr forest moc sync` 保持同步，不造冗余中间层级。

---

## 2. 任意资料入林流水线（扫 → 收 → 判 → 蓝图确认 → 拆炼写 → 验与闭环）

当用户丢入外部 PDF、TXT、Markdown、Office 文档、网页文章、长对话，或面对多目录/网盘/零散 PC 资料库要求“吸收/内化进知识库”时，按以下流水线执行：

0. **零、扫（Pre-Intake Scan & Triage，面对多目录/网盘/零散 PC 资料时先执行）**
   - 运行 `kr forest scan <path...> --vault <name>` 做**只读元数据测绘**（只读目录项、`stat` 与扩展名，**绝不触发云盘占位文件下载**），将全部候选文件自动归入四桶（`forest_ready` / `research_candidate` / `needs_export` / `skip_non_knowledge`），叠加外部 `ledger` 去重状态并生成按子目录汇总的战役清单（含 `new_actionable_count`）。
   - 严禁把整个网盘或混杂目录直接灌进 Forest：重型 PDF 与大部头报告优先 `kr research attach` 原位建索引，仅挑出主题集中的 `forest_ready` 子目录或 Dropzone 批次进入下一步 `ingest`（完整战役制与投递口飞轮见 [assets/forest/dropzone_scan_sop.md](../assets/forest/dropzone_scan_sop.md)）。
1. **一、收（Ingest & Dedup）**
   - 运行 `kr forest ingest <path>` 解析单份外部资料，或直接传入多个文件/目录 `kr forest ingest <path1> <path2|dir>` 进行批量预处理与主题聚类：自动处理 UTF-8/GB18030 `.md/.txt`、`.pdf`、Office、HTML 及长文档分块，并输出跨文件共享词与主题簇；对 `.pptx` 提供**原生按页解析**（输出 `slides[]` 角色分诊、表格、已有 `Speaker Notes` 与媒体计数，操作规范见 [assets/forest/pptx_intake_sop.md](../assets/forest/pptx_intake_sop.md)）；若检测到扫描版、复杂双栏或公式密集 PDF，会显式给出 **`MinerU` 转交提示**（建议先转高质量 Markdown 再入林，不硬吃乱码）。
   - 核对外部 `kr forest ledger` 去重状态（`New` / `Duplicate` / `v2 Update`），避免重复吸收同一份文档。
2. **二、判（Suggest & Route）**
   - 运行 `kr forest suggest` 检索现有大树、枝干与相关树叶，执行**三步路由**（见第 3 节）并识别与既有叶子的重叠或冲突。
   - **多资料综合与冲突规则**（详见 [assets/forest/multi_source_synthesis_sop.md](../assets/forest/multi_source_synthesis_sop.md)）：一次吸收多份资料时，**先按主题聚类再落位**（严禁 1 个原始文件硬开 1 根枝干）；不同资料中的重叠论点必须合并进同一片规范树叶（优先修订/补充既有叶，不造重复叶）；遇到观点冲突或数据分歧，在自然行文中写清各自适用边界与出处，不贴生硬的 `[conflict]` 标签。
3. **三、蓝图确认（Mandatory 1-Screen Blueprint）**
   - **写入或修改任何 Forest 枝干前**，必须按 [assets/forest/intake_blueprint_template.md](../assets/forest/intake_blueprint_template.md) 输出一屏蓝图（资料清单与去重状态、目标 Tree/Branch/Action、拟写树叶大纲表、`_资料/` 外置与非森林分流、最多 1–3 个待拍板问题），经用户确认后再执行写盘。
4. **四、拆炼写（Offload, Distill & Commit）**
   - 原始大表、原图、完整脚本或 PDF 附件通过 `kr forest attach` 只读复制到 `200_Area/<Tree>/_资料/`（PPT 高价值原图/架构图可用 `kr forest extract-media <deck.pptx> --tree <Tree> --slide N` 按页提取入 `_资料/`，绝不修改或删除外部原文件），正文用 `[[_资料/...]]` 或 `![[_资料/...]]` 引用。
   - 行动待办分流到 `kr streams append todo`，高频流水留在运营区。
   - 按 [assets/forest/voice_calibration.md](../assets/forest/voice_calibration.md) 提炼正文，使用 `kr forest add-branch --body`（整章新建）、`kr forest add-leaf --under "<Section Heading>"`（定向挂载到指定父标题下）或 `kr forest add-leaves`（单次事务批量落叶）写入。
5. **五、验与闭环（QA & Closure）**
   - 逐项核对 [assets/forest/style_qa_checklist.md](../assets/forest/style_qa_checklist.md)，运行 `kr forest check --vault <name> --json` 确认零 `oversized` / 零 `empty`、无父标题下孤立正文。
   - 运行 `kr forest moc sync --vault <name>` 刷新两级目录，并用 `kr forest ledger` 在 Vault 外记录来源哈希与落位映射（无侵入溯源，不污染书架正文）。

---

## 3. 新知识落位：三步路由与扩张门槛（寻树 → 寻枝 → 落叶）

任何新知识进入（阅读摘录、外部资料、对话洞察、`000_Inbox` 沉淀），按三步定坐标：

1. **Step 1 · 寻树（找问题书）**
   - 用 `kr forest trees` 查看现存纯主题大树，按“它回答哪类长期问题”落位。
   - **开新树门槛**：仅当某个全新长期领域已攒够 **≥ 3 根独立枝干**、且放入现有大树明显违和时，才 `kr forest init-tree` 建新树；不足 3 根时先暂挂最相近大树或留在 `000_Inbox` 酝酿。
2. **Step 2 · 寻枝（先追加、慎新开）**
   - 先查 `<Tree>/_MOC.md` 或运行 `kr forest suggest` / `kr forest search "<query>" --vault <name>`。
   - **80–90% 场景优先追加旧枝**：能并入既有章节的新观点/新证据，用 `kr forest add-leaf --under` 或 `kr forest add-leaves` 长成新叶，让书越长越厚而非满地薄文件。
   - **开新枝门槛**：仅当属于独立子题且至少能撑起 **≥ 3 片实质树叶（约 ≥ 500 字）** 时，才用 `kr forest add-branch` 新开章节；若仅 1–2 句灵感或空选题，记入 `000_Inbox` 或 `<Tree>/_选题池.md`，**严禁为空想法开薄枝干**。
3. **Step 3 · 落叶（正文 vs 随书资料）**
   - 洞察、机理、框架、边界条件、可复述案例 → 写入 Branch 末端小节（叶子）。
   - 原始大表、完整代码/配置、截图原件、原 PDF、外发草稿 → 经 `kr forest attach` 存入 `200_Area/<Tree>/_资料/`，正文以 `[[_资料/...]]` 引用。

---

## 4. 传统笔记转化：四步标准动作 SOP（判 → 拆 → 炼 → 验）

将 Vault 内既有传统 Markdown 笔记（长文剪藏、读书笔记、专题汇报、历史杂记）迁入森林体系时，执行四步：

1. **一、判（分流筛选，禁止无脑全转）**
   - **复利知识** → 走入林蓝图并转化；
   - **运营台账**（日常台账、项目跟踪器、联系人表）→ 保留原位作运营数据层，仅抽取通用规律入林；
   - **重复/空壳/历史截断残片** → 有价值的空白选题并入 `_选题池.md`，其余冷备封存或清理。
2. **二、拆（重型资产剥离 + 无损清单锁定）**
   - 将超长表格、完整配置文件、本地白板/截图移入 `<Tree>/_资料/`，保持与章节正文链接。
   - 列出原稿必须 **100% 保留的资产清单**：关键数值、公式、人名/学者、外部 URL、配图链接（`strip_markdown_for_speech` 自动跳过图片与 URL，保留原图原链**零时长代价**）。
3. **三、炼（自然切叶与写盘）**
   - 去掉重复 `H1` 与杂乱旧标签，按“一个小节讲透一件事”重构 `##`–`######` 目录骨架，依据自然厚度落入 `short / medium / deep`（单叶超 1300 字按逻辑转折自然拆两叶）。
   - 使用 `kr forest add-branch --body @draft.md --preview` 或 `kr forest add-leaves` 原子落盘，保持短文件名稳定以防 Vault 内外入链断裂。
4. **四、验（双校验与退役闭环）**
   - **结构体检**：运行 `kr forest check --vault <name> --json`，确认 `oversized = 0 / empty = 0 / unmigrated_note_count = 0`。
   - **无损审查**：按 [assets/forest/lossless_audit_rubric.md](../assets/forest/lossless_audit_rubric.md) 逐项对照锁定清单核验图、链、数与核心论点；批量目录级迁移须派出未参与起草的独立只读 Subagent 做 **Lossless Diff Audit**，在 `_archived/_review.md` 明示每篇评级与残留资产，经 Vault 外 SHA-256 冷备及用户审阅后再清退旧稿。
   - **防回流收口**：运行 `kr forest moc sync`；若清零退役某个历史目录，须同步运行 `kr contexts register` 从已注册维护 Context 中移除旧目录路径并执行 `kr sync --full`。

---

## 4.5 全林质检与翻新闭环（`kr forest audit` Refurbishment Loop）

定期或大规模入林/迁移后，执行只读体检与按优先级翻新（评分与无损标准详见 [assets/forest/lossless_audit_rubric.md](../assets/forest/lossless_audit_rubric.md)）：

1. **只读评分与冗余扫描**：运行 `kr forest audit --vault <name> [--tree <Tree>] [--min-similarity 0.38] [--top 15] --json`。
   - 对每根 `type: branch` 枝干做透明扣分评级（`A: 90–100`、`B: 75–89`、`C: 60–74`、`D: <60`），综合检查结构告警（超长叶、空叶、父标题孤立正文、跳级标题、重复标题）、可读性与声线提示（`wall_of_text`、`bullet_dump`、`reportese_hint`）、薄枝干（`< 3` 叶）及 `_MOC.md` 漂移。
   - 跨叶（同枝、跨枝、跨树）扫描高相似近重复树叶，输出按分数升序排列的 `refurbishment_queue` 及建议动作（`split_or_fix_structure` / `rewrite_voice` / `merge_redundant_leaves` / `sync_moc`）。
2. **分批翻新写盘**：从 `D/C` 级枝干与高相似度冗余对入手，用 `kr forest split-leaf` / `replace-leaf` / `add-leaf --under` / `moc sync` 逐项修复（每次大改前先确认蓝图与无损清单）。
3. **复检收口**：再次运行 `kr forest audit --vault <name>` 与 `kr forest check --vault <name>`，确认平均分上升、关键冗余清零且 `_MOC.md` 同步完成。

---

## 5. 五条高频工作流速查

- **流 A（外部任意资料 / 多文件目录 → 树叶）**：（面对大型/混杂外部目录或 Dropzone 清理时，先 `kr forest scan <dir> --vault <name>` 只读分诊选战役）→ `kr forest ingest <path1> [path2|dir]` → `kr forest suggest` → 一屏蓝图确认 → `kr forest attach`（如有重附件）→ `kr forest add-branch` / `add-leaf --under` / `add-leaves` → `kr forest check` → `kr forest moc sync` → `kr forest ledger`。
- **流 B（外部研究库 / 对话 / Inbox → 树叶）**：`kr research search/extract/synthesize` 或对话洞察按“寻树 → 寻枝 → 落叶”追加进成熟枝干；`000_Inbox/{idea,memo}` 与外部研究镜像保持只读原样。
- **流 C（传统笔记 / 历史目录 → 森林）**：按“判 → 拆 → 炼 → 验”四步 SOP 转化，独立 Diff 审查与冷备完成后清退旧稿、同步 `_MOC.md` 并更新 Context scope。
- **流 D（检索 → 临时拼装表达 / Slide Deck 蓝图）**：`kr forest search` / `kr query --forest` / `--band short|medium|deep` 跨章选叶 → `kr forest assemble --vault <name> --leaf ... [--format markdown|slides|json]` 输出有序骨架与总时长，附加 `--format slides` 时 1:1 投影为含 Action Title、要点、配图槽位与逐字 Speaker Notes 的幻灯片蓝图（**仅输出至 stdout，绝不落盘**）。
- **流 E（存量体检 → 翻新闭环）**：`kr forest audit` 查看评级分布、近重复树叶与 `refurbishment_queue` → 定向 `split-leaf` / `replace-leaf` / 合并去重 / `moc sync` → 复跑 `kr forest audit` 验收。

---

## 6. 安全边界（`capture_broker` 唯一写入口）

- 全部 Forest 写操作均经 `capture_broker` 校验并支持 `--preview` 与 `--idempotency-key`；外部原始资料文件永不被修改或删除。
- `append-create` 策略下仅开放三类严格受限的 Forest 写权限（详见 [references/safety_contract.md](safety_contract.md)）：
  1. `type: branch` 枝干的创建、追加与原地替换（`replace-leaf` / `split-leaf` / `add-leaf --under` / `add-leaves`），双验磁盘与负载均声明 `type: branch`；
  2. `kr forest moc sync` 仅作用于 `200_Area/_Forest_MOC.md` 与 `200_Area/<Tree>/_MOC.md`（排除 `Biography/`、`Investment/`），带原文备份与 CAS；
  3. `kr forest attach` 仅只读复制外部文件至 `200_Area/<Tree>/_资料/`，拒绝路径穿越与排除目录。
- 未迁移旧笔记、非 `_MOC.md` 的 `_` 前缀文件、`Biography/`、`Investment/` 始终禁止原地覆盖。
