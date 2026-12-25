"""No Docker access. Map a trusted OIC identity and explicit actions to a site grant."""

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ACTIONS = json.loads(Path(__file__).with_name("app.yaml").read_text("utf8"))["actions"]
MAX_FRAME_BYTES = 1 << 20


def emit(**packet):
    body = json.dumps(packet, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
    if len(body) > MAX_FRAME_BYTES and packet.get("type") == "result":
        packet = dict(
            type="error",
            call_id=packet.get("call_id"),
            error=dict(code="RESULT_TOO_LARGE", message="result exceeds the frame budget"),
        )
        body = json.dumps(packet, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
    sys.stdout.buffer.write(body)
    sys.stdout.buffer.flush()


class LocalOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def invoke(config, frame):
    ctx = frame["context"]
    ref = ctx["instance_ref"]
    name = frame["handler"]
    identity = ctx["access_identity"]
    if not identity or not ref or name not in ACTIONS:
        raise ValueError()
    (grant,) = [
        g
        for g in config["allowed_callers"]
        if identity == g["identity"] and ref == g["instance_ref"]
        and isinstance(g["actions"], list) and name in g["actions"]
    ]
    path = Path(grant["grant_file"])
    if not path.is_absolute() or path.is_symlink():
        raise ValueError()
    token = path.read_text(encoding="utf8").strip()
    body = dict(
        action=name,
        input=frame["input"],
        request_id=ctx.get("idempotency_key") or frame["call_id"],
    )
    url = "http://127.0.0.1:%d/v1/call" % int(config["port"])
    request = urllib.request.Request(
        url,
        json.dumps(body).encode(),
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
        },
    )
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), LocalOnly)
    try:
        with client.open(request, timeout=25) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return dict(error=json.load(e).get("error", "request_rejected"))


def main():
    stream = sys.stdin.buffer
    packet = json.loads(stream.readline(MAX_FRAME_BYTES))
    if packet.get("type") != "start" or packet.get("protocol") != 1:
        return 2
    config = packet["config"]
    emit(
        type="ready",
        protocol=1,
        handlers=list(ACTIONS),
        result_formats=["json"],
    )
    for line in stream:
        frame = json.loads(line)
        if frame["type"] == "cancel":
            continue
        cid = frame.get("call_id", "")
        try:
            if frame["type"] != "invoke" or not cid:
                raise ValueError()
            result = invoke(config, frame)
            if "error" not in result:
                emit(type="result", call_id=cid, result=result)
                continue
            code = result["error"]
        except (KeyError, ValueError, TypeError):
            code = "access_denied"
        except OSError:
            code = "manager_unavailable"
        emit(type="error", call_id=cid, error=dict(code=code.upper(), message=code))


if __name__ == "__main__":
    sys.exit(main())
