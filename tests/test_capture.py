"""An FDE authors once and an offline consumer independently resolves the ontology."""
import copy
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from workbench.store import Store


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "examples" / "semantic-workbench"


class CaptureTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory(prefix="建模 空格 ")
        self.addCleanup(home.cleanup)
        self.directory = Path(home.name)
        self.project = self.directory / "项目"
        self.path = self.directory / "现场笔记.json"

    def cli(self, script, *args, fail=False):
        p = subprocess.run([sys.executable, "-B", "-X", "utf8", ROOT / "scripts" / (script + ".py"),
                            *map(str, args)], cwd=self.directory, capture_output=True, encoding="utf-8")
        self.assertEqual(p.returncode, 2 if fail else 0, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def knowledge(self, *args):
        return self.cli("knowledge", "--project", self.project, *args)["result"]

    def capture(self, notes, *args, fail=False):
        self.path.write_text(notes if isinstance(notes, str) else json.dumps(notes, ensure_ascii=False),
                             encoding="utf-8-sig")
        return self.cli("capture", "--project", self.project, "--file", self.path, *args, fail=fail)

    def docs(self):
        self.knowledge("import", "--file", FIXTURES / "transport.sql", "--seed-draft")
        self.knowledge("import", "--file", FIXTURES / "transport-v1.txt")
        doc = (ROOT / "references" / "capture.md").read_text(encoding="utf-8")
        return [json.loads(block) for block in re.findall(r"```json\n(.+?)\n```", doc, re.S)]

    def test_documented_example_and_correction_offline(self):
        notes, correction = self.docs()
        store = Store(self.project)
        before = store.read()
        preview = self.capture(notes, "--preview", "--confirm")
        self.assertEqual(store.read(), before)
        self.assertEqual(preview["mode"], "preview")
        self.assertEqual(preview["result"]["inspection"]["blockers"], 0)
        self.assertEqual(preview["capture"]["citation_uses"], 6)
        self.assertEqual(preview["capture"]["distinct_citations"], 3)
        field = preview["capture"]["physical_ids"]["@vehicle.id"]
        flags = ["--revision", preview["revision"], "--confirm", "--operation-id", "first"]
        saved = self.capture(notes, *flags)
        self.assertEqual(saved, self.capture(notes, *flags))
        self.assertEqual(len(saved["result"]["result"]["asset_ids"]), 8)

        package = self.directory / "离线核对.zip"
        self.knowledge("export", "--id", "maintains", "--id", "abnormal", "--out", package)

        def read(*args):
            return self.cli("semantic_read", "--package", package, *args)

        self.assertTrue(read("verify")["complete"])
        path = read("path", "--from-id", "firm", "--to-id", "car")
        self.assertEqual([n["id"] for n in path["nodes"]], ["firm", "maintains", "car"])
        self.assertEqual(read("path", "--from-id", "car", "--to-id", "firm")["status"], "no_declared_path")
        ctx = read("context", "--id", "abnormal")
        self.assertNotIn("maintains", ctx["required_asset_ids"])
        rows = {a["id"]: a for a in ctx["assets"]}
        self.assertEqual(rows["identity"]["to"], field)
        self.assertEqual(rows["identity"]["relation_type"], "maps_to")
        self.assertEqual(rows[field]["properties"]["column"], "id")
        self.assertEqual(rows["distinct"]["properties"]["requirement"], "只计一辆")
        ev = read("sources", "--id", "distinct")["evidence"][0]
        self.assertEqual(ev["assertion"]["quote"], notes["evidence"]["count"]["quote"])
        self.assertEqual(ev["source_name"], "transport-v1.txt")
        self.assertTrue(ev["fragment"]["id"])
        rev = store.read()["revision"]
        self.capture(correction, "--revision", rev, fail=True)
        self.assertEqual(store.read()["revision"], rev)
        correction.update(domain="不得覆盖已保存的业务域", scope="也不覆盖范围")
        self.capture(correction, "--revision", rev, "--confirm")
        updated = next(a for a in self.knowledge("state")["assets"] if a["id"] == "abnormal")
        for key in ("domain", "scope", "refs"):
            self.assertEqual(updated[key], rows["abnormal"][key])
        self.assertEqual(updated["properties"]["unit"], "辆")
        self.assertEqual(updated["properties"]["inclusions"], "在册车辆当日有效异常")
        self.assertEqual(updated["evidence"][1]["actor"], "合成演练负责人")
        self.assertIn("在册", updated["definition"])
        self.assertEqual(read("context", "--id", "abnormal")["assets"], ctx["assets"])

    def test_rollback_revision_confirmation_and_retry(self):
        notes, correction = self.docs()
        store = Store(self.project)
        original = store.read()
        rev = original["revision"]
        self.capture(notes, "--confirm", fail=True)
        bad = copy.deepcopy(notes)
        bad["assets"]["abnormal"]["refs"].append("missing")
        self.capture(bad, "--revision", rev, "--confirm", fail=True)
        self.capture(notes, "--revision", rev, "--expect-grain", "每企业每日异常记录", "--confirm", fail=True)
        self.capture('{"assets":{"x":{},"x":{}}}', fail=True)
        self.assertEqual(store.read(), original)
        draft = self.capture(notes)
        self.assertTrue(all(a["status"] == "draft" for a in self.knowledge("state")["assets"]))
        self.assertEqual(self.capture(notes, fail=True)["status"], "conflict")
        self.capture(correction, fail=True)
        err = self.capture(notes, "--revision", rev, "--confirm", fail=True)
        self.assertEqual(err["status"], "conflict")
        reviewed = {"patch": {k: {} for k in notes["assets"]}, "physical": notes["physical"]}
        req = ["--revision", draft["revision"], "--confirm", "--operation-id", "confirm-1"]
        result = self.capture(reviewed, *req)
        corrected = self.capture(correction, "--revision", result["revision"], "--confirm")
        self.assertEqual(self.capture(reviewed, *req), result)
        self.assertEqual(store.read()["revision"], corrected["revision"])
        for a in self.knowledge("state")["assets"]:
            if a["kind"] in {"dataset", "field"}:
                self.assertEqual(a["status"], "confirmed" if a["name"] in {"vehicle", "vehicle.id"} else "draft")

    def test_ambiguous_source_fragment_and_structure_never_guess(self):
        src = self.directory / "手册.txt"
        src.write_text("甲处处置。\n\n乙处处置。", encoding="utf-8")
        first = self.knowledge("import", "--file", src)["result"]["source_id"]
        self.knowledge("import", "--file", src, "--distinct-source")
        item = {"source": "手册.txt", "quote": "处置。"}
        notes = {"evidence": {"q": item}, "assets": {
            "unit": {"kind": "entity", "name": "甲处", "cite": ["q"]}}}
        self.assertEqual(self.capture(notes, fail=True)["details"]["code"], "SOURCE_SELECTION")
        del item["source"]
        item["source_id"] = first
        err = self.capture(notes, fail=True)["details"]
        self.assertEqual(err["code"], "QUOTE_SELECTION")
        self.assertEqual(len(err["fragment_ids"]), 2)
        item["fragment_id"] = err["fragment_ids"][0]
        item["quote"] = "材料未提到"
        self.capture(notes, fail=True)
        item["quote"] = "甲处处置。"
        self.capture(notes, "--preview")
        graph = [{"id": aid, "kind": "dataset", "name": "same", "domain": aid} for aid in ("d1", "d2")]
        self.path.write_text(json.dumps(graph), encoding="utf8")
        self.knowledge("edit", "--file", self.path)
        notes["assets"]["unit"]["refs"] = ["@same"]
        self.assertEqual(self.capture(notes, fail=True)["details"]["code"], "PHYSICAL_SELECTION")
        notes["assets"]["unit"]["refs"] = ["d2"]
        self.capture(notes)
        self.assertEqual(self.knowledge("state")["assets"][-1]["refs"], ["d2"])

    def test_recite_after_source_update_replaces_only_selected_evidence(self):
        src = self.directory / "定义.txt"
        src.write_text("销账按入账日。", encoding="utf8")
        initial = self.knowledge("import", "--file", src)
        notes = {"domain": "核验", "scope": "本期",
                 "evidence": {"p": {"source": src.name, "quote": "销账按入账日。"}},
                 "assets": {"day": {"kind": "term", "name": "销账日", "definition": "按入账日",
                                    "aliases": ["销账口径"], "cite": ["p"]}}}
        self.capture(notes, "--revision", initial["revision"], "--confirm")
        src.write_text("销账按付款日。", encoding="utf8")
        change = self.knowledge("import", "--file", src, "--source-id", initial["result"]["source_id"])
        self.assertEqual(self.knowledge("state")["assets"][0]["status"], "needs_review")
        fix = {"evidence": {"p": {"source": src.name, "quote": "销账按付款日。"}},
               "patch": {"day": {"definition": "按付款日", "cite": ["p"]}}}
        flags = ["--revision", change["revision"], "--confirm"]
        self.capture(fix, *flags, fail=True)
        day = fix["patch"]["day"]
        day["replace_cite"] = day.pop("cite")
        self.capture(fix, *flags)
        updated = self.knowledge("state")["assets"][0]
        self.assertEqual(updated["status"], "confirmed")
        self.assertNotIn("review_reason", updated)
        self.assertEqual(updated["aliases"], ["销账口径"])
        self.assertEqual([r["revision"] for r in updated["evidence"]], [2])


if __name__ == "__main__":
    unittest.main()
