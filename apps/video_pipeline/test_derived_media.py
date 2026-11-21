import concurrent.futures
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from derived_media import copy_verified
from util_ffmpeg import build_lightweight_proxy, ffprobe


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg not installed")
class TestLightweightProxy(unittest.TestCase):
    def _make_source(self, path: Path, with_audio: bool):
        cmd = ["ffmpeg", "-y", "-loglevel", "error",
               "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=25:duration=1"]
        if with_audio:
            cmd += ["-f", "lavfi", "-i", "sine=frequency=440:duration=1"]
        cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
        if with_audio:
            cmd += ["-c:a", "aac", "-shortest"]
        cmd.append(str(path))
        subprocess.run(cmd, check=True)

    def test_proxy_is_360p_h264_with_optional_audio(self):
        for with_audio in (True, False):
            with self.subTest(with_audio=with_audio), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                src = root / "src.mp4"
                out = root / "nested" / "proxy.mp4"
                self._make_source(src, with_audio)

                build_lightweight_proxy(str(src), str(out))

                self.assertTrue(out.exists())
                streams = ffprobe(str(out))["streams"]
                video = [s for s in streams if s["codec_type"] == "video"]
                audio = [s for s in streams if s["codec_type"] == "audio"]
                self.assertEqual(len(video), 1)
                self.assertEqual(video[0]["codec_name"], "h264")
                self.assertEqual((video[0]["width"], video[0]["height"]), (640, 360))
                self.assertEqual(len(audio), 1 if with_audio else 0)


class TestCopyVerified(unittest.TestCase):
    def test_copy_verified_writes_expected_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src.bin"
            dst = root / "nested" / "dst.bin"
            payload = b"mainbrain-derived-copy"
            src.write_bytes(payload)

            copy_verified(src, dst)

            self.assertTrue(dst.exists())
            self.assertEqual(dst.read_bytes(), payload)
            leftovers = list(dst.parent.glob("*.tmp"))
            self.assertEqual(leftovers, [])

    def test_copy_verified_handles_concurrent_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src.bin"
            dst = root / "dst.bin"
            payload = b"x" * 1024
            src.write_bytes(payload)

            def publish() -> None:
                copy_verified(src, dst)

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
                futures = [executor.submit(publish) for _ in range(2)]
                for future in futures:
                    future.result()

            self.assertTrue(dst.exists())
            self.assertEqual(dst.read_bytes(), payload)
            leftovers = list(root.glob("*.tmp"))
            self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
