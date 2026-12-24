"""Public service descriptions. Only a site operator can bind a trusted source."""

import re
import subprocess

from sdk.contract import Refusal, fields, label, require

# id, display name, icon, purpose, setup requirement
LOOM = (
    ("ra", "Remote Agent", "terminal", "在网页里和 Agent 对话，让它在工作区完成任务。", "准备模型连接和 RA 配置。使用工作区时还需连接 OIS。"),
    ("ois", "OI Server", "flow", "集中发现设备和工具，把调用路由到对应主机。", "准备 OIS 配置、事件存储与设备接入地址。"),
    ("one", "Loom One", "spark", "运行 One 的个人空间、持续思考与协作。", "准备 One 发行包，连接 RA、OI、Chat、记忆和场景服务。"),
    ("devops", "Loom DevOps", "stack", "管理项目发布、服务状态和访问入口。", "使用独立的管理库与站点目录，避免覆盖当前管理台。"),
    ("oic", "OI Client", "server", "把主机上的应用与工作区接入 OIS。", "准备目标主机、OIS 地址和设备授权。"),
    ("chat", "Loom Chat", "chat", "保存会话和群聊消息，向参与者实时投递。", "准备已接入 OIS 的 OIC、Chat 专用 PostgreSQL 库、共享 Redis 事件流和 Chat 身份绑定。"),
    ("memory", "Memory Use", "database", "为 Agent 保存和检索经历、实体与关系。", "准备已核准的 OIC 应用包和记忆存储。"),
    ("scene", "3D Scene", "cube", "托管三维场景，支持多人访问和回看。", "准备场景服务端、存储目录和访问配置。"),
    ("magpie", "Magpie", "branch", "统一连接模型供应商，管理模型和调用路由。", "准备固定版本的网关镜像和模型供应商配置。"),
    ("registry", "OI Registry", "box", "维护应用包索引，供设备查找应用和选择版本。", "准备已接入 OIS 的 OIC、核准的 Registry 包和索引目录，分别授权查询与发布。"),
    ("diagram", "Diagram Use", "grid", "把图表描述渲染成可分享的文件。", "准备渲染镜像和应用运行环境。"),
)
INFRA = (
    ("postgres", "PostgreSQL", "database", "为服务提供持久化关系数据库。", "准备 PostgreSQL 镜像、独立数据目录、内网和口令文件。"),
    ("redis", "Redis", "stack", "为多个副本提供共享缓存与事件通道。", "准备 Redis 镜像、独立数据目录、内网和含口令的 Redis 配置文件。"),
    ("nginx", "Nginx", "flow", "按域名和路径转发请求，在服务副本间分配流量。", "准备内网网关配置和专用监听端口。"),
    ("caddy", "Caddy", "shield", "接收公网 HTTPS 流量并管理证书。", "准备公网节点、证书目录与域名准入配置。"),
    ("frps", "FRP 服务端", "world", "在公网节点接收来自内网的隧道连接。", "准备公网监听地址、专用端口和认证配置。"),
    ("frpc", "FRP 客户端", "link", "把内网服务接到指定的公网节点。", "准备 FRPS 地址、站点授权和业务线路配置。"),
    ("alist", "AList", "folder", "为 File Store 提供共享文件和 WebDAV 存储。", "准备独立的挂载目录和 WebDAV 访问配置。"),
)
SERVICES = {
    key: dict(title=title, icon=icon, description=description, setup=setup, group=group)
    for group, entries in (("loom", LOOM), ("infra", INFRA))
    for key, title, icon, description, setup in entries
}
SERVICES["registry"]["launch"] = "由现有 OIC 托管应用包索引，查询与发布分别授权。"
SERVICES["chat"]["launch"] = (
    "同时启动仅监听回环地址的 Chat 服务和同机 OI 适配器。会话持久保存，按绑定身份访问。"
)


def official_id(source):
    """Never trust a repository name, project name or the contents of a manifest."""
    service = source.get("official")
    if "github" in source or not isinstance(service, str):
        return None
    return service if service in SERVICES else None


def annotate(item, source, grant):
    service = official_id(source)
    if not service:
        return
    item["official"] = service
    needs = ["publish"] + ([] if item["registered"] else ["save_project"])
    item["can_launch"] = (
        "current" in item and not source.get("approve_digest")
        and all(grant.has("actions", a) for a in [*needs, "build", "deploy", "get_operation"])
        and all(grant.has("approvals", a) for a in needs)
    )


def _can_view(grant, environment):
    return (
        grant.has("catalog_links", environment)
        and grant.has("environments", environment)
        and grant.has("actions", "discover")
        and grant.has("actions", "status")
    )


def _links(env):
    """Ignore malformed entries without making the rest of discovery unavailable."""
    links = env.get("catalog_links")
    if not isinstance(links, dict):
        return
    for key, item in links.items():
        try:
            label(key)
            fields(item, "official name", "container unit")
        except Refusal:
            continue
        name = item["name"]
        if not (official_id(item) and isinstance(name, str) and name.strip() and name.isprintable()):
            continue
        if ("container" in item) == ("unit" in item):
            continue
        if "container" in item:
            target, pattern = item["container"], r"[A-Za-z0-9][A-Za-z0-9_.-]+"
        else:
            target, pattern = item["unit"], r"[A-Za-z0-9][A-Za-z0-9_.:@-]*\.service"
        if isinstance(target, str) and re.fullmatch(pattern, target):
            yield key, item


def link_choices(site, grant):
    """Return public descriptions only. Discovery never queries the host."""
    result = []
    for environment, env in site["environments"].items():
        if not env.get("catalog_links") or not _can_view(grant, environment):
            continue
        try:
            label(environment)
        except Refusal:
            continue
        for key, item in _links(env):
            result.append(dict(id=key, environment=environment,
                               official=item["official"], name=item["name"]))
    return result


def _read_states(command):
    try:
        # Both tools can return valid rows and a nonzero exit code for a
        # partially missing batch. Never forward diagnostics to the browser.
        return subprocess.run(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=3, encoding="utf-8", errors="replace",
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _containers(names):
    states = {}
    if names:
        output = _read_states([
            "docker", "inspect", "--type", "container", "--format",
            "{{.Name}} {{.State.Status}}", "--", *names,
        ])
        for line in output.splitlines():
            name, _, status = line.partition(" ")
            name = name.removeprefix("/")
            if name in names:
                states[name] = {"running": "running", "exited": "stopped",
                                "created": "stopped", "dead": "failed"}.get(status, "unknown")
    return states


def _units(names):
    states = {}
    if names:
        output = _read_states([
            "systemctl", "show", "--no-pager", "--property=Id,LoadState,ActiveState",
            "--", *names,
        ])
        for record in output.split("\n\n"):
            row = dict(line.split("=", 1) for line in record.splitlines() if "=" in line)
            name = row.get("Id")
            if name in names and row.get("LoadState") == "loaded":
                states[name] = {"active": "running", "inactive": "stopped",
                                "failed": "failed"}.get(row.get("ActiveState"), "unknown")
    return states


def official_status(site, grant, args):
    """Read only the explicitly linked names in one authorized environment."""
    fields(args, "environment")
    environment = label(args["environment"])
    require(_can_view(grant, environment), "denied")
    require(environment in site["environments"], "not_found")
    links = dict(_links(site["environments"][environment]))
    containers = _containers(sorted({v["container"] for v in links.values() if "container" in v}))
    units = _units(sorted({v["unit"] for v in links.values() if "unit" in v}))
    return dict(states={
        key: (containers.get(v["container"], "unknown") if "container" in v
              else units.get(v["unit"], "unknown"))
        for key, v in links.items()
    })
