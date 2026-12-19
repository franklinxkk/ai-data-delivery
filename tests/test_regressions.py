"""Executable regressions are inherited with receipts, independent of model and chat history."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "scripts"), str(HERE)]
import flow
import regressions
import tickets
import test_close as jobs
del sys.path[:2]


class Checks(unittest.TestCase):
    def test_exact_replacement_without_relaxing_scope(self):
        def control(m, value, path=None):
            return dict(month=m, face=120, expect={"2026-02": [[path or ["items", "x"], value]]})
        old = control("2026-02", 9)
        new = control("2026-03", 11)
        controls = [old, new]
        job = dict(revision="v2", since="2026-02", allow=["items"])
        def resolved(**changes):
            return regressions.active_checks(controls, prior=dict(release="v1"), job=dict(job, **changes))
        self.assertEqual(resolved()[0]["expect"], new["expect"])
        self.assertEqual(old["expect"]["2026-02"][0][1], 9)
        for changed in [dict(revision="v1"), dict(since="2026-03"), dict(allow=["other"])]:
            with self.assertRaisesRegex(ValueError, "authorized replacement"):
                resolved(**changed)
        new["expect"]["2026-02"][0][0][-1] = "z"
        self.assertEqual(resolved()[0]["expect"], old["expect"])
        controls.append(control("2026-03", 12, ["items", "z"]))
        with self.assertRaisesRegex(ValueError, "authorized replacement"):
            resolved()

    def test_failed_negative_probe_prevents_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            plan = dict(updates=[["ticket", "id", 7, "price", 110, 100]])
            scope = dict(project="test", entity="A", rule="P", period="2026-02", evidence="E")
            decision = dict(ticket=flow.fingerprint(plan), approve=False, basis="回填", reviewer="张")
            original = tickets.recall
            def wrong(history, context, proposal):
                return original(history, scope, proposal)
            with patch.object(tickets, "recall", wrong), self.assertRaisesRegex(ValueError, "reassess"):
                regressions.capture(folder, scope, plan, decision, "2026-04")
            self.assertEqual(list(folder.iterdir()), [])
            recorded = regressions.capture(folder, scope, plan, decision, "2026-04")
            self.assertEqual(recorded["probes"], 3)
            with self.assertRaisesRegex(ValueError, "another project"):
                regressions.load_refusals(folder, "elsewhere")
            record = regressions.load_refusals(folder, "test")
            self.assertEqual(list(record), [recorded["record"]])
            self.assertEqual(tickets.recall(record, dict(scope, period="2026-05"), plan)["status"], "reassess")


class PortableRegression(unittest.TestCase):
    setUp = jobs.CloseTests.setUp
    cmd = jobs.CloseTests.cmd
    month = jobs.CloseTests.month

    def amend(self, period, app, fee):
        project = jobs.read(self.d / "2/state.json")["journal"]["project"]
        old = jobs.read(self.d / str(period) / "model.json")
        original = self.d / ("更正" + app + ".txt")
        original.write_text(f"再次更正，二月起逐票扣 {fee} 元。", "utf8")
        change = dict(base=old["revision"], since="2026-02", allow=["items"],
                      evidence={app: [original.name, 1]}, params=dict(fee=fee))
        self.cmd(jobs.CLOSE, "pack", "--prior", period, "--file", jobs.save(self.d / f"{app}.json", change),
                 "--dest", app, "--project", project)

    def test_two_legitimate_restatements_and_bound_refusal(self):
        self.assertEqual(self.cmd(jobs.CLOSE, "regress", "--prior", 2)["status"], "no_cases")
        self.amend(2, "b", 7)
        project = jobs.read(self.d / "2/state.json")["journal"]["project"]
        scope = dict(project=project, entity="A", rule="P", period="2026-01", evidence="bill-002")
        plan = dict(updates=[["tickets", "id", "a", "price", 100, 99]])
        decision = dict(ticket=flow.fingerprint(plan), approve=False, reviewer="甲", basis="无变更单")
        case = self.cmd("b/close.py", "remember", "--scope", jobs.save(self.d / "scope.json", scope),
                        "--plan", jobs.save(self.d / "plan.json", plan),
                        "--decision", jobs.save(self.d / "decision.json", decision), "--until", "2026-05",
                        "--history", "history")
        policy = jobs.save(self.d / "current.json", {"effective_from":"2026-02-01"})
        tested = ["items", "b", "amt"]
        def close_month(app, month, total, expected, *extra, fail=None):
            m = f"2026-0{month}"
            control = dict(month=m, face=total, expect={"2026-02": [[tested, expected]], m: [[["total"], total]]})
            self.cmd(f"{app}/close.py", "--prior", month - 1, "--month", m, "--db", self.db, "--dest", month,
                     "--policy", policy, "--control", jobs.save(self.d / "ctl.json", control), *extra, fail=fail)
        close_month("b", 3, 135, 113, "--history", "history")
        self.amend(3, "c", 8)
        close_month("c", 4, 150, 111, fail="independent check failed")
        self.assertFalse((self.d / "4").exists())
        close_month("c", 4, 150, 112)
        for name in ("1", "2", "3", "history"):
            shutil.rmtree(self.d / name)
        cmd = ["c/close.py", "regress", "--prior", "4"]
        info = self.cmd(*cmd, "--list")
        self.assertEqual(info["cases"], ["change@2026-03", "change@2026-04", case["case"]])
        self.assertEqual(info["refusal_probes"], 3)
        self.assertEqual(info["independent"], 4)
        for month, old, new in [("03", 115, 113), ("04", 113, 112)]:
            saved = self.cmd(*cmd, "--case", "change@2026-" + month)["detail"]
            witness = next(row for row in saved["independent"] if row["path"] == tested)
            self.assertEqual((witness["previous"], witness["expected"]), ([old], new))
            self.assertEqual(saved["observed"]["2026-02"]["changed"], ["settle"])
            self.assertEqual(saved["observed"]["2026-02"]["stable"], ["cash","question"])
        ref = self.cmd(*cmd, "--case", case["case"])
        self.assertEqual(ref["detail"]["decision"]["basis"], "无变更单")
        self.cmd(*cmd, "--project", "unknown", fail="project mismatch")
        path = self.d / "4/state.json"
        state = jobs.read(path)
        state.pop("revision")
        state["regressions"]["cases"]["change@2026-03"]["observed"]["2026-02"]["changed"] = ["cash"]
        jobs.save(path, dict(state, revision=flow.fingerprint(state)))
        self.cmd(*cmd, fail="regression evidence changed")


if __name__ == "__main__":
    unittest.main()
