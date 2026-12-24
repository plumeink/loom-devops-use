# Polaris-B 的 OI Registry 发布与设备接入

[可构建的应用、Bundle 和前置条件](../catalog/BUILD.md) · [构建工作流](../.github/workflows/registry-build.yml) · [设备命令](https://github.com/wyw-ai/loom-oi/blob/main/docs/spec/reference/cli.md)

## 设备

RA 的「添加设备」为 Windows amd64 分发带有 Registry 接入描述的 OIC。使用网页生成的短期邀请命令，在本机选择工作区目录、权限和是否安装 Code Mode。OIC 在 WSS 登记后接收 OIS 提供的源，通过同一个 OIS 下载并校验包。仅在用户选择时安装 Code Mode。普通设备没有站点发布权。

单独使用 OIC 时，在已接入 B 区的设备上可执行下列命令。使用自定义配置的设备在每条命令的 `oic` 后加 `--config <路径>`。先确认自动发现的源名，示例采用默认连接的 `default`。工作区和程序存储各用一个独立目录。

```powershell
oic registries
oic search workspace --packages --registry default
oic install default/bundle/polaris-b/workspace --version latest --set root=E:/Work --set name=MyWork
oic install default/app/polaris-b/code-mode --version latest --run --set state_dir=E:/LoomState/code-mode
```

## 升级

CI 发布后设备保留现有版本。先确认升级影响哪些实例，再选择重启时间。

```powershell
oic upgrade bundle:workspace --version latest --dry-run
oic upgrade code-mode --version latest --dry-run
oic upgrade bundle:workspace --version latest --restart
oic upgrade code-mode --version latest --restart
```

从本地包切换时，需给出完整来源，例如 `oic upgrade loom-chat default/app/polaris-b/loom-chat --version latest --dry-run`。预检结果不会改动运行实例。管理 Registry 自身时须保留独立恢复通道及旧版本。

如果工作区委派发生变化，在本机核对预检中的目录、权限、摘要和审阅编号。若 OIS 的受邀工作区绑定也发生变化，由站点管理员通过 `/api/v1/channels/{channel}/workspace-binding` 先 GET 审阅，再确认本次变更。不要在定时脚本里自动同意授权。验证时应从工作区实例 读取一个已知文件，并确认 Code Mode 原有程序仍可执行。

## 发布链路

1. 来源仓库在 main 有相应路径变动时调用公共工作流。也可在 main 手动触发。构建任务只读源码。每次发布的版本取提交的 UTC+08 日期和工作流运行编号加 1000。同一次运行的不同平台与重试使用相同版本。Windows Code Mode 在独立的 Windows Runner 上用 MSVC 构建，先解压成品并通过启动和 Lua 求值检查，再上传。
2. 上传任务从工作流制品中读取构建清单。它通过 GitHub OIDC 向 `https://devops-b.canfuu.com/registry/v1/upload` 分块提交。站点凭据仅由站点发布进程读取。
3. Nginx 只把上述上传路径交给 `polaris-b-registry-ci.socket`。systemd 在 Unix socket 上启动 `catalog/ingest.py`。运行需要 Linux、Python 3.11+ 和支持 RS256 的 PyJWT。受信任的工作流、仓库 ID、可见性、提交、包名、平台和通道由站点校验。日志不应输出请求头和正文。
4. `catalog/publish.py` 校验归档后，以独立发布身份调用 OIS 中 `site.json` 指定的 Registry 实例（`instance_ref`） 先发布 App 再发布 Bundle。只有 Registry 回执匹配后才写入制品元数据和允许访问的通道。OIS 使用只读挂载，按设备身份过滤搜索并重新核验下载。制品源只监听回环地址。
5. 发布完成后检查两台 OIS 查询到的版本、各平台包的 SHA-256、Bundle 子包摘要以及相应设备的安装预检。私有包只对站点配置的通道开放。发布到 Registry 不会升级正在运行的设备，也不会自动授予 App 调用权。

### 站点配置与恢复

| 对象 | Polaris-B 部署值 |
| --- | --- |
| 入口 | `/srv/polaris-b/stack/portal/registry.sock`，仅反向代理和接收进程可访问 |
| 发布端 | `/opt/polaris-b-catalog/ingest.py`、`publish.py`，账号 `polaris-b-catalog` |
| 站点策略 | `/var/lib/polaris-b-catalog/site.json`，由站点维护，引用本机凭据文件与 CA |
| 可写目录 | 发布服务的 `incoming` 暂存目录和 `artifacts` 挂载，后者对应 `/srv/polaris-b/stack/runtime/ois/config/registry` |
| 只读源 | `polaris-b-artifacts.service` 运行 `publish.py serve`，保留 DevOps 原有制品回退目录 |
| OIS | `device_registry: registry`，两台实例配置相同的只读源和访问控制文件 |

新增应用时修改构建器、来源工作流路径和站点的对应仓库白名单。新增仓库使用 [调用模板](../catalog/caller.yml)。私有仓库必须列举允许访问的通道。发布器代码变动需单独更新站点服务。恢复站点应同时恢复 Registry 数据、制品及对应的访问清单，保留旧摘要。遇到内容冲突时用新版本发布，不覆盖已有版本。

上传失败先查看工作流日志和站点服务日志中的错误种类。相同内容可以重试并断点续传。确认 `polaris-b-ops`、`polaris-b-registry-ci.socket`、`polaris-b-artifacts` 正常，检查两个 OIS 副本和本机回环制品源。更新网关前留意仍在使用旧连接的长连接设备，排空超时先核实实际流量，不要连续提交相同部署。

```sh
python -m unittest discover -s tests -p 'test_registry*.py'
```
文件锁及发布回执重试测试在 Linux 上运行。
