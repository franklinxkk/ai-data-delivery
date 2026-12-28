"""Exercise the portable field delivery through its real command line."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest


CLOSE = Path(__file__).resolve().parents[1] / "scripts" / "close.py"
JAN, FEB = "2026-01", "2026-02"
SALES, REFUNDS = "销售额是多少", "退款额是多少"
RULES = ["按成交月汇总销售额。", "按退款月汇总退款额。", "二月起每笔销售额最多计入一千元。"]


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf8")
    return path


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def question(text, month=JAN, **extra):
    return dict(question=text, month=month, **extra)


def card(table, wording, rule):
    month = FEB if rule == 3 else JAN
    amount = "min(amount,1000)" if rule == 3 else "amount"
    sql = f"SELECT id, {amount} AS units FROM {table} WHERE posted>=:start AND posted<:end"
    spec = dict(scope=RULES[rule-1], evidence={"policy": ["业务决定.md", rule]},
                nodes={"entries": [RULES[rule-1], "policy", sql, "id"]},
                outputs={"value": {"from": "entries", "value": "sum units"}})
    fields = dict(key=["id"], clocks=["posted"], required=["amount"], compare=["amount", "posted"])
    return dict(id=table, revision="v2" if rule == 3 else "v1", since=month, basis=RULES[rule-1],
                assets={table: fields}, unit="元", model=spec, patterns=["{month}" + wording],
                examples=[question(wording, month, accept=True), question("分门店" + wording, month, accept=False)])


class FieldDelivery(unittest.TestCase):
    def field(self, *args, rc=0, portable=False):
        runner = self.app / "close.py" if portable else CLOSE
        process = subprocess.run([sys.executable, "-B", "-X", "utf8", str(runner), "field", *map(str, args)],
                                 cwd=self.root, capture_output=True, encoding="utf8", timeout=40)
        self.assertEqual(process.returncode, rc, process.stdout + process.stderr)
        return json.loads(process.stdout)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="现场 交接 ")
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        self.app, self.batch = root / "初版", root / "业务批次"
        self.batch.mkdir()
        (root / "业务决定.md").write_text("\n".join(RULES), encoding="utf8")
        model = dict(project="stores", assurance="legacy", cards=[card("sales", SALES, 1), card("refunds", REFUNDS, 2)])
        model["cards"][0]["examples"].append(question(SALES, FEB, accept=True))
        self.built = self.field("pack", "--file", write(root / "首版.json", model), "--dest", self.app)
        self.assertEqual(self.built["status"], "BUILT")
        self.db = self.batch / "ledger.db"
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("""
                CREATE TABLE sales(id TEXT PRIMARY KEY, posted TEXT, amount INTEGER, private_note TEXT);
                INSERT INTO sales VALUES ('S11','2026-01-01',1200,'internal memo'),
                                         ('S12','2026-01-31',300,'internal memo'),
                                         ('S13','2026-02-01',1600,'internal memo');
                CREATE TABLE refunds(id TEXT PRIMARY KEY, posted TEXT, amount INTEGER);
                INSERT INTO refunds VALUES ('R81','2026-01-31',90);
            """)
        coverage = dict(complete=True, since={"posted": "2026-01-01"}, through={"posted": "2026-03-01"})
        self.receipt = dict(project="stores", batch="Q1",
                            tables={"sales": dict(coverage, rows=3), "refunds": dict(coverage, rows=1)},
                            approved={name: self.built["bindings"][name + "@v1"] for name in ("sales", "refunds")})
        # Counter slips and the accounting close are fixed independently from the SQLite calculation.
        self.proof = {}
        for table, total, rows in (
                ("sales", 1500, [["S11", 1200, "2026-01-01"], ["S12", 300, "2026-01-31"],
                                 ["S13", 1600, "2026-02-01"]]),
                ("refunds", 90, [["R81", 90, "2026-01-31"]])):
            self.proof[table] = dict(project="stores", batch="Q1", month=JAN, revision="v1",
                                     source="会计签单-" + table, capability=table, expected={"value": total},
                                     lines={table: dict(columns=["id", "amount", "posted"], rows=rows)})
        self.freeze()

    def freeze(self):
        self.receipt["snapshot"] = hashlib.sha256(self.db.read_bytes()).hexdigest()
        write(self.batch / "receipt.json", self.receipt)
        write(self.batch / "proof.json", self.proof)

    def evaluate(self, request, app=None, baseline=None):
        args = ["--baseline", baseline] if baseline else []
        return self.field("run", "--app", app or self.app, "--batch", self.batch,
                          "--request", write(self.root / "问题.json", request), *args)

    def publish(self, status, month=JAN, baseline=None):
        release = self.root / ("交付" + month)
        args = ["--baseline", baseline] if baseline else []
        checked = self.field("certify", "--app", self.app, "--batch", self.batch, "--month", month, "--dest", release, *args)
        self.assertEqual(checked["status"], status, read(release / "review.json"))
        self.assertEqual(checked["total"], 2)
        grant = dict(project="stores", batch=self.receipt["batch"], month=month, revision=checked["revision"],
                     allow=["sales", "refunds"])
        return release, grant

    def ask(self, release, grant, requests, **options):
        return self.field("ask", "--app", self.app, "--release", release,
                          "--grant", write(self.root / "授权.json", grant),
                          "--request", write(self.root / "问题.json", requests), **options)

    def test_compensating_errors_hold_only_the_affected_capability(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("UPDATE sales SET amount=1100 WHERE id='S11'; UPDATE sales SET amount=400 WHERE id='S12';")
        self.freeze()
        requests = [question(SALES), question(REFUNDS)]
        bad, good = self.evaluate(requests)
        self.assertEqual(bad["status"], "HOLD")
        self.assertNotIn("value", bad)
        self.assertEqual({(x["code"], x["key"]["id"], x["field"]) for x in bad["issues"]},
                         {("line_mismatch", "S11", "amount"), ("line_mismatch", "S12", "amount")})
        self.assertEqual((good["status"], good["value"]), ("OK", 90))
        release, grant = self.publish("PARTIAL")
        held, answer = self.ask(release, grant, requests)
        self.assertEqual(held["status"], "HOLD")
        self.assertEqual(answer["value"], 90)
        self.assertEqual(answer["unit"], "元")
        for secret in ("S11", "S12", "会计签单", "internal memo", "1500"):
            self.assertNotIn(secret, str([held, answer, read(release / "release.json")["results"]]))

    def test_portable_reader_needs_only_release_and_current_grant(self):
        info = self.field("inspect", "--app", self.app, portable=True)
        self.assertEqual(info["bindings"], self.built["bindings"])
        self.assertEqual(len(info["examples"]), 5)
        release, grant = self.publish("CHECKED")
        self.batch.rename(self.root / "已移交归档")
        (release / "review.json").unlink()
        (self.root / "业务决定.md").unlink()
        grant["allow"] = ["sales"]
        requests = [question("一月" + SALES), question(REFUNDS), question("分门店" + SALES),
                    question("二月" + SALES), question(SALES, FEB), question(SALES, sql="SELECT 1"),
                    question(SALES, readings=["sales", "refunds"]), question(SALES)]
        answers = self.ask(release, grant, requests, portable=True)
        self.assertEqual([x["status"] for x in answers],
                         ["OK", "HOLD", "UNSUPPORTED", "CLARIFY", "HOLD", "HOLD", "CLARIFY", "OK"])
        self.assertEqual(answers[0]["value"], 1500)
        self.assertEqual(answers[0], answers[-1])
        for answer in answers[1:-1]:
            self.assertNotIn("value", answer)
        for field in ("revision", "batch", "project"):
            with self.subTest(field=field):
                result = self.ask(release, {**grant, field: "old"}, question(SALES))
                self.assertEqual(result["status"], "HOLD")
                self.assertNotIn("value", result)
        tampered = read(release / "release.json")
        tampered["results"]["sales"]["value"] = 99
        write(release / "release.json", tampered)
        self.assertEqual(self.ask(release, grant, question(SALES), rc=2)["status"], "HOLD")

    def test_inherit_prior_rules_and_reapprove_only_the_new_definition(self):
        next_app = self.root / "二版"
        patch = dict(project="stores", base=self.built["revision"],
                     cards=[dict(card("sales", SALES, 3), replaces="v1")])
        built = self.field("pack", "--prior", self.app, "--file", write(self.root / "改版.json", patch),
                           "--dest", next_app, portable=True)
        self.assertEqual([item["id"] for item in built["impact"]], ["sales"])
        cases = self.field("inspect", "--app", next_app)["examples"]
        retired = [x for x in cases if x.get("retired")]
        self.assertEqual(retired, [dict(id="sales", revision="v1", month=FEB, retired=True)])
        self.assertEqual({x["accept"] for x in cases if x["id"] == "sales" and x["month"] == FEB
                          and not x.get("retired")}, {True, False})
        for key, binding in self.built["bindings"].items():
            self.assertEqual(built["bindings"][key], binding)
        old, retained = self.evaluate([question(SALES), question(REFUNDS)], next_app)
        self.assertEqual((old["revision"], old["value"], retained["value"]), ("v1", 1500, 90))
        feb = question(SALES, FEB)
        self.assertEqual(self.evaluate(feb, next_app)["issues"][0]["code"], "approval")
        self.receipt["approved"]["sales"] = built["bindings"]["sales@v2"]
        self.freeze()
        self.assertEqual(self.evaluate(feb, next_app)["issues"][0]["code"], "proof_scope")
        self.proof["sales"].update(month=FEB, revision="v2", expected={"value": 1000})
        self.freeze()
        current = self.evaluate(feb, next_app)
        self.assertEqual((current["revision"], current["value"]), ("v2", 1000))
        self.assertEqual(self.evaluate(feb)["issues"][0]["code"], "approval")
        patch["base"] = "stale"
        invalid = self.root / "未批准"
        self.field("pack", "--prior", self.app, "--file", write(self.root / "失效.json", patch),
                   "--dest", invalid, rc=2)
        self.assertFalse(invalid.exists())

    def later_batch(self, month):
        self.receipt["batch"] = "update-" + month
        for name, proof in self.proof.items():
            proof.update(month=month, batch=self.receipt["batch"])
            self.receipt["tables"][name]["through"]["posted"] = "2026-04-01"
        self.proof["sales"].pop("expected", None)
        self.proof["refunds"]["expected"] = {"value": 0}
        self.freeze()

    def test_baseline_recomputes_current_data_and_cannot_be_chained(self):
        direct, _ = self.publish("CHECKED")
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("""
                INSERT INTO sales VALUES ('S14','2026-02-28',70,'new');
                INSERT INTO sales VALUES ('S15','2026-03-01',55,'new');
            """)
        self.receipt["tables"]["sales"]["rows"] = 5
        self.proof["sales"]["lines"]["sales"]["rows"].extend([["S14", 70, "2026-02-28"], ["S15", 55, "2026-03-01"]])
        self.later_batch(FEB)
        self.assertEqual(self.evaluate(question(SALES, FEB))["issues"][0]["code"], "calibration")
        second, grant = self.publish("CHECKED", FEB, direct)
        for origins in ({}, {"sales":{"ledger":["feed","ETL"],"proof":["ETL","accounting"]}},
                        {"sales":{"ledger":["feed"],"proof":["FEED"]}},
                        {"sales":{"ledger":["feed"],"proof":["unknown"]}},
                        {"sales":{"ledger":[],"proof":["books"]}}):
            held, untouched = self.ask(second, dict(grant,origins=origins), [question(SALES, FEB),question(REFUNDS,FEB)])
            self.assertEqual(held["status"], "HOLD")
            self.assertNotIn("value",held)
            self.assertEqual(untouched["status"],"OK")
        grant["origins"]={"sales":{"ledger":["feed"],"proof":["books"]}}
        sale, refund = self.ask(second, grant, [question(SALES, FEB), question(REFUNDS, FEB)])
        self.assertEqual((sale["basis"], sale["value"]), ("calibrated", 1670))
        self.assertEqual((refund["basis"], refund["value"]), ("direct", 0))
        self.assertNotIn("expected", read(self.batch / "proof.json")["sales"])
        self.later_batch("2026-03")
        march = question(SALES, "2026-03")
        chained = self.evaluate(march, baseline=second)
        self.assertEqual((chained["status"], chained["issues"][0]["code"]), ("HOLD", "calibration"))
        self.assertNotIn("value", chained)
        self.assertEqual(self.evaluate(march, baseline=direct)["value"], 55)

    def test_calibration_cannot_waive_current_controls_or_schema_drift(self):
        direct, _ = self.publish("CHECKED")
        self.later_batch(JAN)
        self.assertEqual(self.evaluate(question(SALES), baseline=direct)["issues"][0]["code"], "calibration")
        self.later_batch(FEB)
        feb = question(SALES, FEB)
        lines = self.proof["sales"].pop("lines")
        self.freeze()
        self.assertEqual(self.evaluate(feb, baseline=direct)["issues"][0]["code"], "line_columns")
        self.proof["sales"].update(lines=lines, expected={"value": 1500})
        self.freeze()
        self.assertEqual(self.evaluate(feb, baseline=direct)["issues"][0]["code"], "output_mismatch")
        self.proof["sales"].pop("expected")
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("ALTER TABLE sales ADD COLUMN category TEXT;")
        self.freeze()
        drift = self.evaluate(feb, baseline=direct)
        self.assertEqual((drift["status"], drift["issues"][0]["code"]), ("HOLD", "calibration"))
        self.assertNotIn("value", drift)
        self.proof["sales"]["expected"] = {"value": 1600}
        self.freeze()
        self.assertEqual(self.evaluate(feb, baseline=direct)["basis"], "direct")

    def test_calibration_does_not_turn_missing_aggregate_into_an_answer(self):
        model = read(self.root / "首版.json")
        spec = model["cards"][0]["model"]
        spec["nodes"]["entries"] = [RULES[0], "policy",
            "SELECT sum(amount) AS units FROM sales WHERE posted>=:start AND posted<:end"]
        spec["outputs"]["value"]["value"] = "one units"
        self.app = self.root / "空集合"
        built = self.field("pack", "--file", write(self.root / "空集合.json", model), "--dest", self.app)
        self.receipt["approved"]["sales"] = built["bindings"]["sales@v1"]
        self.freeze()
        direct, _ = self.publish("CHECKED")
        self.later_batch("2026-03")
        result = self.evaluate(question(SALES, "2026-03"), baseline=direct)
        self.assertEqual(result["status"], "HOLD", result)
        self.assertNotIn("value", result)

    def test_source_gap_then_recovery_checks_the_same_snapshot(self):
        self.receipt["tables"]["refunds"]["complete"] = False
        self.freeze()
        sales, refunds = self.evaluate([question(SALES), question(REFUNDS)])
        self.assertEqual(sales["value"], 1500)
        self.assertEqual((refunds["status"], refunds["issues"][0]["code"]), ("DATA_GAP", "incomplete"))
        self.receipt["tables"]["refunds"]["complete"] = True
        self.freeze()
        self.assertEqual(self.evaluate(question(REFUNDS))["value"], 90)
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("UPDATE refunds SET amount=91;")
        hold = self.evaluate(question(REFUNDS))
        self.assertEqual((hold["status"], hold["issues"][0]["code"]), ("HOLD", "snapshot"))
        self.assertNotIn("value", hold)


if __name__ == "__main__":
    unittest.main()
