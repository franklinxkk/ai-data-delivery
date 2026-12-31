"""A generic declaration does not confirm an inferred business claim."""
from copy import deepcopy
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from workbench.knowledge import normalize_asset
from workbench.neo4j_export import export_neo4j
from workbench.semantic_package import (PackageError, SemanticPackage, assertion_fingerprint,
                                        build_package, validate_semantic_assets)

ROOT = Path(__file__).resolve().parents[1]


def case():
    return {"kind": "entity", "id": "active", "domain": "Example", "scope": "Depot A",
            "name": "Active sites", "definition": "Only sites in operation",
            "properties": {"assertion_basis": "model_inferred"},
            "evidence": [{"type": "manual", "actor": "Synthetic operator",
                          "quote": "For A, include operating sites and exclude closed sites."}]}


def review(item):
    return {"decision": "accept", "actor": item["evidence"][0]["actor"],
            "quote": item["evidence"][0]["quote"], "claim_sha256": assertion_fingerprint(item),
            "applies": "Open today", "excludes": "Closed yesterday"}


def reader(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        return SemanticPackage({n: z.read(n) for n in z.namelist()})


class AssertionReviewTests(unittest.TestCase):
    def test_reject_unbound_partial_copied_and_outdated_choices(self):
        item = case()
        item["properties"]["assertion_review"] = review(item)
        for key, value in (("decision", "reject"), ("decision", "partial"), ("decision", "defer"),
                           ("actor", "Someone else"), ("quote", "A different claim"),
                           ("excludes", "  OPEN today  "), ("applies", " ")):
            other = deepcopy(item)
            other["properties"]["assertion_review"][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(PackageError):
                normalize_asset(other, confirm=True)
        for key, value in (("id", "closed"), ("scope", "Depot B"), ("definition", "Every site"),
                           ("effective_to", "2026-12-01"), ("refs", ["different"])):
            with self.subTest(key=key), self.assertRaises(PackageError):
                normalize_asset({**item, key: value}, confirm=True)
        gap = deepcopy(item)
        gap["properties"]["knowledge_gaps"] = ["What counts as operating?"]
        gap["properties"]["assertion_review"] = review(gap)
        with self.assertRaisesRegex(PackageError, "缺口"):
            normalize_asset(gap, confirm=True)
        prior = normalize_asset(item)
        with self.assertRaisesRegex(PackageError, "推断标记"):
            validate_semantic_assets([{**prior, "properties": {}}], previous=([prior], []))

    def test_legacy_snapshot_remains_inspectable_and_unrelated_root_still_works(self):
        old = normalize_asset(case())
        old["status"] = "confirmed"
        other = normalize_asset({**case(), "id": "other", "properties": {}}, confirm=True)
        with patch("workbench.semantic_package.assertion_issue", return_value=None):
            raw, manifest = build_package([old, other], [], project_id="site", revision=1)
        self.assertTrue(manifest["complete"])
        package = reader(raw)
        self.assertFalse(package.verify()["complete"])
        self.assertEqual(package.context(["active"], intent="calculate")["decision"], "needs_review")
        self.assertEqual(package.context(["other"], intent="calculate")["decision"], "requires_execution")
        with self.assertRaises(ValueError):
            export_neo4j(package, review=False)
        self.assertEqual(export_neo4j(package, review=True)[1]["purpose"], "review_only")
        with self.assertRaises(PackageError):
            build_package([old], [], project_id="site", revision=2)
        _, current = build_package([old, other], [], project_id="site", revision=2, asset_ids=["other"])
        self.assertTrue(current["complete"])

    def test_reused_quote_rejected_then_scoped_capture_reopens_in_an_independent_reader(self):
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            file = work / "notes.json"
            project = work / "project"
            def call(script, *args, code=0):
                result = subprocess.run([sys.executable, "-B", "-X", "utf8", ROOT / "scripts" / (script + ".py"),
                                         "--project", project, *args], cwd=d, capture_output=True, encoding="utf-8")
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                return json.loads(result.stdout)
            def submit(notes, *args, code=0):
                file.write_text(json.dumps(notes), encoding="utf8")
                return call("capture", "--file", file, *args, code=code)
            call("knowledge", "import", "--file", ROOT / "examples/semantic-workbench/transport.sql", "--seed-draft")
            item = case()
            notes = {"assets": {"active": item}, "evidence": {"statement": item.pop("evidence")[0]}}
            del item["id"]
            item["cite"] = ["statement"]
            accepted = notes["evidence"]["statement"]["quote"]
            notes["evidence"]["statement"]["quote"] = "I only confirm that site_id is a column."
            rejected = submit(notes, "--revision", "1", "--confirm", code=2)
            self.assertEqual(rejected["details"]["code"], "ASSERTION_REVIEW_REQUIRED")
            self.assertEqual(call("knowledge", "state")["result"]["revision"], 1)
            notes["evidence"]["statement"]["quote"] = accepted
            preview = submit(notes, "--preview")
            item["properties"]["assertion_review"] = {
                **review(case()), "claim_sha256": preview["result"]["claim_sha256"]["active"]}
            submit(notes, "--revision", "1", "--confirm")
            target = work / "model.zip"
            call("knowledge", "export", "--out", target, "--id", "active")
            package = reader(target.read_bytes())
            self.assertTrue(package.verify()["complete"])
            self.assertEqual(package.context(["active"], intent="calculate")["decision"], "requires_execution")
            self.assertNotIn(accepted, json.dumps(package.context(["active"], detail="summary")))
            self.assertEqual(export_neo4j(package, review=False)[1]["purpose"], "checked_offline")
