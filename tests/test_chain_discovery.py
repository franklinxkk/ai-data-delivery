import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from workbench.chain_discovery import discover
from workbench.store import Store


class Discovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sql = """
          CREATE TABLE crm_cases (id INT PRIMARY KEY) COMMENT='售后服务';
          CREATE TABLE sales_cases (id INT PRIMARY KEY);
          CREATE TABLE old_cases (id TEXT PRIMARY KEY);
          CREATE TABLE other_cases (org_id INT, id INT, PRIMARY KEY(org_id,id));
          CREATE TABLE crm_users (id INT PRIMARY KEY);
          CREATE TABLE crm_case_members (
            id INT PRIMARY KEY, case_id INT, user_id INT,
            owner_type INT COMMENT '来源类型决定关联对象', status INT COMMENT '在办或已取消',
            effective_date DATE, data TEXT, note TEXT
          ) COMMENT='服务人员';
        """
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "entities.sql"
            path.write_text(sql, encoding="utf-8")
            cli = Path(__file__).resolve().parents[1] / "scripts/knowledge.py"
            subprocess.run([sys.executable, str(cli), "--project", tmp, "import", "--file",
                            str(path), "--seed-draft"], capture_output=True, check=True)
            cls.assets = Store(tmp).read()["document"]["model"]["semantic"]["assets"]

    def test_question_bridge_and_ambiguous_short_keys_are_only_leads(self):
        before = copy.deepcopy(self.assets)
        result = discover(self.assets, "哪些服务在办？", ["在办", "费率"], ["crm_users", "crm_cases", "missing"])
        self.assertEqual(self.assets, before)
        self.assertEqual(result["status"], "review_only")
        self.assertEqual(result["missing_tables"], ["missing"])
        self.assertEqual(result["missing_terms"], ["费率"])
        card = result["tables"][2]
        self.assertEqual(card["table"], "crm_case_members")
        fields = {v["column"]: v for v in card["fields"]}
        self.assertEqual(fields["case_id"]["possible_keys"], ["crm_cases.id", "sales_cases.id"])
        self.assertEqual(fields["user_id"]["possible_keys"], ["crm_users.id"])
        self.assertEqual(fields["owner_type"]["role"], "role")
        self.assertEqual(fields["effective_date"]["role"], "time")
        self.assertEqual(fields["status"]["meaning"], "在办或已取消")
        for column, meta in fields.items():
            asset = next(a for a in self.assets if a["name"] == card["table"] + "." + column)
            self.assertEqual(meta["fragment_id"], asset["evidence"][0]["fragment_id"])
            self.assertEqual(card["evidence"]["source_id"], asset["evidence"][0]["source_id"])
        json.dumps(result)

    def test_question_alone_and_bounds(self):
        result = discover(self.assets, "售后服务？", [], [], 1)
        self.assertEqual(result["tables"][0]["table"], "crm_cases")
        self.assertGreater(result["tables_omitted"], 0)
        self.assertEqual(discover(self.assets, "库存？", [], [])["tables"], [])
        for count in (0, True, -1, 41):
            with self.assertRaises(ValueError):
                discover(self.assets, "库存？", [], [], count)
        with self.assertRaises(ValueError):
            discover(self.assets, " ", [], [])
        with self.assertRaises(ValueError):
            discover(self.assets, "库存？", "库存", [])

    def test_no_cross_source_stale_or_retired_match(self):
        for mode in ("other", "stale", "retired", "manual"):
            data = copy.deepcopy(self.assets)
            for a in data:
                if a["name"] == "crm_cases":
                    if mode == "retired":
                        a["status"] = "retired"
                    elif mode == "stale":
                        a["evidence"][0]["revision"] += 1
                    elif mode == "manual":
                        a["evidence"][0]["type"] = "manual"
                    else:
                        a["evidence"][0]["source_id"] = "other"
            card = discover(data, "服务", ["在办"], ["crm_case_members"], 1)["tables"][0]
            field = next(f for f in card["fields"] if f["column"] == "case_id")
            self.assertEqual(field["possible_keys"], ["sales_cases.id"])
