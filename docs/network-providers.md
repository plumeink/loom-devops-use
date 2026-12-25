# 站点网络接入

应用在 `deploy` 或 `set_ingress` 里提交域名、端点等[入口参数](spec/reference/ingress.md)。管理员先登记下列 `site.network` 资源，配置中只写凭据引用。授权、主机及路径冲突由入口规划器在访问实际资源之前检查。网络适配器只对批准的边缘节点执行操作。

## 复用泛解析和公网网关

下面是站点配置的一部分，示例地址与镜像摘要都是占位值。替换为本机已有镜像、公网 IP、业务 FRPS 与专用文件。已有公网网关须将准入域名转到业务回源端口，保留原始 Host。FRPS 的业务端口应只允许该公网网关访问。Nginx 必须已经在指定网络内监听，且已登记环境、允许公开的端点和公网业务探针。

```json
{
  "network": {
    "namespace": "polaris-b",
    "state_dir": "/srv/polaris-b/network",
    "gateway": {
      "directory": "/srv/polaris-b/ingress",
      "container": "polaris-b-gateway",
      "resolver": "127.0.0.11",
      "listen": 8080,
      "forwarded_proto": "https",
      "drain_timeout": 30
    },
    "zones": [
      {
        "name": "apps.example.com",
        "provider": "external",
        "default_edge": "east",
        "allowed_edges": ["east"]
      }
    ],
    "edges": {
      "east": {
        "address": "192.0.2.10",
        "verify_timeout": 60,
        "tunnel": "east-web",
        "certificate": "public-web"
      }
    },
    "certificates": {
      "public-web": {"kind": "external", "names": ["*.apps.example.com"]}
    },
    "frpc_defaults": {
      "kind": "frpc",
      "purpose": "business",
      "image": "sha256:0000000000000000000000000000000000000000000000000000000000000000",
      "network": "polaris-b-devops",
      "remote_port": 18081,
      "protocol": "websocket",
      "ca_file": "/srv/polaris-b/secrets/frp.ca.crt",
      "tls_name": "frp.example.com"
    },
    "tunnels": {
      "east-web": {
        "server": "frp.example.com",
        "server_port": 80,
        "token_file": "/srv/polaris-b/secrets/east.token"
      }
    }
  }
}
```

- `provider: external` 仅复用解析。`certificates` 的 `names` 只约束可申请的主机名，`*.apps.example.com` 只匹配一层。公网网关可按需签发，预检不要求证书已签好。发布后必须逐节点以域名验证真实证书。`edge.ca_file` 设置网站证书的受信根，`frpc_defaults.ca_file` 则仅用于 FRPS 身份校验。
- 已登记的线路由 `edge.tunnel` 指定，共用节点也可声明 `edge.tunnels` 按环境名分别指定线路。无隧道的直连节点可省略两个字段。复用站点自行运维的 FRP 线路时将对应 `tunnels` 记录设为 `{"kind":"external","purpose":"business"}`，适配器不会更改它。
- 自建线路每台 FRPS 只需填 `server`、`server_port`、`token_file`，单条配置可覆盖公用默认值。`protocol` 缺省为 `tcp`。直连 TCP 的 FRPS 要使用非特权端口。`server_port: 80` 仅允许 `websocket`，握手后在隧道内启用 FRP TLS，具体见 [FRP WebSocket 文档](https://gofrp.org/en/docs/features/common/network/network-websocket/)。配置 `ca_file` 后按 `tls_name` 或 `server` 验证身份。两者都省略时仍加密，但不验证 FRPS 身份，生产建议配置专用 CA。
- 默认值为 `network: polaris-b-edge`、`gateway: polaris-b-gateway`、`gateway_port: 8080`，名称前缀取自 `namespace`。业务路径仅允许该命名空间内的网关。端口 22、65533、SSH 名称和同一 FRPS 上重复的业务端口会被拒绝。管理器不修改已有 FRPS 或 SSH 线路。
- 在 Docker 宿主机和执行器上，`state_dir`、`token_file` 和可选的 `ca_file` 须使用一致的绝对路径。提前创建站点独占的状态目录，令牌文件对 FRPC 容器的运行账号可读。生成的 JSON 使用 [FRP 文件令牌](https://gofrp.org/en/docs/features/common/authentication/)，内容不写入 JSON、命令行或操作回执。启用前由同一镜像离线执行 `frpc verify`。镜像只允许不可变 ID 或摘要，校验和启动均禁止自动拉取。
- 线路名称由命名空间和线路引用确定，多个域名或路径只开通一次。复用时检查专属标签和容器状态，同名异主或参数不一致会中止。暂时无法登录时由 FRPC 自动重连。容器在运行仅表明进程已启动，最终仍以实际业务响应为准。撤下最后一个入口也不自动移除共享线路。

## 站点一次性准备

`FRPS 地址 + 端口 + 令牌文件` 描述了已具备业务模板的节点接入。新装站点仍要分配业务回源端口、明确 FRP 连接哪一侧网关、授权域名并准备 HTTPS。公网端的端口分配、身份验证和可用范围需与客户端模板一致。禁止把 SSH 的 FRPC、FRPS 配置或管理口令改作业务资源。

1. 按[管理器安装说明](running.md)初始化独立站点，维护 `site.json`。将前一节的网络配置与下面的环境片段合并。模板示例用独立 Docker 网络 `polaris-b-devops`。管理员预先创建该网络，确保数据库和管理端口不会暴露给业务项目。
2. 在管理器目录执行 `python -B devops.py --state "$STATE" init-gateway`。只生成拒绝未知入口的初始 Nginx 配置，不覆盖在用文件。用经核验的 Nginx 1.28 或更新版本容器，命名为 `gateway.container`，加入相同业务网络。把整个 `gateway.directory` 只读挂载到 `/etc/loom-gateway`，以 `nginx -c /etc/loom-gateway/nginx.conf -g 'daemon off;'` 运行。网关校验实际容器、挂载和配置摘要，先检测语法，再平滑切换。不挂载 Docker socket。
   不用容器时，把 `gateway.kind` 设为 `systemd`，并给出 `gateway.unit`、`gateway.binary` 和 `/run/` 下的 `gateway.pid_file`。用同一个 Nginx 版本创建专用 systemd service，`ExecStart` 固定为 `nginx -c <gateway.directory>/nginx.conf`，`ExecReload` 先走同一配置的 reload。执行器校验 unit 活性、主进程命令行、配置路径和 worker 代次，然后 `systemctl reload`。站点不得把系统默认 nginx.service 或别的业务 unit 复用为 DevOps 网关。
3. 公网节点可先离线。已具备 HTTPS 的公网网关按主机名将请求转发到 FRPS 仅回环监听的业务回源端口，保留 Host。若用 Caddy 按需签证，在本地网关指定 `ask_host` 为保留的专用主机名。公网侧只给本机证书服务提供反代，将其请求保留查询串转发到隧道的 `/authorize` 并设置该 Host。外部流量禁止使用此 Host，只准入本站域名，校验 Host 与 SNI 一致。只批准已登记的精确域名。泛域名证书应由独立的证书服务管理。
4. 站点授权给调用者的环境、项目、部署之外，还要允许 `set_ingress` 并指定 `domains`、`endpoints` 和 `edges`。创建或扩大入口同时需要发布与入口授权。业务项目只声明逻辑端点，不能通过参数指定上游 IP、主机目录、凭据或 Docker 选项。

```json
{
  "environments": {
    "polaris-b": {
      "slots": {
        "music-prod": {
          "project": "music",
          "max_replicas": 2,
          "units": {
            "server": {
              "provider": "docker",
              "network": "polaris-b-devops",
              "container_port": 8080,
              "members": [{"name": "blue", "port": 18901}, {"name": "green", "port": 18902}]
            }
          }
        }
      },
      "ingress": {
        "allowed_edges": ["east"],
        "projects": {
          "music": {
            "domains": ["music.apps.example.com"],
            "endpoints": ["web"],
            "endpoint_services": {"web": "music"},
            "default_access": "public",
            "groups": {"default": ["blue", "green"], "blue": ["blue"], "green": ["green"]},
            "probe": {"path": "/", "contains": "Music"}
          }
        }
      }
    }
  }
}
```

Docker 副本模式每个受管单元对应一个 HTTP、HTTPS 或 WebSocket 端点。HTTPS 单元在站点配置里指定 `probe_ca` 为宿主机上的绝对 PEM 路径，证书须覆盖回环 IP `127.0.0.1` 和业务域名。把受信 CA 挂载到网关，在 `gateway.upstream_ca` 配置容器内路径。网关按业务域名校验上游证书。WebSocket 单元通过 HTTP 健康路径检查。站外 `probe.path` 可保留目录结尾的单个斜线，例如 `/webui/`。探针不会跟随重定向。

站点可以为单元指定 `config_dir`，只读挂载到每个副本的 `/run/loom`。成员可单独覆盖该路径，并指定独占的 `data_dir`，以读写方式挂载到 `/var/lib/loom`。这些目录须事先创建，使用无符号链接的绝对路径，分别为容器用户设置权限。可写目录与其他副本的数据目录或任一配置目录不得重叠。凭据只通过站点配置目录交付，勿加入项目快照、镜像、命令行或业务参数。操作前核对实际挂载路径与读写属性，发现漂移时停止变更。

成员端口仅绑定宿主机回环，网关经容器网络访问端点内部端口。使用 `resolver` 时跟踪 Docker DNS。其他运行方式可在站点的 `slot.upstreams[端点名]` 配置逻辑成员到受信地址的映射。多组按每个新请求的标识分配权重，组内轮询或配置 `balance: least_conn`。只有可安全重试的读请求可在失败时改投同组成员。正在提供服务的连接应先排空。仅一个成员时，替换窗口可能短暂不可用。

## 给服务加域名

发布时附上 `"ingress":[{"domain":"music.apps.example.com"}]`。管理器从 [manifest](spec/reference/ingress.md#endpoint) 读取唯一或默认端点。后续可在管理台用域名反查，使用 `set_ingress` 调整别名、路径或分流。[调用示例](spec/reference/ingress.md#change)中的所有改动都要预检。同一网关的变更串行执行。先通过探针再纳入副本，更新共享网关时检查其他部署配置未漂移。

本地发布成功并不保证公网可用。以 `status` 的 `routes` 和 `public_checks` 读取最新观测，`get_operation` 保留当时的结果。已启动 FRPC 的持续重连与业务代理都不依赖后台查询。管理器运行时约每 15 秒重试未就绪的地址，已验证的地址约每 3 分钟重验。仅通过验证的域名有 URL。站点探针验证 DNS 和各节点的 TLS，再用相同域名与指定地址发送业务 GET，核对网关注入的 `X-Loom-Route`、状态码及配置的响应标记。认证入口须先验证匿名请求返回 401，再使用站点 `probe.authorization_file` 中的 Basic 认证头验证业务。密钥文件只对站点开放，禁止放入项目或请求参数。

每条路由由站点派生 `service`。网关配置用 `# loom-service` 标记、`$loom_service` 访问日志和内部 `X-Loom-Service` 头记录它；DNS 计划、命令适配器的 `desired` 和业务探针回执携带共享记录关联的服务清单。探针会先核对这份清单，发现漂移时在发起公网请求前阻塞。

## 管理 DNS

每个根域名或委派子区单独登记，最长后缀优先。对需要管理解析的区域将 `zones[].provider` 改为以下引用，并在执行器环境中配置仅作用于该区域的 DNS 令牌。

```json
{
  "dns_providers": {
    "apps-zone": {
      "kind": "cloudflare",
      "zone_id": "00000000000000000000000000000000",
      "token_env": "LOOM_APPS_DNS_TOKEN",
      "owner": "polaris-b",
      "ttl": 120,
      "reuse_wildcard": true
    }
  }
}
```

`owner` 是该区域内唯一的稳定站点标识。适配器先按名称[读取记录](https://developers.cloudflare.com/api/dns/records/methods/list/)，检查下级委派、归属和修订。仅维护自己标记的非代理 A 和 AAAA 记录，保留无关记录。遇到现存第三方同名地址、CNAME 或子区委派时停止。启用 `reuse_wildcard` 后，仅在精确名称为空且外部独立管理的同级泛解析地址完全一致时复用。新增其他节点的入口会单独写入精确地址。

同主机的多条路径共享记录。只在最后一条规则移除时撤销记录，保护泛域名例外的拒绝规则也计入引用。变更前重读，按记录 ID 和预期地址差异发起[批量更新](https://developers.cloudflare.com/api/dns/records/methods/bulk-apply/)，随后读回验证。不同 DNS 缓存可在不同时间生效，切换期间仍须保护旧入口。站点需保证同一记录集只有一个写入者。

`active_active` 发布多个节点的地址。普通多地址解析无法保证均匀分配或故障转移。`failover` 需要具备健康切换的外部服务并明确设置 `zones[].failover: true`，或由下文的站点适配器实现。内置 Cloudflare 记录操作遇到主备需求会拒绝。每个节点包含备用节点，都需要通过证书与业务检查。

## 接入已有站点脚本

DNS、证书或线路条目都可使用 `kind: command`。在管理员配置中指定固定 `argv` 列表，按需用 `env` 列出额外环境变量名，线路仍需 `purpose: business`。执行器不拼装 shell 字符串，不向脚本转发管理数据库地址。默认超时 30 秒，最长 180 秒。

脚本读取标准输入的一份 JSON。字段包括 `action`、`kind`、`ref`、`host`、`desired`。线路的 `host` 为空，证书与线路要求 `{"state":"ready"}`。DNS 的 `desired` 包含 `edges`、`strategy` 和 `services`，空节点列表表示撤销本条受管记录。脚本用引用查找自己的详细配置和历史快照。

| 操作 | 脚本职责 |
| --- | --- |
| `check` | 只读，返回当前状态的 64 位小写十六进制 `revision` 和是否需要变更的布尔值 `changed` |
| `apply` | 仅在 `expected` 仍为当前修订时应用，返回新修订。执行器再调用 `check` 验证 |
| `restore` | 仅在 `expected` 仍为当前修订时恢复 `restore` 指向的快照，返回恢复后的修订 |

脚本成功退出且标准输出为 `{"ok":true,"revision":"…","changed":false}` 才可通过检查。原始输出不对 Agent 返回。脚本负责严格限制实际变更范围，包括不得改动其他环境与救援线路。

## 切换和查错

1. `plan(site, before, after, domains)` 接受共享域名下全部部署的规范化规则。可传本次需要复查的名称列表，省略时只检查变动名称。管理器须串行化相同资源的切换。
2. `prepare` 开通必要的证书和业务线路。管理器启用经验证的网关配置后，`commit` 才切换解析。共享同一份操作日志和可选持久化回调，写入前与确认后各保存一次。
3. `verify` 检查本机解析器答案、逐节点 TLS 的主机名、有效期和证书指纹。泛域名用 `ingress-probe` 子域抽样。`verify_timeout` 以秒计，缺省只试一次，最长重试 120 秒。站点另须从独立公网客户端通过正常地址核对业务身份与版本。隔离测试显式设置 `network.local_only: true` 时 DNS 和 TLS 只记 `not_checked`，不得据此宣称公网验证通过。
4. 临时不可达可在节点恢复后重新检查。`dns_not_ready`、`tls_not_ready`、`tunnel_unavailable`、`dns_unavailable`、`network_unavailable` 和 `provider_offline` 都不能计为成功。遇到 `outcome_unknown` 先读回核对，禁止盲目重复提交。`rollback` 按相反顺序核对本次回执，仅撤销可证明仍归本次操作的变更。无法确认、资源被外部修改或被替换时以 `network_drift` 暂停恢复。

在仓库目录执行 `python -m unittest tests.test_network` 可运行隔离测试。TLS 实测使用本机 OpenSSL 签发临时测试证书，未安装时该项会跳过。Cloudflare 和 Docker 由测试替身隔离，不接入线上账号。
