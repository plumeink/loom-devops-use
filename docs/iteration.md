# 从 One 的开发项目提交一个可回退的 OIApp

`devops.py iteration` 是站点维护者的本机入口，与通用管理器共用站点锁和 [PostgreSQL 管理库](running.md)。仅处理只含 app.yaml 与 worker.py 的标准库 Python OIApp。试跑样例必须是**可重复、无外部副作用、可对项目成员公开输入**的操作。项目卷是申请来源，其写入者可提交草案，不能证明是哪位成员写的。每个权限域使用独立项目卷和发布配置。管理器、目标机管理口令、Registry 发布权和 RA 管理口令都留在项目环境之外。

## 一次性接入

平台是发布坐标的一部分。Python 包若已在第二种系统核准，可在该通道中增加 `"also_publish":{"2.0.0":[{"platform":"windows","arch":"amd64"}]}`。它仅适用于设有独立探针的指定版本。原目标、本版本附加平台和同一 ZIP 摘要进入审批指纹。更改任一项须重新审查。已批准但尚未开始发布的旧计划可用原指纹执行 `reject`，再用新申请号送审。首版上线后给第二版增加 Windows 平台，不会扩大首版的发布范围，也不会阻止首版撤权或作为升级基线。主站会在每个坐标发布并读回验证，所有坐标核实后才开始目标安装。新设备仍要自行信任及实测该摘要。回滚主站或撤销 RA 成员授权不会删除其他电脑上已安装的副本。

审批范围版本为 `2`。旧版按全站配置计算的指纹不能继续批准或执行，即使当时没有添加其他平台也一样。切换前应处理完旧站待执行的申请，新版发布须重新送审。

为每个专用目标实例在 site.json 中增加一项 `iterations`。例子里项目目录是实验容器 /project 对应的站点绝对路径。发布者和目标 OIS 可以不同。把两个 ois_id 换成分别核实的部署标识，只有回环允许使用 HTTP。站点配置中只写环境变量名，由进程管理器提供互不相同的凭据。

```json
{
  "iterations": {
    "music": {
      "project_dir": "/srv/lab/projects",
      "owner": "studio",
      "package": "pulse-use",
      "actions": ["measure"],
      "action": "measure",
      "platform": "linux",
      "arch": "amd64",
      "registry": {
        "name": "studio", "url": "https://registry.example.org", "ois_id": "ois_issuer",
        "channel": "store", "instance": "registry", "service": "registry",
        "write_service": "release", "token_env": "LAB_PUBLISH", "read_token_env": "LAB_READ",
        "publisher": "team", "source": "studio", "store": "approved",
        "artifact_origin": "https://packages.example.org"
      },
      "target": {
        "url": "https://work.example.org", "ois_id": "ois_work",
        "host": "work", "channel": "work", "instance": "meter",
        "token_env": "LAB_MANAGE", "consumer_token_env": "LAB_USE"
      },
      "ra": {
        "url": "http://127.0.0.1:8852", "agent": "musician",
        "owner": "qa", "token_env": "LAB_RA"
      },
      "probes": {
        "1.0.0": {"input": {"text": "independent"}, "expected": {"message": "independent"}}
      }
    }
  }
}
```

1. 在可信 OIC 上安装 [Registry](https://github.com/wyw-ai/loom-oi/blob/main/apps/registry/app.yaml)。私有 `registry` Service 仅发布 search_packages 与 resolve_package，另一个 `release` 仅发布 publish_package。用 OIS 的发布 Service 身份绑定 Registry 的 publishers，例如 `{"consumer:release:LAB_PUBLISH":"team"}`，登记 source 与 artifact_origins。应用 ZIP 用管理器自带的私有只读文件目录分发。启动 `python3 -B devops.py --state /srv/ops artifacts --port 8851`。它只监听回环并提供已批准的 /摘要.zip，读取时复核摘要。多机部署需给它配允许 Registry 与目标机读取的专网 HTTPS 反向代理。不要将其公开。这一适配使用内容寻址目录生成 file_ref，未连独立 File Store 服务。
2. 在目标 OIC 配置 management.registries 与 registry_credentials，使用独立的只读权限。执行 `oic --config oic.yaml registry add studio https://registry.example.org`。设备与 OIS 仅开放 get_host、list_apps、inspect_app、plan_install、install_app、start_instance、stop_instance、upgrade_app 给管理者。允许 work 通道发布 pulse-use，LAB_USE 只作业务调用。设备的来源信任仍由设备管理员独立核准。
3. 选用 RA 时，agent 应已属于配置中的 owner，通过 RA 标准接入方式绑定目标 OIS 并具有业务连接。RA 管理身份按部署隔离。配置只增加 action 指向的一个授权成员，保留其它成员及默认选择。为 `ra` 填入额外字段 `session` 可选入一个已存在的会话，核验也仅认此会话。省略该字段时保留所有旧会话的选择，授权主体可在新会话中明确选择该 Service。省略整个 ra 段时只验证直接业务调用。
4. 将 `/srv/ops/receipts/music` 只读挂入实验容器 `/receipts`。可提前创建该专用目录，不要挂载管理目录或其他项目回执。回执只含原请求、版本、摘要、阶段、最后事件及时间。等待 RA 复核时还有工具名与公开核验输入。它是站点操作时生成的快照，不能替代实时权限检查。

## 从申请到验收

项目成员在 /project 执行下列命令。使用 One 模板默认的回显实现说明交接步骤，实际产品由成员自行实现并验证。为每个新版本定义独立的验收输入和预期对象，保留旧版配置以便回退。

```sh
one-app new pulse-use measure
one-app pack pulse-use --version 1.0.0
one-app request pulse-use measure '{"text":"local"}' --request-id pulse-001 --sha256 "$SHA"
one-app status pulse-use --request-id pulse-001 --sha256 "$SHA"
```

SHA 取 pack 输出。request 在一次性 OIC 安装、重启和调用原 ZIP 后交件。维护者在站点执行下列流程。review 将请求与原包固化到站点私有目录。source 只读展示两份文件，不执行程序。要逐行核对源码、能力范围、目标、公开样例和回退基线，再决定是否批准。FINGERPRINT 取 review 的整份计划指纹，不能用申请人给出的包摘要代替。

```sh
delivery() { python3 -B devops.py --state /srv/ops iteration "$@"; }
delivery review music pulse-001
delivery source music pulse-001
delivery approve music pulse-001 "$FINGERPRINT"
# 由目标机管理员在目标机执行。URL 和 SHA 均来自审核过的计划。
oic --config oic.yaml trust "$URL" --sha256 "$SHA"
# 回到站点管理器执行
delivery run music pulse-001
delivery status music pulse-001
```

run 发布并反查 Registry，要求 OIC 自行解析固定源、发布者、包、版本、平台和摘要，检查独占实例、发布状态与独立业务样例。启用 RA 时，核对 OIS 标识、Host、通道、实例、动作后刷新目录并授予单项，进入 awaiting_run。获准的 Agent 在选好 Service 的会话中执行 refresh_context，scopes 选 tools，再查询并按 verify_input 调用新工具。维护者以真实 Run ID 执行 `delivery verify music pulse-001 "$RUN_ID"`。核验开始时间、主体、会话、刷新顺序、精确调用来源、输入、输出和 OI 回执后才记 active。status 可由原申请号查到历史、当前版本和正在执行的请求，回执索引包含 OIS 调用号、计划号和 RA 运行记录。每个版本的一次批准只适用于对应配置与基线。

<a id="supervision"></a>

## 按版本授权自动发布和持续探测

站点维护者在 review 前，将下面的 `supervision` 放在 `iterations.music` 内，与 `probes` 同级。例子使用独立的 RA 验收 Agent，判断依据来自部署者准备的固定探针。每版仍需给出独立的输入和预期对象。周期检查会重复调用这个 Action，仅允许无外部副作用、可安全重复运行的操作。

```json
{
  "supervision": {
    "1.0.0": {"interval_seconds": 300, "failures": 3, "on_failure": "pause", "run_timeout_seconds": 180},
    "2.0.0": {"interval_seconds": 300, "failures": 3, "on_failure": "rollback", "run_timeout_seconds": 180}
  }
}
```

启用 RA 时不要配置 `ra.session`。授权前准备一个空授权的专用验收 Agent。验收时该 Agent 只能选中本次受管工具，不应具备其它业务授权。管理器每次新建只选择此 Service、无工作区的 Session，送出一次验收事件。模型使用管理器提供的动作名和检查输入，不接收期望答案。每次验收可能产生模型费用，超时只停止等待，不保证已启动的 Run 停止。未启用 RA 时删除 `run_timeout_seconds`，仅核验 OI 的实际业务结果。

使用上文的 delivery 命令。先 review，读 source，确认维护参数、平台、探针与回退版本。在目标机独立核准精确 URL 与 SHA-256 后，**选择一次** `schedule`，普通的 `approve` 仍是手动发布。管理器需有对应的独立环境凭据和可用的 artifacts 服务。

```sh
delivery review music pulse-001
delivery source music pulse-001
delivery schedule music pulse-001 "$FINGERPRINT"
delivery status music pulse-001
```

由进程管理器运行 `python3 -B devops.py --state /srv/ops serve` 即可推进。另有 `python3 -B devops.py --state /srv/ops supervise`，它只扫描一次到期项，返回这次处理的申请和阶段。进程未运行时不会自行唤醒，重启后从管理日志读取状态。站点写入使用同一把独占锁，若显示 executor_busy，待锁释放后先查 status。管理器不会代替用户审查源码、下放发布权限或改变 OIC 信任。

| 阶段 | 行为与检查 |
| --- | --- |
| queued | 检查原始批准指纹、目标代次、配置、工件和现有基线。沿用既有 Registry、OIC 和授权路径。申请卷后续改动不能替换已审包 |
| in_flight | 写入意图后再做变更。进程在执行中消失，接手进程会暂停，避免再次发布、授权、派发模型请求或回退 |
| verifying | 仅查询已经登记的 Run，核对 Agent、新 Session、事件、投递、刷新、单次实际工具调用、来源、结果及 OI 回执。10 到 3600 秒可选。已登记 Run 在重启后不重复投递 |
| monitoring | 每 5 到 86400 秒核对目标身份、安装版本、服务状态、有效成员授权和独立业务结果。成功将连续错误次数归零。仅业务返回与预期不符累计 2 到 20 次时触发指定策略 |
| paused | 无健康可用基线、策略设为 pause、身份或配置变化、网络和执行结果不明、超时等会暂停。保留最后一次检查时间、调用号、结果摘要和原因 |
| finished | 持续检查触发回退后终止本版任务。若前版曾有生效中的自动维护授权且依旧有效，恢复后重新验收再监测。未授权前版保留其原有手动验收流程 |

每次升版都独立授权。申请指纹包括该版本的维护策略，增加未来版本的策略不会扩大当前权力。初次发布就不符合独立样例时仍走原有立即回退或停用流程，`on_failure` 只约束上线后的业务退化。常态检查不重复唤醒模型。运行中的健康记录只保留最近一次观测，切换、暂停、回退、消费等事件进历史。

执行 `delivery disarm music pulse-001 "$FINGERPRINT"` 可停止后续自动操作。撤销已生效的 RA 成员授权时同步停止自动维护。没有开始的申请还可以 reject。已经送出的请求要查目标实际结果，disarm 不会撤销已发生的操作。暂停不能由重复 schedule 解除。先核对现场，再 disarm 转人工处理。项目成员用 `one-app status` 读取受限回执中的 `supervision`，通过 phase、failures、checked_at、reason 了解状态。管理端在 status 中另有检查依据和原始操作号。只产生操作记录，不写入项目笔记。

### 隔离复验

`tests/iteration_e2e.py --supervised` 在 Windows 启动常驻管理器。指定 `LOOM_OI_BIN` 与已构建 Registry 的 `LOOM_REGISTRY_APP`，并确保 PATH 中有 python3。Linux 使用专用、可丢弃且已导入发行镜像的 Docker 实例运行以下命令。

```sh
python3 -B tests/run_iteration.py --supervised --lock "$DELIVERY/release.lock.json" \
  --harness ../loom-remote-agent/tests/harness.py --one-app ../loom-one/deploy/one_app.py \
  --registry "$BUILT_REGISTRY/app.yaml"
```

生成两个受控应用版本，每版分别批准一次。第二版初次验收合格后触发运行中结果错误，核对连续两次失败才回退、恢复首版后在新会话再次实调、撤权后监测解除。Linux 的数据库、Redis、Registry、OIC、OIS、RA 与 Core 使用真实进程，模型、业务输入和故障采用测试夹具。测试不读取生产账户，也不代表站点已经启用这套策略。

## 拒绝、撤权和恢复

- 开始发布前可用 `delivery reject music pulse-001 "$FINGERPRINT"`。断线后先查 status。原申请再次 run 时按同一发布坐标和目标现状接续。授权或来源变化时暂停。未知的业务副作用无法通过此流程消除，禁止配置带副作用的验收样例。
- 新版返回的对象与站点预期不同，会自动回退并复测上一版。初版不合格就停止。网络、发布权限或就绪状态不明时保留暂停点，先查实现场。对已安装的指定版本可执行 `delivery rollback music pulse-001 "$FINGERPRINT"`。回退同样要求保留旧版取件路径与目标信任。它不会删除 Registry 历史，不会重新发放已撤回的 Agent 授权。
- `delivery revoke music pulse-001` 撤销该 Agent 的受管成员并复读。它与目标机停止实例、撤销业务身份及撤销 Registry 信任的作用范围不同。真实受众权限应由各系统分别管理。
- 同一站点只允许一个受保护的状态目录和一个管理器执行者。不要让另一条配置或旧的通用部署同时管理相同实例。每个目标的审批独立。示例联测用两个本机 OIC 进程，不代表两台物理设备实测。

## 把第二台电脑的验收结果记到原申请

管理员可将独立设备和可公开的、无副作用的验收样本一起列入该版本的审批。下例为第二版指定 Windows 验收设备。只登记 `platform` 和 `arch` 时仅发布对应的 Registry 坐标。需要登记实测时同时填写 `device` 和 `probe`，设备 ID 来自目标 OIC。变更设备、样本或预期结果都要重新审查。

```json
{
  "also_publish": {
    "2.0.0": [{
      "platform": "windows",
      "arch": "amd64",
      "device": "travel-win",
      "probe": {
        "input": {"timestamps": [17, 22, 51, 56]},
        "expected": {"intervals": [5, 29, 5], "max_interval": 29, "total_ms": 39}
      }
    }]
  }
}
```

1. 主站已经完成本版验收、申请状态为 `active` 且没有待切换版本时，在管理端执行 `delivery device-check music r2 travel-win`。这会核对审批和附加平台的 Registry 发布记录，生成绑定当前部署批次的验收号。重复查询同一设备返回同一计划。计划包含验收输入，预期结果留在管理端。
2. 管理员通过事先配对的专用验收通道将计划交给设备操作员。核对本机批准的包摘要、动作和样本后，在设备上用 `oic doctor` 检查设备 ID，用 `oic inspect` 核实 Registry 来源、名称、版本、取件 URL 和 SHA-256，再用 `oic test` 对同一实例实际执行样本。确认操作系统、架构、动作和返回结果。只有管理员独立核实通道对端及本次执行后才登记，不能将项目目录中的自述或未核实的远端 JSON 当作设备证明。
3. 将实测回包从该通道送入管理端 `delivery record-device music r2 -` 的标准输入。回包使用计划的全部字段，设备和包字段填现场所见，另加 `result` 对象，大小上限 64 KiB。管理器逐项比对验收号、申请、审批指纹、设备、平台、架构、Registry 来源、发布者、包、版本、摘要、动作、输入及结果。主站已切版、撤权或处于过渡期时不接收。回退恢复同一版后需要新验收号，旧回包不能复用。
4. 用 `delivery status music r2` 查 `request.history` 内的 `operator_device_receipt`。事件保留本机管理员身份 `@local`、登记时间、部署批次、测量内容和规范化 JSON 的 SHA-256。重复登记相同结果返回原回执，变更内容被拒绝。此记录说明管理员验收了这份结果，无法证明实体设备身份或后续运行状态。它不改变主站部署或 RA 授权，也不写入实验容器的主站回执。之后主站回退，记录仍归第二版原申请所有。

## 隔离复测

已有 Kit 锁与本机镜像、RA 夹具、One 的 one_app.py 和已构建的 Linux Registry 目录时，在 DevOps 仓根运行下面的命令。若隔离镜像缺少 psycopg，按[运行说明](running.md)准备离线依赖并附加 `--wheelhouse` 参数。测试自己生成三版无外发程序，不会读取站点状态。真实 OIS、Registry、OIC、RA、Core、Redis、PostgreSQL 参与，模型和人工作出审批决定的部分为测试输入。

```sh
python3 -B tests/run_iteration.py --lock "$LOCK" --harness "$HARNESS" \
  --one-app "$ONE_APP" --registry "$REGISTRY_DIR/app.yaml"
```

直接在隔离开发环境使用 `LOOM_OI_BIN` 和 `LOOM_REGISTRY_APP` 指定本机二进制目录以及打好包的 Registry 清单，运行 `python -B tests/iteration_e2e.py`。环境需要 python3 可执行文件以及同级 One 仓，或用 ONE_LAB_PATH 指向含 one_app.py 的目录。加 `--local-ra` 时还需要 RA 测试夹具及本机 loom-harness，用于测真实授权、指定会话选择与撤权。完整 Core 调用用上面的隔离容器入口。

### 用 One 的实际申请在第二台电脑核验

已核准两个实际申请后，可给 Linux 测试命令添加 `--provider-file "$PRIVATE_PROVIDER"`，用专用 DeepSeek 账户验证第二版首次进入新会话。只启用一次真实推理流程，每次启动最多向固定提供方发出 7 次计费请求。参与测试的程序和样本必须已获准发送给该提供方。Linux 操作者要能为临时套接字指定测试 UID 10001。只给测试进程挂载这个受限推理入口，模型服务配置文件保留在容器外。应用不能由此取得提供方凭据。其余轮次用确定性响应，便于重复触发故障。真实模型没调用工具、重复调用、未走 Core 或测量值不符都会导致该次验收失败。

在独立测试站，由 One 产生 `rhythm-use` 的 r1、r2 两个申请。第一个版本返回相邻毫秒间隔和最大间隔，第二个版本增加 total_ms。管理员检查源码和 ZIP 后，在上面的容器命令中增加 `--requests "$PROJECTS" --first-sha "$SHA1" --second-sha "$SHA2"`。只复制已核准的两个申请及对应文件。错误第三版由测试构造，原项目不变。

Windows 实机验证还需给 Linux 命令加 `--travel-dir "$PRIVATE" --relay "$OI/scripts/e2e/replica_ra.py"`，将完整命令保存为可从 SSH 运行的脚本。PRIVATE 是测试操作者独占的空目录，权限 0700，路径使用绝对路径。双机验收只转发临时 Registry 读入口和产物入口。临时只读身份只在这次测试中有效。确认包可在本机执行后，在 Windows 运行以下命令，替换 REMOTE、PRIVATE 和 RUNNER。

~~~sh
python -B tests/travel_device.py --oic OIC.exe --sha SHA2 -- ssh -T -o ExitOnForwardFailure=yes -L 127.0.0.1:39680:PRIVATE/relay/ois-registry.sock -L 127.0.0.1:39681:PRIVATE/relay/ois-package.sock REMOTE RUNNER
~~~

客户端使用临时 Python 环境和空 OIC 目录，不读取个人配置。在干净环境按 Registry 标识和 SHA-256 校验来源，实调 `measure([17,22,51,56])` 应得到间隔 5、29、5 和总时长 39。Linux 测试管理器用同一份返回结果登记两次，核对原申请只增加一份管理员回执，Windows 核对返回的验收号和摘要。Linux 端继续核对坏版本回退、人工回退和撤权，检查测量记录仍在第二版。测试使用临时状态目录，运行结束后仅保留操作者保存的日志。使用者仍需分别授权两台设备。
