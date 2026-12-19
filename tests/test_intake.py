"""A confirmed dispatch travels with a job and survives loss of intake files and older deliveries."""
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_close as jobs
del sys.path[0]


class IntakeTests(unittest.TestCase):
    cmd = jobs.CloseTests.cmd

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="回函 交付 ")
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        db = sqlite3.connect(self.d / "ledger.db")
        with db:
            db.executescript("""
                create table tickets(id text primary key,day text,price integer);
                insert into tickets values ('a','2026-01-12',100), ('b','2026-02-20',180),
                    ('c','2026-03-02',230);
            """)
        db.close()
        (self.d / "terms.txt").write_text("开票月按票面结算。", "utf8")
        jobs.save(self.d / "model.json", dict(
            scope="月度结算", evidence={"rule": ["terms.txt", 1]},
            objects={"bill": {"from": "tickets t", "where": "start <= t.day < end", "keep": "id",
                              "fields": {"amount": "t.price"}, "key": "id", "cite": "rule"}},
            outputs={"month": "$month", "total": {"from": "bill", "value": "sum amount"},
                     "items": {"from": "bill", "by": "id", "value": ["amount"]}},
            reconcile={"face": ["one", "total"]}, views={"cash": ["month", "total"]}))
        self.scope = dict(project="东区", entity="甲", rule="票价", period="2026-01", evidence="签单25")
        self.plan = {"updates": [["tickets", "id", "a", "price", 100, 95]]}
        revision = hashlib.sha256(json.dumps(self.plan, separators=(",", ":")).encode()).hexdigest()
        self.decision = dict(ticket=revision, approve=False, reviewer="李", basis="例外单不追扣 R83")
        self.refusal = dict(scope=self.scope, plan=self.plan, decision=self.decision, until="2026-06")
        self.original = dict(text="无签字时暂挂", source="一月财务函", since="2026-01")
        self.dispatch = dict(project="东区", facts={"F01": self.original}, refusals=[self.refusal])

    def pack(self, fail=None):
        path = jobs.save(self.d / "回函.json", self.dispatch)
        self.cmd(jobs.CLOSE, "pack", "--file", "model.json", "--start", "2026-01", "--intake", path,
                 "--dest", "app", fail=fail)
        self.assertEqual((self.d / "app").exists(), fail is None)
        path.unlink()

    def month(self, i, intake=None, fail=None):
        m = f"2026-{i:02}"
        amount = [100, 180, 230][i-1]
        ctl = jobs.save(self.d / "ctl.json", dict(month=m, face=amount, expect={m: [[["total"], amount]]}))
        args = ["app/close.py", "--month", m, "--db", "ledger.db", "--control", ctl, "--dest", i]
        if i > 1:
            args.extend(["--prior", i-1])
        if intake:
            args.extend(["--intake", jobs.save(self.d / "追加.json", intake)])
        self.cmd(*args, fail=fail)
        self.assertEqual((self.d / str(i)).exists(), fail is None)

    def test_portable_facts_and_refusal_replay(self):
        self.pack()
        self.month(1)
        self.assertEqual(jobs.read(self.d / "1/state.json")["facts"], {"F01": self.original})
        extra = dict(text="补签另行复核", source="二月财务函", since="2026-02")
        self.month(2, dict(project="东区", facts={"F02": extra}, refusals=[self.refusal]))
        (self.d / "追加.json").unlink()
        self.month(3)
        for folder in ("1", "2"):
            shutil.rmtree(self.d / folder)
        for name in ("model.json", "terms.txt", "ledger.db"):
            (self.d / name).unlink()
        batch = dict(project="东区", questions=[dict(question="凭证 a 一月结算几元？",
                                                   period="2026-01", path=["items", "a", "amount"])],
                     proposals=[dict(scope=dict(self.scope, period="2026-03", evidence=e), plan=self.plan)
                                for e in ("签单25", "签单25改签")])
        cmd = ["app/close.py", "brief", "--prior", "3", "--batch", jobs.save(self.d / "请求.json", batch)]
        result = self.cmd(*cmd)
        self.assertEqual(result["facts"], {"F01": self.original})
        self.assertEqual(result["questions"][0]["first"]["value"], 100)
        self.assertEqual([r["status"] for r in result["proposals"]], ["prior_refusal", "reassess"])
        for row in result["proposals"]:
            self.assertTrue(row["requires_review"])
            self.assertEqual([r["basis"] for r in row["matches"]], [self.decision["basis"]])
        current = self.cmd("app/close.py", "brief", "--prior", "3", "--question", "后补签字怎么办")
        self.assertEqual(current["facts"], {"F01": self.original, "F02": extra})
        replay = self.cmd("app/close.py", "regress", "--prior", "3", "--list")
        self.assertEqual((replay["status"], replay["refusals"], replay["refusal_probes"]), ("passed", 1, 3))

    def test_conflicts_do_not_publish_or_alter_the_source_receipt(self):
        self.refusal["scope"] = dict(self.scope, project="西区")
        self.pack(fail="refusal project mismatch")
        self.refusal["scope"] = self.scope
        self.refusal["decision"] = dict(self.decision, ticket="unrelated")
        self.pack(fail="bound to this ticket")
        self.refusal["decision"] = self.decision
        self.pack()
        self.month(1)
        receipt = self.d / "1/state.json"
        before = receipt.read_bytes()
        self.month(2, dict(project="西区", facts={"F02": self.original}), fail="wrong project")
        self.month(2, dict(project="东区", facts={"F01": dict(self.original, text="直接支付")}),
                   fail="conflicts with a recorded original")
        self.month(2, dict(project="东区", facts={"F02": dict(self.original, since="2026-03")}),
                   fail="unissued business fact")
        self.assertEqual(receipt.read_bytes(), before)
        self.month(2)
        self.assertEqual(jobs.read(self.d / "2/state.json")["facts"], {"F01": self.original})
