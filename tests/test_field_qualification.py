"""Public entry tests including delivery, conflict, an approved synonym, and re-open without data."""
import test_field_delivery as fixture
from test_field_delivery import read, write, question, SALES, REFUNDS, JAN
import json
import hashlib
import unittest


class Qualification(unittest.TestCase):
    field=fixture.FieldDelivery.field
    freeze=fixture.FieldDelivery.freeze
    evaluate=fixture.FieldDelivery.evaluate
    publish=fixture.FieldDelivery.publish
    ask=fixture.FieldDelivery.ask

    def setUp(self):
        fixture.FieldDelivery.setUp(self)
        model=read(self.root/'首版.json')
        del model['assurance']
        self.app=self.root/'可发布'
        self.built=self.field("pack","--file",write(self.root/'模型.json',model),"--dest",self.app)
        self.trace={k:{'primary':self.path(k,v)} for k,v in self.proof.items()}
        write(self.batch/'trace.json',self.trace)

    def path(self,k,proof):
        nodes=[dict(id=i,parents=[],name=i,origin=i,ref='form'+i,channel='channel'+i) for i in ['db','paper']]
        checks=[dict(i,method='registry',verified=True,channel='external',ref='check'+i['id']) for i in nodes]
        h=hashlib.sha256(json.dumps(proof,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()
        return dict(project='stores',month=JAN,batch='Q1',capability=k,binding=self.receipt['approved'][k],
                    snapshot=self.receipt['snapshot'],proof_hash=h,ledger='db',proof='paper',nodes=nodes,checks=checks)

    def test_switched_evidence_scope_and_fallback(self):
        normal=[question(SALES),question(REFUNDS)]
        self.assertEqual(self.evaluate(normal)[0]['value'],1500)
        self.trace['sales']['primary']['checks'][1]['origin']='db'
        write(self.batch/'trace.json',self.trace)
        bad,good=self.evaluate(normal)
        self.assertEqual((bad['status'],good['value']),('HOLD',90))
        self.assertNotIn('value',bad)
        alt=dict(self.proof['sales'],source='档案馆独立原件')
        write(self.batch/'reserve.json',dict(sales=alt))
        self.trace['sales']['reserve']=self.path('sales',alt)
        write(self.batch/'trace.json',self.trace)
        r=self.evaluate(normal)[0]
        self.assertEqual((r['value'],r['channel']),(1500,'reserve'))
        self.trace['sales']['primary']=self.path('sales',self.proof['sales'])
        alt['expected']={'value':800}
        self.trace['sales']['reserve']=self.path('sales',alt)
        write(self.batch/'trace.json',self.trace)
        write(self.batch/'reserve.json',dict(sales=alt))
        rel,g=self.publish('PARTIAL')
        bad,good=self.ask(rel,g,normal)
        self.assertEqual(bad['reason'],'output_mismatch')
        self.assertEqual(good['value'],90)

    def test_language_change_reuses_approved_calculation_but_needs_new_grant(self):
        rel,g=self.publish('CHECKED')
        current=self.app
        new=self.root/'更新'
        (self.root/'决定.md').write_text('全店成交款按原销售额汇总。',encoding='utf8')
        add=dict(id='sales',revision='v1',since=JAN,cite=['决定.md',1],language={'terms':[['成交款']]},
                 examples=[question('成交款多少',accept=True),question('只算周末成交款多少',accept=False)])
        update=dict(base=self.built['revision'],project='stores',additions=[add])
        built=self.field('teach','--prior',current,'--dest',new,'--file',write(self.root/'teach.json',update))
        self.assertEqual(built['bindings'],self.built['bindings'])
        self.app=new
        req=[question('成交款多少'),question('只算周末成交款多少'),question('成交款多少',readings=['refunds','refunds'])]
        self.assertEqual(self.ask(rel,g,req)[0]['status'],'HOLD')
        g['package']=built['revision']
        a,b,c=self.ask(rel,g,req)
        self.assertEqual(a['value'],1500)
        for r in [b,c]:self.assertNotIn('value',r)
        add['language']['sql']='SELECT 1'
        self.field('teach','--prior',current,'--dest',self.root/'拒绝','--file',write(self.root/'teach.json',update),rc=2)

    def test_prior_direct_control_without_trace_denied(self):
        (self.batch/'trace.json').unlink()
        rel,g=self.publish('HOLD')
        r=self.ask(rel,g,question(SALES))
        self.assertNotIn('value',r)
        self.assertEqual(r['status'],'HOLD')
