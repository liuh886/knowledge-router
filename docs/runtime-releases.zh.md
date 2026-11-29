# 本机运行发布与回退

源码仓库是唯一编辑主源。活动运行版是仓库文件的内容寻址快照，包含脚本、Skill、引用契约、
模板和验收材料。快照文件不直接维护；每次启用和启动均校验 manifest 指纹、文件大小/哈希及
完整文件集合，缺失、额外脚本、字节码或篡改会拒绝执行。快照外的 Python 与可选原生工具
仍使用本机环境，不属于此 manifest 的依赖封装范围。

**构建与校验。** 在明确的 Vault/状态目录外建立发布库，其父目录必须已经存在：

```powershell
python scripts/knowledge_router.py runtime build --source-root D:/Documents/GitHub/knowledge-router --release-root C:/Users/ZOZN109/.knowledge-router/releases --json
python scripts/knowledge_router.py runtime verify RELEASE_PATH --json
```

生成 `<version>-<fingerprint>/RELEASE.json`。构建前后比较全部输入哈希，构建中源码改变则拒绝
发布；同内容构建可复用已核验快照。快照保留于外部发布库，工具不会自动清理旧代。

**安装选择入口。** 已安装 KR 使用 `references/local_source.json` 作为本机描述。
其中 `source_root` 继续指向编辑仓库，`state_root` 保留原注册表与策略。首次接入本机实例时
需要已有且正确的这两个绑定；工具不会猜测 Vault 或替用户新建状态绑定。

```powershell
python scripts/knowledge_router.py runtime install-launcher --entry C:/Users/ZOZN109/.codex/skills/knowledge-router/scripts/knowledge_router.py --json
python scripts/knowledge_router.py runtime activate RELEASE_PATH --json
kr --runtime-info
kr runtime status --json
```

安装入口是 `scripts/runtime_launcher.py` 的派生副本，只负责校验、选择和转发。
转发等待实际子命令完成，并返回其退出码；应用的失败码不会变成启动器的成功码。
激活以一份原子描述写入切换 `active_release` 和钉住的指纹，并保留先前已核验运行版；
无法校验的候选不会替换描述。激活不升级写入策略、不移动状态、不写业务来源。
正常控制台调用、PowerShell `kr` 和 Ductor bridge 均使用这一选择；显式自定义
`KNOWLEDGE_ROUTER_ENTRYPOINT` 的调用者需让它指向同一安装入口。

**回退与恢复。**

```powershell
python scripts/knowledge_router.py runtime rollback --json
kr --runtime-info
```

回退校验之前的快照，再原子切换。活动版损坏仍可回退到有效旧版；被拒绝的损坏版本记录为
rejected_release，不成为下一次回退目标。如果活动入口已拒绝执行，应使用上述显式源码命令
执行恢复。没有已记录旧版时明确失败，不暗中改为源码或猜测任一目录。

**开发与诊断。**

直接 `python <repo>/scripts/knowledge_router.py ...` 使用源码。打包控制台如需显式开发，
设置 `KNOWLEDGE_ROUTER_SOURCE_MODE=1`；测试/独立实例可用绝对路径环境变量
`KNOWLEDGE_ROUTER_RUNTIME_DESCRIPTOR` 指定另一份描述。`--runtime-info` 返回实际执行模式、
版本、完整指纹及路径；`status --json` 的 runtime.release 同样披露执行代码。

源码修改不会自动进入活动版。修改后完成对应检查，再 build/verify/activate；宿主进程本身
是否已加载插件、调度是否启用、远端通知是否送达仍需各自验收。

操作前备份安装 launcher、描述及其 Skill；源码检查点和运行状态备份各自保留。发布切换的
恢复边界是代码与契约，业务数据和持久控制记录使用既有备份/恢复流程。
