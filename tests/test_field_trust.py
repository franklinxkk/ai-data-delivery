"""Scope, source identities and independent observations of upstream edges."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import field_trust
import flow


def node(alias, name, origin, channel, parents=()):
    return dict(id=alias, name=name, origin=origin, parents=list(parents),
                channel=channel, ref=f"{channel}/events/{alias}")


def audit(alias, name, origin, parents=(), method="audit"):
    return dict(id=alias, name=name, origin=origin, parents=list(parents),
                channel="independent", ref="case-71/" + alias, verified=True, method=method)


class FieldTrust(unittest.TestCase):
    def setUp(self):
        self.proof = dict(source="收银签单", expected={"value": 17}, lines={"orders": [[1, 17]]})
        self.scope = dict(project="shop", batch="B33", month="2026-01", capability="sales",
                          binding="d" * 64, snapshot="a" * 64, proof_hash=flow.ledger_hash(self.proof))
        # Audit records are separate observations. Their row order and upstream
        # order can differ. Within the ledger both paths legitimately reach pos.
        self.record = dict(**self.scope, ledger="db", proof="slip", nodes=[
            node("db", "离线明细", "store-db", "loader", ["raw", "view"]),
            node("raw", "分区", "etl-245", "ingestor", ["pos"]),
            node("pos", "原始单", "sales-pos", "cashier"),
            node("view", "二次汇整", "adjustments", "reporting", ["pos", "tax"]),
            node("tax", "税额表", "tax-table", "invoices"),
            node("slip", "收银签单", "archive-88", "books", ["paper"]),
            node("paper", "原始单", "cash-notes", "counter"),
        ], checks=[
            audit("slip", "收银签单", "archive-88", ["paper"]),
            audit("paper", "原始单", "cash-notes", method="archive"),
            audit("db", "离线明细", "store-db", ["view", "raw"]),
            audit("pos", "原始单", "sales-pos", method="registry"),
            audit("view", "二次汇整", "adjustments", ["pos", "tax"]),
            audit("tax", "税额表", "tax-table"),
            audit("raw", "分区", "etl-245", ["pos"]),
        ])

    def reject(self, record, code=None, **changes):
        issue, = field_trust.verify(record, **{**self.scope, **changes})
        self.assertEqual(issue.keys(), {"code", "reason", "next"})
        self.assertTrue(all(issue.values()))
        if code:
            self.assertEqual(issue["code"], "origin_" + code)
        self.assertNotIn("case-71", str(issue))
        self.assertNotIn("cash-notes", str(issue))
        return issue["reason"]

    def test_diamond_with_homonymous_sources_ignores_detached_invalid_records(self):
        self.assertEqual(field_trust.verify(self.record, **self.scope), [])
        rogue = node("rogue", "缺口", "unrelated", "independent", ["rogue"])
        self.record["nodes"].extend([rogue, rogue, 4, {"id": []}])
        self.record["checks"].extend([None, {"id": "rogue", "verified": False}])
        self.assertEqual(field_trust.verify(self.record, **self.scope), [])

    def test_scope_uses_only_the_exact_item_and_canonical_digest(self):
        reordered = dict(reversed(self.proof.items()))
        self.assertEqual(field_trust.verify(self.record, **dict(self.scope, proof_hash=flow.ledger_hash(reordered))), [])
        self.proof["lines"]["orders"][0][1] = 17.0
        self.reject(self.record, "scope", proof_hash=flow.ledger_hash(self.proof))
        for field in self.scope:
            with self.subTest(field=field):
                self.reject(dict(self.record, **{field: "c" * 64}), "scope")
                self.reject(dict(self.record, **{field: None}), "scope", **{field: None})
        for field in ("binding", "snapshot", "proof_hash"):
            self.reject(dict(self.record, **{field: "bad"}), "scope", **{field: "bad"})

    def test_legacy_pairs_missing_leaves_and_malformed_records(self):
        for record in (None, [], True, 7, {}, {"ledger": ["erp"], "proof": ["bank"]}):
            self.reject(record)
        for field in self.record:
            with self.subTest(field=field):
                incomplete = dict(self.record)
                incomplete.pop(field)
                self.reject(incomplete)
                self.reject(dict(self.record, **{field: {}}))
        self.reject(dict(self.record, proof="db"), "shared")
        self.reject(dict(self.record, ledger="none"), "record")
        self.reject(dict(self.record, ledger="unlisted"), "missing")
        self.reject(dict(self.record, proof=["control"]), "record")

    def test_names_identifiers_and_entire_parent_sets_must_be_observed(self):
        for field, bad in (("name", "另一张单"), ("origin", "different"),
                           ("parents", []), ("parents", ["raw"]), ("parents", ["raw", "view", "pos"])):
            with self.subTest(field=field, bad=bad):
                record = deepcopy(self.record)
                record["checks"][2][field] = bad
                reason = self.reject(record, "conflict")
                for location in ("nodes[0]", "checks[2]", field):
                    self.assertIn(location, reason)
        self.record["nodes"][1]["parents"].clear()
        self.reject(self.record, "conflict")

    def test_missing_duplicate_and_invalid_node_or_observation(self):
        for table, index in (("nodes", 2), ("checks", 3)):
            with self.subTest(table=table):
                record = deepcopy(self.record)
                removed = record[table].pop(index)
                self.reject(record, "missing")
                record[table].extend([removed, dict(removed, id="POS", origin="other")])
                self.reject(record, "duplicate")
            for field in self.record[table][index]:
                with self.subTest(table=table, field=field):
                    record = deepcopy(self.record)
                    item = record[table][index]
                    item.pop(field)
                    self.reject(record)
                    for bad in (False, " ", {}, "unknown", "未核实"):
                        item[field] = bad
                        self.reject(record)

    def test_unknown_unverified_or_unreliable_edge_and_oral_root(self):
        for i, field, bad in ((1, "method", "oral"), (3, "method", "self"),
                              (6, "verified", 1), (4, "verified", False), (5, "verified", "true")):
            with self.subTest(index=i, field=field):
                record = deepcopy(self.record)
                record["checks"][i][field] = bad
                self.reject(record, "unverified")
        for bad in (["raw", "RAW"], ["raw", True], ["unknown"], [[]], "raw"):
            self.record["nodes"][0]["parents"] = bad
            self.reject(self.record, "parents")

    def test_self_attestation_including_by_the_other_chain(self):
        for field, value in (("channel", "loader"), ("channel", "COUNTER"),
                             ("channel", "cash-notes"), ("channel", "pos"),
                             ("ref", "loader/events/db"), ("ref", "books/events/slip")):
            with self.subTest(field=field, value=value):
                record = deepcopy(self.record)
                record["checks"][2][field] = value
                self.reject(record, "self")

    def test_aliases_of_root_or_processing_step_and_reused_receipt(self):
        for source in ("SALES-pos", "ｔａｘ-table", "ETL-245", "store-db"):
            with self.subTest(source=source):
                record = deepcopy(self.record)
                record["nodes"][6]["origin"] = record["checks"][1]["origin"] = source
                self.reject(record, "shared")
        self.record["nodes"][5]["ref"] = "ingestor/events/raw"
        reason = self.reject(self.record, "shared")
        self.assertIn("nodes[1]", reason)
        self.assertIn("nodes[5]", reason)

    def test_cycle_missing_parent_and_conflicting_aliases(self):
        for parent, code in (("raw", "cycle"), ("POS", "cycle"), ("upstream", "missing")):
            with self.subTest(parent=parent):
                record = deepcopy(self.record)
                record["nodes"][2]["parents"] = record["checks"][3]["parents"] = [parent]
                self.reject(record, code)
        self.record["nodes"][3]["origin"] = self.record["checks"][4]["origin"] = "etl-245"
        self.reject(self.record, "conflict")

    def test_long_chain_does_not_depend_on_python_recursion(self):
        self.record["ledger"] = "step0"
        for i in range(1100):
            alias = "step" + str(i)
            parents = ["step" + str(i + 1)] if i < 1099 else ["db"]
            self.record["nodes"].append(node(alias, "转换", alias, "processor", parents))
            self.record["checks"].append(audit(alias, "转换", alias, parents))
        self.assertEqual(field_trust.verify(self.record, **self.scope), [])
        self.record["checks"][1]["origin"] = self.record["nodes"][6]["origin"] = "step990"
        self.reject(self.record, "shared")


if __name__ == "__main__":
    unittest.main()
