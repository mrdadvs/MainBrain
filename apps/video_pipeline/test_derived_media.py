import concurrent.futures
import tempfile
import unittest
from pathlib import Path

from derived_media import copy_verified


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
