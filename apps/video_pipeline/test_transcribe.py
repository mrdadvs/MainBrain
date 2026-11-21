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


class TestWhisperPreflight(unittest.TestCase):
    def test_preflight_loads_model_from_local_cache_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"MB_MODEL_CACHE": tmp}, clear=True):
                with patch.object(transcribe, "WhisperModel") as model_cls:
                    result = transcribe.preflight_whisper_model("small")

        model_cls.assert_called_once()
        self.assertTrue(model_cls.call_args.kwargs["local_files_only"])
        self.assertEqual(result["cache_root"], tmp)

    def test_preflight_reports_missing_model_without_downloading(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"MB_MODEL_CACHE": tmp}, clear=True):
                with patch.object(transcribe, "WhisperModel", side_effect=OSError("not cached")) as model_cls:
                    with self.assertRaises(RuntimeError) as ctx:
                        transcribe.preflight_whisper_model("small")

        self.assertIn("not loadable", str(ctx.exception))
        self.assertTrue(model_cls.call_args.kwargs["local_files_only"])


if __name__ == "__main__":
    unittest.main()
