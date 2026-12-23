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
