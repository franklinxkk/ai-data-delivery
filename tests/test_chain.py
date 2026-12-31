import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]


class ChainTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.d = Path(temp.name)
        self.plan = {
          "id": "shipment",
          "domain": "发运",
          "scope": "本仓当前交接清单",
          "question": "各承运商有几票已交接？",
          "grain": "一行一票",
          "time": "当前快照，以交接状态为准",
          "objects": {
            "s": {
              "table": "shipment",
              "name": "运单",
              "key": [
                "id"
              ]
            },
            "c": {
              "table": "carrier",
              "name": "承运商",
              "key": [
                "id"
              ]
            }
          },
          "joins": {
            "carrier": {
              "name": "承运",
              "on": [
                "s.company=c.id"
              ],
              "cardinality": "N:1",
              "guard": "仅查本仓",
              "unmatched": "无有效承运商单列待查"
            }
          },
          "columns": {
            "waybill": "s.id",
            "carrier": "c.id",
            "state": "s.state"
          },
          "rules": {
            "handoff": {
              "when": "判定交接",
              "apply": "只计状态 2，不含已制单状态 1",
              "case": "一票已制单但未交接",
              "expect": "0 票",
              "alternative": "1 票",
              "uses": [
                "state"
              ]
            }
          },
          "metrics": {
            "count": {
              "name": "交接票数",
              "unit": "票",
              "grain": "每承运商",
              "expression": "按 {carrier} 分组，对 {state}=2 的 {waybill} 去重计数",
              "inclusions": "已交接",
              "exclusions": "未交接或承运商未匹配",
              "unknown": "缺状态单列，不能报告为 0",
              "uses": [
                "state",
                "carrier",
                "waybill"
              ]
            }
          },
          "limits": [
            "不能证明货款结清"
          ],
          "gaps": []
        }
        self.call("knowledge", "import","--file", self.file("shop.sql",
                  "CREATE TABLE shipment(id INTEGER PRIMARY KEY, company INTEGER, state INTEGER);\n"
                  "CREATE TABLE carrier(id INTEGER PRIMARY KEY);"), "--seed-draft")
        self.call("knowledge", "import", "--file", self.file("record.txt", "票 10 只有制单标记，交接登记为空。"))
        self.response = {"review":self.preview()["review"],"decisions":{"handoff":{
            "actor":"合成样例", "quote":"只看已交接的票。", "choice":"0 票"}}}

    def file(self, name, data):
        path = self.d / name
        path.write_text(data if isinstance(data,str) else json.dumps(data,ensure_ascii=False),encoding="utf-8")
        return str(path)

    def call(self, command, *args, fails=False):
        r = subprocess.run([sys.executable,"-I","-B","-X","utf8", ROOT/"scripts"/(command+".py"),
                            "--project",self.d/"project",*args],capture_output=True,encoding="utf8")
        self.assertEqual(2 if fails else 0, r.returncode, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def preview(self, fails=False):
        return self.call("chain","review","--plan",self.file("plan.json",self.plan),fails=fails)

    def save(self, mode, rev=2, fails=False):
        return self.call("chain","save","--plan",self.file("plan.json",self.plan),
                         "--answers",self.file("answers.json",self.response),mode,"--revision",str(rev),fails=fails)

    def test_review_on_change(self):
        self.save("--confirm",fails=True)
        self.response["decisions"]["handoff"]["choice"]="1 票"
        self.save("--exercise",fails=True)
        self.response["decisions"]["handoff"]["choice"]="0 票"
        self.plan["scope"]="另一个仓"
        self.save("--exercise",fails=True)
        self.response["review"]=self.preview()["review"]
        result=self.save("--exercise")
        self.assertEqual(3, result["revision"])
        self.assertIn("handoff", self.preview()["previous_choices"])
        self.save("--exercise",fails=True)
        self.call("knowledge","export","--out",self.d/"no.zip","--id",result["roots"][0],fails=True)
        self.call("knowledge","export","--out",self.d/"draft.zip","--id",result["roots"][0],"--draft")
        self.assertFalse((self.d/"no.zip").exists())
        with zipfile.ZipFile(self.d/"draft.zip") as z:
            rows=json.loads(z.read("model.json"))["assets"]
            self.assertEqual({"dataset","field","entity","term","metric","mapping","relation","rule"},
                             {r["kind"] for r in rows})
            self.assertTrue({"shipment.company","carrier.id","shipment.state"} <= {r["name"] for r in rows})
        self.call("knowledge","--revision","3","edit","--file",self.file("row.json",next(r for r in rows if r["kind"]=="metric")),
                  "--confirm",fails=True)
        self.plan["rules"]["handoff"]["apply"]="只计已完成交接且有回单的票"
        self.assertEqual(["handoff"], self.preview()["changed_cards"])
        self.save("--exercise",rev=3,fails=True)

    def test_confirmation(self):
        d=self.response["decisions"]["handoff"]
        d.update(original={"source":"shop.sql","quote":"company INTEGER"},observed="0 票")
        self.save("--confirm",fails=True)
        d.update(original={"source":"record.txt","quote":"票 10 只有制单标记，交接登记为空。"},observed="1 票")
        self.save("--confirm",fails=True)
        d["observed"]="0 票"
        self.save("--confirm")
        self.call("knowledge","export","--out",self.d/"delivery.zip","--id","shipment.metric.count")
        with zipfile.ZipFile(self.d/"delivery.zip") as z:
            self.assertTrue(json.loads(z.read("manifest.json"))["complete"])

    def test_bad_projection(self):
        self.plan["metrics"]["count"]["expression"]="乘以 {ghost}"
        self.preview(True)
        self.plan["metrics"]["count"]["expression"]="计算 {state}"
        self.plan["columns"]["carrier"]="c.missing"
        self.preview(True)
        self.plan["columns"]["carrier"]="c.id"
        self.plan["joins"]={}
        self.preview(True)
