# 安装和运行

站点管理器使用 Python 3.10 及以上、psycopg 3 和 PostgreSQL（已验证 17.12）。采用 YAML 文本的清单额外需要 PyYAML 6。容器任务需要已授权的 Docker 和 Compose v2。部署源、执行目录、管理口令、用户数据与安装包分别保管。

[站点网络接入](network-providers.md)说明域名、反向代理、负载均衡和离线 FRPS 如何配合。未配置入口时仍可独立发布。参见 [Polaris-B 公网验收记录](polaris-b-verification.md)。

## 浏览器登录

管理台用站点凭据换取独立会话。管理 API 和 OIC 原来的 Bearer 调用方式保持不变。管理台应使用独立域名和 HTTPS，开发时可使用浏览器信任的本机回环地址。反向代理需保留原始 Host（使用非默认端口时包含端口）、Origin、Authorization、X-Loom-Console、Cookie 和 Set-Cookie。管理台的 `/` 与 `/v1/call` 必须同源。不要在代理日志中记录凭据、Cookie 或请求正文。

会话使用 `__Host-loom_devops` Cookie，设置 Secure、HttpOnly、SameSite=Strict 与 Path=/。站点 PostgreSQL 日志按随机会话标识的摘要保存身份、来源、凭据校验值及固定失效时间。登录不会把管理凭据复写到数据库。每个请求重新核对凭据和现行权限。退出只撤销当前浏览器会话，过期记录在访问或后续登录时清理。服务器重启或入口副本切换无需重新登录。

## 取包

在构建机运行 `python -B release.py dist/v1`，得到 `manager.zip`、`loom-devops.zip` 和 `SHA256SUMS`。先从信任的交付通道核验摘要。管理器解压到自己的程序目录，单独的 OIC 取得第二个包。应用包只带三份文件，不带站点配置、密钥、Docker 接口或执行器。无需 Agent 也能管理站点。

## 准备管理库

在管理器的 Python 虚拟环境中执行 `python3 -m pip install -r requirements.txt`。只运行 OIApp 的设备无需连接数据库。可复用现有 PostgreSQL 实例。由数据库管理员在 psql 中确认名称未占用后创建专用角色和库。

```sql
CREATE ROLE loom_devops LOGIN CONNECTION LIMIT 8;
\password loom_devops
CREATE DATABASE loom_devops OWNER loom_devops ENCODING 'UTF8' TEMPLATE template0;
REVOKE CONNECT ON DATABASE loom_devops FROM PUBLIC;
GRANT CONNECT ON DATABASE loom_devops TO loom_devops;
```

通过站点的机密配置为管理器、本机 CLI 和 Kit 交接进程注入 `LOOM_DEVOPS_DATABASE_URL`，指向上述库的可写主节点。连接串形如 `postgresql://loom_devops@db-host:5432/loom_devops`，密码可由该账户的 libpq 密码文件提供。使用直连或会话池，执行锁要求同一数据库会话。不要把连接串写进部署源、site.json、OIApp 或工作区。

一个 `serve` 进程使用一个后台连接和至多四个并发 HTTP 连接，余下三个名额可供 CLI 和运维使用。若维护会停掉同一 PostgreSQL 实例，需提前把管理库放到独立实例，或停用管理器走独立离线恢复流程。同一实例分库无法隔离停库。

### 新站点

```sh
python3 -B devops.py --state /srv/ops/state init
python3 -B devops.py pin /srv/ops/sources/demo-v1
python3 -B devops.py --state /srv/ops/state call discover '{}'
python3 -B devops.py --state /srv/ops/state serve --port 8850
```

`init` 创建 `loom_devops` 模式和表，在管理库登记站点，将其标识写入 `site.id` 并创建初始 `site.json`。仅站点维护者可写该目录。本机 CLI 以站点管理员执行。在目标机回环地址 127.0.0.1:8850 使用 Web 或经专用隧道访问。服务在后台受理作业和探针。由站点的进程管理器拉起 `serve` 并监测进程退出。没有常驻服务时，本地执行用 `call ACTION 'JSON' --wait` 或在受理后运行 `drain`。不应将管理口令或服务端口开放给通用工作区。

### 从 SQLite 站点迁移

停止原管理器和所有 CLI 写入，备份完整站点目录，核对未完成的操作。保留原 `site.json` 和 `manager.sqlite`，配置好新库后直接导入，跳过 `init`。

```sh
python3 -B devops.py --state /srv/ops/state import-sqlite
python3 -B devops.py --state /srv/ops/state call discover '{}'
```

导入器只读打开旧库，检查完整性，按原顺序在一个事务中写入全部记录。提交后才发布 `site.id`。已绑定站点拒绝重复导入。核对输出条数、项目、最近发布和待处理操作，再启动 `serve`。切换后所有新写入仅保存在 PostgreSQL。切换前可恢复原目录和程序，切换后需先对账，直接启用旧库会丢失新增记录。

备份时暂停管理器和本机写入，配套保存管理库的一致性备份、站点目录和受管应用数据。恢复时核对 `site.id` 和部署现场，禁止用 `init` 替代丢失的标识。暂时不可用时管理 API 返回 503，恢复后按原请求号查询已提交操作，外部结果未知时先核对现场。

## 登记一个固定版本

以下为示例站点。部署源是专用只读目录，内含下面的 `deploy/deployment.yaml`，无工作卷和密钥。执行 `pin` 计算整个源目录的摘要，填入 `digest`。准备本机已有的 nginx:1.28-alpine，用 Docker inspect 返回的完整镜像 ID 填入 `pins`。示例中的环境变量指向一枚仅具有查询权限的站点凭据，至少 24 字节，交由进程管理器注入。

```json
{
  "version": 1,
  "sources": {"demo": {"project":"site", "current":"r1",
    "revisions":{"r1":{"path":"/srv/ops/sources/demo-v1","digest":"REPLACE_TREE_DIGEST"}}}},
  "pins": {"nginx:1.28-alpine":"sha256:REPLACE_WITH_IMAGE_ID"},
  "environments":{"local":{"slots":{"www":{"project":"site","units":{
    "web":{"provider":"docker","port":28181,"container_port":80,"url":"http://127.0.0.1:28181/"}
  }}}}},
  "grants":{"reader":{"token_env":"SITE_READER","projects":["site"],"environments":["local"],
    "deployments":["*"],"actions":["discover","status","history","get_operation"],"audit":["others"]}}
}
```

```json
{
  "version":1, "project":"site",
  "artifacts":{"nginx":{"kind":"image","source":"offline","image":"nginx","version":"1.28-alpine"}},
  "units":{"web":{"provider":"docker","artifact":"nginx"}},
  "maintenance":{"on_failure":"rollback"}
}
```

先预检后确认。预检结果显示目标、影响、依赖和计划号。下例用 Linux 站点本机执行，每次须填入刚核对的计划号。

```sh
ops() { python3 -B devops.py --state /srv/ops/state call "$@"; }
ops preflight '{"action":"save_project","input":{"mode":"create","project":"site","source":"demo"}}'
ops save_project '{"plan_ref":"REPLACE_A","confirm":true}' --wait
ops preflight '{"action":"publish","input":{"project":"site","revision":"r1","environment":"local","name":"www"}}'
ops publish '{"plan_ref":"REPLACE_B","confirm":true}' --wait
ops get_operation '{"plan_ref":"REPLACE_B"}'
```

同一个计划只能生成一次操作。断线先查 `get_operation`。值为 `unknown` 时需要核对真实设备和目标版本，禁止直接重放有副作用的变更。旧版可恢复且站点指纹未变化时，维护者可在独占执行权下运行 `python3 -B devops.py --state /srv/ops/state recover OPERATION_ID` 尝试恢复已受影响的副本。失败时暂停。普通单容器替换可能短暂停机。Kit 的组合部署使用独立的入口、多个命名副本和每个副本自己的健康地址。

如果 `unknown` 操作的 `recovery` 为 `verification_failed`，且该操作属于 `publish / deploy / rollback`，维护者已独立核对现场后，可运行 `python3 -B devops.py --state <state-dir> abandon OPERATION_ID` 取得该操作当前状态的指纹，再用同一命令传入指纹确认。该命令只把这一条操作改为终态 `failed`，不改 deployment/release 记录，不调用 `release_unused`，不代替恢复，也不放宽 `unexpected_package`、`wrong_image` 或来源快照校验；GitHub 目录槽位仍由后续正常发布或删除流程处理。之后可更新 slot 的 `adoption` 元数据（已安装包 SHA-256 与实例 revision），并通过正常 DevOps 发布或部署完成 forward adoption；本机 provider 会重新核对包摘要、实例身份、不可变来源树摘要和未变化的 binding 指纹。

## 发布应用

从 One 的项目卷提交应用时，参见[从开发申请到 Registry、OIC 与 RA 验收](iteration.md)。站点本机用 `devops.py iteration` 复核原包、绑定批准指纹、验证业务结果和处理回退。下面的离线配置也可继续用于已有项目。

站点配置把每个 `provider=oic` 单元绑定到唯一的 OIS、通道、设备、包名、实例、导出动作 及获准的版本。使用 `source=offline` 时，项目的 `kind=oiapp` 制品把 `version` 填为 64 位小写 ZIP SHA-256，`package` 填入对应包名。单元配置示例如下。

```json
{
  "provider":"oic","url":"https://oi.example.org","token_env":"STUDIO_APP_MANAGER",
  "channel":"studio","host":"studio","package":"rhythm-use","instance":"meter",
  "exports":{"actions":["measure"]},
  "releases":{"REPLACE_SHA256":"/approved/rhythm-use.zip"}
}
```

1. 源文件由目标 OIC 读取。先核对制品和代码，目标机通过本机信任配置批准具体来源和摘要。DevOps 没有更改该信任表的接口。
2. OIS 授予独立部署者 `oic-studio` 所需的管理成员，另通过 `instance_grants` 指定业务实例和动作白名单。管理器只向指定的 `channel / oic / action` 发起请求。发布需要清单声明、目标信任、管理权限和可发布范围同时满足。

OIC Bundle 使用同一审批边界，但 `package` 必须写成 `bundle:<code>`。此时站点额外提供 `bundle_packages`（完整成员包列表）和 `inputs`（Bundle 自身声明的初始化输入）；`instance` 与 `service` 只描述 Bundle 清单直接声明的管理实例，不得把托管子实例伪装成独立部署单元。`plan_install` 不接收单包的 `instance` 或 `service` 覆盖。

通过 Registry 分发的单元还会按当前制品摘要登记 `registry_releases`。如需在 `check_updates` 中查看已发布版本，在同一单元配置中增加只读 `registry_read`。端点必须与来源登记一致，`token_env` 只引用具有 `list_versions` 查询权限的独立环境变量，不填写令牌值；可选 `ois_id` 用于固定预期管理实例，`ca_file` 和 `timeout_seconds` 分别用于私有 CA 与查询超时。

```json
{
  "registry_releases":{
    "REPLACE_CURRENT_SHA256":{
      "name":"registry","package":"rhythm-use","publisher":"team",
      "endpoint":"https://registry.example.org",
      "instance_ref":"REPLACE_INSTANCE_REF","instance_id":"REPLACE_OIS_ID"
    }
  },
  "registry_read":{
    "url":"https://registry.example.org",
    "token_env":"STUDIO_REGISTRY_READ",
    "channel":"studio"
  }
}
```

查询先由目标 OIC 读取主机平台和架构，再以 Registry 只读身份调用 `list_versions`。结果仅作为 `check_updates` 组件行的信息性候选；当前、已批准、弃用、来源不符或元数据无效的版本不会冒充站点候选，也不会触发安装。查询失败只记录在 `registry.conditions`，不改变站点候选的稳定性判断。来源缺失、只读身份未配置、来源不匹配、权限拒绝、连接失败、目标不可用、响应无效、无候选、候选弃用及结果截断都有独立条件码。

同一台机器上的既有 OIC 也可使用 `local` 绑定，由 Manager 通过受控的本机 CLI 操作；CLI 可以由部署包装为受审计的 `docker exec`，但站点仍须使用 Host、channel、包、实例和不可变制品的精确绑定。首次接入已安装包时必须给单元配置 `adoption: {"sha256":"…","revision":"…"}`，且首次 `apply` 的制品目录摘要、包来源、实例 owner 和实时 revision 全部一致。它只登记现有状态，不会补写 Service、改配置或重启实例；未显式配置或任一指纹不符都会拒绝。已有接收记录时，只有 `adoption` 与现场包摘要、实例 revision 和不可变来源树摘要完全一致，且 binding 指纹未变化，才允许通过正常 DevOps 操作重新登记。之后通过同一站点版本升级，不得手工编辑 OIC 或 Manager 的接收记录。

本机 Bundle 使用相同 `local` 绑定与 adoption 机制，`releases` 指向 `bundle.yaml`。升级仍以 `upgrade_instances` 审批整个受影响集合，但只停止 Bundle 声明的 local 管理实例，由其正常释放托管子实例，绝不单独停止 `manager:*` 子实例。当前本机 Bundle 支持 apply/probe/start/stop/restart；卸载继续走人工审核的 Workspace 交接，避免把业务工作区误当普通包删除。

Bundle 升级先核对 dry-run 的成员包和全部待停实例。站点必须用 `upgrade_instances` 明确批准这次计划允许停止的管理实例及托管子实例；出现任何额外实例都会在停止前拒绝。卸载只移除 Bundle 管理实例和 Bundle 记录，OIC 保留成员包及工作区文件，不递归删除业务数据。离线 Bundle 暂不支持 `registry_releases`，以免把 Bundle 审批与子包 Registry 来源混为一谈。
3. 安装时绑定预检返回的计划并核对实例。升级先预览，独占包和对应实例才可切换。完成后重新读取版本、就绪、登记与发布状态。旧版和新版记录需同时保留，撤销上版授权后无法再回滚到它。
4. 独立消费者取得业务授权并刷新服务目录后再调用，管理授权与业务授权分开。One 沙箱生成的项目仍需上述交接。示例见 [OIS 与 OIC 实测](../tests/oi_release.py)。

## 登记服务来源

`discover` 与 `status` 为 Compose 子服务和 OIApp 单元返回 `unit_versions`，每项带 `kind`（`compose` / `oiapp` / `bundle`）、不可变 `digest`、清单里的包 `version`，以及 `repository`、`commit` 和 `provenance_status`。部署自身的 `version` 是发布快照，不是子服务版本；子服务行绝不回退到它。

仓库与提交来自站点登记，并按不可变制品摘要绑定：Compose 用镜像 ID（`sha256:…`），OIApp 用 ZIP SHA-256。用 `devops.py` 登记：

```sh
python3 -B devops.py --state /srv/ops/state provenance <project> records.json --verify-github
```

`records.json` 以单元名为键，每项含 `digest`、`repository`（GitHub HTTPS 仓库 URL）、可选 `commit`（40 位提交）、`version`、`source_path`、`package_sha256`（OIC 自身包摘要，用于与运行实例交叉核对）与 `note`（部署补丁、平台内置制品等必要说明）。命令要求无 pending 操作，且每个 `digest` 必须属于该项目当前运行中的 release；`--verify-github` 还会通过公开 GitHub API 核对提交号，任何不一致都拒绝写入。同一摘要只能登记一次相同内容，重新登记不同内容会报 `provenance_conflict`。

OIApp 单元另带 `host`/`channel`，用于区分同一包名在不同 OIC 上的实例；Bundle 标 `kind=bundle` 并附 `members`，不当作单个 OIApp。清单缺少版本时留空，绝不把摘要填进 `version`。详情页按当前服务过滤 `unit_versions`；同一仓库内的多个 OIApp 仍各有一条独立记录，不要在单服务详情里混合展示其他单元。

状态含义：`verified` 为仓库与提交均已绑定该摘要；`partial` 为只有仓库（例如仅由镜像标签证明来源的第三方镜像），界面显示“无源码提交”；`unverified` 为尚未登记，界面显示“未溯源”。无法核实的归属不要猜测，先补齐仓库迭代记录再登记。

## 组合、维护与限制

- 已接管的 Compose 组合需要调整环境或服务名时，使用同一 bundle 的
  `python3 -B bundle.py --state /srv/ops/state --bundle /srv/ops/bundle --expect <rollout-sha256> --project <project> --environment <environment> --name <slot> --rehome`。
  该命令只移动站点配置和 deployment 记录，不启动、停止或重建容器；要求目标空位、无 pending、
  来源为 `compose`、旧位置标记 `adopt_only`，且 bundle 的服务序列和状态标记与当前 release 完全一致。
- [One 集群工具](https://github.com/wyw-ai/loom-oi-server-kit/tree/main/deploy/one-cluster) 负责引导、锁定、入口和业务验收。初次接管检查 6 个实际副本和发布清单。普通滚动只切换声明内的服务。对单写实例的替换另走 Kit 停写、加密备份、重启、健康复核和 `import_maintenance`。该交接注销跨检查点的普通回滚，旧数据要走离线恢复。
- 同站点使用 PostgreSQL 执行锁和本机目录锁，数据库断开时本地锁仍保护正在运行的操作。跨主机接管需另行核对现场。源与站点配置必须由维护者保护。原生程序、专用沙盒、外部备份和构建可由受信任的站点适配器实现。依赖匹配和配额检查已实现，通用桌面供应、跨机租约和所有上游自动升级尚未验收。
- `set_policy` 配合 slot 中的 `monitor` 执行周期检查。监测身份单独授权，连续失败达到阈值、策略允许且有健康前版时才能自动回退。窗口为 UTC 小时。维护作业同样保留受理与执行记录。只允许清理预检列出且已失去引用的受管制品。
- 既有部署可在 `publish` 预检中传 `components`，只构建和应用选定单元。未选单元保留上一发布的不可变制品或镜像摘要；混合发布记录选择范围，后续状态、回滚和溯源仍使用同一发布记录。组件顺序、单元配置、来源、共享制品绑定或 Compose 端点变化时拒绝子集发布，要求完整交接。
- `auto_update` 为组件列表时，周期维护只为有站点候选差异且稳定的已列组件创建子集 `publish`。未列或被阻塞的组件不构建、不替换、不重启；Registry 信息性候选永不自动安装。保留 `project` 哨兵时仍按旧语义创建整 deployment 发布。
- 将 `LOOM_DEVOPS_DATABASE_URL` 指向一次性测试库，临时目录清理后测试记录仍留在库中。用 `python -B -m unittest discover -s tests` 验证计划、审批、恢复、依赖、包和交接边界。用 `python -B tests/oi_e2e.py` 验证单实例的五组动作授权，`LOOM_OI_BIN` 指向 OIS/OIC 二进制目录。Linux 的 `tests/rolling_linux.py` 在独立的 Compose 项目模拟第二副本故障。包联测仅在无外网、非特权、一次性 Linux 容器运行。不要对在线站点执行故障注入。

### 验收 One 开发的两个应用版本

在隔离 Linux 机器预装初装锁里的镜像并审核两个包的实现。若运行镜像未带 psycopg，在相同 Linux 架构和 Python 版本的构建环境执行 `python3 -m pip download --only-binary=:all: -r requirements.txt -d /path/to/wheels`，给下方命令追加 `--wheelhouse /path/to/wheels`。容器内使用 pip 离线安装。以下命令只使用本机 Docker，测试目录和 RA 测试夹具须可供容器内普通用户读取。提供 `rhythm-use` 的首版和增加总时长的第二版，分别核准 ZIP 的 SHA-256。测试入口只挂载选定的测试代码和两个包，不挂载实际站点。

~~~sh
python3 -B tests/run_iteration.py --lock "$DELIVERY/release.lock.json" \
  --harness ../loom-remote-agent/tests/harness.py \
  --first "$V1" --first-sha "$V1_SHA" --second "$V2" --second-sha "$V2_SHA"
~~~

测试新建只含回环接口的一次性环境。DevOps 通过 OIC 计划和安装。RA 等待目录发现，仅为测试 Agent 授予 measure 成员。新 Session 刷新后通过 Code Mode、Core、OIS 和目标 OIC 执行。验证旧会话没有自动增加实例选择、OIC 重启、升级后新结果、回退后换 RA 目录重试、撤权后停止披露，最后停用并卸载。使用真实 PG、Redis、RA 和 OI。模型用预设请求保证断言可复现，授权由夹具中的测试管理员执行。此用例不会向真实站点授予安装或管理权。
