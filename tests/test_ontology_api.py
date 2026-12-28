import copy
import json
import threading
import time
import unittest
import urllib.request
from urllib.error import HTTPError

from scripts import ontology as o, ontology_api as api


def example():
    return (dict(project='lab',title='排班',
                 objects=[dict(id='shifts',name='班次',key='id',columns=['id','day','team','hours'],rows=[
                     [1,'2026-01-01','X',4],[2,'2026-01-04','X',5],[3,'2026-02-13','X',10],[4,'2026-02-14','Y',2]]),
                     dict(id='teams',name='小组',key='id',columns=['id','name'],rows=[['X','甲'],['Y','乙']])],
                 relations=[dict(left='shifts',leftKey='team',right='teams',rightKey='id')],
                 documents=[dict(id='a',month='2026-01',version='v1',title='规则',text='每组每月上限8小时')]),
        dict(project='lab',parameters={'cap':[dict(since='2026-01',value=8,source='a')]},
             nodes=[dict(id='totals',name='工时',description='分组计时',fields={'team':'小组','total':'小时'},depends=['shifts'],
                         grain=['team'],sources=['a'],source='shifts',select={'team':'team','total':'sum(hours)'},
                         where='day>=:start AND day<:end',group=['team']),
                    dict(id='pay',name='计费',description='封顶',fields={'team':'小组','total':'小时','bill':'计费小时'},
                         grain=['team'],depends=['totals'],sources=['a'],sql='SELECT team,total,min(total,:cap) AS bill FROM totals'),
                    dict(id='people',name='分组',description='分组信息',fields={'id':'编号','name':'名称'},
                         grain=['id'],depends=['teams'],sources=['a'],sql='SELECT id,name FROM teams')],
             links=[dict(id='owner',name='承办组',left='pay',right='people',on={'team':'id'})],
             checks=[dict(month='2026-01',node='pay',op='sum',column='bill',equals=8)]))


class FieldTests(unittest.TestCase):
    def setUp(self):
        self.a,self.f = example()
        self.months = ['2026-01','2026-02']
        self.m = o.publish(self.f,self.a,self.months)
        self.g = dict(revision=self.m['revision'],project='lab',enabled=True,expires=time.time()+60,
                      nodes=['pay','people'],months=self.months,documents=['a'])

    def ask(self,**opts):
        return api.answer(self.m,self.a,self.g,dict(op='query',node='pay',months=self.months,**opts))

    def test_pair(self):
        r = self.ask(join='owner',group=['period','owner_name'],
                     measures={'gap':['subtract',['sum','total'],['sum','bill']]},order=[['gap','desc']])
        self.assertEqual(r['rows'],[['2026-02','甲',2],['2026-01','甲',1],['2026-02','乙',0]])
        self.assertEqual(self.ask(where=[['bill','=',2]])['rows'],[['2026-02','Y',2,2]])
        self.assertEqual(self.ask(where=[['bill','>',888]],measures={'x':['sum','total']})['rows'],[[None]])
        with self.assertRaises(ValueError):
            self.ask(ignore='scope')
        with self.assertRaises(ValueError):
            self.ask(columns=['total;'])
        with self.assertRaises(ValueError):
            self.ask(where=[['bill','=',None]])

    def test_change(self):
        doc=dict(id='b',month='2026-02',version='v2',text='上限 9',title='修订')
        a,m,i = o.amend(self.m,self.a,doc,'cap',9,[])
        self.assertEqual(i['replayed'],{'2026-01':[],'2026-02':['pay']})
        self.assertEqual(self.ask()['rows'][1][-1],8)
        with self.assertRaises(ValueError):
            api.answer(m,a,self.g,dict(op='catalog'))
        self.g.update(revision=m['revision'],documents=['a','b'])
        r=api.answer(m,a,self.g,dict(op='query',node='pay',months=self.months))
        self.assertEqual(r['rows'][1][-1],9)
        self.assertEqual(r['sources'],['a','b'])

    def test_contract(self):
        for key,value in [('grain',[]),('sql','SELECT team,total,0 AS bill FROM shifts'),
                          ('depends',['people']),('sources',['bad']),('sql','DELETE FROM totals')]:
            bad=copy.deepcopy(self.f)
            bad['nodes'][1][key]=value
            with self.assertRaises(ValueError):
                o.publish(bad,self.a,self.months)
        self.a['objects'][0]['rows'][0][2]='Z'
        with self.assertRaises(ValueError):
            o.publish(self.f,self.a,self.months)
        with self.assertRaises(ValueError):
            self.ask()

    def test_permissions(self):
        with self.assertRaises(ValueError):
            api.answer(self.m,self.a,self.g,dict(op='data',id='shifts'))
        self.g['nodes']=['pay']
        with self.assertRaises(ValueError):
            self.ask(join='owner')
        self.g.update(enabled=False)
        with self.assertRaises(ValueError):
            self.ask()

    def test_endpoint(self):
        token='z'*32
        def current():
            return (self.m,self.a,self.g)
        with api.service(current,token) as svc:
            thread = threading.Thread(target=svc.serve_forever,daemon=True)
            thread.start()
            try:
                def call(credential):
                    req = urllib.request.Request('http://127.0.0.1:%s/v1'%svc.server_port,
                         data=b'{"op":"catalog"}',headers={'Authorization':'Bearer '+credential,'Content-Type':'application/json'})
                    with urllib.request.urlopen(req,timeout=3) as resp:
                        return json.load(resp)
                self.assertEqual(len(call(token)['nodes']),2)
                with self.assertRaises(HTTPError):
                    call('wrong')
                self.g['enabled']=False
                with self.assertRaises(HTTPError):
                    call(token)
            finally:
                svc.shutdown()
                thread.join()
