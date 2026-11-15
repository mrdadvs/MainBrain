import importlib
import os
import unittest
from unittest.mock import patch


class TestWorkerGating(unittest.TestCase):
    def _load_module(self, env: dict[str, str]):
        with patch.dict(os.environ, env, clear=False):
            import mcp_server_http
            return importlib.reload(mcp_server_http)

    def test_workers_disabled_by_default(self):
        module = self._load_module(
            {
                "MB_ENABLE_BACKGROUND_WORKERS": "0",
                "MB_WORKER_ROLE": "api",
                "MB_PRIMARY_WORKER_ROLE": "primary",
            }
        )
        self.assertFalse(module.should_run_background_workers())

    def test_workers_enabled_for_primary_role_only(self):
        module = self._load_module(
            {
                "MB_ENABLE_BACKGROUND_WORKERS": "1",
                "MB_WORKER_ROLE": "primary",
                "MB_PRIMARY_WORKER_ROLE": "primary",
            }
        )
        self.assertTrue(module.should_run_background_workers())

        module = self._load_module(
            {
                "MB_ENABLE_BACKGROUND_WORKERS": "1",
                "MB_WORKER_ROLE": "api",
                "MB_PRIMARY_WORKER_ROLE": "primary",
            }
        )
        self.assertFalse(module.should_run_background_workers())


if __name__ == "__main__":
    unittest.main(verbosity=2)
