import unittest
import os
from pathlib import Path
from unittest.mock import patch

from providers.runtime import composition, compose_argv
from sdk.contract import Refusal


class TestComposeArgv(unittest.TestCase):
    def test_plugin_is_preferred(self):
        with patch("providers.runtime.command") as command:
            command.return_value = "Docker Compose version"
            self.assertEqual(compose_argv(), ["docker", "compose"])
            command.assert_called_once_with(["docker", "compose", "version"], timeout=5)

    def test_standalone_compose_is_fallback(self):
        with patch("providers.runtime.command") as command:
            command.side_effect = Refusal("provider_failed")
            self.assertEqual(compose_argv(), ["docker-compose"])

    def test_composition_uses_selected_runtime(self):
        with patch("providers.runtime.compose_argv", return_value=["docker-compose"]):
            self.assertEqual(
                composition(Path("/tmp"), {"project": "demo"}),
                [
                    "docker-compose",
                    "--env-file",
                    os.devnull,
                    "--project-name",
                    "demo",
                    "-f",
                    str(Path("/tmp") / "compose.yaml"),
                ],
            )


if __name__ == "__main__":
    unittest.main()
