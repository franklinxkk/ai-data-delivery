"""Exercise the actual author and recipient entry points using disposable projects."""
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from workbench.replay import members
from workbench.knowledge import KnowledgeService
from workbench.store import Store
from workbench.semantic_package import read_package

ROOT = Path(__file__).resolve().parents[1]
PLAN = {"key": "id", "date": "d", "group": "site", "unique_group": True}
CHANGE = {**PLAN, "overrides": [{"from": "2026-03-01", "when": {"mode": "partner"}, "group": "shop"}]}
ROWS = [dict(zip(("id", "d", "site", "shop", "mode"), row)) for row in (
    ("001", "2026-03-01", "E", "W", "partner"), ("010", "2026-03-31", "W", "E", "partner"),
    ("011", "2026-03-10", "W", "E", "store"), ("011", "2026-03-11", "W", "E", "store"),
    ("012", "2026-04-01", "E", "W", "partner"))]
OLD = {"E": ["001"], "W": ["010", "011"]}
NEW = {"E": ["010"], "W": ["001", "011"]}
PERIOD = ["2026-03-01", "2026-04-01"]


class CorrectionTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory(prefix="站点 核算 ")
        self.addCleanup(td.cleanup)
        self.d = Path(td.name)
        self.k = ["knowledge", "--project", "p"]
        self.r = ["replay", "--project", "p"]
        self.metric = dict(id="m", kind="metric", name="交易数", definition="按服务站统计", domain="交易", scope="北区",
                           evidence=[{"type": "manual", "actor": "owner", "quote": "按服务站按月统计交易"}],
                           properties={"unit": "笔", "grain": "站内编号去重", "inclusions": "当月交易",
                                       "exclusions": "跨月排除", "time_scope": "自然月"})
        self.cli(*self.k, "edit", "--file", self.save("asset", self.metric), "--confirm")
        with (self.d/"data.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(ROWS[0]))
            w.writeheader()
            w.writerows(ROWS)

    def cli(self, command, *args, code=0):
        p = subprocess.run([sys.executable, "-B", "-X", "utf8", ROOT/"scripts"/(command+".py"), *args],
                           cwd=self.d, capture_output=True, encoding="utf-8")
        self.assertEqual(p.returncode, code, (args, p.stdout[-1500:], p.stderr[-800:]))
        return json.loads(p.stdout)

    def save(self, name, obj):
        (self.d/name).write_text(json.dumps(obj, ensure_ascii=False), "utf-8-sig")
        return name

    def proposal(self, plan, expected, cid="sample", **kw):
        return dict(metric="m", actor="负责人", reason="三月起按渠道确认实际归属" if plan == CHANGE else "按站统计",
                    definition="按月、每站内交易号去重，按当前渠道口径分站", plan=plan,
                    cases=[dict(id=cid, start=PERIOD[0], end=PERIOD[1], rows=ROWS, expected=expected)], **kw)

    def apply(self, req, revision, op, code=0):
        return self.cli(*self.r, "--revision", str(revision), "--operation-id", op, "apply", "--confirm",
                        "--file", self.save("correction", req), code=code)

    def execute(self, package, *args, code=0):
        return self.cli("replay", "--package", package, "run", "--id", "m", "--csv", "data.csv",
                        "--start", PERIOD[0], "--end", PERIOD[1], *args, code=code)

    def test_correction_then_replay_then_regression(self):
        self.apply(self.proposal(PLAN, OLD), 1, "first")
        self.cli(*self.k, "export", "--out", "old.zip")
        self.assertEqual(self.execute("old.zip", "--out", "baseline")["result"]["members"], OLD)
        req = self.proposal(CHANGE, NEW, cid="changed", supersede={"sample": "三月追溯至新口径"})
        preview = self.cli(*self.r, "preview", "--file", self.save("correction", req))["result"]
        self.assertEqual(preview["diff"]["proposed"][0]["change"]["W"]["removed"], ["010"])
        rev = preview["revision"]
        self.assertEqual(self.apply(req, rev-1, "conflict", 2)["status"], "conflict")
        wrong = {**req, "plan": PLAN}
        self.assertEqual(self.apply(wrong, rev, "wrong", 2)["details"]["code"], "REPLAY_MISMATCH")
        changed = self.apply(req, rev, "correct")
        self.assertEqual(changed, self.apply(req, rev, "correct"))
        self.assertTrue(self.cli(*self.r, "check")["ok"])
        self.cli(*self.k, "export", "--out", "new.zip")
        result = self.execute("new.zip", "--baseline", "baseline", "--observed", self.save("actual", OLD), code=1)
        self.assertFalse(result["ok"])
        self.assertEqual(result["result"]["members"], NEW)
        self.assertEqual(result["result"]["comparison"]["changed_groups"]["E"]["added"], ["010"])
        self.assertTrue(result["result"]["comparison"]["same_input"])
        self.assertTrue(self.execute("new.zip", "--observed", self.save("actual", NEW))["ok"])
        with zipfile.ZipFile(self.d/"new.zip") as z:
            self.assertNotIn(b'"001"', b"".join(z.read(n) for n in z.namelist()))
        # A different consumer accidentally reverts the binding. Prior checks cannot remain green.
        s = self.cli(*self.k, "state")["result"]
        metric = s["assets"][0]
        metric["properties"]["replay"] = PLAN
        self.cli(*self.k, "--revision", str(s["revision"]), "edit", "--file", self.save("broken", metric), "--confirm")
        self.assertEqual(self.cli(*self.r, "check", code=1)["result"]["checks"][0]["status"], "failed")
        self.assertEqual(self.cli(*self.k, "export", "--out", "bad.zip", code=2)["details"]["code"], "REPLAY_REVIEW_REQUIRED")
        self.assertFalse((self.d/"bad.zip").exists())
        self.assertEqual(self.execute("old.zip")["result"]["members"], OLD)

    def test_author_status_is_opt_in(self):
        scenario = dict(id="q", asset_ids=["m"], question="如何计算交易数？",
                        acceptance={"cases": [{"id": "sample", "expectation": "跨月排除"}]})
        self.cli(*self.k, "scenario", "--file", self.save("q", scenario))
        current = self.cli(*self.k, "check", "--scenario", "q")["result"]["acceptance"]
        record = dict(scenario_id="q", case_id="sample", basis_fingerprint=current["basis_fingerprint"],
                      outcome="failed", observed="private observation", actor="internal", evidence="local-only")
        self.cli(*self.k, "assess", "--file", self.save("rec", record))
        for filename, flags in [("default", []), ("shared", ["--share-review"])]:
            self.cli(*self.k, "handoff", "--scenario", "q", "--out", filename, *flags)
            package = read_package(self.d/filename)
            with zipfile.ZipFile(self.d/filename) as z:
                self.assertNotIn(b"private observation", b"".join(z.read(n) for n in z.namelist()))
            b = package.brief()
            self.assertEqual(b["acceptance_status"], "not_verified")
            self.assertEqual(b.get("author_review"), {"sample":"recorded_failed"} if flags else None)
        diff = read_package(self.d/"shared").compare(read_package(self.d/"default"))
        self.assertIn("author_review", diff["task_fields"])

    def test_rule_and_examples_are_reverted_together(self):
        store = Store(self.d/"p")
        svc = KnowledgeService(store)
        metric = svc.state()["assets"][0]
        metric["refs"] = ["rule"]
        rule = {**metric, "id": "rule", "kind": "rule", "refs": [], "name": "归属",
                "properties": {"condition": "当月", "requirement": "按站"},
                "effective_from": "2026-03-01", "effective_to": "2026-03-31"}
        svc.edit({"revision": 1, "operation_id": "bind", "asset": [metric, rule], "confirm": True})
        patch = {"rule": {"definition": "按渠道调整", "condition": "合作渠道", "requirement": "用销售店"}}
        correction = self.proposal(CHANGE, NEW, rules=patch)
        correction["cases"][0]["start"] = "2026-02-28"
        self.assertEqual(self.apply(correction, 2, "too_early", 2)["details"]["code"], "REPLAY_MISMATCH")
        correction["cases"][0]["start"] = PERIOD[0]
        self.apply(correction, 2, "fixed")
        self.assertTrue(self.cli(*self.r, "check")["ok"])
        self.assertEqual(svc.state()["assets"][1]["properties"]["requirement"], "用销售店")
        with self.assertRaisesRegex(ValueError, "独立复算"):
            svc.merge({"revision": 3, "operation_id": "remove", "merged_id": "m", "survivor_id": "rule"})
        svc.undo({"revision": 3, "operation_id": "undo", "target_revision": 3})
        self.assertEqual(svc.state()["assets"][1]["properties"]["requirement"], "按站")
        self.assertFalse(svc.state().get("replay_reviews"))
        self.assertTrue(self.cli(*self.k, "export", "--out", "original.zip")["ok"])

    def test_review_stale_after_text_change_and_invalid_baseline(self):
        self.apply(self.proposal(PLAN, OLD), 1, "first")
        self.cli(*self.k, "export", "--out", "old.zip")
        result = self.execute("old.zip")["result"]
        result["counts"]["E"] = True
        self.execute("old.zip", "--baseline", self.save("bad", result), code=2)
        result.pop("snapshot")
        self.execute("old.zip", "--baseline", self.save("bad", result), code=2)
        state = self.cli(*self.k, "state")["result"]
        metric = state["assets"][0]
        metric["definition"] = "调整定义但未复核实现"
        self.cli(*self.k, "--revision", str(state["revision"]), "edit", "--file", self.save("change", metric), "--confirm")
        self.assertEqual(self.cli(*self.r, "check", code=1)["result"]["checks"][0]["status"], "stale")
        self.cli(*self.k, "export", "--out", "stale.zip", code=2)

    def test_known_gap_flagged_before_first_write_and_limits_survive(self):
        field = "区域和完整性由输入提供方保证，本次仅核算给定范围"
        req = self.proposal(PLAN, OLD)
        def patch(revision, context, *args):
            data = {"patch": {"m": {"properties": context}}}
            return self.cli("capture", "--project", "p", "--revision", str(revision),
                            "--file", self.save("notes", data), "--confirm", *args)
        gap = {"knowledge_gaps": ["交易号是否为正确去重对象"]}
        preview = patch(1, gap, "--preview")["result"]
        self.assertEqual(preview["metric_context"]["m"]["blocking_gaps"][0]["asset_id"], "m")
        patch(1, gap)
        diff = self.cli(*self.r, "preview", "--file", self.save("fix", req), code=1)["result"]["diff"]
        self.assertTrue(diff["matched"])
        self.assertFalse(diff["ready"])
        self.assertEqual(self.apply(req, 2, "failed", 2)["details"]["code"], "REVIEW_CONTEXT")
        patch(2, {"knowledge_gaps": [], "scope_limits": [field]})
        self.apply({**req, "properties": {"scope_limits": "invalid"}}, 3, "bad-limit", 2)
        req["properties"] = {"scope_limits": [field, "无完整名录"]}
        pp = self.cli(*self.r, "preview", "--file", self.save("limit", req))["result"]["diff"]
        self.assertEqual(pp["previous_metric_limits"], [field])
        self.apply(req, 3, "ok")
        self.cli(*self.k, "export", "--out", "m.zip")
        self.assertEqual(self.execute("m.zip")["result"]["scope_limits"],
                         [{"asset_id": "m", "message": field}, {"asset_id": "m", "message": "无完整名录"}])

    def test_correction_cites_one_current_source_or_rolls_back(self):
        req = self.proposal(PLAN, OLD, citation={"source": "更正.txt"})
        (self.d/"更正.txt").write_text(req["reason"], "utf8")
        self.cli(*self.k, "import", "--file", "更正.txt")
        self.assertEqual(self.apply({**req, "reason": "不存在的引文"}, 2, "bad", 2)["details"]["code"], "QUOTE_SELECTION")
        self.apply(req, 2, "ok")
        self.cli(*self.k, "export", "--out", "m.zip")
        stored = read_package(self.d/"m.zip").index["m"]["evidence"]
        self.assertEqual([(e["revision"], e["quote"]) for e in stored if "source_id" in e], [(1, req["reason"])])

    def test_dates_duplicates_absence_and_conflicting_overrides(self):
        self.assertEqual(members(CHANGE, ROWS, *PERIOD), NEW)
        self.assertEqual(members(CHANGE, ROWS, "2026-02-01", "2026-03-01"), {})
        with self.assertRaises(ValueError):
            members(CHANGE, [], *PERIOD)
        with self.assertRaises(ValueError):
            members(CHANGE, [dict(ROWS[0], mode="")], *PERIOD)
        with self.assertRaises(ValueError):
            members({**CHANGE, "overrides": CHANGE["overrides"]*2}, ROWS, *PERIOD)
        with self.assertRaises(ValueError):
            members(PLAN, ROWS + [dict(ROWS[0], site="W")], *PERIOD)
