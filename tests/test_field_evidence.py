"""Independent statements versus a real scoped snapshot, including offsetting mistakes."""
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import field_evidence
import flow


class FieldEvidence(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="月结 ")
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "本批.db"
        db = sqlite3.connect(path)
        with db:
            db.executescript("""
                CREATE TABLE sales(shop TEXT, id INTEGER, amount INTEGER, posted TEXT, note TEXT);
                INSERT INTO sales VALUES ('X',1,1200,'2026-03-01','private'),
                                         ('X',2,800,'2026-03-02','private'),
                                         ('Y',1,0,'2026-02-28','private');
            """)
        db.close()
        self.db = flow.connection(path)
        self.addCleanup(self.db.close)
        self.scope = dict(project="shops", batch="Q1", month="2026-03", capability="cash", revision="v2")
        spec = dict(nodes={"paid": {"sql": "select shop, amount from sales where posted>=:start and posted<:end"}},
                    outputs={"month": "$month", "by_shop": {"from": "paid", "by": "shop", "value": "sum amount"},
                             "count": {"from": "paid", "value": "count"}})
        self.report = flow.compute(self.db, spec, self.scope["month"])[0]
        self.rule = dict(key=["shop", "id"], compare=["amount", "posted"])
        self.contract = {"sales": self.rule}
        self.rows = [[1, "Y", "2026-02-28", 0], [2, "X", "2026-03-02", 800], [1, "X", "2026-03-01", 1200]]
        self.original = dict(columns=["id", "shop", "posted", "amount"], rows=self.rows)
        self.proof = dict(**self.scope, source="柜台结算单 641", expected={"by_shop": {"X": 2000}, "count": 2},
                          lines={"sales": self.original})

    def check(self):
        return field_evidence.compare(self.db, self.report, self.proof, self.contract, **self.scope)

    def test_whole_batch_with_permuted_rows_and_columns(self):
        self.assertEqual(self.check(), [])
        self.proof["expected"]["month"] = "2026-03"
        self.assertEqual(self.check(), [])
        self.rows.pop(0)  # February is outside the March report but inside the batch.
        issue, = self.check()
        self.assertEqual((issue["code"], issue["key"]), ("line_extra", {"shop": "Y", "id": 1}))

    def test_same_group_same_total_different_transactions(self):
        self.rows[1][-1], self.rows[2][-1] = 900, 1100
        issues = self.check()
        self.assertEqual({(i["key"]["id"], i["field"]) for i in issues}, {(1, "amount"), (2, "amount")})
        for secret in ["private", "2026-03-01", "900", "1200", "641"]:
            self.assertNotIn(secret, str(issues))

    def test_unrelated_close_never_discloses_keys(self):
        self.rows.clear()
        for field in self.scope:
            with self.subTest(field=field):
                self.proof[field] = "2026-02" if field == "month" else "old"
                issue, = self.check()
                self.assertEqual((issue["code"], issue["field"]), ("proof_scope", field))
                self.assertNotIn("key", issue)
                self.proof[field] = self.scope[field]
        self.proof["expected"]["month"] = "2026-02"
        issue, = self.check()
        self.assertEqual(issue["code"], "proof_scope")
        self.assertNotIn("key", issue)
        self.proof["source"] = " "
        self.assertEqual(self.check()[0]["code"], "proof_source")

    def test_exact_business_outputs(self):
        for expected in (None, {}, {"month": "2026-03"}, {"count": 2},
                         dict(self.proof["expected"], extra=0), dict(self.proof["expected"], month="2026-02")):
            with self.subTest(expected=expected):
                proof = {**self.proof, "expected": expected}
                self.assertTrue(field_evidence.compare(self.db, self.report, proof, self.contract, **self.scope))
        self.report["by_shop"] = {"X": [1, 0]}
        for value in ([True, 0], [1.0, 0], ["1", 0], [1], [0, 1], [1, None], {"1": 0}):
            self.proof["expected"]["by_shop"]["X"] = value
            self.assertEqual(self.check()[0]["code"], "output_mismatch")

    def test_missing_or_nonfinite_is_not_a_control(self):
        for missing in (None, float("inf"), float("nan"), ""):
            self.report["count"] = self.proof["expected"]["count"] = missing
            self.assertEqual(self.check()[0]["code"], "output_mismatch")

    def test_invalid_duplicate_or_replaced_key(self):
        for bad in (None, True, 1.0, " "):
            self.rows[0][0] = bad
            self.assertEqual(self.check()[0]["code"], "line_key")
        self.rows[0][:2] = [1, "X"]
        self.assertEqual(self.check()[0]["code"], "line_duplicate")
        self.rows[0][:2] = [9, "Y"]
        self.assertEqual({i["code"] for i in self.check()}, {"line_extra", "line_missing"})
        self.rows[0][:2] = [1, "Y"]
        for bad in (False, None, 0.0, "0", float("inf")):
            self.rows[0][-1] = bad
            self.assertTrue(self.check())

    def test_column_scope_and_absent_columns(self):
        self.original["columns"][2] = "amount"
        self.assertEqual(self.check()[0]["code"], "line_columns")
        self.original["columns"][2] = "note"
        self.assertEqual(self.check()[0]["code"], "line_columns")
        self.original["columns"][2] = self.rule["compare"][1] = "unknown"
        self.assertEqual(self.check()[0]["code"], "line_read")
        self.rule["compare"] = ["id"]
        self.assertEqual(self.check()[0]["code"], "line_contract")

    def test_every_declared_table_and_only_those_tables(self):
        self.contract["returns"] = dict(key=["id"], compare=["amount"])
        self.assertEqual(self.check()[0]["table"], "returns")
        self.proof.pop("lines")
        self.assertEqual(len(self.check()), 2)
        for rule in self.contract.values():
            rule.pop("compare")
        self.assertEqual(self.check(), [])
        self.proof["lines"] = {"other": self.original}
        self.assertEqual(self.check()[0]["code"], "line_scope")

    def test_empty_batch_duplicate_snapshot_and_diagnostic_limit(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.db = db
        db.execute("CREATE TABLE sales(shop, id, posted, amount)")
        self.rows.clear()
        self.report = {"count": 0}
        self.proof["expected"] = {"count": 0}
        self.assertEqual(self.check(), [])
        db.executemany("INSERT INTO sales VALUES ('X', ?, '2026-03-01', 10)", [(1,), (1,)])
        self.rows.append([1, "X", "2026-03-01", 10])
        self.assertEqual(self.check()[0]["code"], "line_duplicate")
        db.executemany("INSERT INTO sales VALUES ('X', ?, '2026-03-01', 10)", [(i,) for i in range(2, 20)])
        self.assertEqual(len(self.check()), 5)


if __name__ == "__main__":
    unittest.main()
