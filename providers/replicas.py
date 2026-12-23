"""Site-allocated Docker replicas. No container names, ports or Docker flags from callers."""

import re
from contextlib import nullcontext

from manager.ingress import path
from providers import runtime as rt
from sdk.contract import Refusal, digest, label, require


def _name(value):
    require(isinstance(value, str) and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value)
            and len(value) <= 63, "invalid_replica_name")
    return value


def _port(value):
    require(type(value) is int and 0 < value <= 65535, "invalid_port")
    return value


def validate(conf, shape):
    """Validate all slots before touching even the first member."""
    require(type(shape) is dict and shape.get("protocol", "http") in ("http", "websocket"),
            "unsupported_replica_probe")
    port = _port(shape.get("port"))
    require(_port(conf.get("container_port", port)) == port, "endpoint_port_mismatch")
    path(shape.get("health"))
    _name(conf.get("network"))
    members = conf.get("members")
    require(type(members) is list and members, "invalid_replicas")
    hosts, ports = set(), set()
    for member in members:
        require(type(member) is dict, "invalid_replicas")
        hosts.add(_name(member.get("name")))
        ports.add(_port(member.get("port")))
    require(len(hosts) == len(ports) == len(members), "duplicate_replica")
    wait = conf.get("wait", 12)
    require(type(wait) is int and 0 < wait <= 120, "invalid_wait")


def _slots(site, dep, unit, conf, shape):
    validate(conf, shape)
    namespace = _name(site["network"].get("namespace"))
    require(conf["network"].startswith(namespace + "-"), "foreign_network")
    require(shape.get("unit", unit) == unit, "endpoint_unit_mismatch")
    count = dep.get("replicas", len(conf["members"]))
    require(type(count) is int and 0 < count <= len(conf["members"]), "scale_unsupported")
    owner = label(dep["deployment"])
    base = namespace + "-app-" + digest([owner, label(unit)])[:16]
    result = []
    for index, member in enumerate(conf["members"]):
        name = _name(base + "-" + member["name"])
        labels = {
            "loom.deployment": name, "loom.namespace": namespace,
            "loom.owner": owner, "loom.unit": unit, "loom.member": member["name"],
            "loom.project": label(dep["project"]), "loom.environment": label(dep["environment"]),
        }
        result.append(dict(
            name=name, member=member["name"], labels=labels, active=index < count,
            address=f'{name}:{shape["port"]}', network=conf["network"],
            port=shape["port"], local=member["port"], wait=conf.get("wait", 12),
            probe=f'http://127.0.0.1:{member["port"]}{shape["health"]}',
        ))
    return result


def backends(site, dep, unit, conf, shape):
    """Stable, internal gateway targets. Call verify before admitting traffic."""
    return {s["member"]: s["address"] for s in _slots(site, dep, unit, conf, shape)
            if s["active"]}


def _image(value):
    require(isinstance(value, str) and re.fullmatch("sha256:[0-9a-f]{64}", value), "bad_image")
    return value


def _owned(slot):
    row = rt.current(slot["name"])
    if row is None:
        return None
    labels = row["Config"].get("Labels") or {}
    host = row["HostConfig"]
    require(
        row.get("Name") == "/" + slot["name"] and re.fullmatch("[0-9a-f]{64}", row.get("Id", ""))
        and all(labels.get(k) == v for k, v in slot["labels"].items()), "foreign_container",
    )
    require(
        host["NetworkMode"] == slot["network"] and host["PortBindings"] == {
            f'{slot["port"]}/tcp': [{"HostIp": "127.0.0.1", "HostPort": str(slot["local"])}]
        }, "replica_slot_changed",
    )
    _image(row["Image"])
    return row


def _check(slot, image=None, expected_id=None):
    row = _owned(slot)
    require(row and row["State"]["Running"], "health_failed")
    require(image is None or row["Image"] == image, "wrong_image")
    require(expected_id is None or row["Id"] == expected_id, "replica_changed")
    rt.probe(slot["probe"], slot["wait"])
    actual = _owned(slot)
    require(actual and actual["Id"] == row["Id"] and actual["State"]["Running"],
            "replica_changed")


def verify(site, dep, unit, conf, shape):
    for slot in _slots(site, dep, unit, conf, shape):
        if slot["active"]:
            _check(slot)


def _create(slot, artifact):
    labels = [v for k, value in slot["labels"].items() for v in ("--label", k + "=" + value)]
    return rt.docker(
        "run", "-d", "--name", slot["name"], "--network", slot["network"],
        "--restart", "unless-stopped", "--security-opt", "no-new-privileges",
        "--pull", "never", "-p", f'127.0.0.1:{slot["local"]}:{slot["port"]}',
        *labels, artifact,
    )


def _roll(slot, old, artifact, op, config):
    from providers import gateway

    previous = old and old["Image"]
    if old and previous == artifact and old["State"]["Running"] and op != "restart":
        return _check(slot, artifact, old["Id"])
    if old and previous != artifact:
        require(op == "apply", "wrong_image")
    # Stop/undeploy and scale-in are pre-drained by the ingress controller.
    with gateway.drain(config, slot["address"]) if config else nullcontext():
        if old and previous == artifact:
            rt.docker("restart" if old["State"]["Running"] else "start", old["Id"])
            return _check(slot, artifact, old["Id"])
        if old:
            rt.docker("rm", "-f", old["Id"])
        try:
            cid = _create(slot, artifact)
            _check(slot, artifact, cid)
        except Refusal as error:
            if not old or error.code == "outcome_unknown":
                raise
            # Restore this slot before re-admitting traffic. The executor decides
            # whether the other successful slots must roll back too.
            try:
                failed = _owned(slot)
                if failed:
                    require(failed["Image"] == artifact, "replica_changed")
                    rt.docker("rm", "-f", failed["Id"])
                cid = _create(slot, previous)
                _check(slot, previous, cid)
            except Refusal:
                raise Refusal("outcome_unknown") from None
            raise


def action(site, dep, unit, conf, op, artifact, shape):
    """Roll one member at a time. Only mutate pinned IDs of fully owned slots."""
    require(op in ("apply", "probe", "scale", "start", "restart", "stop", "undeploy"),
            "unsupported_replica_operation")
    _image(artifact)
    slots = _slots(site, dep, unit, conf, shape)
    existing = [(slot, _owned(slot)) for slot in slots]
    if op == "probe":
        for slot, row in existing:
            if slot["active"]:
                _check(slot, artifact)
            else:
                require(not row, "replica_count_changed")
        return
    if op not in ("stop", "undeploy"):
        gateway = site["network"].get("gateway")
        require(gateway or not dep.get("ingress"), "gateway_not_configured")
        for slot, row in existing:
            if slot["active"]:
                _roll(slot, row, artifact, op, gateway)
    for slot, row in reversed(existing):
        if not row:
            continue
        if op == "stop":
            if row["State"]["Running"]:
                rt.docker("stop", row["Id"])
        elif op == "undeploy" or not slot["active"]:
            rt.docker("rm", "-f", row["Id"])
