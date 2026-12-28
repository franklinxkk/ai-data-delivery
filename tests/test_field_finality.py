import unittest
from copy import deepcopy
import hashlib
import json
import test_field_qualification as fixture
from test_field_delivery import JAN, SALES, REFUNDS, write, read, question


def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()


class FieldFinality(unittest.TestCase):
    field=fixture.Qualification.field
    freeze=fixture.Qualification.freeze
    evaluate=fixture.Qualification.evaluate
    publish=fixture.Qualification.publish
    ask=fixture.Qualification.ask
    path=fixture.Qualification.path

    def setUp(self):
        fixture.Qualification.setUp(self)
        model=read(self.root/'模型.json')
        model['cards'][0].update(closure=dict(office='close_team'),witness=dict(origin='vault'))
        self.app=self.root/'定案'
        self.built=self.field('pack','--file',write(self.root/'交付.json',model),'--dest',self.app)
        binding=self.built['bindings']['sales@v1']
        self.receipt['approved']['sales']=binding
        self.freeze()
        self.trace['sales']['primary']=self.path('sales',self.proof['sales'])
        self.seal=dict(project='stores',month=JAN,batch='Q1',capability='sales',binding=binding,revision='v1',
                       snapshot=self.receipt['snapshot'],office='close_team',ref='reg_48',through='2026-02-01',
                       as_of='2026-02-03',state='closed',pending=0)
        self.witness=deepcopy(self.proof['sales'])
        self.witness.pop('expected')
        self.witness['source']='offsite'
        self.record=self.path('sales',self.witness)
        self.record['nodes'][1].update(origin='vault',ref='onsite51',channel='collector')
        self.record['checks'][1].update(origin='vault',ref='paper7',channel='custodian')
        self.update()
        self.q=[question(SALES),question(REFUNDS)]

    def update(self):
        self.record['proof_hash']=digest(self.witness)
        self.trace['sales']['witness']=self.record
        write(self.batch/'trace.json',self.trace)
        write(self.batch/'witness.json',{'sales':self.witness})
        write(self.batch/'closure.json',{'sales':self.seal})

    def test_current_seal_required_after_reopen(self):
        rel,g=self.publish('CHECKED')
        self.assertEqual(self.ask(rel,g,self.q)[0]['status'],'HOLD')
        g['seals']={'sales':digest(self.seal)}
        self.assertEqual(self.ask(rel,g,self.q)[0]['value'],1500)
        self.seal['state']='reopened'
        g['seals']['sales']=digest(self.seal)
        stopped,ok=self.ask(rel,g,self.q)
        self.assertEqual((stopped['status'],ok['value']),('HOLD',90))

    def test_calendar_and_business_are_separate(self):
        base=self.seal.copy()
        for patch,code in [({'through':'2026-01-31'},'closure_window'),({'pending':False},'closure_open'),
                           ({'state':'reopened'},'closure_open'),({'pending':1},'closure_open'),
                           ({'snapshot':'prior'},'closure_scope'),({'office':'other'},'closure_scope'),
                           ({'as_of':'2026-01-31'},'closure_window')]:
            self.seal=dict(base,**patch)
            self.update()
            a,b=self.evaluate(self.q)
            self.assertEqual((a['issues'][0]['code'],b['value']),(code,90))

    def test_countermand_hidden_by_equal_totals(self):
        self.witness['lines']['sales']['rows'][0][1]-=55
        self.witness['lines']['sales']['rows'][1][1]+=55
        self.update()
        a,b=self.evaluate(self.q)
        self.assertEqual((a['status'],b['value']),('HOLD',90))
        self.assertEqual({i['key']['id'] for i in a['issues']},{'S11','S12'})
        self.assertTrue(all(i['channel']=='witness' for i in a['issues']))

    def test_repeated_witness_and_missing_original(self):
        self.record['checks'][1]['channel']='external'
        self.update()
        self.assertEqual(self.evaluate(self.q)[0]['issues'][0]['code'],'origin_repeat')
        (self.batch/'witness.json').unlink()
        self.assertEqual(self.evaluate(self.q)[0]['issues'][0]['code'],'witness_missing')

    def test_discover_period_conflict_without_manually_supplied_disputes(self):
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("ALTER TABLE sales ADD COLUMN invoiced TEXT")
            db.execute("UPDATE sales SET invoiced='2026-02-01'")
        self.freeze()
        card=dict(goal='一月账目',id='sales',assets=dict(sales=dict(key=['id'],clocks=['posted','invoiced'])))
        src=write(self.root/'初判.json',dict(project='stores',month=JAN,cards=[card]))
        result=self.field('survey','--file',src,'--batch',self.batch)
        example=result['results']['sales']['counterexamples'][0]
        self.assertEqual(example['in_month'],[True,False])
        self.assertEqual(example['key'],{'id':'S11'})
