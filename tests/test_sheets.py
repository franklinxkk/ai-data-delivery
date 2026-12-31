import base64
from pathlib import Path
import tempfile
import unittest
from workbench.serve import ModelWorkspace
from workbench.worksheet import transact,inventory
from workbench.semantic_package import read_package
from workbench.sheet_bridge import rehearsal
from workbench.store import Conflict
from scripts import ontology_api as api
import time


class Sheets(unittest.TestCase):
    def setUp(self):
        fs=tempfile.TemporaryDirectory()
        self.addCleanup(fs.cleanup)
        self.root=Path(fs.name)
        self.s=ModelWorkspace(self.root).knowledge
        ddl=b"CREATE TABLE hub(id INT PRIMARY KEY, name VARCHAR(32));\nCREATE TABLE parcel(id INT PRIMARY KEY, state INT, firm INT);"
        self.s.import_material(dict(operation_id="initial",revision=0,filename="sample.sql",seed_draft=True,
                                    content_base64=base64.b64encode(ddl).decode()))
        self.form=dict(name='parcels',question='receipts?',actor='exercise',scope='本批授权对象 · 快照时点',context='bounded',table='parcel',fields='id,state,firm',key='id',
                       parent='hub',target='id',via='firm',relation='owner',extra='name',
                       cards=[dict(title='valid',field='state',op='属于',value='1',case='delivered',yes='count',no='exclude',quote='signed only'),
                              dict(title='owner',field='ref_id',op='有值',value='',case='missing',yes='unknown',no='guess',quote='by key')])
        self.req=dict(form=self.form,revision=1,operation_id="create")
        self.preview()
        transact(self.s,self.req,True)
        self.req.update(editing=self.root_id,revision=2,operation_id="correct")

    def preview(self):
        info=transact(self.s,self.req)
        self.root_id=info["root"]
        self.req.update(token=info["token"],accepted={c["id"]:c["proposal"] for c in info["cards"] if c["id"] in info["changed"]})
        return info

    def test_delta_and_rejection(self):
        self.assertEqual(self.preview()["writes"],[])
        self.req["focus"]="r1"
        self.form["cards"][0].update(value="1,2",quote="two states")
        with self.assertRaises(ValueError):
            transact(self.s,self.req,True)
        delta=self.preview()
        self.assertEqual(delta["changed"],["r1"])
        self.assertEqual(len(delta["writes"]),2)
        self.req["accepted"]["r1"]="exclude"
        with self.assertRaises(ValueError):
            transact(self.s,self.req,True)
        self.preview()
        saved=transact(self.s,self.req,True)
        self.assertEqual(saved["revision"],3)
        with self.assertRaises(Conflict):
            transact(self.s,self.req,True)
        self.req["revision"]=3
        self.form["scope"]="本批授权对象 · 历史有效期"
        self.req["focus"]="r1"
        with self.assertRaises(ValueError):
            self.preview()
        self.req.pop("focus")
        self.assertEqual(len(self.preview()["changed"]),2)
        self.form["cards"][0]["value"]="1); DELETE FROM hub"
        with self.assertRaises(ValueError):
            self.preview()
        self.assertEqual(inventory(self.s)["revision"],3)

    def test_frozen_api(self):
        result=self.s.publish(dict(asset_ids=[self.root_id],revision=2,operation_id="make",draft=True))
        f=self.root/"snapshot.zip"
        f.write_bytes(self.s.download(result["result"]["snapshot_id"]))
        p=read_package(f)
        source=dict(hub=[dict(id=2,name='A')],parcel=[dict(id=1,state=1,firm=2),dict(id=2,state=None,firm=4)])
        def build():
            return rehearsal(p.manifest,list(p.index.values()),source,'2026-10',
                             expected_snapshot=p.manifest["snapshot_id"],allowed_roots=[self.root_id])
        m,a=build()
        node=m["form"]["nodes"][0]["id"]
        grant=dict(project=a['project'],revision=m['revision'],enabled=True,expires=time.time()+100,
                   nodes=[node],months=m["months"],documents=[a["documents"][0]["id"]])
        data=api.answer(m,a,grant,dict(op="query",node=node,months=m['months'],columns=["id","test_1","test_2"]))
        self.assertEqual(sorted(data["rows"]),[[1,1,1],[2,None,0]])
        with self.assertRaises(ValueError):
            api.answer(m,a,grant,dict(op="data",id="hub"))
        source['hub'].append(dict(id=2,name='B'))
        with self.assertRaises(ValueError):
            build()
        source["hub"].pop()
        p.index[self.root_id]["properties"]["worksheet"]["cards"][0]["value"]="2"
        with self.assertRaises(ValueError):
            build()
