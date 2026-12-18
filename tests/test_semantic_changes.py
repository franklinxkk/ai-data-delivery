"""A later delivery need not have the same scope, evidence or question."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from test_semantic_package import asset, fixture
from test_query_control import fixture as query_fixture
from workbench.semantic_package import PackageError, SemanticPackage, build_package

ROOT = Path(__file__).resolve().parents[1]


def delivery(rows, sources=None, project_id="p", revision=1, **kwargs):
    raw, _ = build_package(rows, sources or [], project_id=project_id, revision=revision, **kwargs)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        return SemanticPackage({n: z.read(n) for n in z.namelist()}), raw


class ChangeTests(unittest.TestCase):
    def test_changed_rule_unchanged_summary_and_partial_delivery(self):
        rows = [asset("base", definition="8 days"), asset("fast", refs=["base"], definition="6 days"),
                asset("late", refs=["fast"]), asset("spare")]
        old, _ = delivery(rows, asset_ids=["late", "spare"])
        rows[0]["definition"] = "5 days"
        new, _ = delivery(rows, asset_ids=["late"], revision=2)
        report = new.compare(old)
        by_id = {r["asset_id"]: r for r in report["changes"]}
        self.assertEqual(by_id["base"]["fields"], ["definition"])
        self.assertEqual(by_id["late"]["target_via"], "fast")
        self.assertEqual(by_id["fast"]["baseline_via"], "base")
        self.assertEqual(by_id["spare"]["kind"], "baseline_only")
        self.assertEqual(old.compare(new)["counts"]["target_only"], 1)
        self.assertEqual(new.compare(old, asset_ids=["late"])["total"], 3)
        self.assertFalse(report["answer_verified"] or report["authorization_granted"])
        self.assertEqual(old.index["base"]["definition"], "8 days")
        self.assertEqual(new.index["fast"]["definition"], "6 days")

    def test_evidence_source_head_and_unabridged_warnings(self):
        rows, sources = fixture()
        sources[0]["current_revision"] = 1
        warnings = sources[0]["revisions"][0]["parsed"]["warnings"] = ["parse"] * 30
        old, _ = delivery(rows, sources, asset_ids=["rule"])
        old.compact_cli = True
        for key in ("warning", "revision"):
            if key == "warning":
                warnings[-1] = "another page"
            else:
                warnings[-1] = "parse"
                sources[0]["current_revision"] = 2
            new, _ = delivery(rows, sources, asset_ids=["rule"])
            new.compact_cli = True
            result = new.compare(old)
            self.assertEqual(result["changes"][0]["fields"], ["source_context"])
            self.assertNotIn("企业负责本企业车辆维护。", json.dumps(result, ensure_ascii=False))
            self.assertEqual(new.compare(old, asset_ids=["company"])["total"], 0)

    def test_selection_change_is_not_global_deletion(self):
        rows = [asset("root", refs=["a"]), asset("a"), asset("b")]
        old, _ = delivery(rows)
        rows[0]["refs"] = ["b"]
        new, _ = delivery(rows)
        result = new.compare(old, asset_ids=["root"])
        self.assertEqual(result["counts"], {"changed": 1, "dependency_scope_changed": 2})
        self.assertEqual(new.compare(old)["counts"], {"changed": 1})
        smaller, _ = delivery(rows, asset_ids=["a"])
        self.assertEqual(smaller.compare(new, asset_ids=["a"])["decision"], "no_difference_detected")

    def test_re_export_does_not_invent_source_coverage(self):
        rows, sources = fixture()
        for coverage in (None, {"pages": [2]}):
            if coverage:
                sources[0]["revisions"][0]["parsed"]["coverage"] = coverage
            old, _ = delivery(rows, sources)
            with zipfile.ZipFile(io.BytesIO(old.export(["rule"])[0])) as z:
                selected = SemanticPackage({n: z.read(n) for n in z.namelist()})
            self.assertEqual(selected.sources("rule")["evidence"][0]["parse"].get("source_coverage"), coverage)
            self.assertEqual(selected.compare(old, asset_ids=["rule"])["changes"], [])
            if not coverage:
                selected.source_records[0]["revisions"][0]["parsed"]["source_coverage"] = "selected_evidence_fragments"
                self.assertEqual(selected.compare(old, asset_ids=["rule"])["changes"], [])

    def test_same_label_and_snapshot_cannot_override_project_or_typed_changes(self):
        rows = [asset("term", properties={"key": 0})]
        base, _ = delivery(rows, snapshot_id="same")
        other, _ = delivery(rows, project_id="another", snapshot_id="same")
        with self.assertRaises(PackageError) as e:
            other.compare(base)
        self.assertEqual(e.exception.code, "PROJECT_MISMATCH")
        for props in ({"key": False}, {"key": None}, {}, {"key": "0"}):
            rows[0]["properties"] = props
            target, _ = delivery(rows, snapshot_id="same")
            self.assertEqual(target.compare(base)["changes"][0]["fields"], ["properties.key"])
        rows[0]["properties"] = {"key": None}
        self.assertEqual(delivery(rows)[0].compare(delivery([asset("term")])[0])["total"], 1)
        self.assertEqual(base.compare(base)["decision"], "no_difference_detected")

    def test_task_only_change_and_unmodified_query_dependencies(self):
        rows, task = query_fixture()
        old, _ = delivery(rows, asset_ids=["metric"], task=task)
        task["acceptance"] = {"cases": [{"id": "case", "expectation": "one eligible unit"}]}
        report = delivery(rows, asset_ids=["metric"], task=task)[0].compare(old)
        self.assertEqual(report["task_fields"], ["acceptance"])
        self.assertEqual(report["changes"], [])
        self.assertEqual(report["decision"], "needs_review")
        rows[4]["properties"]["column"] = "retired"
        new, _ = delivery(rows, asset_ids=["metric"], task=task)
        result = new.compare(old)
        self.assertEqual(next(r for r in result["changes"] if r["asset_id"] == "metric")["target_via"], "status")
        self.assertEqual(new.compare(old)["target"]["control_decision"], "blocked")

    def test_merge_redirect_keeps_old_identity_and_never_guesses_from_names(self):
        root = asset("root", refs=["old"])
        old, _ = delivery([root, asset("old", name="余额")])
        new, _ = delivery([root, asset("kept", name="余额")], redirects={"old": "kept"})
        result = {r["asset_id"]: r for r in new.compare(old)["changes"]}
        self.assertEqual(result["old"]["redirect"], {"baseline": None, "target": "kept"})
        self.assertEqual(result["root"]["target_via"], "old")
        self.assertEqual(new.compare(old, asset_ids=["old"])["counts"], {"baseline_only": 1, "target_only": 1})

    def test_cli_pagination_refusal_and_draft_state(self):
        rows = [asset("a", refs=["b"]), asset("b", refs=["a"]), asset("c", refs=["b"])]
        _, before = delivery(rows)
        rows[0]["status"] = "draft"
        _, after = delivery(rows, draft=True)
        with tempfile.TemporaryDirectory(prefix="对照 复查 ") as tmp:
            target, base = Path(tmp)/"本次.zip", Path(tmp)/"首次.zip"
            target.write_bytes(after)
            base.write_bytes(before)

            def run(*args, rc=0):
                proc = subprocess.run([sys.executable, "-X", "utf8", str(ROOT/"scripts/semantic_read.py"),
                                       "--package", str(target), "compare", "--baseline", str(base), *args],
                                      cwd=tmp, capture_output=True, encoding="utf-8")
                self.assertEqual(proc.returncode, rc, proc.stderr or proc.stdout)
                return json.loads(proc.stdout)

            r = run("--limit", "2")
            self.assertEqual(r["counts"], {"changed": 1, "dependent": 2})
            self.assertTrue(r["target"]["draft"])
            self.assertFalse(r["comparison_complete"] or r["target"]["package_complete"])
            last = run("--limit", "2", "--offset", str(r["next_offset"]))
            self.assertEqual(last["changes"][0]["asset_id"], "c")
            self.assertIsNone(last["next_offset"])
            self.assertFalse(last["comparison_complete"])
            self.assertEqual(run("--id", "missing", rc=2)["error"]["code"], "UNKNOWN_ID")
            self.assertEqual(run("--limit", "0", rc=2)["error"]["code"], "INVALID_INPUT")
            self.assertEqual((base.read_bytes(), target.read_bytes()), (before, after))
            base.write_bytes(b"malformed")
            self.assertEqual(run(rc=2)["status"], "error")
