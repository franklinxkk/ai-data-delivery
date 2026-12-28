"""Portable positive and distinguishing decision cases, including a same-total wrong owner."""
import unittest

import test_field_delivery as fixture
from test_field_delivery import read, write, card, SALES, FEB, JAN


def example():
    return dict(month=FEB, why="二月起逐单封顶，归月按成交，月末最后一天应入账。", cite=["业务决定.md", 3],
                against="previous", tables=dict(sales=dict(columns=["id", "posted", "amount"],
                rows=[["secret-boundary", "2026-02-28", 1300], ["secret-early", "2026-01-31", 1000]])),
                approved=dict(value=1000, keys=[["secret-boundary"]]),
                rejected=dict(value=1300, keys=[["secret-boundary"]]))


class Decisions(unittest.TestCase):
    field = fixture.FieldDelivery.field
    freeze = fixture.FieldDelivery.freeze

    def setUp(self):
        fixture.FieldDelivery.setUp(self)
        self.case = example()
        self.new = self.root / "纠正"
        self.updated = dict(card("sales", SALES, 3), replaces="v1", decisions=[self.case])
        self.patch = dict(project="stores", base=self.built["revision"], cards=[self.updated])

    def pack(self, rc=0):
        return self.field("pack", "--prior", self.app, "--file", write(self.root / "月末.json", self.patch),
                          "--dest", self.new, rc=rc)

    def test_replay_even_after_handoff(self):
        built = self.pack()
        self.assertEqual(built["decisions"][0]["status"], "UNCOVERED")
        self.assertEqual(built["decisions"][-1]["status"], "REPLAYED")
        case = built["decisions"][-1]["cases"][0]
        self.assertTrue(case["keys_checked"] and case["previous_replayed"])
        self.app = self.new
        (self.root / "业务决定.md").unlink()
        reopened = self.field("inspect", "--app", self.new, portable=True)
        self.assertEqual(reopened["decisions"], built["decisions"])
        self.assertNotIn("secret-", str(reopened))
        raw = read(self.new / "agent.json")
        self.assertTrue(raw["cards"][-1]["decisions"][0]["record"]["quote"])

    def test_reject_unfit_examples_before_publication(self):
        for change in [
            dict(approved=dict(value=999, keys=[["secret-boundary"]])),
            dict(rejected=dict(value=1299, keys=[["secret-boundary"]])),
            dict(month=JAN), dict(since="2026-03"), dict(cite=["业务决定.md", 4]),
            dict(cite=["../业务决定.md", 1]), dict(why=" "), dict(approved=example()["rejected"]),
            dict(sql="SELECT 1"), dict(tables={"sales": dict(columns=["id"], rows=[[1]] * 129)}),
            dict(tables={"sales": dict(columns=["id"], types={"id":"INTEGER);DROP TABLE sales"}, rows=[[1]])})
        ]:
            with self.subTest(change=change):
                self.updated["decisions"] = [dict(example(), **change)]
                self.pack(rc=2)
                self.assertFalse(self.new.exists())

    def test_equal_totals_with_different_business_keys(self):
        d = self.case
        d.pop("against")
        d["rejected"] = dict(value=1000, keys=[["secret-early"]])
        d["why"] = "核对跨月同额的两笔，必须计二月成交的那张。"
        self.updated["model"]["nodes"]["entries"][2] = (
            "SELECT id, min(amount,1000) AS units FROM sales "
            "WHERE posted >= date(:start, '-1 month') AND posted < :start AND posted < :end")
        self.pack(rc=2)
        self.assertFalse(self.new.exists())
        self.updated["model"] = card("sales", SALES, 3)["model"]
        result = self.pack()
        self.assertFalse(result["decisions"][-1]["cases"][0]["previous_replayed"])

    def test_teaching_a_word_does_not_lose_decisions(self):
        built = self.pack()
        lang = dict(id="sales", revision="v2", since=FEB, cite=["业务决定.md", 3],
                    language=dict(terms=[["封顶成交额"]]),
                    examples=[dict(month=FEB, question="封顶成交额多少", accept=True),
                              dict(month=FEB, question="仅周四封顶成交额多少", accept=False)])
        task = dict(base=built["revision"], project="stores", additions=[lang])
        path = self.root / "新问法"
        taught = self.field("teach", "--prior", self.new, "--dest", path,
                            "--file", write(self.root / "新说法.json", task))
        self.assertEqual(taught["decisions"], built["decisions"])
        self.assertEqual(taught["bindings"], built["bindings"])

    def test_replacing_a_rule_preserves_its_cases_without_claiming_new_coverage(self):
        d = self.case
        d.update(month="2026-03")
        d["tables"]["sales"]["rows"][0][1] = "2026-03-31"
        built = self.pack()
        revision = card("sales", SALES, 3)
        revision.update(revision="v3", replaces="v2", since="2026-03")
        for sample in revision["examples"]:
            sample["month"] = "2026-03"
        task = dict(base=built["revision"], project="stores", cards=[revision])
        out = self.field("pack", "--prior", self.new, "--dest", self.root / "改期",
                         "--file", write(self.root / "改期.json", task))
        self.assertTrue(out["decisions"][-2]["cases"][0]["historical_only"])
        self.assertEqual(out["decisions"][-1]["status"], "UNCOVERED")
