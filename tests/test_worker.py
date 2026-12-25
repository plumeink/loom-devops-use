"""The worker must not forward an unbound or ambiguous grant to the manager."""
import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app import worker


class WorkerScope(unittest.TestCase):
    def test_require_exact_instance_identity_and_action(self):
        ctx = dict(instance_ref="inst-lab", access_identity="consumer:inst-lab:READ")
        grant = dict(instance_ref="inst-lab", identity=ctx["access_identity"], actions=["status"],
                     grant_file="/unused")
        with patch("app.worker.Path") as path:
            for context, grants in [
                (dict(vmcp_id="inst-lab", access_identity=ctx["access_identity"]), [grant]),
                (dict(ctx, instance_ref="inst-other"), [grant]),
                (dict(ctx, access_identity="other"), [grant]),
                (ctx, [dict(grant, actions=["history"])]),
                (ctx, [dict(grant, actions="status")]),
                (ctx, [grant, grant]),
            ]:
                with self.subTest(context=context, grants=grants):
                    with self.assertRaises((ValueError, KeyError)):
                        worker.invoke(dict(allowed_callers=grants), dict(context=context, handler="status"))
            path.assert_not_called()


class WorkerFrames(unittest.TestCase):
    def test_an_answer_above_the_frame_budget_becomes_a_typed_error(self):
        output = io.BytesIO()
        with patch("sys.stdout", SimpleNamespace(buffer=output)):
            worker.emit(type="result", call_id="call-1", result={"blob": "a" * (1 << 20)})
        answer = json.loads(output.getvalue())
        self.assertEqual(answer["type"], "error")
        self.assertEqual(answer["call_id"], "call-1")
        self.assertEqual(answer["error"]["code"], "RESULT_TOO_LARGE")

    def test_ready_offers_json_and_a_start_frame_may_fill_the_budget(self):
        start = json.dumps({
            "type": "start", "protocol": 1,
            "config": {"port": 18851, "allowed_callers": [], "note": "x" * (700 * 1024)},
        }).encode() + b"\n"
        invoke = json.dumps({
            "type": "invoke", "call_id": "call-1", "handler": "status",
            "input": {}, "context": {"access_identity": "identity", "vmcp_id": "workbench",
                                     "instance_ref": "instance"},
        }).encode() + b"\n"
        output = io.BytesIO()
        stdin = SimpleNamespace(buffer=io.BytesIO(start + invoke))
        with patch("sys.stdin", stdin), patch("sys.stdout", SimpleNamespace(buffer=output)), \
                patch.object(worker, "invoke", return_value={"ok": True}):
            self.assertIsNone(worker.main())
        ready, result = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(ready["type"], "ready")
        self.assertEqual(ready["result_formats"], ["json"])
        self.assertEqual(result["type"], "result")
        self.assertEqual(result["result"], {"ok": True})
