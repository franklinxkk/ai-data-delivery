"""End-to-end tests for the portable relational model and its public command line."""
import copy
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
FLOW = SCRIPTS / "flow.py"
DDL = """CREATE TABLE rooms (room_id TEXT PRIMARY KEY, building TEXT NOT NULL);
CREATE TABLE stays (stay_id TEXT PRIMARY KEY, room_id TEXT NOT NULL REFERENCES rooms(room_id),
                    arrival TEXT NOT NULL, nights INTEGER NOT NULL);
"""
V1 = "旅舍按入住月和楼栋统计房晚，单次入住最多计算 2 晚。"
V2 = "从 2025 年 4 月 1 日入住起，每次最多计 3 晚。此前上限和原始晚数都不改变。"


def load(path):
    return json.loads(path.read_text("utf-8-sig"))


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), "utf8")
    return path


class FlowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="旅舍 flow ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.db = self.base / "投宿 账本.db"
        self.ddl = self.base / "schema.sql"
        self.ddl.write_text(DDL, "utf8")
        self.source = self.base / "酒店.md"
        self.source.write_text("前台业务\n\n" + V1 + "\n", "utf8")
        self.amendment = self.base / "补充.md"
        self.amendment.write_text(V2, "utf8")
        conn = sqlite3.connect(self.db)
        with conn:
            conn.executescript(DDL)
            conn.executescript("""
                INSERT INTO rooms VALUES ('R1','East'),('R2','West');
                INSERT INTO stays VALUES ('A','R1','2025-03-31',4),('B','R1','2025-04-01',4),
                    ('C','R1','2025-04-15',1),('D','R2','2025-04-27',2);
            """)
        conn.close()
        self.spec = {
            "scope": "旅舍入住报表", "domain": "酒店", "limits": ["未登记退改费用"],
            "evidence": {"desk": [self.source.name, V1]}, "params": {"cap": 2},
            "roles": {"occupies": {"from": "stays.room_id", "to": "rooms.room_id",
                                   "definition": "住宿关联客房", "cite": ["desk"]}},
            "nodes": {
                "arrivals": {
                    "definition": "本月入住", "key": ["stay_id"], "refs": ["occupies"],
                    "cite": ["desk"], "sql": "SELECT s.*, r.building FROM stays s JOIN rooms r "
                    "ON r.room_id=s.room_id WHERE arrival>=:start AND arrival<:end"},
                "credited": {
                    "definition": "计入上限", "key": ["stay_id"], "cite": ["desk"],
                    "sql": "SELECT stay_id, building, min(nights, :cap) AS units FROM arrivals"},
                "tower": {
                    "definition": "按楼栋计算房晚", "key": ["building"], "cite": ["desk"],
                    "sql": "SELECT building,sum(units) AS nights FROM credited GROUP BY building"}},
            "checks": {
                "nonnegative": {"definition": "计入晚数不得为负", "cite": ["desk"],
                                "sql": "SELECT stay_id FROM credited WHERE units<0"}},
            "outputs": {
                "month": "$month",
                "raw": {"from": "arrivals", "value": "sum nights"},
                "billed": {"from": "tower", "by": "building", "value": "nights"}}
        }
        self.file = dump(self.base / "源.json", self.spec)
        self.v1, self.v2 = self.base / "首版", self.base / "新版本"

    def invoke(self, script, *args, reject=None):
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(script), *map(str, args)],
                                cwd=self.base, capture_output=True, encoding="utf8", timeout=40)
        if reject is not None:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn(reject, result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout[:500])
        return json.loads(result.stdout)

    def build(self, *args, reject=None):
        return self.invoke(FLOW, "build", "--file", self.file, "--db", self.db, "--dest", self.v1,
                           "--months", "2025-03", "2025-04", *args, reject=reject)

    def patch(self):
        revision = self.build("--confirm")["revision"]
        return {
            "base": revision,
            "evidence": {"new": [self.amendment.name, V2]},
            "nodes": {"credited": {"definition": "四月起单次最多 3 晚", "cite": ["desk", "new"],
                                   "sql": "SELECT stay_id, building, min(nights, CASE WHEN arrival "
                                   ">= '2025-04-01' THEN 3 ELSE :cap END) AS units FROM arrivals"}},
            "tests": {"2025-03": {"allow": [], "expect": [[["billed", "East"], 2]]},
                      "2025-04": {"allow": ["billed"], "expect": [[["billed", "East"], 4],
                                                                  [["raw"], 7]]}}}

    def correct(self, patch, *args, reject=None):
        return self.invoke(FLOW, "correct", "--model", self.v1 / "model.json", "--db", self.db,
                           "--file", dump(self.base / "更正.json", patch), "--dest", self.v2, *args,
                           reject=reject)

    def test_correction_and_clean_handoff(self):
        self.assertFalse(self.build()["published"])
        self.assertFalse(self.v1.exists())
        patch = self.patch()
        runner = self.v1 / "run.py"
        self.assertEqual(self.invoke(runner, "info")["limits"], ["未登记退改费用"])
        compact = self.invoke(runner, "trace", "/billed")
        self.assertEqual(compact["params"], {"cap": 2})
        self.assertEqual(compact["evidence"]["desk"]["line"], 3)
        self.assertNotIn("nonnegative", compact["rules"])
        self.assertIn("occupies", compact["rules"])
        self.assertIn("@stays.arrival", compact["dependencies"]["arrivals"])
        self.assertNotIn("raw", compact["outputs"])
        self.invoke(runner, "trace", "/missing", reject="unknown ID")
        preview = self.correct(patch)
        self.assertFalse(self.v2.exists())
        audit = self.correct(patch, "--confirm")
        self.assertEqual(preview["revision"], audit["revision"])
        self.assertFalse(audit["verified_business_truth"])
        self.assertEqual(audit["parent"], patch["base"])
        self.assertEqual(audit["impact"]["affected_outputs"], ["billed"])
        self.assertEqual(audit["impact"]["paths"]["/billed"], ["credited", "tower", "/billed"])
        self.assertIn("nonnegative", audit["impact"]["paths"])
        self.assertEqual(audit["changed"]["2025-03"]["differences"], 0)
        self.assertEqual(audit["changed"]["2025-04"]["discriminating"], 1)
        self.assertEqual(load(self.v2/"changes.json")["2025-04"],
                         [{"path": ["billed", "East"], "before": 3, "after": 4}])
        self.assertEqual(load(self.v1/"2025-04.json")["billed"]["East"], 3)
        self.assertEqual(load(self.v2/"2025-04.json")["billed"], {"East": 4, "West": 2})

        replay = self.invoke(self.v2/"run.py", "verify", "--db", self.db)
        self.assertEqual(replay["reproduced"], ["2025-03", "2025-04"])
        self.assertFalse(replay["verified_business_truth"])

        handoff = self.base / "新同事 独立目录"
        handoff.mkdir()
        for f in ["run.py", "model.json"]:
            shutil.copyfile(self.v2 / f, handoff / f)
        self.assertEqual(runner.read_bytes(), (handoff/"run.py").read_bytes())
        trace = self.invoke(handoff / "run.py", "trace", "/billed")
        self.assertEqual(trace["evidence"]["new"]["quote"], V2)
        conn = sqlite3.connect(self.db)
        with conn:
            conn.execute("INSERT INTO stays VALUES ('M','R2','2025-05-01',7)")
        conn.close()
        self.invoke(self.v2/"run.py", "verify", "--db", self.db, reject="mismatch")
        target = handoff / "新月份.json"
        run_args = [handoff / "run.py", "--db", self.db, "--month", "2025-05", "--out", target]
        self.invoke(*run_args)
        expected = {"month": "2025-05", "raw": 7, "billed": {"West": 3}}
        self.assertEqual(load(target), expected)
        self.invoke(*run_args, reject="error")
        self.assertEqual(load(target), expected)

    def test_scope_change_is_atomic_and_travels_with_execution(self):
        patch = self.patch()
        patch["scope"] = " "
        self.correct(patch, "--confirm", reject="missing scope")
        self.assertFalse(self.v2.exists())
        original = self.invoke(self.v1/"run.py", "info")["scope"]
        patch["scope"] = "按三月旧口径、四月新口径"
        audit = self.correct(patch, "--confirm")
        self.assertEqual(audit["impact"]["context_changes"]["scope"],
                         {"before": original, "after": patch["scope"]})
        self.assertEqual(audit["impact"]["affected_outputs"], ["billed"])
        for call in (("info",), ("trace","/billed")):
            self.assertEqual(self.invoke(self.v2/"run.py", *call)["scope"], patch["scope"])
        self.assertEqual(self.invoke(self.v1/"run.py", "info")["scope"], original)
        self.assertEqual((self.v2/"run.py").read_bytes(), FLOW.read_bytes())
        self.invoke(self.v2/"run.py", "notes", "--out", self.base/"scope.json")
        self.assertEqual(load(self.base/"scope.json")["scope"], patch["scope"])

    def test_successful_notes_capture(self):
        self.spec["metrics"] = {
            "billed": {"unit": "房晚", "grain": "每楼栋每月", "inclusions": "当月入住",
                       "exclusions": "超过单次上限的晚数", "time_scope": "按入住日所在自然月"}}
        dump(self.file, self.spec)
        self.correct(self.patch(), "--confirm")
        notes = self.base / "知识.json"
        self.invoke(self.v2/"run.py", "notes", "--out", notes)
        assets = load(notes)["assets"]
        self.assertEqual(assets["output_billed"]["kind"], "metric")
        self.assertEqual(assets["output_raw"]["kind"], "rule")
        self.assertEqual(assets["output_billed"]["properties"]["unit"], "房晚")
        project = self.base / "知识项目"
        for f in [self.ddl, self.source, self.amendment]:
            self.invoke(SCRIPTS/"knowledge.py", "--project", project, "import", "--file", f,
                        *(["--seed-draft"] if f == self.ddl else []))
        receipt = self.invoke(SCRIPTS/"capture.py", "--project", project, "--file", notes, "--preview")
        self.assertTrue(receipt["ok"], receipt)
        receipt = self.invoke(SCRIPTS/"capture.py", "--project", project, "--file", notes,
                              "--confirm", "--revision", receipt["revision"])
        self.assertTrue(receipt["ok"], receipt)
        self.invoke(SCRIPTS/"knowledge.py", "--project", project, "export", "--id", "output_billed",
                    "--out", self.base/"模型.zip")
        self.assertTrue((self.base/"模型.zip").is_file())

    def test_rejected_patch_leaves_published_files_intact(self):
        patch = self.patch()
        frozen = {p.name: p.read_bytes() for p in self.v1.iterdir()}
        db_before = self.db.read_bytes()
        bad = copy.deepcopy(patch)
        bad["nodes"]["credited"]["sql"] = (
            "SELECT stay_id,building,min(nights, :cap+1) AS units FROM arrivals")
        self.correct(bad, "--confirm", reject="protected output")
        # Dropping March from the supplied assertions must not unprotect a reviewed month.
        del bad["tests"]["2025-03"]
        self.correct(bad, "--confirm", reject="protected output")
        bad = copy.deepcopy(patch)
        bad["base"] = "old"
        self.correct(bad, "--confirm", reject="stale")
        bad = copy.deepcopy(patch)
        bad["evidence"]["new"][1] = "未经业务确认的口径"
        self.correct(bad, "--confirm", reject="quote")
        bad = copy.deepcopy(patch)
        bad["tests"]["2025-04"]["expect"][0][1] = 5
        self.correct(bad, "--confirm", reject="unexpected result")
        bad = copy.deepcopy(patch)
        # A passing unchanged assertion cannot prove the correction was applied.
        bad["tests"]["2025-04"]["expect"] = [[["raw"], 7]]
        self.correct(bad, "--confirm", reject="discriminating")
        bad = copy.deepcopy(patch)
        bad["checks"] = {"nonnegative": {"sql": "SELECT * FROM credited WHERE units>2"}}
        self.correct(bad, "--confirm", reject="regression failed")
        self.assertFalse(self.v2.exists())
        self.assertEqual({p.name: p.read_bytes() for p in self.v1.iterdir()}, frozen)
        self.assertEqual(self.db.read_bytes(), db_before)
        self.correct(patch, "--confirm")
        self.assertTrue((self.v2 / "model.json").is_file())

    def test_duplicate_identity_and_missing_amount_distinct_from_zero(self):
        self.spec["nodes"]["credited"]["key"] = ["building"]
        dump(self.file, self.spec)
        self.build("--confirm", reject="duplicate")
        self.assertFalse(self.v1.exists())
        self.spec["nodes"]["credited"]["key"] = ["stay_id"]
        self.spec["nodes"]["arrivals"]["sql"] += " AND nights >= 0"
        self.spec["nodes"]["arrivals"]["sql"] = (
            "WITH recent AS (" + self.spec["nodes"]["arrivals"]["sql"] + ") SELECT * FROM recent")
        self.spec["nodes"]["credited"]["sql"] = (
            "SELECT stay_id, building, nullif(min(nights,:cap),1) AS units FROM arrivals")
        self.spec["outputs"]["optional"] = {"from": "credited", "value": "sum units"}
        dump(self.file, self.spec)
        self.build("--confirm", reject="NULL")
        self.assertFalse(self.v1.exists())
        self.spec["nodes"]["credited"]["sql"] = (
            "SELECT stay_id, building, min(nights,:cap)-1 AS units FROM arrivals")
        dump(self.file, self.spec)
        self.build("--confirm")
        self.assertEqual(load(self.v1/"2025-04.json")["optional"], 2)

    def test_missing_field_in_grouped_projection_rejected_even_on_empty_month(self):
        self.spec["outputs"]["billed"]["value"] = "sum wrong_column"
        dump(self.file, self.spec)
        self.invoke(FLOW, "build", "--file", self.file, "--db", self.db, "--dest", self.v1,
                    "--months", "2025-01", "--confirm", reject="wrong_column")
        self.assertFalse(self.v1.exists())

    def test_handoff_detects_schema_drift_and_changed_model(self):
        self.build("--confirm")
        target = self.base / "later.json"
        args = [self.v1/"run.py", "--db", self.db, "--month", "2025-04", "--out", target]
        conn = sqlite3.connect(self.db)
        with conn:
            conn.execute("ALTER TABLE rooms ADD COLUMN block TEXT")
        conn.close()
        self.invoke(*args, reject="schema changed")
        self.assertFalse(target.exists())
        edited = load(self.v1/"model.json")
        edited["spec"]["params"]["cap"] = 22
        dump(self.v1/"model.json", edited)
        self.invoke(*args, reject="revision mismatch")
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
