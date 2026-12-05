# Forest Multi-Source Synthesis SOP（多源资料综合入林标准作业程序）

> 当一次同时吸收多份资料（例如 3 份 PDF 研报 + 2 篇零散笔记 + 1 段长对话）时，核心铁律只有一条：**按主题聚类合并，严禁“一篇 PDF 一根枝”。**
> 本 SOP 衔接 [references/forest_protocol.md](../../references/forest_protocol.md) 的五步流水线，配套使用：
> - 声线标尺：[voice_calibration.md](voice_calibration.md)
> - 一屏入林蓝图：[intake_blueprint_template.md](intake_blueprint_template.md)
> - 六项质检清单：[style_qa_checklist.md](style_qa_checklist.md)
> - 独立无损审查标尺：[lossless_audit_rubric.md](lossless_audit_rubric.md)

---

## Step 1：批量预检（Batch Pre-Flight）

先对整批资料做一次**只读预处理**，再决定聚类与落位，绝不边读第一份文件边落盘。

1. **统一提取资料清单**
   - 运行 `kr forest ingest <path1> <path2> ... --vault <name> --json` 或 `kr forest ingest <dir> --vault <name> --json`（所有外部原件始终保持只读，不移动、不改写）。
   - 为每份输入汇总统一清单字段：来源标识（`S1 / S2 / ...`）、文件名与类型/编码、切分 chunk 数、`source_sha256`、`dedup_status` 与解析备注。
2. **逐源核对 `ingest_ledger` 去重与 v2 状态**
   - `Duplicate`（`duplicate`，同 `source_sha256` 已入林）：直接跳过重复消化，仅在跨源对比时按需引用已有叶。
   - `v2 Update`（`updated_version`，同主题/同名新版本）：通过 `kr forest ledger find --vault <name>` 拉出既有 `leaf_ids`，优先做**增量修订（`replace-leaf`）**而非另起炉灶。
   - `New`（`new`）：纳入本批综合聚类池。
3. **拦截低质量解析与非森林内容**
   - 凡解析结果标记为扫描版、复杂双栏或公式密集 PDF（提示 `recommended_parser: mineru`），先交由本地 `MinerU` 转为高质量 Markdown 再入林，不把乱码或残缺公式直接混进综合稿。
   - 若批次中夹杂行动待办或高频时序流水，在预检阶段即标明分流去向（待办走 `kr streams append todo`，流水留原运营区），不硬塞入主题大树。
4. **初筛跨源主题簇（Cross-Source Topic Clusters）**
   - 浏览各源大纲与首尾结论，先圈出 2–5 个反复出现的共同议题，建立全局视野。

---

## Step 2：主题优先聚类，而非“一源一枝”（Topic-First Clustering）

> **硬红线：不要一篇 PDF 一根枝。** 禁止按输入文件机械拆出《报告 A 笔记》《报告 B 笔记》《聊天整理》这类平行薄枝干；读者回翻知识森林时，找的是“某个问题怎么解”，不是“我上个月读过哪份 PDF”。

1. **打散来源，按问题/机制聚类**
   - 从全部输入中抽取出核心论断、关键数字、工程机制、适用边界与反例，放进同一个**跨源议题池（Claim Pool）**。
   - 按“回答同一长期问题”或“解释同一底层机制”把论断聚成若干主题簇，标注每条论断来自哪几份源（例如 `S1 + S3 共识`、`S2 给出反例`）。
2. **向现有森林做主题映射**
   - 对每个主题簇运行 `kr forest suggest "<cluster topic>" --vault <name> --json`（必要时辅以 `kr forest search "<keyword>" --vault <name>`），查清：
     - 该簇落入哪棵纯主题大树（`200_Area/<Tree>/`）；
     - 森林里是否已有高度相关的既有枝干与树叶；
     - 新资料与既有树叶是**补充、升级（v2）还是边界冲突**。
3. **守住扩张门槛**
   - **80–90% 场景优先落入既有枝干**：能并入旧章的主题簇直接作为新叶或旧叶修订落位。
   - 仅当某个跨源主题簇属于独立子题，且合并去重后确实能撑起 **≥ 3 片实质树叶（约 ≥ 500 字）** 时，才提议 `kr forest add-branch` 新开枝干；零散的单一灵感记入 `200_Area/<Tree>/_选题池.md` 或 `000_Inbox`。

---

## Step 3：共识合并与规范树叶更新（Consensus Merging & Canonical Leaf Updates）

多源综合的价值不在于“把三份材料拼长”，而在于**把重复说三遍的道理压成一遍透彻的表达，把真正互补的细节无缝咬合**。

1. **多源共识归一为单一规范叶（Canonical Leaf）**
   - 若多份资料对同一现象或机理达成共识，合并进**同一片树叶**，按 [voice_calibration.md](voice_calibration.md) 走完“现象 → 机制 → 权衡/解法”的单线推演，只讲透一次。
   - 优先保留最具代表性的 1–2 个高杠杆数字，不把每份报告里意思相同的措辞轮流复述一遍。
2. **优先修订既有叶，而非制造重复叶**
   - **观点重叠 / 数据刷新**：用 `kr forest replace-leaf <leaf_id> --body @draft.md --preview` 原地升级既有规范叶，让同一片叶子随新证据自然长厚。
   - **既有枝干新增角度**：用 `kr forest add-leaf <Tree> <Branch> --under "<Section Heading>"` 或 `kr forest add-leaves` 单次事务追加。
   - **防超长拆分**：若合并多源证据后单片叶子超过约 1300 字或明显在讲两个独立子题，按逻辑转折自然拆成两片 `short` / `medium` 树叶（或使用 `kr forest split-leaf`），守住零 `oversized_leaf` 红线。
3. **重型对比资产统一外置 `_资料/`**
   - 跨报告的完整参数对比矩阵、多版本基准跑分总表、长配置脚本、原图或原始 PDF，统一通过 `kr forest attach <path> --tree <Tree> --vault <name>` 只读复制到 `200_Area/<Tree>/_资料/`。
   - 枝干正文只写提炼出的关键差距与判断，并用 `[[_资料/<文件名>]]` 自然挂接底表。

---

## Step 4：冲突证据与适用边界的专栏风写法（Column-Voice Contradiction Pattern）

多份资料几乎必然出现数字口径不一、结论相反或推荐方案打架。**严禁在书架正文贴 `[conflict]`、`[S1 vs S2]` 标签、堆学术脚注编号，或追加机械的 `### 冲突说明 / ### 参考文献` 八股页脚。**

正确做法是用 **1–2 句克制短段** 直接点破分歧来自哪一个维度——**假设前提、时间窗口、规模量级或适用条件**——必要时挂上 `[[_资料/...]]` 原始对比表。

### 模式 A：数字或口径分歧（交代测量窗口与样本差异）

- **Bad（标签杂讯 + 机械罗列）**
  > `[conflict]` 报告 A（2023）称微调带来 18% 提升，但报告 B（2025）称仅提升 3%（详见注 1、注 2）。结论存在冲突，待进一步观察。
- **Good（自然专栏风）**
  > 两批公开评测对“微调值不值得做”给出了截然不同的数字：早期短文本基准里，领域微调能把准确率拉高近两成；而在近年的长文档检索评测里，收益缩水到了 3% 左右。
  >
  > 差距并不来自模型退步，而来自基座能力与任务形态的变化。基座本身已覆盖常规表达时，决定上限的往往不再是语气拟合，而是检索召回的信噪比；完整测试口径对照见 [[_资料/微调与检索基准对比表]]。

### 模式 B：工程观点对立（交代规模与阶段边界）

- **Bad（生硬对立列表）**
  > - **观点 1（来源 A）**：必须上微服务，方便独立扩展。
  > - **观点 2（来源 B）**：千万别上微服务，运维成本太高。
- **Good（自然专栏风）**
  > 关于“要不要拆分微服务”，一线团队之所以吵个不停，往往是因为大家站在不同规模的房间里说话。
  >
  > 三十人以内的产品团队，模块边界每周都在改，过早拆服务只会把一次函数调用变成跨网重试和分布式排障；等研发跨过百人、发布排队成为主瓶颈时，按业务域解耦的收益才会反超运维开销。

### 模式 C：同条件下尚未收敛的真实分歧（克制并置，不强行站队）

- **Good（自然专栏风）**
  > 在超低延迟推理场景里，业内对“激进量化是否会隐性损伤复杂推理”还没有统一答案。一方在数学与代码基准上测出 4-bit 权重量化几乎无损，另一方则在多步长链条规划里观察到约 6%–9% 的尾部落差。
  >
  > 在缺乏统一长链条回归集之前，更稳的做法是把量化先放进吞吐敏感的草稿或召回链路，关键决策节点保留更高精度，待压测样本补齐后再收口；两组实验原始明细归档于 [[_资料/低比特量化长链条评测汇总]]。

---

## Step 5：统一多源入林蓝图与写后闭环（Unified Multi-Source Blueprint）

无论本批输入是 2 份还是 10 份资料，落盘前都只向用户呈现**一份合并后的确认蓝图**。直接复用 [intake_blueprint_template.md](intake_blueprint_template.md) 的五段骨架，并做以下两处多源扩展：

### 1. 第 1 节改为「批量资料清单表」

```markdown
## 1. 资料清单与去重状态（Batch Source Manifest）

| Source ID | 来源文件 / 标识 | 类型与编码 | Chunks | Ledger 状态 | 解析 / 分流备注 |
| --- | --- | --- | --- | --- | --- |
| `S1` | `<report_a.pdf>` | `.pdf` · UTF-8 | 8 | `New` | 正常提取；含横向对比大表拟外置 `_资料/` |
| `S2` | `<paper_b.pdf>` | `.pdf` · 扫描版 | — | `New` | 需先经 `MinerU` 转 Markdown 后再入林 |
| `S3` | `<notes_c.md>` | `.md` · UTF-8 | 2 | `v2 Update` | 对应既有叶 `<Tree>/<Branch>#<Leaf>`，拟原地修订 |
| `S4` | `<chat_d.txt>` | `.txt` · UTF-8 | 1 | `New` | 含 3 条行动项，分流 `kr streams append todo` |
```

### 2. 在第 3 节「拟写入树叶大纲」后追加「来源→树叶覆盖矩阵」

覆盖矩阵用于向用户和后续审核者证明：**每一份新资料的核心增量都被妥善吸收或明确处置，没有静默丢稿。**

```markdown
### 来源→树叶覆盖矩阵（Source-to-Leaf Coverage Matrix）

| Source ID | 核心贡献 / 独有证据 | 落位树叶（或修订目标） | 外置 `_资料/` / 非森林分流 / 舍弃说明 |
| --- | --- | --- | --- |
| `S1` | 机理框架 + 2025 成本基准 | `replace-leaf` `<Branch>#<Leaf 1>`；`add-leaf` `<Branch>#<Leaf 2>` | `[[_资料/成本基准原表.xlsx]]` |
| `S2` | 边界条件与反例实验 | 合并入 `<Branch>#<Leaf 2>`（并置适用边界） | 经 `MinerU` 转换后归档 `[[_资料/paper_b_extract.md]]` |
| `S3` | 线上故障复盘与新阈值 | `replace-leaf` `<Branch>#<Leaf 1>`（v2 升级） | 与 `S1` 重复背景段已去重合并 |
| `S4` | 团队实践经验 + 3 条待办 | 关键权衡并入 `<Branch>#<Leaf 3>` | 3 条待办分流 `kr streams append todo` |
```

### 3. 确认落盘后的收口动作

蓝图获批并完成写入后，按序闭环：

1. 对照 [style_qa_checklist.md](style_qa_checklist.md) 逐项自检，运行 `kr forest check --vault <name> --json` 确认零结构红线；
2. 运行 `kr forest moc sync --vault <name>` 刷新两级目录；
3. **逐源登记外部溯源账本**：对本批每份实际吸收的来源分别运行 `kr forest ledger record --vault <name> --tree <Tree> --branch <Branch> --source <path> --leaf-id <tree>/<branch>#<heading>`（支持重复 `--leaf-id`），确保每份 `source_sha256` 都与实际落位树叶精准映射；
4. 对高价值多源综合批次，交由未参与起草的独立只读审核者按 [lossless_audit_rubric.md](lossless_audit_rubric.md) 完成无损审查。
