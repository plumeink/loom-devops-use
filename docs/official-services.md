# 官方服务目录

管理台的「发现服务」展示 [manager/catalog.py](../manager/catalog.py) 中的 18 个条目。目录随管理器发行，不从网络取索引。它给出名称、用途与准备条件。实际可部署的版本、依赖、运行位置和权限取自当前站点。下列标识可复制到来源的 `official` 字段。

| 分类 | 服务与标识 |
| --- | --- |
| Loom 平台 | Remote Agent `ra`、OI Server `ois`、OI Client `oic`、Loom DevOps `devops`、OI Registry `registry` |
| 个人空间与协作 | Loom One `one`、Loom Chat `chat`、Memory Use `memory`、3D Scene `scene` |
| 扩展服务 | Magpie `magpie`、Diagram Use `diagram` |
| 数据与文件 | PostgreSQL `postgres`、Redis `redis`、AList `alist` |
| 网络入口 | Nginx `nginx`、Caddy `caddy`、FRP 服务端 `frps`、FRP 客户端 `frpc` |

## 站点准备

1. 选择已经审核的发行包。管理器按[项目接入约定](spec/reference/projects.md)读取固定快照。首次登记默认读取 `deploy/deployment.yaml`，已登记项目使用其登记的清单。应用包交给目标 OIC，主机或容器的运行配置由站点提供。已有 Kit 组合仍需按原流程完成安装和接管，不把内部成员拆成独立部署。
2. 在 `site.json` 的对应来源中增加 `official`。保留原有 `project`、`current`、`revisions` 及其他字段。例如，核对过的 `ra-src` 可设置 `sources.ra-src.official = "ra"`。已有的 `ois-src` 和 `devops-src` 同理分别标为 `ois` 和 `devops`。无需修改运行中的容器或重新发布。自定义项目名和来源名可以任意取，GitHub 网页导入的项目不能自行声明官方身份。未知标识不进入目录。
3. 为目标环境配置属于该项目的空闲位置、运行适配、探针和默认依赖绑定。站点首次配置数据库可使用 [PostgreSQL 和 Redis 模板](data-services.md)。确认位置未标记为 `adopt_only`，环境在线且未被接管。已有部署请沿用原位置。仅有宿主机进程、镜像、GitHub 地址或通用空闲资源无法直接运行一个未知配置的服务。
4. 操作者需要对应的来源、项目、环境、部署范围，以及 `discover`、`status`、`preflight`、`get_operation`、`build`、`deploy` 和 `publish` 权限与发布审批权。首次登记还需 `save_project` 权限与审批权。启动已有服务复用 `change_runtime` 的 `start` 意图和审批流程。需要单独核准制品摘要的项目仍按常规方式构建和安装。
5. 在管理台刷新，按[发现服务](console.md#发现服务)核对结果。对外开放端口或域名需另外配置和授权。特别是公网入口服务，须先确认监听地址、证书与现有线路互不冲突。

## 一键部署 OI Registry 和 Loom Chat

站点准备一次后，在「我的服务 → 发现服务 → 可拉起」选择当前环境，点击「一键拉起」并确认。首次发布自动登记项目、核对固定版本、安装到现有 OIC、启动实例、通过 OIS 实调查询。完成后可在「已接入」查看、停启与检查。没有准备发布位置、权限或发行包的站点仍显示接入条件。

### 准备发行包和运行位置

以下命令在安装了管理器的机器上执行，示例使用同一台已连入 OIS 的 Linux OIC。站点提供已批准的 OI 平台发行包中 `apps/registry` 目录、固定提交的 `loom-chat` 源码、Python 3.10 以上和可访问的 OIS。分别用真实发布版本、OIC 的 Host 和通道标识替换示例值。使用自签站点 CA 时传 `--ca-file`，仅回环测试可用 HTTP。

```bash
common=(--environment lab --host lab --channel lab --ois https://ois.example.org
        --oic /opt/ops/oic --config /opt/ops/oic.yaml --user ops
        --receipt-dir /srv/devops/state/receipts)
python3 -B -m providers.official_apps registry "${common[@]}" \
  --out /opt/catalog/registry-v1 --revision v1 --payload /opt/oi/apps/registry \
  --data-dir /opt/ops/state/registry --publisher team --artifact-origin http://127.0.0.1:8851
python3 -B -m providers.official_apps chat "${common[@]}" \
  --out /opt/catalog/chat-v1 --revision v1 --payload /opt/src/loom-chat \
  --data-dir /opt/ops/state/chat --chat-token-file /opt/ops/private/chat.token \
  --issuer lab --subject one --port 7841
```

- 管理器保管来源快照、安装回执和站点配置。每次生成使用新目录，保持发行文件不可写。若管理器和 OIC 使用不同账号，给 OIC 用户只读遍历输出目录、读取 `source/package` 和执行 Registry 二进制的权限。管理器以指定的非 root 用户运行本机 CLI。Windows 和同账户启动时省略 `--user`。
- 业务数据目录归 OIC 用户且仅其可写。Chat 的独立令牌文件夹需事先创建，文件不存在时生成随机令牌。将令牌文件交给 OIC 用户独占读取，放在源码、数据备份和安装回执之外。Chat 使用回环端口，适配器和 HTTP 服务随同一实例启停，聊天记录在 `chat.sqlite`，补读位置和视图锁单独保存。发布 11 个操作和 `message_received` 事件。一个实例固定绑定一个 Actor。
- Registry 始终提供 6 个查询操作。仅在同时指定发布者和可访问的制品源时额外为同一实例生成独立写授权，用于发布包和组合。可调用的动作仍受清单的 `exports.actions` 限制。上例使用同机 [DevOps 制品服务](iteration.md) 的回环端口，跨机交付需选择目标设备可访问的受信 HTTPS 地址。索引持久化在 `releases.json`。目录启动不自动发布项目，也不授予设备安装权。

### 接入站点

1. 核对各 `ois.patch.json` 的 `instance_grants`，按通道、实例和调用身份逐项合并到 OIS 配置，避免重复。OIS 的每个进程都需单独配置相同的凭据引用和对应的非空值。管理器仅需查询身份 `LOOM_REGISTRY_SERVICE` 和绑定身份 `LOOM_CHAT_SERVICE`。发布身份 `LOOM_REGISTRY_PUBLISH` 独立保管。凭据值不写入清单和管理台。Chat 的本地令牌与 OIS 身份分开。
2. 备份站点后合并各自 `site.patch.json` 中的 `sources` 与相应环境的 `slots` 条目，不替换其他条目。仅给预期操作者增加项目和来源的可见范围，按上节授权发布。模板固定目标 Host、通道、包、单一实例和数据目录，不能自动接管外部同名实例。官方包不依赖 Registry 引导自身。
3. 确认发布后查看 OIS 的 `registry.search_packages` 和 `chat.list_scopes`。DevOps 先核对 OIC 的来源摘要、实例归属、就绪和登记，再通过授权身份实调并校验响应。服务下线保留数据、回执按实例生命周期管理。数据迁移须单独审核，操作前先停写并备份。

设置 `LOOM_OI_BIN` 指向含 OIS、OIC 和 `apps/registry` 的发行目录，`LOOM_CHAT_SRC` 指向 Chat 仓库，`LOOM_DEVOPS_DATABASE_URL` 使用隔离 PostgreSQL，运行 `python -B tests/official_apps_e2e.py`。测试通过管理台接口完成首次发布、重复确认、Registry 发布权限隔离、Chat 收发、重启、卸载和数据保留检查。

## 关联由站点独立维护的服务

数据库、网关、OIC 等基础服务可能早已运行，甚至是管理器本身的依赖。管理员可以在环境下显式登记只读关联，供指定操作者在「已接入」查看。以下为站点配置增量示例，实际修改时保留原有配置。

```json
{
  "environments": {
    "lab": {
      "catalog_links": {
        "primary-db": {"official": "postgres", "name": "业务数据库", "container": "lab-postgres"},
        "ops": {"official": "oic", "name": "运维主机", "unit": "lab-ops.service"}
      }
    }
  },
  "grants": {"operator": {"catalog_links": ["lab"]}}
}
```

每个关联仅指定一个本机 Docker 容器名或 systemd 服务名。操作者需要对应环境的访问权，以及 `discover`、`status` 和该环境的 `catalog_links` 权限。目录只返回标识、产品、环境和展示名。打开目录时按环境调用 `official_status`，只查已登记目标。显示「运行中」表明进程在运行，业务可用性还需专用探针确认。查询失败显示「待核实」。关联不会建立发布来源、占用部署位置或取得启停权限。主机上未登记的其他服务不进入目录。

## 请求与回执

`discover(include_choices=true)` 返回已授权来源的 `official` 与 `can_launch`。浏览器结合可见项目、现有实例、当前环境空位和可用版本决定按钮。来源路径、构建命令、密钥和持久目录都不进入目录。

- 管理台向 `/v1/call` 提交 `preview_official`，只接收 `service, project, source, revision, environment, name`。校验站点指定的当前版本、来源和位置。首次登记先生成候选项目，预览不写项目、不启动容器。计划有效期五分钟。
- `publish_official` 只接收 `plan_ref` 和 `confirm: true`。在同一事务中重新核对来源、身份和计划指纹，必要时创建项目，受理普通发布操作。若受理失败则一起回滚。多次确认同一计划只返回原操作。受理后执行失败沿用发布恢复逻辑，已登记的项目可用于诊断和重试。
- 同一环境中该项目已有实例时，目录不再创建第二份。要创建另一份部署可使用「上线新服务」。确认结果不明时先按原计划号调用 `get_operation`。管理台两个操作不改变 OIApp 的 Action 列表。

## 验证

`tests/test_official_ui.py` 覆盖桌面和手机交互，`tests/test_catalog_launch.py` 覆盖授权、并发、原子登记和实际执行器。Linux Docker 可在隔离的测试主机上执行以下联验，两个参数使用已缓存的 PostgreSQL 17 与 Redis 7 官方镜像的完整仓库摘要。

```sh
python3 -B tests/catalog_linux.py --postgres "$POSTGRES_REF" --redis "$REDIS_REF"
```

测试通过回环 HTTP 调用临时站点，使用独立的管理库、数据目录和 Docker 内网，不需要现有站点令牌。分别验证登记、上线、写入、停启、读回和下线保留数据。测试结束销毁自身容器、网络和临时数据。
