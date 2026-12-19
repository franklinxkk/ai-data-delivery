"""Close a ledger, hand it over twice, and test the same public portable entry point."""
import sqlite3
import unittest
import test_flow as tf


class CycleTests(unittest.TestCase):
    setUp = tf.FlowTests.setUp
    invoke = tf.FlowTests.invoke
    patch = tf.FlowTests.patch
    build = tf.FlowTests.build

    def initial(self):
        self.spec["reconcile"] = {"closed": ["one", "raw"]}
        tf.dump(self.file, self.spec)
        control = tf.dump(self.base/"m3.json", {"month": "2025-03", "closed": 4})
        return self.invoke(tf.FLOW, "build", "--file", self.file, "--db", self.db, "--dest", self.v1,
                           "--months", "2025-03", "--control", control, "--confirm")

    def test_repeated_handoff_and_control(self):
        self.initial()
        self.assertIn("cycle", (self.v1/"接手.md").read_text("utf8"))
        self.assertNotIn("arrivals", self.invoke(self.v1/"run.py", "brief", "credited")["rules"])
        args = ["cycle", "--month", "2025-04", "--db", self.db, "--dest", self.v2]
        self.invoke(self.v1/"run.py", *args, "--confirm", reject="missing external")
        for control, msg in [({"month":"2025-03","closed":7}, "expected a new"),
                             ({"month":"2025-04","closed":0}, "control mismatch"),
                             ({"month":"2025-04","closed":7.0}, "control mismatch"),
                             ({"month":"2025-04","other":7}, "controls must match")]:
            self.invoke(self.v1/"run.py", *args, "--confirm", "--control",
                        tf.dump(self.base/"test.json", control), reject=msg)
            self.assertFalse(self.v2.exists())
        args += ["--control", tf.dump(self.base/"m4.json", {"month":"2025-04","closed":7})]
        self.assertFalse(self.invoke(self.v1/"run.py", *args)["published"])
        self.assertFalse(self.v2.exists())
        review = self.invoke(self.v1/"run.py", *args, "--confirm")
        self.assertEqual(review["history_matched"], ["2025-03"])
        self.assertEqual(tf.load(self.v2/"2025-04.json")["billed"], {"East":3,"West":2})
        self.invoke(self.v2/"run.py", "verify", "--db", self.db)
        out = self.base/"下一轮"
        patch = {"base": review["revision"], "evidence": {"s": [self.amendment.name,tf.V2]},
                 "nodes":{"credited":{"definition":tf.V2, "cite":["desk","s"],
                    "sql":"SELECT stay_id,building,min(nights,CASE WHEN arrival>='2025-04-01' THEN 3 ELSE :cap END) units FROM arrivals"}},
                 "tests":{"2025-04":{"allow":["billed"],"expect":[[["billed","East"],4],[["raw"],7]]}}}
        command = ["cycle","--db",self.db,"--month","2025-05","--dest",out,"--file",tf.dump(self.base/"p.json",patch),
                   "--control",tf.dump(self.base/"m5.json",{"month":"2025-05","closed":0}),"--confirm"]
        result = self.invoke(self.v2/"run.py", *command)
        self.assertEqual(result["changes"], {"2025-03":0,"2025-04":1,"2025-05":0})
        self.assertEqual(tf.load(self.v2/"2025-04.json")["billed"]["East"],3)
        self.assertEqual(tf.load(out/"2025-04.json")["billed"]["East"],4)
        self.invoke(out/"run.py","verify","--db",self.db)
        self.invoke(out/"run.py","cycle","--db",self.db,"--month","2025-06","--dest",self.base/"六月",
                    "--control",tf.dump(self.base/"m6.json",{"month":"2025-06","closed":0}),"--confirm")

    def test_previous_receipt_and_frozen_history(self):
        self.build("--confirm")
        entry = self.v1/"run.py"
        args = ["cycle","--db",self.db,"--dest",self.v2,"--confirm","--month"]
        self.invoke(entry,*args,"2025-06",reject="next expected")
        report = self.v1/"2025-03.json"
        original = report.read_bytes()
        report.write_text("{}", "utf8")
        self.invoke(entry,*args,"2025-05",reject="previous result mismatch")
        report.write_bytes(original)
        c = sqlite3.connect(self.db)
        with c:
            c.execute("UPDATE stays SET nights=nights+1 WHERE stay_id='A'")
        c.close()
        self.invoke(entry,*args,"2025-05",reject="history drift")
        self.assertFalse(self.v2.exists())
        receipt = self.v1/"verification.json"
        tf.dump(receipt, dict(tf.load(receipt),months=[]))
        self.invoke(entry,"verify","--db",self.db,reject="mismatch")
        self.invoke(entry,*args,"2025-05",reject="mismatch")

    def test_nested_checks_and_null(self):
        self.spec["reconcile"] = {"billed": ["sum","billed","*"], "rooms":["count","billed","*"],
                                  "levels":["distinct","billed","*"]}
        control = {"month":"2025-04","billed":5,"rooms":2,"levels":2}
        cmd = ["build","--file",tf.dump(self.file,self.spec),"--months","2025-04","--db",self.db,
               "--dest",self.v1,"--control",tf.dump(self.base/"m4.json",control)]
        self.invoke(tf.FLOW,*cmd)
        self.spec["reconcile"]["billed"] = ["sum","billed","bad"]
        tf.dump(self.file,self.spec)
        self.invoke(tf.FLOW,*cmd,reject="missing reconciliation")
        self.spec["reconcile"]["billed"] = ["sum","billed","*"]
        self.spec["nodes"]["tower"]["sql"] = "SELECT building,NULL nights FROM credited GROUP BY building"
        tf.dump(self.file,self.spec)
        self.invoke(tf.FLOW,*cmd,reject="sum requires integers")
