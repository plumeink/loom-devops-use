# 运行环境与依赖声明

**目标格式 v1，待实现。** 应用作者说明程序需要什么，环境所有者决定可使用的设备、来源、限额与权限。DevOps 对两者求交集，按[项目接入](projects.md)分发制品，按[执行权](../architecture/deployment.md)交给唯一执行者。

## 应用作者交付的文件

- `app.yaml` 继续描述 OIApp 的入口、业务 Action 与事件。单独由 OIC 安装的应用仍可只交标准包。
- `deploy/deployment.yaml` 描述项目的制品、运行单元、逻辑网络端点、依赖、就绪条件与维护要求。只有绑定特殊运行环境时才需要额外的 `environment.yaml`。同一模板可供多个单元使用。
- 站点把实际主机、可用设备、已批准模板、配额与凭据引用放在受控配置中。组合方案可以锁定版本与默认绑定。OI Bundle 只负责安装与实例初始化。应用不得携带站点凭据或自行给自己授权。

下面两份文件位于同一 `deploy/` 目录，使用同一份 `minecraft-use` 源码。示例版本和容量仅供验收，游戏客户端由授权方提供。模板构建步骤和游戏适配由应用作者负责。

### deployment.yaml

```yaml
version: 1
project: minecraft-use
artifacts:
  game:
    kind: oiapp
    package: minecraft-use
    source: project
  controls:
    kind: oiapp
    package: computer-use
    source: registry
    version: "2.1.0"
  desktop:
    kind: image
    source: project
    build: ./image
dependencies:
  game_pc:
    kind: environment
    template: ./environment.yaml
    mode: dedicated
    allowed_modes: [dedicated, shared, external]
units:
  controls:
    provider: oic
    artifact: controls
    bindings: {device: game_pc}
    ready: [screen_ready]
  game:
    provider: oic
    artifact: game
    bindings: {device: game_pc}
    requires: [controls]
    ready: [game_ready]
maintenance:
  before_update: [desktop_idle, save_verified]
  verify: [screen_ready, game_ready, load_test_copy]
  on_failure: rollback
```

### environment.yaml

```yaml
version: 1
name: minecraft-desktop
provider: sandbox
capabilities: [display, keyboard, mouse, audio, gpu, game_adapter]
provision:
  image: desktop
  resources: {cpu: 4, memory_mib: 8192, gpu: 1}
  data:
    game_data:
      mount: /data/minecraft
      retention: retain
  ready: [bridge_ready, adapter_ready]
```

`gpu-lab` 是部署所在的 **Environment**，`game_pc` 是部署要使用的桌面。二者可以有不同的所有者。这里两个 worker 均由目标 OIC 托管，共用一个桌面身份。`controls` 通过 GUI Bridge 看屏幕与输入，`game` 连接同一环境的游戏适配程序。游戏运行在桌面容器内。重开会话不会建立第二台电脑。

## 如何解析清单

| 项目 | 规则 |
| --- | --- |
| 版本与引用 | 两份 YAML 都要求 `version: 1`。拒绝未知版本、未知字段、重复键、重复引用歧义及越界路径。文件路径相对于声明文件，在同一已核准的项目快照内解析，拒绝链接逃逸。`project` 必须与登记身份相符 |
| 制品 | `artifacts` 以项目内唯一键命名。`kind` 为 `oiapp / image / binary`，`source` 为 `project / registry / offline`。项目自身包从所属清单构建，镜像与二进制提供 `build` 入口。外部制品以对应的 `package / image / binary` 名称和固定 `version` 定位。版本只用于解析，发布前核验来源、平台、制品摘要及模板修订。仅构建和获取本次实际需要的制品 |
| 依赖 | `dependencies` 可省略。`kind: environment` 关联模板和绑定模式。`kind: deployment` 以 `project`、`capabilities`、`version` 和 `ready` 约束已受管服务。`kind: resource` 以 `capabilities` 和 `ready` 约束已有资源。需要的应用包若自行随项目运行，直接列为 `units`，不用另登记一份部署 |
| 运行单元 | `units` 至少一个。`provider` 为 `oic / docker / native`，分别引用包、镜像或二进制。`bindings` 把单元的输入槽映射到依赖键。`requires` 引用同项目的前置单元。缺省均为空。槽位名称必须受运行适配器支持。多个槽指向同一依赖只解析和准备一次 |
| 网络端点 | `endpoints` 为[目标扩展](ingress.md#endpoint)，可省略。每项引用本项目的 `unit`，同一逻辑单元可有多个端点。声明不开放公网。域名与访问策略由部署的 `ingress` 提供，不写入制品或 `bindings` |
| 模板 | `provider: sandbox` 可按 `provision` 创建独占环境，`image` 引用镜像键。`provider: host` 只检查已有宿主能力。`capabilities` 是必须同时满足的条件。按需要声明正数 CPU、内存、GPU 配额。未声明的资源仍受站点限额约束 |
| 数据 | `provision.data` 以逻辑名区分持久数据。`mount` 是容器内的挂载位置，宿主路径由资源所有者解析。v1 持久数据只允许 `retention: retain`，临时文件由环境单独管理。备份和恢复用逻辑名，如 `game_data`。工作区文件通过 Workspace 的授权范围另行挂载 |
| 探针与维护 | `ready` 列出各阶段都须通过的检查，`maintenance` 可声明变更前条件、业务验证和 `rollback / pause`。缺省失败暂停并保留现场。名称解析到与制品或模板一起核验的检查定义，缺失、无超时或越权即阻塞。持久数据兼容性不明时禁止自动切换 |

版本、检查名称、能力名和逻辑数据名都按声明精确匹配。`game_ready` 等特有能力由应用提供，管理器仅校验接口和报告结果。主动健康检查只运行无业务写入的探针，`load_test_copy` 之类有写入的验收只可运行在隔离副本中。

<a id="bindings"></a>

## 谁提供环境，谁能改变它

依赖的 `mode` 指定默认方式。省略 `allowed_modes` 时只允许该方式，显式列举时须包含默认值。应用允许、站点准许、调用者获权且实际能力符合时，才可通过 `preflight.input.bindings` 指定另一种方式。绑定以依赖键为索引，每项包含 `mode` 和该模式需要的 `ref`。未知键或模式直接拒绝。

| 模式 | 如何取得资源 | 应用下线时 |
| --- | --- | --- |
| `host` | 使用目标环境已核准的宿主。匹配 Host 身份与实际能力，限 `environment` 的宿主模板 | 停本应用，保留主机 |
| `dedicated` | 按沙盒模板为本部署创建或复用专属环境。核准镜像、GPU、卷及执行权。只允许声明了 `provision` 的沙盒环境 | 仅释放本部署获准回收的计算资源。保留持久数据和归属记录 |
| `shared` | 指定已有受管资源的 `ref`，包括共享沙盒或独立 Deployment。核验所有者、能力、消费者与接管限制 | 解除本应用引用。共享资源由其所有者决定何时更新或回收 |
| `external` | 以 `ref` 绑定已有电脑或外部服务，仅通过获准接口验证能力和可用性 | 只解绑，不能停机、删除或替换外部数据 |

`deployment` 依赖使用 `shared`，`resource` 使用 `external`。`shared / external` 须由调用或站点给出明确引用，禁止按标签选第一项。只校验目标能力与已有存储，不执行模板的 `provision`，不把本应用的镜像或卷覆盖到已有设备。持久性和恢复范围按实际绑定核验，不能满足时阻塞。`host / dedicated` 不接收任意外部引用。

Agent 可先提供 `{"game_pc":{"mode":"external"}}` 作为 `bindings`。若缺少指定资源的引用，预检返回 `blocked`、`binding_required` 和获准且能力匹配的候选摘要，包含可直接带回的稳定 `ref` 与选择依据。没有候选时说明所缺能力或待办事项，不泄露未获准的设备。明确选择后重新预检。下例绑定一台已获准使用且具备游戏适配和持久存档能力的电脑。

```json
{
  "action": "deploy",
  "input": {
    "project": "minecraft-use",
    "environment": "gpu-lab",
    "name": "guest-minecraft",
    "release_id": "rel-mc-12",
    "bindings": {"game_pc": {"mode": "external", "ref": "device-07"}}
  }
}
```

省略 `bindings` 时，首次部署使用获准的默认配置，更新复用原绑定。模式或身份改变必须显式展示旧、新目标和数据处置，不能自动搬迁存档。获准的桌面控制权不包含宿主命令执行权。项目不得提交 Docker 套接字、任意宿主挂载、登录令牌或绕开授权的设备地址。

## 从声明到实际运行

1. **校验。** 登记时校验文件和本地引用。预检时解析目标环境、共享依赖与实际制品，合并单元、资源和跨部署依赖图。缺失、循环、版本冲突、无权使用、资源不足时列出阻塞原因与下一步。沙盒管理服务必须能先于待建的桌面工作。
2. **预览。** 逐项列出复用、创建、更新、解绑或阻塞，以及实际执行者、受影响消费者、审批和恢复条件。预检不启动容器或占用 GPU。确定方案后固定版本和绑定，不因资源短缺静默改用别的主机。
3. **执行。** 受理后复核并锁定实际资源。以部署身份和依赖键记录分配意图、资源身份、修订与检查点。示例中 Sandbox 先分配桌面，由执行器准备卷和容器。Bridge 与适配程序就绪后，OIC 依次准备 `controls` 和 `game`。新旧实例分别核对 OIS 授权。需人工登录时停在等待态，真人接管时暂停自动输入。
4. **交付。** 验证屏幕、游戏状态和隔离测试存档，记录实际镜像、包、配置、设备、卷及 Service 来源。应用可运行、服务已发布、One 已获准使用分别报告。需要刷新时由调用端刷新工具目录，刷新不能新增授权。
5. **后续维护。** 只升级变化的组件，在隔离副本验证存档。共享资源先核对所有受影响方，失败按检查点恢复，未知结果先核实。首次失败仅回收本次已确认创建且可安全释放的资源。下线按依赖逆序解除绑定。程序回滚与用户数据恢复分别批准和验证。

同一规则也适用于无桌面的普通服务。一个 Docker 网站只需要一份镜像、一个 `docker` 单元和业务检查。依赖共享数据库时再声明一项 `deployment` 或 `resource`，无需创建沙盒。
