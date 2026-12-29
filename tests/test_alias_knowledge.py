"""Confirmed aliases remain scoped to their identity across knowledge transactions."""
import tempfile
import unittest
import uuid
from pathlib import Path

from workbench.knowledge import KnowledgeService
from workbench.semantic_package import read_package
from workbench.store import Conflict, Store


class KnowledgeAliases(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="知识 别名 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.reopen()
        self.company = self.entity("corp", "运输企业", [" ＦＤＥ  责任主体 "])
        self.driver = self.entity("driver", "驾驶员", [])
        self.call("edit", asset=[self.company, self.driver], confirm=True)

    def reopen(self):
        self.store = Store(self.root)
        self.service = KnowledgeService(self.store)

    def entity(self, key, name, aliases):
        return {"kind":"entity","id":key,"name":name,"domain":"交通","scope":"东区",
                "aliases":aliases,"definition":"按登记表核对。","properties":{},
                "evidence":[{"type":"manual","actor":"业务人员","quote":"按登记表核对。"}]}

    def call(self, method, **kwargs):
        req = dict(kwargs, revision=self.store.read()["revision"], operation_id=uuid.uuid4().hex)
        return getattr(self.service, method)(req)

    def test_grouped_and_later_moves_fail_atomically_but_restore_and_merge_work(self):
        renamed = dict(self.company, aliases=[])
        moved = dict(self.driver, aliases=["fde 责任主体"])
        old = self.store.read()
        with self.assertRaisesRegex(Conflict, "corp.*driver"):
            self.call("edit", asset=[renamed, moved], confirm=True)
        self.assertEqual(self.store.read(), old)
        self.call("edit", asset=renamed, confirm=True)
        self.call("edit", asset=moved, confirm=False)
        self.reopen()
        with self.assertRaisesRegex(Conflict, "corp.*driver"):
            self.call("edit", asset=moved, confirm=True)
        self.call("edit", asset=[self.company, self.driver], confirm=True)
        self.call("merge", survivor_id="driver", merged_id="corp", reason="同一登记主体")
        snap = self.call("publish")["result"]
        path = self.root / "published.zip"
        path.write_bytes(self.service.download(snap["snapshot_id"]))
        package = read_package(path)
        self.assertEqual(package.search("fde 责任主体")["matches"][0]["asset"]["id"], "driver")
        self.assertEqual(package.get("corp")["redirected_from"], "corp")

    def test_scopes_overlap_and_different_names_do_not_mask_a_transfer(self):
        shared = dict(self.driver, aliases=["fde 责任主体"])
        self.call("edit", asset=shared, confirm=True)
        with self.assertRaisesRegex(Conflict, "corp.*driver"):
            self.call("edit", asset=dict(self.company, aliases=[]), confirm=True)
        self.call("edit", asset=dict(shared, scope="西区"), confirm=True)
        self.call("edit", asset=dict(self.company, aliases=[]), confirm=True)
        self.call("edit", asset=dict(shared, domain="制造"), confirm=True)
        with self.assertRaisesRegex(Conflict, "corp.*driver"):
            self.call("edit", asset=dict(self.driver, name="fde 责任主体"), confirm=True)

    def test_legacy_revisions_and_accepted_group_use_the_same_reservation(self):
        self.call("edit", asset=dict(self.company, aliases=[]), confirm=True)
        # Simulate a pre-upgrade workspace containing revisions but no ownership index.
        with self.store.connect() as db:
            db.execute("DELETE FROM project_meta WHERE key='alias_owners_v1'")
        self.reopen()
        source = self.call("import_material", filename="记录.txt", text="按登记表核对。")["result"]
        revision = self.service.state()["sources"][0]["revisions"][-1]
        citation = dict(source_id=source["source_id"], revision=revision["revision"],
                        fragment_id=revision["parsed"]["fragments"][0]["id"], quote="按登记表核对。")
        group = self.call("propose", batch_id=source["batch_id"], complete=True, groups=[{
            "summary":"核对责任主体", "candidates":[{"op":"upsert",
            "asset":dict(self.driver, aliases=["fde 责任主体"], evidence=[citation])}]}])["result"]["group_ids"][0]
        with self.assertRaisesRegex(Conflict, "corp.*driver"):
            self.call("review", group_id=group, action="accept")
