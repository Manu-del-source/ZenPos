"""Unit tests for the sealed installer payload (portable; no real user files)."""
import json
from pathlib import Path
import tempfile
import unittest

from verify_bundle import MANIFEST, seal, validate_windows_paths, verify

FILES = ["ZenPOS.exe", "resources/runtime/python.exe", "resources/server/runtime.py",
         "resources/server/vendor/dotenv/__init__.py", "resources/pgsql/bin/postgres.exe"]


class BundleIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for name in FILES:
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"test content\n")

    def test_seal_and_verify(self):
        seal(self.root)
        verify(self.root)

    def test_reject_corruption(self):
        seal(self.root)
        (self.root / FILES[3]).write_bytes(b"\0" * 4)
        with self.assertRaisesRegex(RuntimeError, "Checksum mismatch"):
            verify(self.root)

    def test_reject_nul_sources_before_sealing(self):
        (self.root / FILES[3]).write_bytes(b"\0" * 4)
        with self.assertRaisesRegex(RuntimeError, "NUL bytes"):
            seal(self.root)

    def test_reject_missing_file(self):
        seal(self.root)
        (self.root / FILES[4]).unlink()
        with self.assertRaisesRegex(RuntimeError, "Missing or invalid"):
            verify(self.root)

    def test_reject_malformed_manifest(self):
        seal(self.root)
        (self.root / MANIFEST).write_text(json.dumps({}))
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            verify(self.root)

    def test_windows_ascii_paths_allow_spaces(self):
        validate_windows_paths(self.root / "Stage", self.root / "Program Files", self.root / "Local AppData")

    def test_windows_reject_unicode_program_path(self):
        with self.assertRaisesRegex(RuntimeError, "ASCII-only installation folder"):
            validate_windows_paths(self.root / "Stage", self.root / "Caf\u00e9", self.root / "Local AppData")

    def test_windows_reject_unicode_data_path(self):
        with self.assertRaisesRegex(RuntimeError, "ASCII-only business data folder"):
            validate_windows_paths(self.root / "Stage", self.root / "Program Files", self.root / "Caf\u00e9")

    def test_reject_path_escape(self):
        seal(self.root)
        manifest = self.root / MANIFEST
        records = json.loads(manifest.read_text())
        records["../outside.txt"] = "0" * 64
        manifest.write_text(json.dumps(records))
        with self.assertRaisesRegex(RuntimeError, "Missing or invalid"):
            verify(self.root)


if __name__ == "__main__":
    unittest.main()
