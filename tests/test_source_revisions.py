"""FDE workflow: inspect a revision, handle exceptions and re-cite unaffected rules."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import uuid
import zipfile

from workbench.knowledge import KnowledgeService
from workbench.semantic_package import read_package
from workbench.store import Store


ROOT = Path(__file__).resolve().parents[1]
DEADLINE = "所有异常车辆均应于十个自然日内维护。"
OTHER = "正常车辆每周检查车灯。"
EXCEPTION = "异常的客运车辆改为五个自然日内维护。"


class SourceRevisionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="来源 重引 ")
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        self.service = KnowledgeService(Store(self.project))

    def call(self, method, **kwargs):
        response = getattr(self.service, method)({"revision": self.service.store.read()["revision"],
                                                  "operation_id": uuid.uuid4().hex, **kwargs})
        return response["result"]

    def start(self, text=DEADLINE + "\n\n" + OTHER, names=("deadline",), **kwargs):
        self.sid = self.call("import_material", filename="手册.md", text=text, **kwargs)["source_id"]
        source = self.service.state()["sources"][0]
        head = source["revisions"][-1]
        paragraph = next(f for f in head["parsed"]["fragments"] if f["text"] == DEADLINE)
        self.evidence = dict(source_id=self.sid, revision=head["revision"], fragment_id=paragraph["id"],
                             quote="十个自然日", extraction_id=head["current_extraction"])
        self.call("edit", confirm=True, asset=[dict(id=k, name=k, kind="rule", definition=DEADLINE,
            domain="运输", scope="本公司", properties=dict(condition="异常", requirement="十日维护"),
            evidence=[self.evidence]) for k in names])

    def revise(self, text, **kwargs):
        return self.call("import_material", filename="手册.md", source_id=self.sid, text=text, **kwargs)

    def cli(self, *args, code=0):
        p = subprocess.run([sys.executable, "-B", "-X", "utf8", ROOT/"scripts"/"knowledge.py",
                            "--project", self.project, *args], encoding="utf8", capture_output=True, cwd=self.project)
        self.assertEqual(code, p.returncode, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def test_mixed_revision_retains_citation_but_blocks_publication_until_review(self):
        self.start()
        old = self.call("publish", asset_ids=["deadline"])["snapshot_id"]
        snapshot = self.service.download(old)
        result = self.revise(DEADLINE + "\n\n正常车辆每月检查车灯。\n\n" + EXCEPTION)
        self.assertEqual(result["affected"], ["deadline"])
        detail = result["source_diff"]
        self.assertEqual(detail["business_impact"], "not_verified")
        self.assertTrue(detail["additional_context"])
        self.assertEqual(detail["removed"]["count"], 1)
        self.assertEqual(detail["added"]["count"], 2)
        exception = detail["added"]["fragments"][-1]
        self.assertEqual(exception["line_start"], 5)
        self.assertEqual(exception["fragment_id"], result["parsed"]["fragments"][-1]["id"])
        self.assertNotIn(EXCEPTION, json.dumps(detail, ensure_ascii=False))
        with self.assertRaises(ValueError):
            self.call("publish", asset_ids=["deadline"])
        self.assertEqual(self.service.download(old), snapshot)
        self.assertEqual(self.service.state()["assets"][0]["evidence"], [self.evidence])

    def test_removed_section_does_not_hide_new_paragraph_after_retained_one(self):
        self.start(OTHER + "\n\n" + DEADLINE)
        update = self.revise(DEADLINE + "\n\n" + EXCEPTION)
        self.assertTrue(update["source_diff"]["additional_context"])
        self.assertEqual(update["affected"], ["deadline"])

    def test_unrelated_rewording_exposes_both_locations_without_blocking_independent_rule(self):
        self.start()
        update = self.revise(DEADLINE + "\n\n正常车辆每月检查车灯。")
        self.assertEqual(update["affected"], [])
        self.assertEqual(self.service.state()["assets"][0]["status"], "confirmed")
        self.assertFalse(update["source_diff"]["additional_context"])
        for key in ("removed", "added"):
            self.assertEqual(update["source_diff"][key]["fragments"][0]["line_start"], 3)
        self.assertEqual(self.call("reaffirm_source", source_id=self.sid, asset_ids=["deadline"],
                                   reason="查灯频率不影响维护期限")["to_revision"], 2)

    def test_cli_group_review_requires_revision_and_reason_preserves_old_delivery_and_confidentiality(self):
        self.start(names=("deadline", "copy"))
        self.cli("export", "--id", "deadline", "--out", "old.zip")
        initial = (self.project/"old.zip").read_bytes()
        update = self.revise("办公楼粉刷每年一次。\n\n" + DEADLINE + "\n\n" + OTHER)
        self.assertEqual(set(update["affected"]), {"deadline", "copy"})
        revision = self.service.state()["revision"]
        args = ["review-source", "--source-id", self.sid, "--id", "deadline", "--id", "copy", "--reason"]
        reason = "办公楼粉刷与车辆维护期限无关。"
        for options in ([], ["--revision", str(revision - 1)]):
            self.assertEqual(self.cli(*options, *args, reason, code=2)["status"], "conflict")
        self.cli("--revision", str(revision), *args, "  ", code=2)
        self.assertEqual(self.service.state()["revision"], revision)
        op = ["--operation-id", uuid.uuid4().hex, "--revision", str(revision)]
        receipt = self.cli(*op, *args, reason)["result"]
        self.assertFalse(receipt["result"]["answer_verified"])
        self.assertEqual(self.cli(*op, *args, reason)["result"], receipt)
        state = KnowledgeService(Store(self.project)).state()
        self.assertEqual(state["revision"], revision + 1)
        self.assertEqual([r["reason"] for r in state["source_reviews"]], [reason])
        for asset in state["assets"]:
            self.assertEqual(asset["status"], "confirmed")
            self.assertEqual(asset["definition"], DEADLINE)
            ev, = asset["evidence"]
            self.assertEqual(ev["quote"], "十个自然日")
            self.assertEqual(ev["revision"], 2)
            self.assertNotEqual(ev["fragment_id"], self.evidence["fragment_id"])
        self.cli("export", "--id", "deadline", "--out", "new.zip")
        self.assertEqual((self.project/"old.zip").read_bytes(), initial)
        current = self.project/"new.zip"
        self.assertEqual(read_package(current).context(["deadline"])["decision"], "context_available")
        with zipfile.ZipFile(current) as z:
            for name in z.namelist():
                self.assertNotIn("办公楼粉刷".encode(), z.read(name))

    def test_moving_paragraph_to_new_heading_is_not_an_unchanged_citation(self):
        self.start("# 范围甲\n\n" + DEADLINE)
        self.revise("# 范围乙\n\n" + DEADLINE)
        self.assertEqual(self.service.state()["assets"][0]["status"], "needs_review")
        self.assert_refused("标题范围")

    def assert_refused(self, message, ids=("deadline",)):
        previous = self.service.store.read()
        with self.assertRaisesRegex(ValueError, message):
            self.call("reaffirm_source", source_id=self.sid, asset_ids=list(ids), reason="仅为反例")
        self.assertEqual(self.service.store.read(), previous)

    def test_duplicate_paragraph_refused_even_if_original_location_survives(self):
        self.start()
        self.revise(DEADLINE + "\n\n" + OTHER + "\n\n" + DEADLINE)
        self.assert_refused("重复")

    def test_short_quote_stays_but_its_paragraph_now_has_an_exception(self):
        self.start()
        self.revise(DEADLINE + EXCEPTION + "\n\n" + OTHER)
        self.assert_refused("段落")

    def test_an_unconfirmed_draft_cannot_be_promoted_during_recitation(self):
        self.start()
        asset = self.service.state()["assets"][0]
        self.call("edit", asset=asset, confirm=False)
        self.revise(DEADLINE + "\n\n" + OTHER + "\n\n独立附款")
        self.assert_refused("并非已确认")

    def test_validity_change_refused_even_with_same_bytes(self):
        self.start()
        self.revise(DEADLINE + "\n\n" + OTHER, effective_from="2026-01-01")
        self.assert_refused("有效期")

    def test_cannot_clear_second_source_review_via_the_first_or_partially_write_batch(self):
        self.start(names=("first", "deadline"))
        second = self.call("import_material", filename="附件.txt", text="附加条款")
        asset = self.service.state()["assets"][1]
        asset["evidence"].append(dict(source_id=second["source_id"], revision=1,
            fragment_id=second["parsed"]["fragments"][0]["id"], quote="附加条款"))
        self.call("edit", asset=asset, confirm=True)
        self.revise(DEADLINE + "\n\n" + OTHER + "\n\n独立附款")
        self.call("import_material", filename="附件.txt", source_id=second["source_id"], text="附加条款调整")
        self.assert_refused("其他来源", ("first", "deadline"))

    def test_long_pointer_lists_have_exact_counts_and_explicit_truncation(self):
        self.start()
        text = DEADLINE + "\n\n" + "\n\n".join(str(i) for i in range(30))
        added = self.revise(text)["source_diff"]["added"]
        self.assertEqual(added["count"], 30)
        self.assertEqual(len(added["fragments"]), 12)
        self.assertTrue(added["truncated"])
