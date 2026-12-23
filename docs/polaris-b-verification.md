# Polaris-B 公网交付验收

2026-12-23 在一台已接入的公网节点和一套独立的 B 区管理器上实测。首批服务包含 [RA WebUI](https://ra-b.canfuu.com/webui/)、[OIS 发现入口](https://ois-b.canfuu.com/.well-known/loom-oi)、[DevOps 管理台](https://devops-b.canfuu.com/) 和 [验收页面](https://devops-check.canfuu.com/)。管理器进程仅监听宿主机回环，管理台通过专用套接字代理管理 API。公网访问管理数据需要站点令牌，PostgreSQL 和 Redis 均未对公网开放。没有修改根域、原 SSH 服务和 A 区部署。测试服务返回实例标记用于观察负载。

## GitHub 项目接入与运行环境

管理台验收使用 B 区已授权的独立 Docker 内部网络，每个服务独占一条桥。界面新建逻辑环境 `preview-b`，容量为 2，共享 `polaris-b` 主机的 6 个位置。域名分配范围为 `*-b.canfuu.com`，原有业务地址保留。部署已登记服务无需重新导入仓库。

在公网管理台选择「从 GitHub 部署」，使用 [MDN 示例仓库](https://github.com/mdn/beginner-html-site-styled/tree/ce5b1ceef4a83bd7fcb69571a0c8bfbc2e7b4129)、环境 `preview-b` 和 [git-demo-b.canfuu.com](https://git-demo-b.canfuu.com/)。未填写项目名、端口、镜像或部署清单。预览固定到提交 `ce5b1ceef4a83bd7fcb69571a0c8bfbc2e7b4129`，确认后得到操作 `op-8c9fd6307515461ca8e572f8f687699c`。

- 两个副本在同一条独立内部桥上通过健康检查，未发布宿主机端口。该桥只有这两个副本和网关。
- 首次签发证书时记录 `tls_not_ready`，随后后台自动验证 DNS、TLS 和业务响应。原操作回执保留当时的等待状态。操作详情依据对应版本的最新检查提供访问链接。
- 通过常规 DNS 和指定公网节点各读取一次 HTTPS 首页，均为 200，文件摘要与固定源码快照一致。现场保留的 RA、OIS、管理台和原公网测试页均通过业务探测。
- 线上样本覆盖静态 HTML。Dockerfile 的识别和限制另有本地测试，不能由此推断任意仓库都能直接运行。

## 现场拓扑

- 公网客户端通过正常解析访问 151 上的 Caddy。HTTP 返回 308 跳转 HTTPS。Caddy 收到已准入域名的请求后，转到 FRPS 在本机回环监听的业务端口。
- B 区自动启动专用 FRPC，使用公网节点的 WebSocket 入口，隧道内启用 FRP TLS 并校验专用证书。公网侧业务 FRPS、反代回源和签证准入接口都只绑定回环。原有 SSH FRPS 独立运行。
- B 区 Nginx 根据 Host、路径和组权重选取已登记的服务副本。Manager 通过配置和健康检查管理入口。业务请求不经过 Manager。
- 管理器以 `polaris-b-devops.service` 运行。发布目录为 `/srv/polaris-b/devops/releases`，`current` 指向 `pb-net-5`，保留前版。配套 OIApp 由独立的非特权 OIC 加载，仅接入 B 区 OIS。站点配置为 `state/site.json`。管理器可通过已授权的运维连接访问宿主机回环 `127.0.0.1:18850`。
- 公网节点的独立单元为 `polaris-b-caddy.service` 和 `polaris-b-frps.service`。B 区管理库登记了 `ingress-check`、`devops`、`ois`、`ra` 四个项目，各有一个部署。增加其他项目时按[站点网络接入](network-providers.md)单独授权。

## 首批服务

RA 和 OIS 在同一台宿主机上分别使用两个 Docker 副本。各副本独立挂载可写数据目录，同角色的副本共享只读配置。RA 与 OIS 分库共用 PostgreSQL 和 Redis，不与管理库共用实例。RA、工作区及运维 OIC 通过 B 区内部负载均衡连接 OIS，公网设备通过校验证书的 HTTPS 回源接入。部署时 RA 为 `c93b3fd`，OI 为 `8716881`，Core 为 `c403ff8`。

DevOps 管理台有两个入口容器，均转到同一个站点管理器。即使 RA 和 OIS 停止，也可以从管理台查询部署和执行恢复。宿主机、站点管理器、数据库实例、Redis、网关及公网节点仍有单点风险。当前验证只覆盖应用副本切换。

用 RA 登录凭据连接 WebUI，选择 Loom 可在新会话中使用 `polaris-b` 工作区。选择 Polaris-B 运维助手可查询受管服务和预检变更。工作区使用独立容器，不挂载站点配置或 Docker 套接字。运维 App 的变更计划需要站点批准，管理员也可在管理台自行核对和提交计划。管理台与 RA 使用不同的登录凭据。

## 首批服务实测

| 验收 | 结果 |
| --- | --- |
| 三个域名 | 各自的 DNS、TLS、业务探针均通过。RA 用 `/webui/`，OIS 用 `/.well-known/loom-oi`，DevOps 用 `/`。管理 API 匿名请求返回 403 |
| 管理台、RA 登录 | 公网浏览器登录管理台，按 RA 部署查看入口和两个成员。登录 RA 后新标签页读取已完成的对话 |
| OI 互通 | 分别访问两个 OIS，实例身份一致，均可通过 OIC 读取管理器。5 组 21 个操作均可发现 |
| 真实推理 | 从一个 RA 提交，另一个读取完成结果。DeepSeek 通过 Code Mode 和 Core 调用 DevOps 的 `discover` 和 `status`。普通会话选择工作区并实际执行 `list_directory` |
| 副本缩扩 | RA、OIS 依次缩至一个副本，确认仍可调用运维 App 后恢复各两个。公网读取 RA 会话和 OIS 目录各 48 次，全部成功 |
| 运维 App 变更 | 预检 RA 重启得到待审批计划，在站点核对指纹批准后经 App 提交。滚动重启 `op-68d4d9225dde44c7a13ac5cc71e0b5f0` 成功，期间 23 次公网读取原会话均成功 |
| Windows 设备接入 | 公网签发短期邀请，下载客户端并核对 SHA-256 与邀请一致。此次未将新 Windows 设备实际入网 |

## 初始验收服务的网络实验

| 实验 | 实际结果 |
| --- | --- |
| 业务 FRPS 停止后发布 | `op-c4d2249c588c49b096758fc7e599c88f` 发布完成，入口为 pending，内网 8 次均 200，两个成员各 4 次 |
| 仅启动业务 FRPS | FRPC 自行重连，证书签发成功，入口转为 verified，未再次发布。查询实时结果用 status，原操作保留当时的 pending 回执 |
| 正常域名访问和定向 HTTPS | 证书校验通过，匹配入口 `ing-65ac1c0f850654172b34f589`。B 区解析命中公网 IP。本机网络提供虚拟 DNS，另直接连接公网 IP 并保留域名 SNI 验证 |
| 双副本等权、固定单副本 | 独立连接各 100 次，全部 200。等权 50/50，固定 100/0 |
| 新请求按 90/10 分流 | 1,000 个独立 HTTPS 连接，全部 200，实际 893/107。随后恢复双副本等权 |
| 缩至一个再扩至两个 | 两次变更均已验证，缩容后 5 次只命中蓝组，扩容后 6 次各命中 3 次 |
| 滚动重启 | 从外部直连公网节点并保留域名 SNI，94 次请求均 200 |
| 滚动升级、回滚和复发 | 升级和回滚期间累计 320 次请求均 200。最终运行 v3，发布操作 `op-947bbd1971da4470a0cd4410275ce015`，保留 v2 |
| 权限和隔离 | 未授权管理 API 请求被拒绝，根域和其他服务域名的绑定预检被拒绝。A 区容器与既有 SSH 容器的名称、ID、运行状态摘要不变，四份原有 FRPC 配置摘要不变，SSH 可继续连接 |

本机 117 项自动测试通过，另用隔离 OIS 与 OIC 跑通 21 个 Action 的发现和授权调用。当前公网实测复用了已有 DNS 解析。未使用正式 DNS 写权限，未做第二公网节点故障切换或 Kubernetes 实机验收。以上请求数只代表本次观察窗口。
