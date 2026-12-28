"""Tests use only synthetic, temporary snapshots and local survey plans."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import field_survey
import flow


class Survey(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="进场 调研 ")
        self.addCleanup(tmp.cleanup)
        self.batch = Path(tmp.name)
        self.src = self.batch / "初判.json"
        self.db = self.batch / "ledger.db"
        self.receipt = self.batch / "receipt.json"
        self.rule = dict(key=["org", "id"], required=["amount"], clocks=["posted"])
        self.path = {"name": "按旧号找客户", "from": "bills", "fields": ["org", "cid"],
                     "to": "clients", "target": ["org", "old"]}
        self.card = dict(id="fees", goal="核定入账金额", hypothesis="按入账日归月",
                         evidence=["制度第 2 页，按入账日"], assets=dict(bills=self.rule))
        self.plan = dict(project="pilot", month="2024-02", cards=[self.card])

    def change(self, sql):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript(sql)

    def snapshot(self):
        self.change("""
            CREATE TABLE bills(org TEXT, id INT, posted TEXT, issued TEXT, amount INT, cid TEXT);
            INSERT INTO bills VALUES ('a',1,'2024-02-29','2024-02-01',0,'one'),
                ('a',2,'2024-03-01','2024-02-29',1,'two'),
                ('a',3,'2024-02-02','2024-02-28',2,'none'),
                ('b',1,'2024-01-30','2024-01-31',3,'one'),
                ('b',2,'2024-02-02','2024-02-03',4,NULL);
            CREATE TABLE clients(org TEXT, old TEXT, secret TEXT);
            INSERT INTO clients VALUES ('a','one','private'), ('b','one','private'),
                ('a','two','private'), ('a','two','private');
        """)

    def confirm(self, **kwargs):
        table = dict(rows=5, complete=True, since=dict(posted="2024-02-01"), through=dict(posted="2024-03-01"))
        table.update(kwargs)
        doc = dict(project="pilot", batch="b1", snapshot=flow.file_hash(self.db), tables=dict(bills=table))
        self.receipt.write_text(json.dumps(doc), encoding="utf-8")

    def inspect(self):
        self.src.write_text(json.dumps(self.plan), encoding="utf-8")
        result = field_survey.survey(self.src, self.batch)
        self.assertEqual(result, json.loads(json.dumps(result, allow_nan=False)))
        self.assertEqual("SURVEY", result["status"])
        return result

    def issues(self):
        return {i["code"]: i for i in self.inspect()["results"]["fees"]["issues"]}

    def test_survey_delayed_window(self):
        self.snapshot()
        self.rule["lag_days"] = {"posted": 2}
        self.confirm(through=dict(posted="2024-03-02"))
        self.assertIn("2024-03-03", self.issues()["coverage"]["next"])
        self.confirm(through=dict(posted="2024-03-03"))
        self.assertNotIn("coverage", self.issues())

    def test_handbook_example(self):
        guide = Path(__file__).resolve().parents[1] / "references/survey.md"
        raw = guide.read_text(encoding="utf-8").split("```json\n")[1].split("```")[0]
        self.plan = json.loads(raw)
        expected = self.inspect()
        self.assertTrue(expected["hold"])
        runner = guide.parents[1] / "scripts/close.py"
        result = subprocess.run([sys.executable, "-X", "utf8", "-B", str(runner), "field", "survey",
                                 "--file", str(self.src), "--batch", str(self.batch)],
                                capture_output=True, encoding="utf-8", check=True)
        self.assertEqual(expected, json.loads(result.stdout))

    def test_start_with_goal_only_no_files(self):
        self.plan["cards"] = [dict(id="unknown", goal="安排次月生产")]
        r = self.inspect()
        self.assertEqual(["unknown"], r["hold"])
        gaps = r["results"]["unknown"]["issues"]
        self.assertEqual({"snapshot", "missing_assets", "missing_evidence", "missing_hypothesis"},
                         {g["code"] for g in gaps})
        self.assertTrue(all(g["owner"] and g["next"] for g in gaps))
        self.assertFalse(self.db.exists())

    def test_partial_batch_then_resurvey_after_upstream_fix(self):
        self.snapshot()
        self.plan["cards"].append(dict(self.card, id="pending", assets=dict(bills=dict(
            self.rule, required=["tax"]), missing=dict(key=["id"]))))
        no_receipt = self.inspect()
        issues = no_receipt["results"]["pending"]["issues"]
        self.assertEqual({"missing_field", "missing_table", "missing_receipt"}, {i["code"] for i in issues})
        self.assertEqual("tax", next(g for g in issues if g["code"] == "missing_field")["field"])
        self.confirm(complete=False, through=dict(posted="2024-02-29"), rows=4)
        self.assertEqual({"incomplete", "coverage", "row_count"}, set(self.issues()))
        self.confirm()
        fixed = self.inspect()
        self.assertEqual(["fees"], fixed["advance"])
        self.assertEqual(["pending"], fixed["hold"])
        self.assertEqual(5, fixed["results"]["fees"]["observed"]["bills"]["rows"])
        self.assertNotIn("value", fixed["results"]["fees"])

    def test_discriminating_record_then_example_when_same_month(self):
        dispute = dict(owner="财务主管", a="按入账日", b="按开票日", original="银行回单",
                       table="bills", clocks=["posted", "issued"])
        self.card["conflicts"] = [dispute]
        self.assertEqual("example", self.issues()["conflict"]["witness"]["kind"])
        self.snapshot()
        self.confirm()
        gap = self.issues()["conflict"]
        self.assertEqual("财务主管", gap["owner"])
        self.assertIn("银行回单", gap["next"])
        self.assertEqual("observed", gap["witness"]["kind"])
        self.assertEqual({"org": "a", "id": 2}, gap["witness"]["key"])
        self.assertEqual([False, True], gap["witness"]["in_month"])
        self.change("UPDATE bills SET issued=posted WHERE id=2")
        self.confirm()
        self.assertEqual("example", self.issues()["conflict"]["witness"]["kind"])
        self.card["conflicts"] = [dict(a="按箱", b="按件", original="出库单", example="一箱两件记几件？")]
        self.assertEqual("一箱两件记几件？", self.issues()["conflict"]["witness"]["question"])

    def test_trials_count_source_rows_and_keep_unavailable_distinct(self):
        self.card["alternatives"] = [self.path, dict(self.path, fields=["org", "missing"])]
        self.assertEqual("UNTESTED", self.inspect()["results"]["fees"]["alternatives"][0]["status"])
        self.snapshot()
        before = self.db.read_bytes()
        result = self.inspect()
        self.assertNotIn("private", str(result))
        trial, unavailable = result["results"]["fees"]["alternatives"]
        self.assertEqual("UNTESTED", unavailable["status"])
        self.assertNotIn("rows", unavailable)
        self.assertIn("bills.missing", unavailable["next"])
        self.assertEqual((5, 2, 1, 2, 1), tuple(trial[k] for k in
                         ("rows", "matched", "ambiguous", "unmatched", "invalid_key")))
        self.assertEqual(self.db.read_bytes(), before)
        self.change("DELETE FROM bills WHERE cid IS NULL OR cid != 'one'")
        self.confirm(rows=2)
        self.rule["required"].append("absent")
        r = self.inspect()
        self.assertEqual("UNIQUE", r["results"]["fees"]["alternatives"][0]["status"])
        self.assertEqual(["fees"], r["hold"])
        self.change("DELETE FROM bills")
        self.confirm(rows=0)
        self.assertEqual("EMPTY", self.inspect()["results"]["fees"]["alternatives"][0]["status"])

    def test_type_affinity_and_repeated_source_key(self):
        self.snapshot()
        self.change("""
            CREATE TABLE codes(legacy TEXT);
            INSERT INTO codes VALUES ('01'),('1'),('2');
        """)
        self.card["alternatives"] = [dict(self.path, fields=["id"], to="codes", target=["legacy"])]
        trial = self.inspect()["results"]["fees"]["alternatives"][0]
        self.assertEqual((5, 0, 4, 1, 2), tuple(trial[k] for k in
                         ("rows", "matched", "ambiguous", "unmatched", "coercion")))

    def test_missing_fields_do_not_hide_other_invalid_data(self):
        self.snapshot()
        self.change("UPDATE bills SET posted='2024-02-30',amount=NULL WHERE id=2")
        self.rule["required"].append("unavailable")
        self.rule["links"] = [dict(fields=["org", "cid"], to="clients", target=["org", "old"])]
        self.confirm()
        gaps = self.issues()
        self.assertTrue({"missing_key", "ambiguous_link", "missing_field", "missing_value", "invalid_date"}
                        .issubset(gaps))

    def test_unreadable_column_does_not_invalidate_unrelated_work(self):
        self.snapshot()
        self.change("UPDATE bills SET cid=CAST(X'FF' AS TEXT) WHERE id=1")
        self.confirm()
        self.card["alternatives"] = [self.path]
        self.plan["cards"].append(dict(self.card, id="clients", assets=dict(bills=dict(self.rule, required=["cid"]))))
        r = self.inspect()
        self.assertEqual(["fees"], r["advance"])
        self.assertEqual(["clients"], r["hold"])
        self.assertEqual("UNTESTED", r["results"]["fees"]["alternatives"][0]["status"])
        self.assertEqual("asset_read", r["results"]["clients"]["issues"][0]["code"])

    def test_wrong_batch_and_snapshot_mismatch_do_not_expose_rows(self):
        self.card["alternatives"] = [self.path]
        self.snapshot()
        self.confirm()
        self.plan["batch"] = "other"
        self.assertIn("receipt_mismatch", self.issues())
        self.plan["batch"] = "b1"
        self.change("UPDATE bills SET amount=10")
        self.assertIn("snapshot_mismatch", self.issues())
        result = self.inspect()["results"]["fees"]
        self.assertEqual({}, result["observed"])
        self.assertEqual("UNTESTED", result["alternatives"][0]["status"])
        self.receipt.write_text("?", encoding="utf-8")
        self.assertIn("invalid_receipt", self.issues())
        Path(str(self.db) + "-wal").write_bytes(b"pending")
        self.assertIn("snapshot", self.issues())

    def test_closed_input_and_quoted_identifiers(self):
        self.snapshot()
        self.card["alternatives"] = [dict(self.path, sql="SELECT * FROM bills")]
        with self.assertRaises(ValueError):
            self.inspect()
        self.card["alternatives"] = [dict(self.path, to='bad"; DROP TABLE bills; --')]
        self.change('CREATE TABLE "bad""; DROP TABLE bills; --"(org TEXT, old TEXT)')
        self.assertEqual(5, self.inspect()["results"]["fees"]["alternatives"][0]["rows"])
        self.plan["cards"].append(self.card)
        with self.assertRaises(ValueError):
            self.inspect()


if __name__ == "__main__":
    unittest.main()
