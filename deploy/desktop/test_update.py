"""Exercise the actual updater against a temporary till, without a live DB."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import apply_cashier_update as updater
import runtime


class UpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.server = self.root / "resources/server"
        self.data = self.root / "data/zenpos-desktop"
        self.data.mkdir(parents=True)
        (self.data / ".env").write_text("keep")
        self.package = self.root / "server-update.zip"
        self.manifest = self.root / "bundle-sha256.json"
        self.manifest.write_text(json.dumps({"unrelated": "keep", "resources/server/frontend/old": "old"}))
        self.server.mkdir(parents=True)
        (self.server / "version.txt").write_text("a" * 40)
        with ZipFile(self.package, "w") as z:
            for name in ("main.cjs", "package.json", "runtime.py", "worker.py"):
                folder = self.root / "resources/app" if name in ("main.cjs", "package.json") else self.server
                folder.mkdir(exist_ok=True)
                shutil.copyfile(Path(__file__).with_name("runtime.py"), folder / name)
                z.write(folder / name, "compat/" + name)
            for name in ("api/requirements/base.txt", "frontend/index.html", "api/manage.py"):
                path = self.server / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("old")
                z.writestr(name, "old" if "requirements" in name else "new")
            z.writestr("version.txt", "b" * 40)
        self.enterContext(patch.object(updater, "EXPECTED", hashlib.sha256(self.package.read_bytes()).hexdigest()))
        self.enterContext(patch.dict("os.environ", XDG_DATA_HOME=str(self.data.parent), LOCALAPPDATA=str(self.data.parent)))
        self.enterContext(patch("builtins.input", return_value="UPDATE"))

    def apply(self):
        updater.update(self.root, self.package)

    def test_repeat_and_manifest(self):
        updater.update(self.root, self.package, check=True)
        self.assertEqual(updater.revision(self.server), "a" * 40)
        self.apply()
        self.apply()
        self.assertEqual((self.server / "frontend/index.html").read_text(), "new")
        self.assertEqual((self.data / ".env").read_text(), "keep")
        self.assertEqual(updater.revision(self.server.parent / "server-before-aaaaaaaaaaaa"), "a" * 40)
        records = json.loads(self.manifest.read_text())
        self.assertEqual(records["unrelated"], "keep")
        self.assertNotIn("resources/server/frontend/old", records)
        self.assertEqual(records["resources/server/frontend/index.html"], hashlib.sha256(b"new").hexdigest())

    def test_corruption(self):
        self.package.write_bytes(b"damaged")
        with self.assertRaisesRegex(RuntimeError, "Checksum"):
            self.apply()

    def test_incompatible(self):
        (self.server / "api/requirements/base.txt").write_text("different")
        with self.assertRaisesRegex(RuntimeError, "dependencies"):
            self.apply()

    def test_running(self):
        with runtime.service_lock(self.data), self.assertRaisesRegex(RuntimeError, "running"):
            self.apply()

    def test_rollback(self):
        with patch.object(Path, "replace", side_effect=PermissionError), self.assertRaises(PermissionError):
            self.apply()
        self.assertEqual(updater.revision(self.server), "a" * 40)
        self.assertEqual((self.server / "frontend/index.html").read_text(), "old")


if __name__ == "__main__":
    unittest.main()
