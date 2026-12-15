"""Run with: python3 -m unittest backup/test_verify_raw.py (no age or database needed)."""

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import verify_raw  # noqa: E402


class VerifyRaw(unittest.TestCase):
    def test_missing_files_are_reported_and_the_rest_still_checked(self):
        good = b"SYNTHETIC raw bytes"
        with tempfile.TemporaryDirectory() as tmp:
            outbox = Path(tmp)
            (outbox / "raw").mkdir()
            (outbox / "raw" / "a.json.age").write_bytes(b"x")
            (outbox / "raw" / "c.json.age").write_bytes(b"x")
            rows = [
                ("a.json", hashlib.sha256(good).hexdigest()),
                ("b.json", "0" * 64),  # file absent
                ("c.json", "1" * 64),  # file present, wrong checksum
            ]
            result = verify_raw.verify(rows, outbox, "id", lambda _p, _i: good)
        self.assertEqual(result, (1, 1, 1))


if __name__ == "__main__":
    unittest.main()
