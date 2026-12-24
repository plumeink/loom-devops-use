"""The worker must not forward an unbound or ambiguous grant to the manager."""
import unittest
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
