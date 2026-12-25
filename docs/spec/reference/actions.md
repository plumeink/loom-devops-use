# Agent 如何管理部署

**目标契约。** 一个 `loom-devops` OIApp 提供五组 21 个 Action。SDK 和应用清单包含 `set_ingress`，可独立于服务发布变更入口。项目接入后，Agent 使用同一套调用管理服务、应用与环境依赖。本文固定名称、输入语义、授权边界和返回约定。

## 先决定需要哪种操作

| Agent 的问题 | 最短路径 |
| --- | --- |
| 我可以把这个应用装在哪台电脑上 | 用 `discover` 找候选。已有目标和版本时直接 `preflight`，查看缺口和影响 |
| 现在跑的是什么，出错了吗 | 已知目标直接 `status`。异常时 `diagnose`，需要新证据再 `healthcheck` |
| 开发完了，帮我上线 | 预检 `publish` 后按批准范围执行。手里已有发布版本则选 `deploy` |
| 发布到指定域名，或给已有服务加域名 | 发布时附 `ingress`。仅改入口则预检 `set_ingress`。已有地址可用 `discover` 反查所属部署，见[示例](ingress.md#change) |
| 刚才断线了，发成功没有 | 用操作号或原计划查 `get_operation`。丢失两者时从 `history` 找回 |
| 升级后游戏打不开了 | 查故障和上次健康版本。分别评估程序回滚和存档恢复的影响 |

Agent 默认只看有权使用的目标、动作和简短摘要。工具说明给出一条适用场景、必填参数、副作用和一例，按需展开。目标名有歧义时返回获准候选，不能选列表第一项。模型不填主机路径、网络凭据、执行者身份、容器 ID 或底层锁。

搜索“安装已有版本”时，`deploy` 的说明要同时展示它的预检参数和确认方式。宿主只展开当前动作对应的 `input` 结构，不要求模型先阅读其余变更。缺参时一次列全缺项，并给出获准的查询入口。已经拿到引用时可跳过发现步骤。

## 五组动作

以下各表是成员白名单。按[发布与授权边界](../architecture/deployment.md#services)对同一实例授权。动作名在五组中唯一。读权限也按项目、环境、部署及数据类别限制。

参数表中 `?` 表示可省略。`target` 取 `{project}`、`{environment}` 或 `{deployment}` 之一，值使用发现结果中的稳定引用。下文直接出现的同名参数也使用这种引用。`deployment` 详情自带项目与环境，无需模型重复填写。列表可附 `limit` 和 `cursor`，默认 10 项，最多 50 项。游标绑定身份、查询与范围，翻页重新核权。

### devops-observe · 发现、查询和预检

| Action | 输入 | 返回与约束 |
| --- | --- | --- |
| `discover` | `kind?, query?, project?, environment?, include_choices?` | 列出获准的 `project / environment / deployment`，默认跨三类搜索。每项给引用、用途、状态和可用下一步。环境摘要包含能力和剩余资源的观测时间 |
| `status` | `target` | 查看项目来源与修订、环境供给或部署的期望与实际版本、健康、副本、依赖、使用方、维护策略及其修订和进行中的操作。报告离线、过期和最近观测时间 |
| `history` | `target, kind?, ref?` | 查询 `release / operation / backup / incident`，默认最近操作。带 `kind` 和该类 `ref` 时返回单项详情。发行记录含未部署候选、制品摘要、验收与恢复资格，故障记录关联后续处置 |
| `get_operation` | `operation_id` 或 `plan_ref` | 取回原操作的步骤、已变更对象、检查点、实际结果与下一步。未受理、仍在核对和已完成须可区分 |
| `diagnose` | `deployment?, operation_id?, view?, since?, cursor?` | 至少给出部署或操作之一。可单查构建日志，同时提供两者时校验归属。默认 `summary` 汇总异常和近期变化。`logs / metrics` 按需分页，单页最多 100 行或 16 KiB，先脱敏再截断。不触发探针或修复 |
| `preflight` | `action, input` | 仅预览下表中 13 个变更动作。按动作校验对应结构，返回影响、阻塞项、审批要求和可执行时的 `plan_ref`。不构建、不申请资源、不改目标 |

网络查询沿用三类 `target`。`discover` 可按域名查部署，`status` 展示可用端点、域名范围、线路、入口修订及实际健康。`diagnose` 定位故障层，`history(kind=operation)` 追溯入口差异，`get_operation` 给出验收过的地址和未完成原因。见[网络回执](ingress.md#observe)。

部署的 `services` 列出 Compose 子服务与非 Compose 的 OIC 单元；`unit_versions` 按单元名给出 `kind`、不可变 `digest`、包 `version`、`repository`、`commit` 与 `provenance_status`（`verified` / `partial` / `unverified`）。部署级 `version` 是发布快照，不代表任何子服务的版本。来源登记见[登记服务来源](../../running.md#登记服务来源)。

#### 首次部署时如何选择版本和位置

在 `discover` 传入 `include_choices=true` 且同时拥有 `status` 和 `preflight` 权限时，无筛选首页（可传 `limit`）会附上 `choices`。默认只返回列表和翻页信息。搜索、筛选和翻页时省略。各项只含授权范围内的名称，不含主机路径或凭据。

- `sources` 按 `project` 和 `source` 给出未退役的源码版本 `revisions`。站点指定的 `current` 仍可选时才返回。`registered` 为真表示该项目当前登记了这个来源。查看其他来源还需要 `save_project` 权限。发布时将所选源码版本传给 `revision`，项目登记的修订号另用于修改登记。
- `slots` 给出可供首次部署选择的 `project, environment, name` 组合。名称由站点预先分配。已停止的部署仍占用原位置，更新已有部署时直接传 `deployment`。
- `actions` 与 `intents` 分别列出获准的操作和启停、重启、扩容选项。选中位置不会预留资源，实际可执行范围仍以预检和提交时的核验为准。

### devops-release · 构建与发布

以下变更表的第二列用于 `preflight.input`。执行时统一使用[已核准的计划](#plan)。

| Action | 预检输入 | 一次操作的范围 |
| --- | --- | --- |
| `build` | `project, revision` | 对固定提交或不可变工作区快照构建和验证，给出候选 `release_id` 与摘要。构建失败不部署 |
| `publish` | 部署目标、`revision`、`components?`、`ingress?` | 固定源码，构建、验证、应用并验收。构建、上线、公开入口分别核权；组件子集仅更新既有部署 |
| `deploy` | 部署目标、`release_id`、`ingress?` | 应用符合项目、平台和来源要求的既有制品。首次安装与升级走同一路径 |
| `rollback` | `deployment, release_id` | 选择本部署曾成功且仍可恢复的版本及配置，重新核对依赖、数据和现行入口兼容性。禁止覆盖数据或复活已撤销的地址 |

“部署目标”只能选一种。已有部署传 `deployment`。首次创建传 `project, environment, name`，其中 `name` 是环境内的新部署名。两种均可附获准的 `bindings`，取值规则见[依赖绑定](runtime.md#bindings)。同名已有部署返回冲突，不因名称相同接管。首建前按环境和新名称防重，成功受理后返回稳定部署引用。`release_id` 指向不可变候选，实际绑定与验收结果逐次追加，不能把其他环境的授权一同复制。

已有部署的 `publish` 可用 `components` 选择本次变更的单元子集。预检和执行仍走相同计划、审批和确认；执行记录保留该子集，并生成包含选择范围与基准发布号的不可变混合发布。未选单元沿用上一发布的制品或镜像摘要，不构建、不替换、不重启。组件顺序、单元配置、来源、共享制品绑定或 Compose 端点发生变化时必须走完整发布，不能借子集发布绕过交接检查。

`ingress` 只声明要增加或保持的[服务入口](ingress.md)，不得隐式删除、改绑或放宽已有入口。省略时首建保持私有，升级保留现有规则并复验。有显式公网要求时，容器就绪只能算中间进度。

### devops-runtime · 运行、入口与下线

| Action | 预检输入 | 一次操作的范围 |
| --- | --- | --- |
| `change_runtime` | `deployment, intent, replicas?` | `start / stop / restart / scale` 四选一，按意图分别授权。仅 `scale` 要求正整数副本数。目标不支持扩容时说明原因。已达到的启停状态返回无需变更 |
| `set_ingress` | `deployment, expected_revision?, add?, update?, remove?` | 只变更本部署的入口。预检比较路由、证书、解析和实际流量差异。更新或移除须匹配入口集合修订。详见[增改与撤销](ingress.md#change) |
| `undeploy` | `deployment` | 先撤流并核对入口归属，再释放获准的独占运行资源、解除共享及外部绑定。预览须列出保留的数据。保留项目定义、存档、备份和审计记录 |

### devops-maintenance · 更新检查与维护

| Action | 输入方式 | 一次操作的范围 |
| --- | --- | --- |
| `check_updates` | 直接调用 `deployment, component?` | 只查候选、来源、版本差异、稳定期与不满足的条件。按组件独立报告，不安装 |
| `healthcheck` | 直接调用 `deployment, incident?` | 运行已登记、限时、无业务写入的探针，返回操作号和证据。只在关联故障的恢复条件得到验证后记录解决，不能手工把失败标成成功 |
| `backup` | 预检 `deployment, data` | 为声明过的持久数据创建恢复点，返回 `backup_id`、一致性与可恢复性检查结果。未经验证的备份不能作为升级依据 |
| `prune` | 预检 `deployment` | 列出并只清理计划中的过期未引用制品。保留当前、上一组可恢复版本与所有其他引用。不能触及持久卷、用户文件或备份 |

### devops-admin · 项目、维护策略与数据恢复

| Action | 预检输入 | 一次操作的范围 |
| --- | --- | --- |
| `save_project` | `mode, project, source, manifest?, expected_revision?` | `create` 传清单中的新项目键，禁止附原修订，同名拒绝。成功后返回项目引用与修订。`update` 传已登记引用并匹配原修订。`source` 指向已授权仓库或 Workspace 的固定快照。清单默认 `deploy/deployment.yaml`。登记不启动部署 |
| `remove_project` | `project, expected_revision` | 有部署、在途操作或依赖引用时拒绝。只移除登记，保留源码、历史与恢复依据 |
| `set_policy` | `deployment, expected_revision, changes` | 修改维护窗口、允许自动更新的组件、检查与回退条件。受所有者批准范围约束，不能借策略扩大权限或给自己授权 |
| `restore` | `deployment, data, backup_id, destination` | 恢复同一归属下已验证的备份。`new` 恢复到隔离副本，`replace` 须停写、备份现状并单独批准覆盖。核对版本和内容后再开放写入 |

`set_policy.changes` 仅接受 `window`（站点已批准的维护窗口引用）、`auto_update`（允许自动更新的组件键列表）、`checks`（已登记的附加检查）及 `on_failure`（`rollback / pause`）。省略项不变，列表整体替换。首次默认只报告候选。不能跳过应用必需的检查或建立新的信任来源。组件列表只允许差异且稳定的已列组件进入同一次子集 `publish`；未列、无变化或不稳定组件不构建也不重启。兼容哨兵 `project` 保留整 deployment 自动发布语义。维护任务也须走相同计划和受理流程，失败的候选暂停自动重试。

`check_updates` 的结果同时保留部署级字段和 `components` 行。每行对应一个受管组件，给出运行摘要、站点候选摘要、来源与 `stable`；`conditions` 只列出当前就能核实的原因（候选缺失、候选快照不可读或已漂移、已隔离、不在 `auto_update`、不在维护窗口、部署忙、槽位仅接管等）。OIApp 与 bundle 的单元审批表还会报告该单元未核准此候选；compose 审批属于修订级，不套用单元级审批条件。无法核实的候选明确标注，不猜测上游最新版本，也不执行任何安装。给定 `component` 时只返回该组件行；`component="project"` 保留为部署级查询的兼容哨兵，未知组件名返回 `unknown_component`。

已声明 Registry 来源的单元可在组件行附带 `registry`，其中 `source` 标识来源，`candidates` 给出最多 20 个按版本排序的信息性候选，`total` 是本次响应中符合来源、平台和架构的有效候选数，`truncated` 表示仍有后续页或展示截断。当前、站点已批准及弃用摘要不进入候选。Registry 查询不改变组件行的 `candidate`、`change`、`stable`，不产生安装或发布计划，也不授予确认权限。`registry.conditions` 使用 `registry_read_not_configured`、`registry_origin_missing`、`registry_origin_invalid`、`registry_source_mismatch`、`registry_rejected`、`registry_not_connected`、`registry_unavailable`、`registry_target_unavailable`、`registry_invalid_response`、`registry_invalid_metadata`、`registry_no_candidates`、`registry_candidate_deprecated` 或 `registry_candidates_truncated`；弃用或元数据缺陷不会因同时存在有效候选而被隐藏，这些条件也不混入站点候选的阻塞原因。

<a id="plan"></a>

## 预检和执行

1. **给出业务意图。** `preflight.action` 只允许以上 13 个变更名。`input` 采用对应动作的独立字段集。拒绝未知字段、互斥组合和跨范围引用。只读者可在获准范围看预览，执行权限不足时不给可执行引用。预览可记录计划，不能产生运行环境变更。
2. **固定计划。** 返回 `ready / blocked / no_change`、目标、影响对象、资源变化、需暂停的操作、数据保留与恢复办法、审批条件、有效期和下一步。只有 `ready` 产生不透明的 `plan_ref`。绑定调用主体、动作、规范化输入、目标及来源修订、依赖、制品、恢复点和预期影响。`ready` 表示技术条件满足，审批状态单列。
3. **提交一次。** 变更动作只收 `{plan_ref, confirm:true}`。批准可来自有权用户或事先限定的维护策略。执行端核验批准凭据和实时权限，布尔值只表示确认意图。目标、制品、授权或影响发生变化时停止并要求重新预检。不得添加参数临时改投另一台主机。
4. **处理构建结果。** `build` 和 `publish` 预检时固定源码、构建输入与验证规则。输出摘要产出后写入发布记录。只有事先批准的构建来源、产物校验与部署条件都满足，`publish` 才能继续。需要对实际摘要审批时止于候选，返回 `release_id` 和预检 `deploy` 的提示，明确尚未上线。
5. **受理和恢复。** 以可信主体、动作和计划标识作为稳定请求键，一份计划最多产生一个操作。返回 `operation_id`。每次先核权并查原受理记录，再判断未受理计划是否过期。已受理的重复提交返回原操作，不能再次重启或新建环境。结果未知时查询原记录和执行者实际状态，不能用新计划绕过未决操作。非变更型探针按可信调用号去重。
6. **分清进度与结果。** 操作状态为 `queued / running / waiting / unknown / succeeded / failed`。等待登录、接管释放或外部批准时指明负责人，原执行者在条件满足后核对检查点再继续，过期后按恢复计划收尾。失败后单列 `recovery` 和实际版本，成功恢复旧版仍记本次发布失败。发布后再次异常另开关联故障，`history` 可追溯检测、处理和恢复证据。

默认回执包含简短结论、目标、状态和一个调用者能执行的下一步。失败附稳定原因码、已发生的变更和是否可重试。例如 `missing_capability` 指明缺少 GPU，`stale_plan` 提示重新预览，`outcome_unknown` 指向原操作。无权查看的其他使用方仅显示存在共享影响。需要人工批准时指明等待项，禁止建议模型自行提升权限。

## 首次部署示例

假定项目已登记，Agent 已通过 `discover` 和 `history(kind=release)` 取得目标与版本。以下是三次独立调用。第二次使用预检返回且获准的计划，第三次使用受理回执。示例引用不能直接复用。

```json
[
  {"action":"preflight","arguments":{"action":"deploy","input":{"project":"minecraft-use","environment":"gpu-lab","name":"one-minecraft","release_id":"rel-mc-12"}}},
  {"action":"deploy","arguments":{"plan_ref":"plan-42","confirm":true}},
  {"action":"get_operation","arguments":{"operation_id":"op-42"}}
]
```

预检摘要应足以让人判断是否同意。下面的示例仍在等待批准。确认前若有人占用了设备，执行端必须重新核验并停止失效的计划。

```json
{
  "state": "ready",
  "plan_ref": "plan-42",
  "target": {"project": "minecraft-use", "environment": "gpu-lab", "name": "one-minecraft"},
  "summary": "申请一台独占桌面和 1 个 GPU，创建一个持久存档卷。下线时保留存档。",
  "changes": {"create": ["game_pc", "game_data"], "install": ["minecraft-use"], "reuse_package": ["computer-use"]},
  "recovery": "首次部署失败时释放本次新建的计算资源，保留存档。",
  "approval": "pending",
  "expires_in_seconds": 300
}
```

受理后宿主按回执建议的间隔查询进度。若缺少 GPU，第一次预检即停止，回执只给出可执行的下一步，不提供确认入口。

```json
{
  "state": "blocked",
  "code": "missing_capability",
  "summary": "所选主机没有可用 GPU，尚未创建桌面。",
  "target": {"environment": "cpu-lab"},
  "effects": [],
  "retryable": false,
  "next": {"action": "discover", "arguments": {"kind": "environment", "query": "gpu"}}
}
```

`retryable` 表示是否允许原样重试。`next` 只建议有权限的查询或预检，涉及确认时向人说明影响，不能把确认自动填好。见 [Minecraft 验收](../goals/minecraft.md)。
