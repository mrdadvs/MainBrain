import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import transcribe


class TestTranscribeCacheConfig(unittest.TestCase):
    def test_configure_model_cache_sets_writable_envs(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"MB_MODEL_CACHE": tmp}, clear=True):
                cache_root = transcribe._configure_model_cache()

                self.assertEqual(cache_root, Path(tmp))
                self.assertEqual(os.environ.get("XDG_CACHE_HOME"), tmp)
                self.assertTrue(os.environ.get("HF_HOME", "").startswith(tmp))
                self.assertTrue(os.environ.get("TORCH_HOME", "").startswith(tmp))


if __name__ == "__main__":
    unittest.main()
