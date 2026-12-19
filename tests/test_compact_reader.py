"""Compact projections must preserve scope transitions, all affected IDs and evidence identity."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_semantic_changes import delivery
from test_semantic_package import asset, fixture
from workbench.semantic_package import PackageError

ROOT = Path(__file__).resolve().parents[1]


class CompactReaderTests(unittest.TestCase):
    def test_scope_changes_do_not_mask_a_rule_or_business_effective_date(self):
        rows = [asset("rule"), asset("alias", refs=["rule"]), asset("amount", refs=["alias"]),
                asset("other"), asset("expiry"), asset("bound", scope={"station": "North"})]
        old, _ = delivery(rows)
        for row in rows[:2] + rows[3:5]:
            row.update(scope="South", updated="2026-12-19", confirmed_at="2026-12-19")
        rows[0]["definition"] = "corrected"
        rows[4]["effective_to"] = "2027-01-01"
        rows[5]["scope"]["station"] = "South"
        new, _ = delivery(rows)
        raw = new.compare(old)
        view = new.compare(old, compact=True)
        self.assertEqual(view["total"], raw["total"])
        self.assertEqual(view["review_counts"], dict(direct=3, dependent=1, scope_or_timestamps_only=2))
        self.assertEqual(view["scope_time_groups"], [
            dict(fields=["confirmed_at", "scope", "updated"], baseline_scope="本地演示范围",
                 target_scope="South", asset_ids=["alias", "other"])])
        self.assertEqual(view["paths"]["target"]["amount"], ["amount", "alias", "rule"])
        self.assertEqual(view["paths"]["baseline"]["alias"], ["alias", "rule"])
        self.assertEqual(set(r["asset_id"] for r in view["changes"]), {"rule", "amount", "expiry", "bound"})
        self.assertEqual(view["decision"], "needs_review")
        self.assertEqual(new.compare(old), raw)

    def test_all_scope_changes_are_still_reviewable_and_paginated(self):
        rows = [asset("a"), asset("b"), asset("c"), asset("x", refs=["c"])]
        old, _ = delivery(rows)
        rows[0]["scope"] = rows[1]["scope"] = "all branches"
        rows[2]["scope"] = "one branch"
        new, _ = delivery(rows)
        result = new.compare(old, compact=True, limit=2)
        self.assertEqual(result["changes"][0]["asset_id"], "x")
        self.assertEqual(result["paths"]["target"]["x"], ["x", "c"])
        self.assertFalse(result["comparison_complete"])
        ids = []
        while True:
            page = [r["asset_id"] for r in result["changes"]]
            page.extend(k for g in result["scope_time_groups"] for k in g["asset_ids"])
            self.assertEqual(result["page_asset_count"], len(page))
            ids += page
            if result["next_offset"] is None:
                break
            result = new.compare(old, compact=True, limit=2, offset=result["next_offset"])
        self.assertEqual(sorted(ids), ["a", "b", "c", "x"])
        only = new.compare(old, compact=True, asset_ids=["a"])
        self.assertEqual(only["decision"], "needs_review")
        self.assertEqual(only["scope_time_groups"][0]["asset_ids"], ["a"])
        self.assertFalse(only["answer_verified"] or only["authorization_granted"])

    def test_different_edges_and_cycles_are_not_spliced_across_snapshots(self):
        def graph(link):
            return [asset("root", refs=["mid"]), asset("mid", refs=["root", link]), asset(link)]
        old, _ = delivery(graph("gone"))
        new, _ = delivery(graph("here"))
        report = new.compare(old, compact=True)
        self.assertEqual(report["counts"], dict(baseline_only=1, target_only=1, changed=1, dependent=1))
        for side, end in (("baseline", "gone"), ("target", "here")):
            self.assertEqual(report["paths"][side], {"root": ["root", "mid"], "mid": ["mid", end]})
        with self.assertRaises(PackageError) as error:
            new.compare(delivery(graph("here"), project_id="other")[0], compact=True)
        self.assertEqual(error.exception.code, "PROJECT_MISMATCH")

    def test_redirect_is_an_endpoint_and_a_cycle_is_not_its_own_cause(self):
        root = asset("root", refs=["old", "consumer"])
        consumer = asset("consumer", refs=["root"])
        old, _ = delivery([root, consumer, asset("old")])
        new, _ = delivery([root, consumer, asset("kept")], redirects={"old": "kept"})
        report = new.compare(old, compact=True)
        self.assertEqual(report["paths"]["target"]["consumer"], ["consumer", "root", "old"])
        root["name"] = "changed"
        later, _ = delivery([root, consumer, asset("kept")], redirects={"old": "kept"})
        self.assertEqual(later.compare(new, compact=True)["paths"]["target"], {"consumer": ["consumer", "root"]})

    def test_changed_consumer_can_also_be_downstream_of_an_indirect_change(self):
        rows = [asset("a", refs=["middle"]), asset("middle", refs=["a", "root"]),
                asset("root"), asset("diamond", refs=["a", "middle"])]
        old, _ = delivery(rows)
        rows[0]["name"] = "edited label"
        rows[2]["definition"] = "corrected basis"
        new, _ = delivery(rows)
        view = new.compare(old, compact=True, asset_ids=["diamond"])
        self.assertEqual(view["review_counts"], dict(direct=2, dependent=2, scope_or_timestamps_only=0))
        self.assertEqual(view["paths"]["target"]["a"], ["a", "middle", "root"])
        self.assertEqual(view["paths"]["target"]["diamond"], ["diamond", "a"])
        self.assertEqual(len({r["asset_id"] for r in view["changes"]}), 4)

    def test_cli_projection_and_quotes_preserve_source_location_and_warnings(self):
        rows, sources = fixture()
        parsed = sources[0]["revisions"][0]["parsed"]
        parsed["fragments"][0]["text"] += "附带的长片段" * 1000
        parsed["warnings"] = ["selection only"]
        original, raw = delivery(rows, sources)
        rows[0]["scope"] = "local"
        _, after = delivery(rows, sources)
        with tempfile.TemporaryDirectory(prefix="小证据 ") as tmp:
            old, new = Path(tmp)/"原模型.zip", Path(tmp)/"新模型.zip"
            old.write_bytes(raw)
            new.write_bytes(after)
            def read(*args):
                proc = subprocess.run([sys.executable, "-B", "-X", "utf8", str(ROOT/"scripts/semantic_read.py"),
                                       "--package", str(new), *args], cwd=tmp, capture_output=True, encoding="utf8")
                self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
                return json.loads(proc.stdout)
            view = read("compare", "--baseline", str(old), "--compact")
            self.assertEqual(view["scope_time_groups"][0]["asset_ids"], ["vehicle"])
            full = read("sources", "--id", "rule")
            result = read("sources", "--id", "rule", "--compact")
            citation = result["evidence"][0]
            self.assertEqual(citation["assertion"], full["evidence"][0]["assertion"])
            self.assertEqual(citation["location"], {"line_start": 1, "line_end": 1})
            self.assertEqual(citation["parse"]["warnings"], ["selection only"])
            self.assertEqual(citation["source_sha256"], "a" * 64)
            self.assertNotIn("附带的长片段", json.dumps(result, ensure_ascii=False))
            self.assertEqual(result["evidence_coverage"], full["evidence_coverage"])
            self.assertTrue(result["fragment_bodies_omitted"])
            self.assertIn("fragment", original.sources("rule")["evidence"][0])
            self.assertEqual((old.read_bytes(), new.read_bytes()), (raw, after))

    def test_missing_evidence_stays_missing(self):
        pkg, _ = delivery([asset("row", evidence=[], status="draft")], draft=True)
        result = pkg.sources("row", compact=True)
        self.assertEqual(result["missing_evidence_asset_ids"], ["row"])
        self.assertFalse(result["request_complete"])
