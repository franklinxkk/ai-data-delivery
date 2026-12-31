"""Data platform 07 review exports must remain isolated drafts."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
import uuid

from workbench.knowledge import KnowledgeService
from workbench.semantic_package import read_package
from workbench.store import Store


def definition():
    return dict(format="semantic-definition-review", schemaVersion="1.0",
                exportedBy=dict(tenantId="factory", name="private-actor"),
                objects=[dict(id="pump", n="水泵", key="id", tbl="machines", note="按在用设备统计",
                              props=[dict(p="id", cn="泵号", idf=True)]),
                         dict(id="line", n="产线", props=[dict(p="pump_id", cn="供水泵号")])],
                relations=[dict(id="supply", a="pump", b="line", v="供水", leftKey="id",
                                rightKey="pump_id", confirmed=True, verified=True)],
                terms=[dict(id="alias%20ID", std="供水", syn=["补水"], alias=["feed"])],
                gaps=[dict(targetRef=dict(kind="object", id="pump"), t="依据不足", d="需核对工单")],
                metricRefs=[dict(id="total", name="在用水泵数量", sql="DROP TABLE attachments")],
                permissions={"all": True}, assets=[{"id": "injected", "kind": "rule"}])


class DefinitionReviewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="07 测试 ")
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.service = KnowledgeService(Store(folder.name))

    def call(self, method, **values):
        return getattr(self.service, method)(dict(operation_id=uuid.uuid4().hex, language="zh",
                                                  revision=self.service.state()["revision"], **values))["result"]

    def load(self, data, **values):
        return self.call("import_material", filename="07.json", text=json.dumps(data, ensure_ascii=False),
                         definition_draft=True, **values)

    def assets(self):
        return {a["id"]: a for a in self.service.state()["assets"]}

    def test_isolated_projections_and_offline_package(self):
        result = self.load(definition())
        self.assertEqual(result["definition_review"]["new"], 9)
        self.assertEqual(result["definition_review"]["source_gaps"], 1)
        self.assertEqual(self.service.state()["groups"], [])
        assets = self.assets()
        self.assertTrue(all(a["status"] == "draft" and not a["aliases"] for a in assets.values()))
        self.assertEqual(assets["supply"]["refs"], ["attr.pump.id", "attr.line.pump_id"])
        self.assertIn("依据不足 · 需核对工单", assets["pump"]["properties"]["knowledge_gaps"])
        term = next(a for a in assets.values() if a["kind"] == "term")
        self.assertEqual(term["properties"]["candidate_aliases"], ["feed"])
        self.assertNotIn("injected", assets)
        self.assertNotIn("DROP TABLE", json.dumps(assets))
        self.assertNotIn("private-actor", json.dumps(self.service.state()["sources"]))
        self.assertTrue(all(a["evidence"][0]["source_id"] == result["source_id"] for a in assets.values()))
        self.assertNotIn("供水泵号", assets["pump"]["evidence"][0]["quote"])
        snapshot = self.call("publish", draft=True)
        target = self.path / "model.zip"
        target.write_bytes(self.service.download(snapshot["snapshot_id"]))
        self.assertEqual(set(read_package(target).index), set(assets))

    def test_unseeded_duplicate_then_edit_and_delta(self):
        doc = definition()
        source = self.call("import_material", filename="07.json", text=json.dumps(doc, ensure_ascii=False))
        self.assertFalse(self.assets())
        self.assertEqual(self.load(doc)["definition_review"]["new"], 9)
        pump = self.assets()["pump"]
        pump["definition"] = "人工修订，不含水箱泵"
        self.call("edit", asset=pump, confirm=True)
        self.assertEqual(self.load(doc)["definition_review"]["new"], 0)
        self.assertEqual(self.assets()["pump"]["status"], "confirmed")
        doc["objects"][0]["note"] = "改为包含备用水泵"
        doc["terms"] = []
        doc["metricRefs"].append(dict(id="ratio", name="使用率"))
        report = self.load(doc, source_id=source["source_id"])["definition_review"]
        self.assertEqual(report["changed"], ["pump"])
        self.assertEqual(len(report["missing"]), 1)
        self.assertEqual(report["new"], 1)
        self.service = KnowledgeService(Store(self.path))
        assets = self.assets()
        self.assertEqual(len(assets), 10)
        self.assertEqual(assets["pump"]["definition"], pump["definition"])
        self.assertEqual(assets["pump"]["status"], "needs_review")
        self.assertEqual(assets["pump"]["evidence"][0]["revision"], 1)
        self.assertEqual(assets["ratio"]["evidence"][0]["revision"], 2)
        self.assertEqual(self.load(doc, source_id=source["source_id"])["definition_review"]["new"], 0)
        with self.assertRaisesRegex(ValueError, "旧修订"):
            self.load(definition())

    def test_no_write_for_collisions_invalid_source_or_dangling_endpoint(self):
        original = definition()
        source = self.load(original)["source_id"]
        before = self.service.state()
        for change in (lambda d: d["objects"].append(d["objects"][0]),
                       lambda d: d["relations"][0].update(a="unknown"),
                       lambda d: d["metricRefs"][0].update(id="pump"),
                       lambda d: d["objects"][0]["props"].append({"p": "id"}),
                       lambda d: d["exportedBy"].update(tenantId="another"),
                       lambda d: d.update(schemaVersion="2.0"),
                       lambda d: d.update(format="other")):
            doc = copy.deepcopy(original)
            change(doc)
            with self.assertRaises(ValueError):
                self.load(doc, source_id=source)
        with self.assertRaisesRegex(ValueError, "重复字段"):
            self.call("import_material", filename="07.json", source_id=source,
                      text='{"objects":[],' + json.dumps(original)[1:], seed_draft=True)
        with self.assertRaisesRegex(ValueError, "占用"):
            self.load(original, distinct_source=True)
        after = self.service.state()
        for k in ("revision", "sources", "assets"):
            self.assertEqual(after[k], before[k])
        with self.service.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM attachments").fetchone()[0], 1)

    def test_missing_join_key_is_a_gap_not_a_binding(self):
        data = definition()
        data["relations"][0]["leftKey"] = "not_here"
        result = self.call("import_material", filename="07.json", text=json.dumps(data), seed_draft=True)
        self.assertIn("seeded", result)
        edge = self.assets()["supply"]
        self.assertEqual(edge["refs"], ["attr.line.pump_id"])
        self.assertIn("水泵的关联键待核对", edge["properties"]["knowledge_gaps"])
        self.assertNotIn("execution", edge)
