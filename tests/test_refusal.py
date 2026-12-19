"""Refusals are scoped precedents. Only the usual per-ticket decision can restore."""
from copy import deepcopy
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "scripts"), str(HERE)]
import tickets
import review_card
import test_close as jobs
import test_review_card as cards
del sys.path[:2]


class RefusalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="审核 记录 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.scope = dict(project="orders", entity="ACME", rule="price-v2", period="2026-01", evidence="invoice-7/v2")
        self.plan = {"updates": [["orders", "id", "A-15", "price", 110, 100]]}
        self.decision = dict(ticket=tickets.fingerprint(self.plan), approve=False, reviewer="业务甲", basis="更正单 #7")

    def lookup(self, plan=None, **scope):
        return tickets.recall(self.root, dict(self.scope, **scope), plan or self.plan)

    def remember(self, **changes):
        return tickets.remember(self.root, self.scope, self.plan, dict(self.decision, **changes), "2026-03")

    def test_scope_evidence_period_and_typed_actions(self):
        self.assertEqual(self.lookup()["status"], "no_match")
        self.assertEqual(self.remember(), self.remember())
        self.assertEqual(len(list(self.root.iterdir())), 1)
        before = {p: p.read_bytes() for p in self.root.iterdir()}
        for month in ("2026-01", "2026-02", "2026-03"):
            result = self.lookup(period=month)
            self.assertEqual(result["status"], "prior_refusal")
            self.assertTrue(result["requires_review"])
            self.assertEqual(result["matches"][0]["basis"], self.decision["basis"])
        for changed in (dict(project="sales"), dict(entity="ACME2"), dict(rule="price-v3"), dict(period="2025-12")):
            self.assertEqual(self.lookup(**changed)["matches"], [])
        for i, value in enumerate(("prices", "number", "B-1", "quantity", "110", 101)):
            altered = deepcopy(self.plan)
            altered["updates"][0][i] = value
            result = self.lookup(altered)
            self.assertEqual(result["status"], "no_match" if i < 4 else "reassess")
        for diff, changed in (("evidence", dict(evidence="invoice-7/v3")), ("expired", dict(period="2026-04"))):
            result = self.lookup(**changed)
            self.assertEqual(result["status"], "reassess")
            self.assertEqual(result["matches"][0]["differences"], [diff])
        self.assertEqual({p: p.read_bytes() for p in self.root.iterdir()}, before)

    def test_whole_decision_not_inherited_by_individual_rows_or_columns(self):
        self.remember()
        other = ["orders", "id", "A-16", "price", 110, 100]
        combined = dict(updates=[other, *self.plan["updates"]])
        self.assertEqual(self.lookup(combined)["matches"][0]["differences"], ["targets"])
        mapping = dict(rename={"r": {"elapsed": "hours"}}, drop={"r": ["offset"]})
        tickets.remember(self.root, self.scope, mapping, dict(self.decision, ticket=tickets.fingerprint(mapping)), "2026-02")
        self.assertEqual(self.lookup(mapping)["status"], "prior_refusal")
        self.assertEqual(self.lookup(dict(rename=mapping["rename"]))["status"], "reassess")
        self.assertEqual(self.lookup(dict(rename={"r": {"elapsed": "seconds"}}))["matches"][0]["differences"],
                         ["targets", "change"])

    def test_invalid_decision_does_not_create_record_and_tampering_is_visible(self):
        for bad in (dict(approve=True), dict(approve=0), dict(ticket="other"), dict(reviewer="  "), dict(basis="")):
            with self.assertRaisesRegex(ValueError, "explicit refusal"):
                self.remember(**bad)
        with self.assertRaisesRegex(ValueError, "until"):
            tickets.remember(self.root, self.scope, self.plan, self.decision, "2025-12")
        with self.assertRaisesRegex(ValueError, "scope"):
            self.lookup(entity="")
        with self.assertRaisesRegex(ValueError, "repeated"):
            self.lookup(dict(updates=self.plan["updates"] * 2))
        self.assertEqual(list(self.root.iterdir()), [])
        self.remember()
        path, = self.root.iterdir()
        original = path.read_bytes()
        path.write_bytes(original.replace(b"ACME", b"OTHER"))
        with self.assertRaisesRegex(ValueError, "changed precedent"):
            self.lookup()
        path.write_bytes(original)
        self.assertEqual(self.lookup()["status"], "prior_refusal")

    def test_common_evidence_is_shared_but_differences_stay_visible(self):
        ticket = cards.sample()
        ticket.pop("revision")
        diag = ticket["diagnosis"]
        for pk, value in (("009", 9), ("010", 9), ("011", "9"), ("012", 7), ("013", 8)):
            probe = deepcopy(diag["probes"][0])
            probe.update(key={"id": pk}, observed=value)
            if pk == "012":
                probe["effects"][0]["other_differences"] = 1
            if pk == "013":
                probe["effects"][0]["routes"] = {"tax": ["@r.hours", "tax", "/tax"]}
            diag["probes"].append(probe)
            ticket["plan"]["updates"].append(["r", "id", pk, "hours", value, 0])
        ticket["revision"] = tickets.fingerprint(ticket)
        text = review_card.plain(ticket)
        self.assertEqual(text.count("旧口径"), 1)
        for line in ("共同依据", '3 项，样本 "007" 9 → 0', '例外 · "011" "9" → 0', '"012" 7 → 0', '"013" 8 → 0'):
            self.assertIn(line, text)
        self.assertNotIn('"010"', text)
        expanded = review_card.plain(ticket, detail=True)
        self.assertIn('"010" 9 → 0', expanded)
        self.assertEqual(expanded.count("核对全部 6 项动作明细"), 1)
        html = cards.ReviewTest().check_surface(ticket)
        details = html.split("核对全部 6 项动作明细")[1].split("</details>")[0]
        self.assertEqual(details.count('<th scope="row">'), 6)
        self.assertIn("010", details)
        self.assertIn('id="download"', html)

    def test_packaged_history_and_reapproval(self):
        # Execute the copied runner outside the source tree, with real immutable monthly receipts.
        job = jobs.CloseTests()
        self.addCleanup(job.doCleanups)
        original = job.cmd
        job.cmd = lambda *args, **kw: original(*args, *(["--project", "orders"] if "--start" in args else []), **kw)
        job.setUp()
        cli, run, d = "a/close.py", job.cmd, job.d
        shutil.copyfile(job.db, d / "trusted.db")
        with sqlite3.connect(job.db) as db:
            db.execute("UPDATE tickets SET price=110 WHERE id='a'")
        db.close()
        source = job.db.read_bytes()
        incident = ["--prior", "2", "--db", job.db, "--against", "trusted.db"]
        initial = run(cli, "ticket", *incident, "--dest", "initial.json")
        scope = jobs.save(d / "scope.json", self.scope)
        context = ["--history", "历史 记录", "--scope", scope]
        decision = dict(self.decision, ticket=initial["ticket"], basis="已更正 <签发单>")
        rejected = jobs.save(d / "return.json", decision)
        jobs.save(scope, dict(self.scope, project="other"))
        run(cli, "remember", *context, "--ticket", "initial.json", "--decision", rejected,
            "--until", "2026-03", fail="scope project")
        run(cli, "ticket", *incident, *context, "--dest", "wrong.json", fail="scope project")
        self.assertFalse((d / "wrong.json").exists())
        jobs.save(scope, self.scope)
        stored = run(cli, "remember", *context, "--ticket", "initial.json", "--decision", rejected,
                     "--until", "2026-03")
        self.assertEqual(stored["status"], "recorded")
        jobs.save(scope, dict(self.scope, period="2026-02"))
        lookup = run(cli, "recall", *context, "--plan", jobs.save(d / "plan.json", initial["plan"]))
        self.assertEqual(lookup["status"], "prior_refusal")
        self.assertEqual(lookup["ticket"], tickets.fingerprint(initial["plan"]))
        new = run(cli, "ticket", *incident, *context, "--dest", "new.json", "--html", "new.html")
        self.assertEqual(new["refusal_history"], lookup)
        self.assertNotEqual(initial["ticket"], new["ticket"])
        self.assertIn("既往退回", review_card.plain(jobs.read(d / "new.json")))
        self.assertIn("已更正 &lt;签发单&gt;", (d / "new.html").read_text("utf8"))
        restore = [cli, "restore", *incident, "--ticket", "new.json", "--dest", "fixed.db", "--approval"]
        run(*restore, rejected, *context, fail="explicit review")
        approval = jobs.save(d / "approve.json", dict(decision, approve=True))
        run(*restore, approval, *context, fail="explicit review")
        jobs.save(approval, dict(decision, approve=True, ticket=new["ticket"], basis="核验原票并核实更正已撤销"))
        run(*restore, approval, fail="--history")
        jobs.save(scope, dict(self.scope, period="2026-02", evidence="changed"))
        run(*restore, approval, *context, fail="regenerate")
        self.assertFalse((d / "fixed.db").exists())
        jobs.save(scope, dict(self.scope, period="2026-02"))
        self.assertEqual(run(*restore, approval, *context)["status"], "restored_copy")
        self.assertEqual(job.db.read_bytes(), source)
        with sqlite3.connect(d / "fixed.db") as db:
            self.assertEqual(db.execute("SELECT price FROM tickets WHERE id='a'").fetchone(), (100,))
        db.close()


if __name__ == "__main__":
    unittest.main()
