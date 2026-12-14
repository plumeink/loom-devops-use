# Loom DevOps

Loom DevOps 的目标是让人和 Agent 用同一套发布记录管理普通项目、Loom 服务和应用依赖。给定一个项目和目标环境，应当能解释当前运行的版本、谁可以改变它、下一次发布会影响谁，以及失败时如何恢复。

**当前为目标设计。** 本仓还没有可运行的发行包。现有专用发布器只覆盖 RA 和 OIS 的发布与回退。目标沿用 `loom-devops` 应用身份，将 20 个 Action 按职责分为五个可分别授权的 Service。通用项目、多主机执行和持续健康管理仍需实现与联验。

例如“给 One 装好 Minecraft，下次还能接着玩”。应用作者交付包、桌面模板和检查方法。Agent 选定获准环境，预览资源和影响，确认部署后凭操作号跟进。系统准备桌面、安装应用并重新挂载存档。下次换会话无需重装。

## 从哪里开始

- [规范入口](docs/spec/README.md)汇总目标、架构和验收。
- [Agent 调用契约](docs/spec/reference/actions.md)列出五个 Service、20 个 Action 与预检、确认、断线查询示例。
- [运行环境与依赖声明](docs/spec/reference/runtime.md)说明怎样选择宿主、独占沙盒、共享资源和已有设备。
- [Minecraft 验收](docs/spec/goals/minecraft.md)从第一次分配电脑走到保留存档重建、独立升级与恢复。
- [部署拓扑与故障处理](docs/spec/architecture/deployment.md)说明管理器、执行器、OIC 和 Sandbox 怎样合作。
- [项目如何接入](docs/spec/reference/projects.md)说明应用作者、运维者和组合方案作者各自交付什么。
- [验收场景](docs/spec/goals/acceptance.md)从一台空机开始，覆盖普通网站、双副本服务、主机应用、隔离桌面和共享依赖。

## 代码应该放在哪里

下表是计划中的源代码布局。目录表示代码归属，单机可将管理和执行合在一个进程中。

| 目标路径 | 维护内容 |
| --- | --- |
| `manager/` | 项目和部署清单、依赖计划、授权范围、发布记录、维护策略、跨主机协调 |
| `executor/` | 主机侧操作日志、执行权核验、检查点、切换、探测、回退和限定范围的产物清理 |
| `providers/` | Docker、原生服务、OIC、Sandbox 的调用适配。只实现通用交互 |
| `app/` | 普通 OIApp `loom-devops` 的清单、worker 和调用身份检查 |
| `cli/`、`web/` | 本机引导与恢复、远程管理台。共享管理接口和审计记录 |
| `sdk/`、`examples/`、`tests/` | 部署描述与校验、普通项目示例、执行一致性和故障演练 |

应用的构建、版本判断和业务探针放在应用自己的仓库。站点把多个项目组合起来时，拓扑、版本锁、升级顺序和联验放在组合方案仓库。部署一个新项目不应要求给管理器添加项目名分支。

OI 的[包管理与授权](https://github.com/wyw-ai/loom-oi/blob/main/docs/spec/reference/packages.md)由目标 OIC 执行。通用沙盒和桌面工具由 [loom-oi-apps](https://github.com/wyw-ai/loom-oi-apps) 维护。基础 Docker 项目可以独立部署，无需先安装 RA、One 或 OI。
