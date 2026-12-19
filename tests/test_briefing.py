"""Brief one project from the last receipt only. No external files or prior benchmark required."""
from copy import deepcopy
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import briefing
import flow
import tickets
import timeline


class BriefingTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="中文 交接 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        first = {"items": {"A": {"net": 5, "tax": None}}}
        latest = {"items": {"A": {"net": 0, "tax": None}}}
        digest = flow.ledger_hash(first)
        self.archive = timeline.locate(self.root, digest)
        self.archive.parent.mkdir()
        flow.write(self.archive, first)
        flow.write(self.root/"2026-01.json", latest)
        old = dict(report=digest, version="a")
        new = dict(report=flow.ledger_hash(latest), version="b")
        history = {
            "2026-01": dict(deltas={"2026-01": old}, issued=None),
            "2026-02": dict(deltas={"2026-01": new, "2026-02": new}, issued="2026-02-11"),
        }
        model = dict(revision="a", sources={"a": dict(file="原件", line=1)},
                     spec=dict(outputs={"items": {"from": "row", "by": "id", "value": ["net", "tax"]}},
                               evidence={"a": ["原件", "net 是到款额。"]}),
                     objects={"fees": {"from": "orders w", "fields": {"net": "w.price", "tax": "w.tax"},
                                       "cite": ["a"]},
                              "first": {"from": "fees", "keep": "*"},
                              "row": {"from": "first", "keep": "id net tax"}},
                     compilation=dict(aliases={"fees.net": ["净收"], "fees.tax": ["税款"]}))
        revised = deepcopy(model)
        revised["revision"] = "b"
        revised["objects"]["fees"].update(join={"rates r": "r.id == w.id"})
        revised["objects"]["fees"]["fields"]["net"] = "w.price - r.fee"
        self.scope = dict(project="East", rule="价格", evidence="表1", entity="发货部门", period="2026-01")
        self.plan = {"updates": [["orders", "id", "A", "price", 100, 101]]}
        approval = dict(ticket=flow.fingerprint(self.plan), approve=False, reviewer="甲", basis="核定后禁改")
        tickets.remember(self.root/"refusal", self.scope, self.plan, approval, "2026-02")
        self.state = dict(journal={"project": "East", "history": history},
                          active="b", revision="last", periods={"2026-01": new, "2026-02": new},
                          versions={"a": model, "b": revised},
                          facts={"f1": dict(since="2026-01", source="回函", text="运费由寄件人出"),
                                 "f2": dict(since="2026-02", source="回函2", text="不覆盖旧件")},
                          regressions={"refusals": dict(tickets.records(self.root/"refusal"))})
        self.runner = Mock()
        self.runner.previous.return_value = self.state
        self.q = dict(question="究竟收到几块钱", period="2026-01", path=["items", "A", "net"])
        self.request = dict(project="East", questions=[self.q], proposals=[
            dict(scope=self.scope, plan=self.plan),
            dict(scope=dict(self.scope, evidence="表1复签"), plan=self.plan)])

    def ask(self, *args):
        return briefing.run(["--prior", str(self.root), *map(str, args)], self.runner)

    def batch(self, obj, *args):
        with patch("sys.stdin", io.StringIO(json.dumps(obj))):
            return self.ask("--batch", "-", *args)

    def test_together_once_and_against_evidence(self):
        notice = self.root/"新规.md"
        notice.write_text("重新核实 fees.net。", "utf-8")
        request = self.root/"接手.json"
        flow.write(request, dict(self.request, questions=[self.q, dict(self.q, question="净收")]))
        before = deepcopy(self.state)
        with patch.object(timeline, "check_report", wraps=timeline.check_report) as read:
            summary = self.ask("--file", notice, "--batch", request)
        self.runner.previous.assert_called_once_with(self.root, preview=True)
        self.assertEqual(read.call_count, 2)
        self.assertEqual(summary["project"], "East")
        self.assertEqual(summary["on"], "last")
        self.assertEqual(summary["facts"], self.state["facts"])
        self.assertIn("rates r", summary["change"]["objects"]["fees"]["links"])
        a, b = summary["questions"]
        self.assertEqual(a["first"]["value"], 5)
        self.assertEqual(a["latest"]["value"], 0)
        self.assertEqual(a["lookup"]["formula"], "w.price - r.fee")
        self.assertEqual(a["first"]["lookup"]["formula"], "w.price")
        self.assertEqual(a["lookup"]["via"], "path")
        self.assertEqual(b["lookup"]["via"], "exact")
        old, changed = summary["proposals"]
        self.assertEqual(old["status"], "prior_refusal")
        self.assertEqual(old["matches"][0]["basis"], "核定后禁改")
        self.assertEqual(changed["status"], "reassess")
        self.assertEqual(changed["matches"][0]["differences"], ["evidence"])
        self.assertTrue(old["requires_review"] and changed["requires_review"])
        self.assertEqual(before, self.state)

    def test_legacy_and_missing_history_are_not_replaced(self):
        self.archive.unlink()
        r = self.batch([self.q])
        self.assertNotIn("on", r)
        self.assertNotIn("f2", r["facts"])
        q = r["questions"][0]
        self.assertEqual(q["first"]["status"], "unavailable")
        self.assertNotIn("value", q["first"])
        self.assertEqual(q["latest"]["value"], 0)
        self.state.pop("regressions")
        self.state["journal"]["history"].pop("2026-01")
        r = self.batch(self.request)
        self.assertEqual(r["proposals"][0]["status"], "unavailable")
        self.assertEqual(r["questions"][0]["first"]["status"], "unavailable")
        self.assertNotIn("value", r["questions"][0]["first"])
        r = self.batch([dict(self.q, period="2027-01")])
        self.assertFalse(r["facts"])
        self.assertNotIn("value", r["questions"][0]["latest"])

    def test_corrupt_archive_and_wrong_project_are_fatal(self):
        with self.assertRaisesRegex(ValueError, "project mismatch"):
            self.batch(self.request, "--project", "North")
        with self.assertRaisesRegex(ValueError, "proposal project"):
            self.batch(dict(proposals=[dict(scope=dict(self.scope, project="West"), plan=self.plan)]))
        self.archive.write_text("{}", "utf8")
        with self.assertRaisesRegex(ValueError, "altered"):
            self.batch(self.request)

    def test_ambiguous_and_explicit_conflict(self):
        m = self.state["versions"]["b"]
        for terms in m["compilation"]["aliases"].values():
            terms.append("合计")
        res = self.ask("--question", "合计金额", "--fact", "f1", "--fact", "missing")
        q = res["questions"][0]["lookup"]
        self.assertEqual(q["status"], "ambiguous")
        self.assertNotIn("formula", q)
        self.assertEqual(res["unavailable_facts"], ["missing"])
        self.assertEqual(list(res["facts"]), ["f1"])
        answer = self.ask("--question", "税款", "--period", "2026-01", "--path", "items", "A", "net")
        self.assertEqual(answer["questions"][0]["lookup"]["status"], "conflict")
        answer = self.ask("--question", "税款", "--period", "2026-01", "--path", "items", "A", "tax", "--proof")
        self.assertIsNone(answer["questions"][0]["latest"]["value"])
        self.assertEqual(answer["questions"][0]["latest"]["version"], "b")

    def test_inline_and_invalid_input(self):
        brief = self.root/"混合.json"
        flow.write(brief, dict(self.request, notice="核对 fees.tax"))
        self.assertIn("fees", self.ask("--file", brief)["change"]["objects"])
        with self.assertRaisesRegex(ValueError, "nonempty notice"):
            self.batch(dict(notice=""))
        with self.assertRaisesRegex(ValueError, "select a scalar"):
            self.batch([dict(self.q, path=["items"])])
        with self.assertRaisesRegex(ValueError, "requires period"):
            self.ask("--question", "费用", "--path", "items", "A", "net")
        with self.assertRaisesRegex(ValueError, "duplicate key"):
            with patch("sys.stdin", io.StringIO('{"project":"East","project":"West"}')):
                self.ask("--batch", "-")


if __name__ == "__main__":
    unittest.main()
