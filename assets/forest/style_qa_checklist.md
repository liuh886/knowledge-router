# Forest Style & Integrity QA Checklist（入林六项质检清单）

> 每次写入或修订 Forest 枝干前后，逐项核对以下 6 条闸门。前 4 条在落盘前自检，后 2 条在落盘后通过 CLI 实测验证。

---

## 写前自检（Pre-Commit）

1. **事实先行与开篇钩子（Facts-First & Hook）**
   - [ ] 首句直接切入具体事实、工程现象或认知反差。
   - [ ] 已清除所有抽象铺垫（如“本文旨在……”“随着……发展”“综上所述”）。
   - [ ] 语气克制有判断，没有感叹号轰炸或自媒体煽情口号。

2. **单线递进与零重复（Linear Progression & Zero Repetition）**
   - [ ] 每片叶子只讲透一个核心增量（单一职责），顺着一条主线层层推进。
   - [ ] 无跨段换词复述，无不必要的“第一/第二/第三”教科书编号。
   - [ ] 多份资料重叠的观点已合并为同一规范树叶，没有制造重复叶。

3. **视觉节奏与反堆砌（Visual Rhythm & Anti-Dump）**
   - [ ] 以 1–2 句短段为主，穿插单句独立成段的节奏停顿，无超过 260 字的密集文字墙。
   - [ ] `short` 树叶纯短段成文（零项目符号）；全篇无密集加粗要点堆砌（`**① …** **② …**`）。
   - [ ] 无冗长的括号套参数/括号套引文杂讯。

4. **无损保真与边界条件（Lossless Fidelity & Boundary Conditions）**
   - [ ] 关键数字、公式、核心实体/人名、外部 URL 与配图链接全部无损保留（关键数字每段 1–2 个点睛）。
   - [ ] 适用边界与冲突证据已用自然中文写清，没有生硬的 `[conflict]` 标签或八股页脚。
   - [ ] 重型大表、原始配置、截图原件或原始附件已通过 `kr forest attach` 外置到 `200_Area/<Tree>/_资料/`，正文有精准 `[[_资料/...]]` 引用。

---

## 写后实测（Post-Commit）

5. **结构与层级完整（Structure & Hierarchy Integrity）**
   - [ ] 非末端父标题下无孤立正文（只做目录骨架，不夹散落段落），无跳级标题（如 `##` 直接跳 `####`）。
   - [ ] 运行 `kr forest check --vault <name> --json` 确认 `oversized = 0`、`empty = 0`，且目标大树内无未迁移散落笔记（`unmigrated_note_count = 0`）；关注 `deep_heavy_branch` 提示。

6. **闭环收口（Closure）**
   - [ ] 已运行 `kr forest moc sync --vault <name>` 刷新 `200_Area/<Tree>/_MOC.md` 与 `200_Area/_Forest_MOC.md`。
   - [ ] 已通过 `kr forest ledger` 记录外部溯源与哈希（支持后续去重与 v2 增量更新）。
   - [ ] 外部原始资料文件保持只读原样，未被移动、改写或删除。
