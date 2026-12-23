# 在发现服务中提供 PostgreSQL 和 Redis

站点管理员可给一个环境预留一个单实例数据库位置。生成器只写新目录中的部署清单和配置增量，不连接 Docker、读取口令、修改站点或授予权限。操作者获准后可从「发现服务」发起标准 `publish`。数据库不依赖域名和公网网关。

## 准备内网和持久目录

在运行管理器的 Linux Docker 主机上，提前准备来自受信来源的 PostgreSQL 17 或 Redis 7 官方镜像。下例沿用 RA 的镜像系列。确认本机镜像 ID 与站点核准的制品一致，发布时只使用已固定的本地镜像。管理器自己的 PostgreSQL 必须独立于这些受管实例。

如果本机只有按仓库摘要导入的镜像，生成时可另加 `--image-ref postgres@sha256:<仓库摘要>` 或 `--image-ref redis@sha256:<仓库摘要>`。仍需填写版本标签和 `--image-id`。执行器按此引用检查本机镜像 ID，无需给镜像重新打标签。

给每个位置单独建立内部网桥，只让获准的消费者接入。不要使用 GitHub 部署池的网桥。以下示例各准备一条新网桥，已有同名网络时先核对归属。

```sh
docker network create --driver bridge --internal lab-postgres
docker network create --driver bridge --internal lab-redis
```

- 每个位置使用一个已存在的空数据目录。确保镜像内的数据库进程可写。位置下线后保留目录，复用前核对数据归属和版本。
- 由站点机密管理工具准备独立文件。PostgreSQL 文件只含初始化用的随机口令。Redis 文件是受保护的 `redis.conf`，含一行 `requirepass`、空格和不带引号的随机十六进制口令，使用默认端口。模板强制在 `/data` 开启 AOF。
- 使用绝对路径，不用符号链接。口令或私密配置文件放在数据目录与发布源之外，只读挂载，并保证容器内对应进程可读。不要把口令写进命令行或站点 JSON。

## 生成配置增量

在管理器程序目录执行。每个 `--out` 都要指向新目录。可只生成需要的服务。

```sh
python3 -B -m providers.data_service postgres \
  --environment lab --slot db-main --network lab-postgres \
  --data-dir /srv/ops/data/pg --secret-file /srv/ops/private/pg-password \
  --tag 17-alpine --image-id "$(docker image inspect -f '{{.Id}}' postgres:17-alpine)" \
  --out /srv/ops/sources/postgres-r1

python3 -B -m providers.data_service redis \
  --environment lab --slot cache-main --network lab-redis \
  --data-dir /srv/ops/data/cache --secret-file /srv/ops/private/redis.conf \
  --tag 7.4-alpine --image-id "$(docker image inspect -f '{{.Id}}' redis:7.4-alpine)" \
  --out /srv/ops/sources/redis-r1
```

每个输出目录含两部分。

- `source/deploy/deployment.yaml` 是标准 v1 单元清单，只含项目、镜像、版本和失败策略。生成后将 `source/` 作为只读快照保留在原路径。
- `site.patch.json` 包含 `sources`、`pins` 和 `environments.<环境>.slots` 的新增条目。保留原有站点配置，逐项核对和合并这些条目。遇到名称冲突可用 `--project`、`--source` 或 `--revision` 修改默认值。前两者默认为服务标识，修订默认为镜像标签。

`source.official` 为 `postgres` 或 `redis`。管理员还需按[站点说明](running.md)授权具体项目、来源、环境、部署位置和操作。首次上线需登记和发布审批，已有项目须绑定同一来源。生成器不会创建操作身份。

## 上线和维护

在「发现服务」选择目标环境和相应卡片，核对上线计划。服务就绪后，同一专用桥上的获准容器可用 `postgres:5432` 或 `redis:6379` 访问。凭据由站点单独交付。模板不会发布宿主端口，也不会自动把其他项目接入该网桥。

- PostgreSQL 使用 `pg_isready` 检测本机 TCP 是否已接受连接。已有数据库的口令不会随初始化文件自动变更。Redis 使用 `redis-cli` 验证匿名访问被拒绝且认证后返回 `PONG`。客户端读写权限仍由应用单独验收。
- 数据项名为 `db`。先停止写入、停止服务并验证备份和恢复路径。更新时保留旧修订、快照、镜像和固定 ID，以不同的镜像标签追加新修订。确认新旧镜像都能使用同一份数据后，才在对应位置设置 `"compatible": true` 并发布。审核完成后撤销该设置。
- 回滚只切回原镜像，数据恢复需单独操作。模板支持同一数据布局下的更换镜像，不执行跨主版本迁移、自动扩容或数据清除。停用和下线也保留数据目录。若执行结果未知，先查原操作和容器现场。
