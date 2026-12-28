import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from maintainer import build_skill


class CommunityPackage(unittest.TestCase):
    def test_extra_static_files_are_not_distributed(self):
        self.assertEqual(build_skill.runtime_paths([
            "workbench/static/index.html", "workbench/static/users.json",
            "workbench/static/.env", "docs/images/ai-data-delivery.png",
        ]), ["workbench/static/index.html"])

    def test_same_payload_and_offline_handoff_in_either_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            entries = {}
            for path in build_skill.RUNTIME:
                src = build_skill.ROOT / path
                self.assertTrue(src.is_file(), path)
                entries["LICENSE.md" if path == "LICENSE" else path] = src.read_bytes()
            for name, prefix in (("install", "ai-data-delivery/"), ("community", "")):
                target = folder / (name + ".zip")
                sha = build_skill.write_archive(target, entries, prefix)
                self.assertEqual(sha, hashlib.sha256(target.read_bytes()).hexdigest())
                with zipfile.ZipFile(target) as archive:
                    self.assertEqual(archive.read(prefix + "SKILL.md"), entries["SKILL.md"])
                    self.assertEqual({k.removeprefix(prefix) for k in archive.namelist()}, set(entries))
                    archive.extractall(folder / name)
                demo = folder / name / prefix / "examples/ontology/demo.py"
                data = json.loads(subprocess.check_output(
                    [sys.executable, "-I", "-B", "-S", str(demo)], cwd=folder, timeout=30))
                self.assertEqual([r[1:] for r in data["rows"]], [[11, 8], [11, 9], [11, 8]])
                self.assertEqual(data["citations"]["2026-02"], ["exception", "normal"])
                self.assertEqual(data["receipt_after_withdrawal"], "blocked")
                self.assertEqual(data["still_available"], [data["rows"][0], data["rows"][2]])
