"""Regenerate the self-contained worker's discovery files with python -m sdk.generate."""

import json
from pathlib import Path

from sdk.contract import CALLS, CHANGES, GROUPS

HELP = {
    "discover": "查找有权使用的项目、环境和部署，可按域名、节点或线路反查。需要版本和可选服务名时，单独传 include_choices=true",
    "status": "按 target 查看端点、环境网络或部署状态，只有 routes 中通过验证的 URL 才能报告公网已通",
    "history": "按 target 查看操作、制品、备份或故障",
    "get_operation": "按 operation_id 或 plan_ref 查原操作，断线后先查再决定",
    "diagnose": "按部署或操作查看检查点、耗时与错误",
    "preflight": "用 action 和对应 input 预览变更，只有 ready 提供可提交的 plan_ref",
    "check_updates": "查看候选版本，不安装",
    "healthcheck": "核验在运行的副本，返回操作号",
    "build": "构建不可变候选版本",
    "publish": "构建并发布。部署目标选 deployment 或 project+environment+name。需要公网时可附 ingress 域名列表",
    "deploy": "安装已有版本。部署目标选 deployment 或 project+environment+name。可附 ingress 域名列表",
    "rollback": "退回本部署已验证版本，保留数据",
    "change_runtime": "选择 start、stop、restart 或 scale，扩容须给 replicas",
    "set_ingress": '仅改服务入口。给已部署端点加域名用 add:[{"domain":"music.example.com"}]。update/remove 按 ingress_id 并提供 status 的 ingress_revision 作为 expected_revision',
    "undeploy": "下线并保留持久数据",
    "backup": "对停写数据生成经核验的恢复点",
    "prune": "仅清理预检列出的不再引用的制品",
    "save_project": "登记或更新已授权来源",
    "remove_project": "按修订移除闲置项目登记",
    "set_policy": "按策略修订更新维护约束",
    "restore": "恢复到隔离副本，覆盖原数据另需停写和批准",
}


def generate():
    folder = Path(__file__).resolve().parents[1] / "app"
    services = {k: v.split() for k, v in GROUPS.items()}
    output = {}
    for action, (required, optional) in CALLS.items():
        helptext = HELP[action]
        if action in CHANGES:
            if action in ("deploy", "publish"):
                helptext += '。可选 ingress:[{"domain":"music.example.com"}]，按站点策略开放服务'
            req, opt = CHANGES[action]
            helptext += "。先调 preflight，action=" + action + "，input 必填 " + req
            if opt:
                helptext += "，其他字段 " + opt
            helptext += "。核准后仅提交 plan_ref 和 confirm=true。"
        props = {}
        for key in (required + " " + optional).split():
            if key == "confirm":
                props[key] = dict(type="boolean", const=True)
            elif key == "include_choices":
                props[key] = dict(type="boolean")
            elif key == "limit":
                props[key] = dict(type="integer", minimum=1, maximum=50)
            elif key in ("target", "input"):
                props[key] = dict(type="object")
            else:
                props[key] = dict(type="string", minLength=1)
        output[action] = dict(
            description=helptext,
            input_schema=dict(
                type="object",
                required=required.split(),
                properties=props,
                additionalProperties=False,
            ),
        )
    manifest = dict(
        version=1,
        app=dict(code="loom-devops"),
        runtime=dict(command=["python3", "-I", "-B", "-u", "worker.py"]),
        actions=output,
    )
    for filename, result in (("app.yaml", manifest), ("services.json", services)):
        (folder / filename).write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
        )


if __name__ == "__main__":
    generate()
