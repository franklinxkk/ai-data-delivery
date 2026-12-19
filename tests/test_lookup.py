"""Offline retrieval on two synthetic monthly receipts. No benchmark files required."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import concepts
import handoff


def receipt():
    objects={"parcel":{"from":"packages w","fields":{"debit":"w.sender","zone":"w.area"},
                        "cite":["start"]}}
    spec={"outputs":{},"evidence":{"start":["开账.md","debit 由原发货方承担。zone 为原揽收分区。"]}}
    model=dict(revision="a",objects=objects,spec=spec,sources={"start":dict(file="开账.md",line=4)})
    revised=copy.deepcopy(model)
    revised["revision"]="b"
    revised["objects"]["parcel"].update(
        join={"contracts c":"c.stop == w.stop"},cite=["start","order"],
        fields={"debit":"coalesce(c.payer,w.sender)","zone":"w.area",
                "flag":"1 if c.id is not None else 0"})
    revised["spec"]["evidence"]["order"]=[
        "修订.md","站点协议未覆盖时，debit 仍归发货部门。签约日期按寄件日判断。"]
    revised["sources"]["order"]=dict(file="修订.md",line=8)
    revised["business"]={"dictionary":{"contracts.payer":{"label":"签约承担方","line":7},
                                        "contracts.id":{"label":"站点协议编号","line":3},
                                        "packages.area":{"label":"分拨区","line":6}},
                         "files":[{},{"file":"字典.tsv"}]}
    changes=[dict(model="a",since="2026-01",added=["parcel"],edits=[],params=[],restated=[],
                  citations=["start"]),
             dict(model="b",since="2026-02",added=[],edits=["parcel.fields.debit","parcel.fields.flag"],
                  params=[],restated=["items"],citations=["order"])]
    return dict(revision="receipt",active="b",periods={"2026-01":{"version":"a"},"2026-02":{"version":"b"}},
                versions={"a":model,"b":revised},decisions=changes)


class LookupTests(unittest.TestCase):
    def setUp(self):
        self.state=receipt()
        self.current=self.state["versions"]["b"]

    def query(self,q,period=None):
        return handoff.recall(self.state,[],period=period,question=q)

    def test_chinese_question_and_notice_without_field_names(self):
        before=copy.deepcopy(self.state)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"中文 通知.md"
            path.write_text("签约日期改按寄件当日核对站点协议。","utf-8-sig")
            notice=handoff.recall(self.state,[],path,"2026-02",False)
        for answer in [notice,self.query("寄件当天站点协议还没签，费用算给哪家？")]:
            self.assertEqual(answer["lookup"]["status"],"matched")
            self.assertEqual(answer["objects"]["parcel"]["fields"],{"debit":"coalesce(c.payer,w.sender)"})
            self.assertEqual(answer["lookup"]["candidates"][0]["sources"][0]["file"],"修订.md")
            self.assertNotIn("index",answer)
        self.assertEqual(self.state,before)

    def test_dictionary_and_no_later_evidence(self):
        answer=self.query("分拨区怎么查？")
        self.assertEqual(answer["lookup"]["candidates"][0]["sources"][0],
                         {"id":"@packages.area","file":"字典.tsv","line":6})
        old=self.query("分拨区怎么查？","2026-01")
        self.assertEqual(old["lookup"]["status"],"not_found")
        self.assertNotIn("objects",old)
        self.assertNotIn("on",old)
        self.assertEqual(old["historical_model"],"a")
        self.assertNotIn("修订.md",str(old))
        self.assertEqual(self.query("parcel.debit","2026-01")["objects"]["parcel"]["fields"],
                         {"debit":"w.sender"})

    def test_compact_citations_and_explicit_notice_references(self):
        self.current["objects"]["parcel"]["cite"]="start order"
        self.current["business"]["tables"]={"contracts":{"columns":{"payer":"TEXT"}}}
        answer=self.query("寄件当天站点协议还没签，费用算给哪家？")
        self.assertEqual(answer["lookup"]["candidates"][0]["sources"][0]["id"],"order")
        with tempfile.TemporaryDirectory() as directory:
            notice=Path(directory)/"修订.md"
            notice.write_text("核实 parcel.debit 和 parcel.zone，注意 contracts.payer。","utf8")
            answer=handoff.recall(self.state,[],notice)
        self.assertEqual(set(answer["objects"]["parcel"]["fields"]),{"debit","zone"})
        self.assertEqual(answer["tables"],{"contracts":["payer"]})
        self.assertEqual(answer["lookup"]["status"],"ambiguous")

    def test_shared_names_and_explicit_selection(self):
        self.current["objects"]["other"]=dict(fields={"debit":"w.amount"},cite=["start"],**{"from":"packages w"})
        self.current["compilation"]=dict(aliases={"parcel.debit":["结算部门"],"other.debit":["结算部门"]})
        for q in ["debit","谁来确定结算部门？"]:
            answer=self.query(q)
            self.assertEqual(answer["lookup"]["status"],"ambiguous")
            self.assertEqual({x["field"] for x in answer["lookup"]["candidates"]},
                             {"parcel.debit","other.debit"})
            self.assertNotIn("objects",answer)
        self.assertEqual(set(self.query("parcel.debit")["objects"]),{"parcel"})
        self.assertEqual(self.query("结算部门","2026-01")["lookup"]["status"],"not_found")

    def test_pack_aliases_are_scoped_to_actual_fields(self):
        def compile_with(labels):
            task=dict(objects={"bill":{"from":"packages","fields":{"charge":"amount-1"}}},
                      aliases=labels,evidence={"invoice":["开票.md","费用"]})
            handoff.expand(task,None,Path(),None)
            decision=handoff.describe(task,[])
            self.assertNotIn("aliases",task)
            objects=concepts.compile_objects(task,None)
            return handoff.build_record("compiler",None,objects,task,task,decision)
        record=compile_with({"bill.charge":["应收余额"]})
        self.assertEqual(record["aliases"],{"bill.charge":["应收余额"]})
        self.assertEqual(handoff._aliases({},record,{}),{})
        for invalid in [{"no.charge":["总额"]},{"bill.charge":"金额"},{"bill.charge":[" "]},
                        {"bill.charge":["Abc","abc"]}]:
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                compile_with(invalid)

    def test_unknown_and_legacy(self):
        self.assertEqual(self.query("退货赔付上限是多少")["lookup"]["status"],"not_found")
        self.state.pop("decisions")
        answer=handoff.recall(self.state,["parcel.zone"],None,None,True)
        self.assertEqual(answer["objects"]["parcel"]["fields"],{"zone":"w.area"})
        self.assertNotIn("lookup",answer)
        self.assertEqual(self.query("签约承担方")["lookup"]["status"],"matched")


if __name__=="__main__":
    unittest.main()
