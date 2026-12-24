# Loom DevOps

Loom DevOps 的目标是让人和 Agent 用同一套发布记录管理普通项目、Loom 服务和应用依赖。给定一个项目和目标环境，应当能解释当前运行的版本、谁可以改变它、下一次发布会影响谁，以及失败时如何恢复。

**已有可运行的站点管理器与独立 OIApp。** 一个 OIApp 实例提供 21 个 Action，可按五组职责授权。管理器支持本机 Docker、Kit 组合的逐副本发布、目标 OIC 的应用管理和站点提供的适配程序。已验证一个站点的独占执行、自动恢复与离线维护。多主机执行权迁移、通用桌面供应和所有上游的自动维护仍需开发。详见[安装、使用和验证](docs/running.md)。

**公网交付。** 管理员[登记可用域名、网关、线路和端点](docs/network-providers.md)后，Agent 发布时只需额外指定域名。已有部署可用 `set_ingress` 独立调整映射与负载。FRPS 离线时本地服务仍可先上线，公网验证通过后再返回可访问地址。见[交付验收与覆盖范围](docs/spec/goals/ingress.md)。

例如“给 One 装好 Minecraft，下次还能接着玩”。应用作者交付包、桌面模板和检查方法。Agent 选定获准环境，预览资源和影响，确认部署后凭操作号跟进。系统准备桌面、安装应用并重新挂载存档。下次换会话无需重装。

## 从哪里开始

- [发现服务](docs/console.md#发现服务)展示 Loom 和官方配套服务。站点[标记已批准的来源](docs/official-services.md)并分配运行位置后，在网页确认一次即可登记并上线。内置 [PostgreSQL 和 Redis 模板](docs/data-services.md)。
- [从网页部署 GitHub 项目](docs/console.md)只需提供公开仓库、运行环境和域名。站点管理员先[配置部署资源和授权](docs/spec/reference/projects.md#github-网页接入)。管理台还支持已有来源发布、调整副本、回滚和排查故障。
- [One 项目发布](docs/iteration.md)说明离线申请、批准、Registry 分发、指定 Agent 验收、撤权与回退。维护者可以[按版本授权自动发布和持续探测](docs/iteration.md#supervision)。
- [规范入口](docs/spec/README.md)汇总目标、架构和验收。
- [Agent 调用契约](docs/spec/reference/actions.md)列出五组职责的 21 个 Action，含 `set_ingress`。
- [域名、穿透与反向代理](docs/spec/architecture/ingress.md)说明流量如何从公网到达副本。[入口声明与变更](docs/spec/reference/ingress.md)给出部署和单独调整入口的参数。
- [运行环境与依赖声明](docs/spec/reference/runtime.md)说明怎样选择宿主、独占沙盒、共享资源和已有设备。
- [Minecraft 验收](docs/spec/goals/minecraft.md)从第一次分配电脑走到保留存档重建、独立升级与恢复。
- [部署拓扑与故障处理](docs/spec/architecture/deployment.md)说明管理器、执行器、OIC 和 Sandbox 怎样合作。
- [项目如何接入](docs/spec/reference/projects.md)说明应用作者、运维者和组合方案作者各自交付什么。
- [验收场景](docs/spec/goals/acceptance.md)从一台空机开始，覆盖普通网站、双副本服务、主机应用、隔离桌面和共享依赖。

## 代码归属

管理器和执行器在同一站点运行。管理器通过 `LOOM_DEVOPS_DATABASE_URL` 连接独立的 PostgreSQL 管理库。站点目录保留 `site.id`、`site.json` 和本机产物。OIC 上的应用仅访问管理 API。旧站点按[安装说明](docs/running.md)停写后导入一次。

| 目标路径 | 维护内容 |
| --- | --- |
| `manager/` | 项目和部署清单、依赖计划、授权范围、发布记录、维护策略、跨主机协调 |
| `executor/` | 主机侧操作日志、执行权核验、检查点、切换、探测、回退和限定范围的产物清理 |
| `providers/` | Docker、原生服务、OIC、Sandbox 的调用适配。目标还包括 DNS、证书、网关与隧道适配 |
| `app/` | 普通 OIApp `loom-devops` 的清单、worker 和调用身份检查 |
| `devops.py`、`bundle.py`、`web/` | 本机引导、Kit 交接与回环管理台。共享管理接口和审计记录 |
| `release.py`、`sdk/`、`tests/` | 独立打包、部署描述与校验、执行一致性和故障演练 |

应用的构建、版本判断和业务探针放在应用自己的仓库。站点把多个项目组合起来时，拓扑、版本锁、升级顺序和联验放在组合方案仓库。部署一个新项目不应要求给管理器添加项目名分支。

OI 的[包管理与授权](https://github.com/wyw-ai/loom-oi/blob/main/docs/spec/reference/packages.md)由目标 OIC 执行。通用沙盒和桌面工具由 [loom-oi-apps](https://github.com/wyw-ai/loom-oi-apps) 维护。基础 Docker 项目可以独立部署，无需先安装 RA、One 或 OI。
