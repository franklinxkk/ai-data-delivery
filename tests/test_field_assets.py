"""Source batch acceptance against actual physical reads in a flow transaction."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import field_assets
import flow


class FieldAssets(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="来源 交付 ")
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "源.db"
        self.change("""
            CREATE TABLE clients(org TEXT, id TEXT);
            CREATE TABLE bills(org TEXT, id TEXT, cid TEXT, amount INTEGER, posted TEXT, memo TEXT);
            INSERT INTO clients VALUES ('A','secret'), ('B','other');
            INSERT INTO bills VALUES ('A','x','secret',0,'2024-02-29',NULL),
                                     ('B','x',NULL,3,'2024-03-01','secret');
        """)
        self.contract = dict(clients=dict(key=["org", "id"]),
            bills=dict(key=["org", "id"], clocks=["posted"], required=["amount"],
                       links=[dict(fields=["org", "cid"], to="clients", target=["org", "id"])]))
        self.bills = dict(rows=2, complete=True, since=dict(posted="2024-02-01"),
                          through=dict(posted="2024-03-01"))
        self.receipt = dict(project="p", batch="b", tables=dict(clients=dict(rows=2, complete=True),
                                                               bills=self.bills))

    def change(self, sql):
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript(sql)

    def inspect_batch(self, query=None, month="2024-02"):
        with closing(flow.connection(self.path)) as db:
            args = self.contract, self.receipt, "p", "b", month
            if query is None:
                issues = field_assets.preflight(db, *args)
            else:
                spec = dict(nodes=dict(scan=dict(sql=query)), outputs=dict(rows={"from":"scan", "value":"rows"}))
                _, graph, _, _ = flow.compute(db, spec, month)
                issues = field_assets.audit(db, graph, *args)
            for issue in issues:
                self.assertEqual(set(issue), {"code", "table", "field", "reason", "next"})
                self.assertTrue(issue["next"] and issue["reason"])
                self.assertNotIn("secret", str(issue))
            return [(i["code"], i["table"], i["field"]) for i in issues]

    def test_late_decisions(self):
        rule = self.contract["bills"]
        for bad in (True, -1, "2"):
            rule["lag_days"] = {"posted": bad}
            self.assertEqual("lag_days", field_assets._contract_error(rule))
        rule["lag_days"] = {"posted": 3}
        self.bills["through"]["posted"] = "2024-03-03"
        self.assertIn(("coverage", "bills", "posted"), self.inspect_batch())
        self.bills["through"]["posted"] = "2024-03-04"
        self.assertEqual([], self.inspect_batch())

    def test_scope_and_real_reads(self):
        sql = "SELECT amount, memo FROM bills WHERE posted>=:start AND posted<:end"
        self.assertEqual(self.inspect_batch(), [])
        self.assertEqual(self.inspect_batch(sql), [])
        self.contract["unused"] = dict(key=["id"])
        self.assertEqual(self.inspect_batch(sql), [])
        self.assertIn(("missing_table", "unused", ""), self.inspect_batch())
        del self.receipt["tables"]["clients"]
        self.assertIn(("missing_receipt", "clients", ""), self.inspect_batch(sql))
        del self.contract["bills"]
        self.assertIn(("missing_contract", "bills", ""), self.inspect_batch("SELECT count(*) FROM bills"))

    def test_legitimate_zero_requires_confirmation_and_coverage(self):
        self.change("DELETE FROM bills")
        self.assertIn(("row_count", "bills", ""), self.inspect_batch())
        self.bills["rows"] = 0
        self.assertEqual(self.inspect_batch("SELECT count(*) FROM bills"), [])
        self.bills["complete"] = 1
        self.assertIn(("incomplete", "bills", ""), self.inspect_batch())
        self.bills.update(complete=True, through={"posted": "2024-02-29"})
        self.assertIn(("coverage", "bills", "posted"), self.inspect_batch())
        self.bills.update(through={"posted":"2024-03-01"}, since={"posted":"2024-02-02"})
        self.assertIn(("coverage", "bills", "posted"), self.inspect_batch())
        self.bills.update(since={"posted":"2024-01-32"}, rows=False)
        self.assertIn(("invalid_coverage", "bills", "posted"), self.inspect_batch())
        self.assertIn(("invalid_rows", "bills", ""), self.inspect_batch())

    def test_duplicate_same_count_and_absent_values(self):
        self.change("UPDATE bills SET org='A', amount=NULL, posted='2024-02-30' WHERE org='B'")
        issues = self.inspect_batch("SELECT count(*) FROM bills")
        self.assertCountEqual(issues, [("duplicate_key","bills","org,id"), ("missing_value","bills","amount"),
                                      ("invalid_date","bills","posted")])
        self.change("UPDATE bills SET id='  ', posted=NULL")
        self.assertIn(("missing_value", "bills", "posted"), self.inspect_batch())
        self.assertIn(("missing_value", "bills", "id"), self.inspect_batch())

    def test_composite_link_and_required_foreign_key(self):
        self.change("UPDATE bills SET cid='secret' WHERE org='B'")
        self.assertEqual(self.inspect_batch(), [("missing_link", "bills", "org,cid")])
        self.change("UPDATE bills SET cid=NULL WHERE org='B'")
        self.contract["bills"]["required"].append("cid")
        self.assertIn(("missing_value", "bills", "cid"), self.inspect_batch())

    def test_compare_columns_are_bound_and_disjoint_from_key(self):
        rule = self.contract["bills"]
        rule["compare"] = ["amount", "posted"]
        self.assertEqual(self.inspect_batch(), [])
        rule["compare"] = ["unknown"]
        self.assertIn(("missing_field", "bills", "unknown"), self.inspect_batch())
        rule["compare"] = ["org"]
        self.assertIn(("invalid_contract", "bills", "compare"), self.inspect_batch())

    def test_schema_on_empty_table_and_graph(self):
        self.change("DELETE FROM bills")
        self.bills["rows"] = 0
        self.contract["bills"]["required"].append("unknown")
        self.assertIn(("missing_field", "bills", "unknown"), self.inspect_batch())
        with closing(flow.connection(self.path)) as db:
            issues = field_assets.audit(db, {"scan":["@bills.changed"]}, self.contract, self.receipt,
                                        "p", "b", "2024-02")
            self.assertIn("changed", [i["field"] for i in issues])

    def test_wrong_batch_project_and_invalid_contract(self):
        for key in ("project", "batch"):
            old = self.receipt[key]
            self.receipt[key] = "wrong"
            self.assertEqual(self.inspect_batch(), [("receipt_mismatch", "", key)])
            self.receipt[key] = old
        self.assertEqual(self.inspect_batch(month="2024-13"), [("invalid_month", "", "month")])
        self.contract["bills"]["key"] = []
        self.assertIn(("invalid_contract", "bills", "key"), self.inspect_batch())


    def test_link_target_must_be_unique_even_when_table_key_is_valid(self):
        self.contract['bills']['links']=[dict(fields=['cid'],to='clients',target=['id'])]
        self.change("UPDATE clients SET id='secret' WHERE org='B'")
        for sql in (None,'SELECT count(*) FROM bills'):
            self.assertIn(('ambiguous_link','clients','id'),self.inspect_batch(sql))

    def test_distinct_text_keys_can_match_the_same_numeric_reference(self):
        self.contract['bills']['links']=[dict(fields=['amount'],to='clients',target=['id'])]
        self.change("UPDATE clients SET id=CASE WHEN org='A' THEN '0' ELSE '00' END")
        self.assertIn(('ambiguous_link','bills','amount'),self.inspect_batch())

if __name__ == "__main__":
    unittest.main()
