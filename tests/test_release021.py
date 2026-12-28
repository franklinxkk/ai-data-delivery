import copy
import time
import tempfile
import unittest
from pathlib import Path
from scripts import ontology as o, ontology_api as api

MONTHS=['2026-01','2026-02','2026-03']


class Release(unittest.TestCase):
    def setUp(self):
        self.assets=dict(project='hire',title='租用',
            documents=[dict(id='regular',month=MONTHS[0],title='常规',text='每天8元',version='v1')],
            objects=[dict(id='cases',key='id',name='订单',columns=['id','day'],rows=[[1,'2026-01-28'],[2,'2026-02-10'],[3,'2026-03-12']]),
                     dict(id='slips',key='seq',name='单据',columns=['seq','case_id','rev','days','received'],
                          rows=[[1,1,1,2,'2026-01-30'],[2,2,1,2,'2026-02-10'],[3,2,2,5,'2026-02-20'],[4,2,2,5,'2026-02-21'],[5,3,1,3,'2026-03-15']])],
            relations=[dict(left='slips',leftKey='case_id',right='cases',rightKey='id')])
        self.f=dict(project='hire',parameters={'price':[dict(since=MONTHS[0],value=8,source='regular')]},
          evidence={'slips':dict(key=['case_id'],revision='rev',values=['days'],calendar=dict(table='cases',on={'case_id':'id'},date='day'))},
          nodes=[dict(id='orders',name='订单',description='按月',depends=['cases'],sources=['regular'],grain=['id'],fields={'id':'单号'},
               sql='select id from cases where day>=:start and day<:end'),
                 dict(id='amount',name='金额',description='每订单',depends=['orders','slips'],sources=['regular'],grain=['id'],fields={'id':'编号','bill':'租金'},
               sql='select id,days*:price as bill from (select a.id,b.days,row_number() over(partition by a.id order by b.rev desc,seq) as rn from orders a join slips b on a.id=b.case_id) where rn=1')],
          checks=[dict(month=MONTHS[2],node='amount',column='bill',op='sum',equals=24)])
        self.m=o.publish(self.f,self.assets,MONTHS)
        self.grant=dict(project='hire',enabled=True,expires=time.time()+50,months=MONTHS,nodes=['orders','amount'],documents=['regular'],revision=self.m['revision'])
        self.doc=dict(id='sale',month=MONTHS[1],title='临时',version='v1',text='二月每天6元')
        self.q=dict(op='query',node='amount',months=MONTHS)

    def amend(self):
        self.assets,self.m,i=o.amend(self.m,self.assets,self.doc,'price',6,[],until=MONTHS[1])
        self.grant.update(revision=self.m['revision'],documents=['regular','sale'])
        self.assertEqual(i['replayed'],{MONTHS[0]:[],MONTHS[1]:['amount'],MONTHS[2]:[]})

    def call(self,**q):
        return api.answer(self.m,self.assets,self.grant,q)

    def test_expiry_and_explanation(self):
        self.amend()
        r=self.call(**self.q)
        self.assertEqual([x[-1] for x in r['rows']],[16,30,24])
        self.assertEqual([x['parameters']['price']['value'] for x in r['evidence'].values()],[8,6,8])
        self.assertEqual(self.call(op='catalog')['nodes'][1]['sources'],['regular','sale'])
        verify=dict(op='validate',request=self.q,receipt=r['receipt'],citations={k:x['sources'] for k,x in r['evidence'].items()})
        self.assertTrue(self.call(**verify)['ok'])
        bad=copy.deepcopy(verify)
        bad['citations'][MONTHS[1]]=['regular']
        with self.assertRaisesRegex(ValueError,'sources'):self.call(**bad)
        with self.assertRaisesRegex(ValueError,'stale'):self.call(**dict(verify,receipt='old'))
        self.grant['withdrawn']=['sale']
        for q in (verify,self.q,dict(op='document',id='sale')):
            with self.assertRaises(ValueError):self.call(**q)
        self.assertEqual(self.call(op='query',node='amount',months=[MONTHS[2]])['rows'][0][-1],24)
        self.assertEqual(len(self.call(op='query',node='orders',months=MONTHS)['rows']),3)
        self.assertEqual(self.call(op='catalog')['nodes'][1]['sources'],['regular'])
        self.grant['withdrawn']=[]
        self.assertEqual(r,self.call(**self.q))

    def test_publish_hold_and_recovery(self):
        self.assets['objects'][1]['rows'][3][3]=4
        for f in (self.f,{**self.f,'evidence':{}}):
            with self.assertRaises(ValueError):o.publish(f,self.assets,MONTHS)
        self.f['conflicts']='isolate'
        self.m=o.publish(self.f,self.assets,MONTHS)
        self.grant.update(revision=self.m['revision'])
        self.assertEqual(self.m['holds'][MONTHS[1]]['amount']['slips'][0]['records'],[3,4])
        with self.assertRaisesRegex(ValueError,'conflicting'):self.call(**self.q)
        self.assertEqual(self.call(op='query',node='orders',months=[MONTHS[1]])['rows'][0][1],2)
        self.assertEqual(self.call(op='query',node='amount',months=[MONTHS[2]])['rows'][0][-1],24)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'runtime'
            o.deliver(self.m,self.assets,p)
            self.assertEqual(self.m,o.read(p/'model.json'))
        self.assets['objects'][1]['rows'].append([6,2,3,4,'2026-02-28'])
        m=o.publish(self.f,self.assets,MONTHS)
        self.assertFalse(any(m['holds'].values()))
        with self.assertRaises(ValueError):self.call(**self.q)

    def test_binding_cannot_escape_lineage(self):
        for sql in ['@price','$price','?1']:
            f=copy.deepcopy(self.f)
            f['nodes'][1]['sql']=f['nodes'][1]['sql'].replace(':price',sql)
            with self.assertRaises(ValueError):o.publish(f,self.assets,MONTHS)
        with self.assertRaises(ValueError):o.amend(self.m,self.assets,self.doc,'price',6,[],until=MONTHS[0])

    def test_scope_and_grain(self):
        r=self.call(**self.q,group=['period'],measures={'cost':['sum','bill']})
        self.assertEqual(r['grain'],['period'])
        self.assertEqual(r['source_grain'],['id'])
        self.grant['documents']=[]
        with self.assertRaises(ValueError):self.call(**self.q)
