# 构建 Registry 制品

从 `loom-devops-use` 目录执行。每个来源仓库放在 `--root` 下同名目录中。
只构建一个来源时，仅需检出构建器和该来源。构建使用指定提交的 Git 归档，
默认读取各仓库的 `HEAD`，不会带入暂存区、工作树或本机配置。此步骤不需要站点凭据。

```sh
python -m pip install PyYAML==6.0.3
python catalog/build.py --root .. --repo loom-oi --publisher polaris-b --out dist/oi
python catalog/build.py --root .. --ref loom-oi=8716881 --version 2026.1223.1 \
  --only workspace-bundle,code-mode,registry --publisher polaris-b --out dist/core
python -B -m unittest tests.test_registry_build
```

- `--repo`、`--platform`、`--ref 仓库=提交` 均可重复。默认包含下表全部仓库的 Linux、Windows amd64 包。Browser 需原生构建，Windows 版 Code Mode 只在 Windows 上生成。
- `--only` 接受逗号分隔的应用或组合名称。组合会同时生成独立子包。`computer-use` 按目标平台选取相应来源。
- Polaris-B 的 CI 和站点临时发布统一按提交时间的 UTC+08 日历日编号，CI 第三段使用 1000 加工作流运行序号，1 到 999 留给当天的临时发布。未传入版本的本地构建默认取提交的 UTC 年、月乘 100 加日、Unix 秒数。站点发布使用三段十进制数字，每段都不加前导零，例如 `2026.123.4` 表示 1 月 23 日的第 4 次发布。重建已发布的版本时，使用原来的提交、构建器与工具链。内容变更时使用更高的版本。
- 每次成功构建都会更新输出目录中的 `manifest.json`，仅列出本次构建选中的制品。归档路径相对于清单。相同的发布者、类型、名称、版本、平台和架构只允许写入同一份字节。发布器独立验证来源、权限、长度和 SHA-256。

## 构建环境

使用 Git、Python 3.11 以上及 PyYAML 6.0.3。Go worker 使用 Go 1.26.3，关闭 CGO。
Code Mode 需要 Rust stable、Cargo 和目标平台的 C 编译器。Ubuntu amd64 上的常规构建生成 Linux GNU 版，清单的 `excluded` 会列出跳过的 Windows 版。Windows 版在独立的 `windows-code-mode` 任务中用 MSVC 构建。可在装有 Visual Studio C++ 构建工具的 Windows amd64 主机上执行以下命令。

```sh
rustup default stable-x86_64-pc-windows-msvc
python catalog/build.py --root .. --repo loom-oi --publisher polaris-b --only code-mode --platform windows --out dist/code-mode
```

构建器解压待发布的 Windows ZIP，按清单启动程序，检查 `ready` 和 `execute`，并要求 `return 6*7` 返回 `42` 且进程正常退出。验证失败时不会写入发布目录。
若在 Windows 交叉编译 Linux 版 Code Mode，
还需安装 `x86_64-unknown-linux-musl` 目标和对应的 C 编译器、静态库工具。

Browser 在目标原生系统上运行 Node.js 24.13.0 x64 和 npm，需能下载锁定的 Chromium 并启用浏览器沙箱。Linux 预装 Chromium 共享库。
下例在 Windows 执行，Linux 将 `windows` 改成 `linux`。构建器自动执行 npm 依赖安装、浏览器安装和上游打包流程，包含启动验证和许可证。

```sh
python catalog/build.py --root .. --repo loom-oi --publisher polaris-b \
  --only browser --browser --platform windows --out dist/browser
```

## 清单来源与运行要求

表中应用默认支持两个平台。Python 包要求宿主机能通过清单指定的命令启动 Python 3.11 以上。普通解释器命令在 Linux 上使用 `python3`，在 Windows 上使用 `python`。显式指定的绝对路径和降权命令保持不变。构建器拒绝带有旧 `service` 声明的清单。
站点提供数据库、授权、服务和外部程序。代码包不含用户记录、服务凭据、个人配置或运行结果。

| 本地仓库 | 源码目录 | Registry 名称与要求 |
| --- | --- | --- |
| loom-oi | `apps/<名称>` | `workspace`、`filesystem`、`skills`、`shell`、`registry`、`file-store`、`loom-oi`、`code-mode`、`obsidian`、`sql-use`、`browser`、`computer-use`。此处的 `computer-use` 仅限 Windows。Shell 使用 Bash 或 PowerShell 7 |
| loom-oi | `apps/rule-engine` | `rule-engine` 随包提供初始化所需的 `state.sql`，运行时由宿主给每个实例指定独立的 SQLite 文件，数据库不入包 |
| loom-oi | `apps/rule-engine/attention` | `one-attention`，使用授权的本地 One 接口 |
| loom-oi | `scripts/workspace` | Bundle `workspace`，构建参数 `workspace-bundle`。包含 workspace、filesystem、shell 和 skills，保留上游工作区授权与输入 |
| loom-oi-apps | `apps/media-use`、`apps/model-use` | `media-use`、`model-use`，宿主安装随包的 requirements.txt 依赖。模型包内含媒体库模块 |
| 3d-scene-use | `oiapp` | `scene-use`，连接配置的场景服务 |
| loom-chat | `oiapp/gateway` | `loom-chat-gateway`，多身份宿主接入包。安装随包 requirements.txt，配置专用发行方、操作主体和只供宿主访问的 Chat 令牌、PG 地址。见[网关部署](../docs/official-services.md#chat-gateway) |
| loom-chat | `oiapp` | `loom-chat`，宿主安装随包的 requirements.txt 依赖。独立适配器连接 Chat 服务和 PostgreSQL 补读库，站点用绝对路径 `database_url_file` 提供连接串。含 HTTP 服务和 Redis 事件总线的整包按[官方服务说明](../docs/official-services.md)生成 |
| loom-devops-use | `app` | `loom-devops`，需要本地站点管理器 |
| loom-memory | 根目录和 `memorylib` | `memory-use`，GitHub 来源为 memory-use。需要含 JSON 支持的 SQLite |
| loom-one-evals | `app`、`one_evals`、`cases`、`scenarios` | 私有 `loom-one-evals`，提供评测队列前端及案例目录。独立执行器、待测 One 目录、任务目录和调用者白名单由站点配置 |
| loom-diagram-use | 根目录、`core/archify`、`tools` | Linux `diagram-use`。随包提供固定渲染器，站点提供 Docker、渲染镜像与交换区 |
| loom-magpie-use | `apps/magpie-use` | Linux `magpie-use`，由站点配置 Magpie 网关与授权 |
| loom-oi-server-kit | `apps/<名称>`、`shared` | Linux `computer-use`、`diagram-composer`、`docker-use`、`dockerctl`、`file-kit`、`file-manager`。GUI 桥、Docker 权限、交换目录均按应用单独授予 |
| loom-oi-server-kit | `scripts/registry` 的子集打包格式 | Linux Bundle `loom-oi-server-kit`，只固定上一行的六个包，安装时不创建任何实例 |

三个 Linux worker（magpie-use、diagram-composer、file-kit）保留原有
`setpriv` 降权命令。需要具备相应降权能力的宿主。若 OIC 以 root 身份安装，
默认私有缓存对 UID 1000 不可读。先仅安装包，在隔离的宿主上为 UID 1000 提供
对该包程序文件的只读访问和必需目录的遍历权限，再创建实例。不要开放整个 OIC 状态目录。
不满足这些条件的宿主应跳过这三个实例。

不发布文档示例、模板、数据库、内嵌的旧 filesystem 清单、重复的旧 workspace 或旧 loom-devops。
涉及私有消息处理、专用消息桥和绑定个人主机的 sandbox-admin 同样排除。未审查的新清单不会自动加入。
各项排除原因可在构建清单的 `excluded` 中查看。
