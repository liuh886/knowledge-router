# 森林内容容器（200_Area Forest）实施与重构记录

> 设计契约：[`docs/forest-content-container-design.zh.md`](file:///D:/Documents/GitHub/knowledge-router/docs/forest-content-container-design.zh.md)  
> 经验规则：[`tasks/lessons.md`](file:///D:/Documents/GitHub/knowledge-router/tasks/lessons.md)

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
