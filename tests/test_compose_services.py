import unittest

from manager.api import compose_services


class FakeDB:
    def __init__(self, release):
        self.release = release

    def get(self, kind, key, must=True):
        assert kind == "release"
        return self.release


class ComposeServices(unittest.TestCase):
    def test_lists_managed_compose_steps(self):
        release = dict(spec=dict(compose=dict(steps=[
            dict(service="ois"), dict(service="ra")
        ])))
        self.assertEqual(compose_services(FakeDB(release), dict(release_id="rel-1")), ["ois", "ra"])

    def test_omits_regular_deployments_and_missing_releases(self):
        self.assertEqual(compose_services(FakeDB(dict(spec={})), {}), [])
        self.assertEqual(compose_services(FakeDB(None), {}), [])


if __name__ == "__main__":
    unittest.main()
