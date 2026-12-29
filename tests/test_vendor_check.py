import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from maintainer import vendor_check as vendor


class VendorCheck(unittest.TestCase):
    def setUp(self):
        self.lock = json.loads(vendor.LOCK.read_bytes())
        self.assets = vendor.read_assets(vendor.HERE.parent)

    def test_offline_check_and_both_release_layouts(self):
        with patch("socket.socket", side_effect=AssertionError("unexpected network")), \
             patch("subprocess.run", side_effect=AssertionError("unexpected build")), \
             tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(vendor.check_files(self.lock, self.assets), 31)
            for prefix in ("", "ai-data-delivery/"):
                path = Path(tmp) / "release.zip"
                with zipfile.ZipFile(path, "w") as z:
                    z.writestr(prefix + "SKILL.md", "")
                    for name, data in self.assets.items():
                        z.writestr(prefix + vendor.VENDOR + name, data)
                self.assertEqual(vendor.check_files(self.lock, vendor.read_assets(None, path)), 31)

    def test_modified_bundle_or_notices_and_missing_sources_fail(self):
        for name in ("force-graph-3d.js", "elk-LICENSE.md", "force-graph-3d-LICENSE.txt"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                vendor.check_files(self.lock, {**self.assets, name: self.assets[name] + b" "})
        del self.assets["force-graph-3d-source.json"]
        with self.assertRaisesRegex(ValueError, "file set"):
            vendor.check_files(self.lock, self.assets)

    def test_inventory_must_agree_with_unchanged_notice_text(self):
        self.lock["npm"]["d3-array"]["license"] = "MIT"
        with self.assertRaisesRegex(ValueError, "inventory"):
            vendor.check_files(self.lock, self.assets)

    def test_integrity_checked_before_unpacking(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "3d-force-graph.tgz").write_bytes(b"invalid tarball")
            with self.assertRaisesRegex(ValueError, "integrity mismatch"):
                vendor.verify_archives(self.lock["npm"], self.assets, folder, folder)
            self.assertFalse((folder / "node_modules").exists())
