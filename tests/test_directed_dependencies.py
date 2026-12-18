"""One declared business dependency from authoring through a cold handoff."""
import io
import tempfile
import unittest
import uuid
import zipfile

from tests.test_semantic_package import asset
from workbench.authoring_inspect import inspect_model
from workbench.knowledge import KnowledgeService
from workbench.semantic_package import PackageError, SemanticPackage, build_package
from workbench.store import Store


def link(aid="uses", left="metric", right="deadline", **options):
    return asset(aid, "relation", **{"from": left, "to": right, "predicate": "requires",
                                    "relation_type": "depends_on", **options})


def unpack(content):
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        return SemanticPackage({name: z.read(name) for name in z.namelist()})


def deliver(rows, roots=("metric",), **options):
    raw, _ = build_package(rows, [], project_id="p", revision=1, asset_ids=list(roots), **options)
    return unpack(raw)


class DirectedDependencyTests(unittest.TestCase):
    def setUp(self):
        self.metric = asset("metric", "metric", name="逾期车辆数")
        self.rule = asset("deadline", "rule", name="维护时限", definition="异常超过十天未维护才计入")
        self.edge = link()
        self.rows = [self.metric, self.rule, self.edge]

    def test_change_reaches_previously_assessed_question_and_independent_reader(self):
        temp = tempfile.TemporaryDirectory(prefix="规则 修订 ")
        self.addCleanup(temp.cleanup)

        def call(action, **options):
            service = KnowledgeService(Store(temp.name))
            return getattr(service, action)({"revision": service.store.read()["revision"],
                                             "operation_id": uuid.uuid4().hex, **options})["result"]

        def check():
            return KnowledgeService(Store(temp.name)).scenario_check({"scenario_id": "q"})

        def handoff():
            sid = call("publish", scenario_id="q")["snapshot_id"]
            return unpack(KnowledgeService(Store(temp.name)).download(sid))

        call("edit", asset=self.rows, confirm=True)
        call("scenario", scenario={"id": "q", "question": "异常第七天未维护的车辆是否逾期？",
            "asset_ids": ["metric"], "acceptance": {"required_asset_ids": ["deadline"],
            "cases": [{"id": "day7", "expectation": "未逾期"}]}})
        before = check()["acceptance"]
        self.assertEqual(before["context_contract"]["status"], "passed")
        call("scenario_assess", scenario_id="q", case_id="day7", outcome="passed", actor="tester",
             basis_fingerprint=before["basis_fingerprint"], observed="未逾期", evidence="7 < 10")
        self.assertEqual(check()["acceptance"]["status"], "recorded_pass")
        original = handoff()
        self.assertEqual(original.index["metric"]["refs"], ["uses"])
        self.assertEqual(original.context(["metric"])["required_asset_ids"], ["metric", "deadline", "uses"])
        self.assertEqual(original.path("metric", "deadline")["status"], "path_found")
        self.assertEqual(original.control()["rules"][0]["asset_id"], "deadline")
        self.rule["definition"] = "异常超过五天未维护才计入"
        impact = call("edit", asset=self.rule, confirm=True)["change_impact"]
        self.assertEqual(impact["impacted_questions"][0]["paths"], [["metric", "uses", "deadline"]])
        self.assertEqual(impact["dependent_via"], {"uses": "deadline", "metric": "uses"})
        self.assertEqual(check()["acceptance"]["status"], "stale")
        updated = handoff()
        changes = updated.compare(original, asset_ids=["metric"])
        self.assertEqual(changes["decision"], "needs_review")
        by_id = {row["asset_id"]: row for row in changes["changes"]}
        self.assertEqual(by_id["metric"]["target_via"], "uses")
        self.assertEqual(by_id["uses"]["baseline_via"], "deadline")
        self.assertIn("十天", original.index["deadline"]["definition"])
        self.assertIn("五天", updated.index["deadline"]["definition"])
        # Project refs are never duplicated, and deleting the dependency does
        # not leave a stale generated ref behind.
        project = KnowledgeService(Store(temp.name)).state()["assets"]
        self.assertEqual(next(a for a in project if a["id"] == "metric")["refs"], [])
        self.edge["relation_type"] = "business"
        removed = call("edit", asset=self.edge, confirm=True)["change_impact"]
        self.assertEqual(removed["previous_dependent_via"]["metric"], "uses")
        self.assertNotIn("metric", removed["dependent_via"])
        self.assertEqual(set(handoff().index), {"metric"})
        self.assertEqual(check()["acceptance"]["context_contract"]["status"], "failed")

    def test_explanation_reverse_draft_retired_and_unrelated_do_not_expand_scope(self):
        rows = self.rows + [asset("other"), link("note", right="other", relation_type="business"),
                           link("incoming", left="other", right="metric"),
                           link("proposal", right="other", status="draft"),
                           link("old", right="other", status="retired")]
        info = inspect_model(rows, [], asset_ids=["metric"])
        self.assertEqual(info["required_asset_ids"], ["deadline", "metric", "uses"])
        self.assertEqual([issue["code"] for issue in info["issues"]], ["DRAFT_DEPENDENCY"])
        self.assertEqual(set(deliver(rows).index), {"metric", "deadline", "uses"})
        self.assertEqual(set(deliver(rows, ["deadline"]).index), {"deadline"})
        self.edge["status"] = "needs_review"
        self.assertEqual(inspect_model(rows, [], asset_ids=["metric"])["blockers"], 1)
        with self.assertRaises(PackageError):
            deliver(rows)
        self.assertFalse(deliver(rows, draft=True).verify()["complete"])

    def test_cross_scope_and_unconfirmed_target_do_not_leak_into_delivery(self):
        for a in self.rows:
            a["scope"] = {"district": "east", "active": False}
        self.rule["scope"] = {"district": "east", "active": 0}
        self.rule["definition"] = "RESTRICTED_OUTSIDE_SCOPE"
        issue = inspect_model(self.rows, [], asset_ids=["metric"])["issues"][0]
        self.assertEqual(issue["code"], "DEPENDENCY_SCOPE_REVIEW")
        self.assertEqual(issue["relation_ids"], ["uses"])
        with self.assertRaises(PackageError):
            deliver(self.rows)
        draft = deliver(self.rows, draft=True)
        self.assertEqual(set(draft.index), {"metric"})
        self.assertFalse(draft.verify()["complete"])
        self.assertNotIn(b"RESTRICTED_OUTSIDE_SCOPE", b"".join(draft._entries.values()))
        self.assertEqual(draft.context(["metric"])["decision"], "needs_review")
        self.assertNotIn("unresolved_conflicts", self.metric["properties"])
        self.metric["refs"] = ["uses"]
        self.assertEqual(deliver(self.rows).index["metric"]["refs"], ["uses"])
        self.rule["status"] = "draft"
        with self.assertRaises(PackageError):
            deliver(self.rows)

    def test_transitive_cycle_deduplication_and_redirects(self):
        rows = self.rows + [asset("base"), link("via", "deadline", "base"), link("back", "base", "metric")]
        self.metric["refs"] = ["uses"]
        self.edge["from"] = "renamed"
        package = deliver(rows, redirects={"renamed": "metric"})
        self.assertEqual(package.index["metric"]["refs"], ["uses"])
        self.assertEqual(set(package.index), {"metric", "uses", "deadline", "via", "base", "back"})
        self.metric["refs"] = []
        self.assertEqual(package.index, deliver(rows, redirects={"renamed": "metric"}).index)

    def test_existing_snapshot_keeps_its_original_closure_on_read_and_reslice(self):
        # A legacy file contains this business edge in the full graph only.
        legacy = deliver(self.rows, ["metric", "deadline", "uses"], _from_snapshot=True)
        self.assertEqual(legacy.context(["metric"])["required_asset_ids"], ["metric"])
        self.assertEqual(set(unpack(legacy.export(["metric"])[0]).index), {"metric"})
        current = deliver(self.rows, ["metric", "deadline", "uses"])
        self.assertEqual(set(unpack(current.export(["metric"])[0]).index), {"metric", "uses", "deadline"})
        self.assertEqual(current.compare(legacy, asset_ids=["metric"])["decision"], "needs_review")
