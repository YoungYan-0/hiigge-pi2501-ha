"""Validate generated files with a fake session, never an account."""

import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import setup_local


class TestSetup(unittest.TestCase):
    def test_outside_and_private(self):
        with (
            tempfile.TemporaryDirectory() as td,
            patch("socket.socket.connect", side_effect=AssertionError("offline")),
        ):
            d = Path(td) / "new"
            args = (
                SimpleNamespace(token="example-only", uuid="demo", channel=1),
                "unit-test",
                8123,
                False,
            )
            with self.assertRaises(ValueError):
                setup_local.build(ROOT / "example-temp", *args)
            setup_local.build(d, *args)
            grant = json.loads((d / "grant.json").read_text())
            self.assertFalse(grant["allow_remote"])
            self.assertFalse((d / "grant.json").stat().st_mode & 0o077)
            self.assertTrue((d / "hiigge_pi2501/snow/vendor/api.py").is_file())
            self.assertFalse((d / "hiigge_pi2501/grant.json").exists())
            snapshot = json.loads((d / "config/hiigge_snapshot.yaml").read_text())
            self.assertEqual(snapshot["triggers"][0]["webhook_id"], grant["hook"])
            self.assertTrue(snapshot["triggers"][0]["local_only"])
            self.assertNotIn("example-only", str(snapshot))
            self.assertGreaterEqual(len(grant["hook"]), 40)
            with self.assertRaises(ValueError):
                setup_local.build(d, *args)


if __name__ == "__main__":
    unittest.main()
