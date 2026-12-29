"""Release tests for evidence ceilings across publication, dependency, grant and receipt."""
import copy
import json
import secrets
import threading
import time
import unittest
import urllib.error
import urllib.request

from scripts import ontology as model, ontology_api as api
from test_ontology_api import example
import test_capture

JAN, FEB = "2026-01", "2026-02"


class EvidenceService(unittest.TestCase):
    def setUp(self):
        self.assets, self.form = example()
        self.rule = self.assets["documents"][0]
        self.grant = dict(project="lab", enabled=True, expires=time.time()+90, nodes=["pay","people"],
                          months=[JAN,FEB], documents=["a"], tables=[], attestations={})
        self.q = dict(op="query", node="pay", months=[JAN])

    def publish(self):
        self.model = model.publish(self.form, self.assets, [JAN,FEB])
        self.grant["revision"] = self.model["revision"]

    def attest(self,doc,months=None):
        proof = dict(kind=doc["kind"], digest=model.digest(doc), months=months or [JAN,FEB], reference="approval-A")
        self.grant["attestations"][doc["id"]] = proof
        return proof

    def ask(self, request):
        return api.answer(self.model, self.assets, self.grant, request)

    def test_legacy_is_not_proof_and_policy_cannot_be_lowered(self):
        self.publish()
        self.assertEqual(self.ask(self.q)["claims"][JAN]["a"],"unclassified")
        self.grant["requires"] = {"pay":{"a":"original"}}
        with self.assertRaisesRegex(ValueError,"review required"):
            self.ask(self.q)
        self.rule["kind"]="manual"
        self.form["nodes"][0]["requires"]={"a":"original"}
        self.publish()
        self.attest(self.rule)
        self.grant["requires"] = {"pay":{"a":"confirmed"}}
        with self.assertRaisesRegex(ValueError,"original"):
            self.ask(self.q)
        # An unrelated node may use a confirmed operator statement.
        self.assertEqual(self.ask(dict(self.q,node="people"))["claims"][JAN]["a"],"manual")
        self.assertFalse(self.ask({"op":"catalog"})["nodes"][0]["availability"][JAN]["available"])
        with self.assertRaises(ValueError):
            self.ask(dict(self.q,requires={}))
        self.form["nodes"][0]["requires"]={"missing":"document"}
        with self.assertRaisesRegex(ValueError,"invalid evidence"):
            self.publish()

    def test_temporary_source_cannot_inherit_review_of_prior_rule(self):
        self.rule["kind"]="policy"
        self.form["nodes"][1]["requires"]={":cap":"policy"}
        self.publish()
        self.attest(self.rule)
        memo=dict(id="b",month=FEB,title="temporary",version="1",text="February cap 9",kind="manual")
        self.assets,self.model,_ = model.amend(self.model,self.assets,memo,"cap",9,[],until=FEB)
        self.grant.update(documents=["a","b"],revision=self.model["revision"])
        self.attest(memo)
        self.assertEqual(self.ask(self.q)["rows"][0][-1],8)
        with self.assertRaisesRegex(ValueError,"policy"):
            self.ask(dict(self.q,months=[FEB]))
        self.assertTrue(self.ask(dict(self.q,node="people",months=[FEB]))["ok"])

    def test_host_review_gates_join_and_receipt_over_http(self):
        doc=dict(id="b",month=JAN,title="roster",version="1",text="Signed team register",kind="original")
        self.assets["documents"].append(doc)
        self.form["nodes"][2].update(sources=["b"],requires={"b":"original"})
        self.grant["documents"].append("b")
        self.publish()
        token=secrets.token_hex(24)
        with api.service(lambda:(self.model,self.assets,self.grant),token) as server:
            t=threading.Thread(target=server.serve_forever,kwargs={"poll_interval":0.02},daemon=True)
            t.start()
            def post(q,fail=False):
                req=urllib.request.Request("http://127.0.0.1:%d/v1"%server.server_port,
                    data=json.dumps(q).encode(),headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"})
                try:
                    with urllib.request.urlopen(req,timeout=5) as r:
                        self.assertFalse(fail)
                        return json.load(r)
                except urllib.error.HTTPError as e:
                    with e:
                        self.assertTrue(fail)
                        self.assertEqual(e.code,422)
                        result=json.load(e)
                        self.assertFalse(result["ok"])
                        self.assertNotIn("rows",result)
            try:
                q=dict(self.q,join="owner",columns=["owner_name","bill"])
                post(q,True)
                post(dict(q,attestations={}),True)
                record=self.attest(doc,[JAN])
                result=post(q)
                self.assertEqual(result["rows"],[["甲",8]])
                self.assertEqual(result["claims"][JAN]["b"],"original")
                post(dict(q,months=[FEB]),True)
                post(dict(op="data",id="teams"),True)
                validate=dict(op="validate",request=q,receipt=result["receipt"],citations={JAN:["a","b"]})
                post(validate,True)
                post(dict(validate,claims={JAN:{"b":"original","a":"original"}}),True)
                validate["claims"]=result["claims"]
                self.assertTrue(post(validate)["ok"])
                record["reference"]="edited"
                post(validate,True)
                for bad in [{"digest":"other"},{"kind":"manual"},{"months":[FEB]},{"expires":time.time()-1}]:
                    self.grant["attestations"]["b"]=dict(record,**bad)
                    post(q,True)
                self.grant["attestations"].clear()
                post(validate,True)
                self.assertTrue(post(self.q)["ok"])
            finally:
                server.shutdown()
                t.join()

    def test_an_inference_cannot_be_certified_as_a_statement(self):
        self.rule["kind"]="inference"
        self.publish()
        self.attest(self.rule)
        with self.assertRaisesRegex(ValueError,"review required"):
            self.ask(self.q)


class ReaderHandoff(unittest.TestCase):
    def test_document_binding_and_original_review_survive_export(self):
        # Reuse the public capture example and its CLI process helper.
        case=test_capture.CaptureTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        notes,_=case.docs()
        props=notes["assets"]["identity"].setdefault("properties",{})
        props["evidence_requirement"]="document"
        bad=case.capture(notes,"--preview","--confirm",fail=True)
        self.assertIn("DOCUMENT_REQUIRED",str(bad))
        props["evidence_requirement"]="declared"
        implicit=notes["assets"]["distinct"]["properties"]
        implicit["evidence_requirement"]="original"
        bad=copy.deepcopy(notes)
        bad["evidence"]["count"]["quote"]="材料里没有的条文"
        self.assertIn("QUOTE_SELECTION",str(case.capture(bad,"--preview","--confirm",fail=True)))
        current=case.capture(notes,"--preview","--confirm")
        case.capture(notes,"--confirm","--revision",current["revision"])
        path=case.directory/"handoff.zip"
        case.knowledge("export","--id","abnormal","--out",path)
        def read(*args):
            return case.cli("semantic_read","--package",path,*args)
        self.assertTrue(read("verify")["complete"])
        for option in ([],["--compact"]):
            r=read("sources","--id","identity",*option)["evidence"][0]
            self.assertEqual((r["status"],r["basis"],r["original_verified"]),("declared","operator_statement",False))
            d=read("sources","--id","distinct",*option)["evidence"][0]
            self.assertEqual(d["basis"],"source_fragment")
            self.assertFalse(d["original_verified"])
        for mode in ("summary","full"):
            ctx=read("context","--id","abnormal","--detail",mode,"--limit","1")
            self.assertIn("HOST_ORIGINAL_REQUIRED",[g["code"] for g in ctx["gaps"]])
        resolution=read("resolve","--question","异常车辆数","--id","abnormal","--intent","calculate")
        self.assertEqual(resolution["decision"],"needs_review")
        self.assertFalse(resolution["request_complete"])
        self.assertFalse(read("context","--id","identity")["original_verified"])
        bundle=read("articles","--id","abnormal","--month",JAN)
        self.assertFalse(bundle["authorization_granted"])
        self.assertEqual({d["kind"] for d in bundle["documents"]},{"manual","document","original"})
        assets=dict(title="交通",project="fleet",documents=bundle["documents"],relations=[],
                    objects=[dict(id="alerts",key="seq",name="有效异常",columns=["seq","car","firm","day"],
                                  rows=[[1,"X","A","2026-01-01"],[2,"X","A","2026-01-01"],[3,"Y","A","2026-01-01"]])])
        node=dict(id="daily",name="异常车辆数",description="按企业每日去重",grain=["firm","day"],
                  fields={"firm":"企业","day":"日期","cars":"辆"},sources=bundle["sources"],depends=["alerts"],
                  sql="SELECT firm,day,count(distinct car) as cars FROM alerts WHERE day>=:start AND day<:end GROUP BY firm,day")
        form=dict(project="fleet",nodes=[node],checks=[])
        saved=model.publish(form,assets,[JAN])
        grant=dict(enabled=True,project="fleet",revision=saved["revision"],months=[JAN],
                   expires=time.time()+60,nodes=["daily"],tables=[],documents=bundle["sources"],attestations={})
        q=dict(op="query",node="daily",months=[JAN])
        def ask(request):
            return api.answer(saved,assets,grant,request)
        for d in bundle["documents"]:
            if d["kind"]=="original":
                original=d
            else:
                grant["attestations"][d["id"]]=dict(kind=d["kind"],months=[JAN],reference="A",digest=model.digest(d))
        with self.assertRaisesRegex(ValueError,"original"):
            ask(q)
        with self.assertRaisesRegex(ValueError,"incomplete semantic"):
            model.publish(dict(form,nodes=[dict(node,sources=[d for d in node["sources"] if d!=original["id"]])]),assets,[JAN])
        grant["attestations"][original["id"]]=dict(kind="original",months=[JAN],reference="B",digest=model.digest(original))
        result=ask(q)
        self.assertEqual(result["rows"],[[JAN,"A","2026-01-01",2]])
        proof=dict(op="validate",request=q,receipt=result["receipt"],claims=result["claims"],citations={JAN:bundle["sources"]})
        self.assertTrue(ask(proof)["ok"])
        grant["withdrawn"]=[original["id"]]
        with self.assertRaisesRegex(ValueError,"unavailable"):
            ask(proof)
        edit={"patch":{"distinct":{"properties":{"evidence_requirement":"declared"}}}}
        refused=case.capture(edit,"--preview","--confirm",fail=True)
        self.assertIn("EVIDENCE_DOWNGRADE",str(refused))
