import json
import threading
import time
import unittest
import urllib.request
from urllib.error import HTTPError

from scripts import ontology as o, ontology_api as api


JAN, FEB = '2026-01', '2026-02'


def ledger():
    # In January three lines refer to only two of three accounts. Amounts
    # coincide on purpose: row counts and DISTINCT amounts both mislead.
    accounts = ['rowid','month','branch','account','credit','balance','tier']
    lines = ['line','month','office','ref','owner_units','kind']
    assets = dict(project='demo',title='Accounts',relations=[],objects=[
        dict(id='headers',name='accounts',columns=accounts,key='rowid',rows=[
            [1,JAN,'X',1,40,0,'A'], [2,JAN,'X',2,40,None,'A'], [3,JAN,'Y',1,80,8,'B'],
            [4,FEB,'X',1,10,1,'A'], [5,FEB,'X',2,20,2,'A'], [6,FEB,'Y',1,30,3,'B']]),
        dict(id='entries',name='entries',columns=lines,key='line',rows=[
            [1,JAN,'X',1,3,'open'], [2,JAN,'X',1,4,'close'], [3,JAN,'X',2,7,'open'],
            [4,FEB,'X',1,2,'open'], [5,FEB,'X',2,5,'open'], [6,FEB,'Y',1,1,'close']])],
        documents=[dict(id='d',month=JAN,version='1',title='Terms',text='Monthly limit per account')])

    def node(name,table,grain,cols):
        return dict(id=name,name=name,description=name,grain=grain,sources=['d'],depends=[table],
                    fields={c:c for c in cols},source=table,select={c:c for c in cols},where='month=:month')
    form = dict(project='demo',nodes=[node('accounts','headers',['branch','account'],accounts[2:]),
                    node('lines','entries',['line'],lines[:1]+lines[2:])],
                links=[dict(id='owner',name='account',left='lines',right='accounts',
                            on={'office':'branch','ref':'account'})])
    return assets,form


class GrainTest(unittest.TestCase):
    def setUp(self):
        self.assets,self.form = ledger()
        self.publish()

    def publish(self):
        self.model = o.publish(self.form,self.assets,[JAN,FEB])
        self.grant = dict(revision=self.model['revision'],project='demo',enabled=True,
                          expires=time.time()+120,months=[JAN,FEB],nodes=['lines','accounts'],documents=['d'])

    def ask(self,months=(JAN,),node='lines',join='owner',**params):
        q = dict(op='query',node=node,months=list(months),**params)
        if join:
            q['join'] = join
        return api.answer(self.model,self.assets,self.grant,q)

    def test_same_count_both_missing_and_repeated(self):
        self.assertEqual(self.ask(node='accounts',join=None,measures={'x':['sum','credit']})['rows'],[[160]])
        for expr in (['sum','owner_credit'],['avg','owner_credit'],['count','owner_account'],
                     ['ratio',['add',['sum','owner_units'],['sum','owner_credit']],['count','*']]):
            with self.subTest(expr=expr),self.assertRaisesRegex(ValueError,'accounts.*repeated.*incomplete'):
                self.ask(measures={'total':expr})
        for group in (['kind'],['owner_account'],['period','owner_branch']):
            with self.subTest(group=group),self.assertRaisesRegex(ValueError,'repeated'):
                self.ask(where=[['office','=','X']],group=group,measures={'total':['avg','owner_credit']})

    def test_child_actions_and_selected_distinct(self):
        self.assertEqual(self.ask(columns=['line','owner_credit'],order=[['line','asc']])['rows'],
                         [[1,40],[2,40],[3,40]])
        self.assertEqual(self.ask(group=['owner_tier'],measures={
            'units':['sum','owner_units'],'n':['count','*'],'accounts':['distinct','owner_account'],
            'values':['distinct','owner_credit']})['rows'],[['A',14,3,2,1]])

    def test_min_max_require_coverage_only(self):
        for op in ('min','max'):
            with self.assertRaisesRegex(ValueError,'incomplete'):
                self.ask(measures={'amount':[op,'owner_credit']})
            self.assertEqual(self.ask(where=[['owner_tier','=','A']],
                                      measures={'amount':[op,'owner_credit']})['rows'],[[40]])

    def test_filter_must_prove_native_coverage_before_group_and_limit(self):
        opts = dict(group=['owner_tier'],order=[['amount','desc']],limit=1,
                    measures={'amount':['sum','owner_credit']})
        with self.assertRaisesRegex(ValueError,'incomplete'):
            self.ask([FEB],where=[['kind','=','open']],**opts)
        with self.assertRaisesRegex(ValueError,'incomplete'):
            self.ask([JAN,FEB],where=[['kind','=','open']],**opts)
        for condition in (['owner_tier','=','A'],['office','=','X'],['owner_branch','=','X']):
            self.assertEqual(self.ask([JAN,FEB],where=[['kind','=','open'],condition],**opts)['rows'],[['A',110]])
        self.assertEqual(self.ask([JAN,FEB],where=[['period','=',FEB]],measures={
            's':['sum','owner_credit'],'a':['avg','owner_credit'],'n':['count','owner_account']})['rows'],
            [[60,20.0,3]])

    def test_semijoin_by_month_and_whole_key(self):
        r = self.ask([JAN,FEB],scope='matched_parent',group=['period','owner_tier'],
                     measures={'paid':['sum','owner_credit'],'n':['count','*'],'a':['avg','owner_credit']},
                     order=[['period','asc'],['owner_tier','asc']])
        self.assertEqual(r['scope'],'matched_parent')
        self.assertEqual(r['rows'],[[JAN,'A',80,2,40.0],[FEB,'A',30,2,15.0],[FEB,'B',30,1,30.0]])
        # X/1 in Jan, Y/1 in Feb. Neither component alone identifies a parent.
        self.assertEqual(self.ask([JAN,FEB],scope='matched_parent',where=[['kind','=','close']],
                         measures={'x':['sum','owner_credit']})['rows'],[[70]])
        self.assertEqual(self.ask([JAN,FEB],scope='matched_parent',where=[['kind','=','close'],['owner_tier','=','A']],
                         measures={'x':['sum','owner_credit']})['rows'],[[40]])

    def test_empty_null_and_zero(self):
        opts = dict(scope='matched_parent',measures={
            's':['sum','owner_balance'],'n':['count','owner_balance'],'rows':['count','*'],
            'rate':['ratio',['sum','owner_credit'],['sum','owner_balance']]})
        self.assertEqual(self.ask(**opts)['rows'],[[0,1,2,None]])
        self.assertEqual(self.ask(where=[['ref','=',2]],**opts)['rows'],[[None,0,1,None]])
        self.assertEqual(self.ask(where=[['line','>',9]],**opts)['rows'],[[None,0,0,None]])
        self.assertEqual(self.ask(where=[['line','>',9]],group=['period'],**opts)['rows'],[])
        with self.assertRaisesRegex(ValueError,'incomplete'):
            self.ask(where=[['line','>',9]],measures={'s':['sum','owner_credit']})
        self.assertEqual(self.ask(where=[['ref','>',9]],measures={'s':['sum','owner_credit']})['rows'],[[None]])
        with self.assertRaisesRegex(ValueError,'non-numeric'):
            self.ask(scope='matched_parent',measures={'s':['sum','owner_tier']})
        with self.assertRaisesRegex(ValueError,'non-numeric'):
            self.ask([FEB],measures={'x':['add',['max','owner_tier'],['count','*']]})
        self.assertEqual(self.ask([FEB],measures={'x':['max','owner_tier']})['rows'],[['B']])

    def test_month_has_no_child_rows(self):
        entries = self.assets['objects'][1]
        entries['rows'] = [r for r in entries['rows'] if r[1]!=JAN]
        self.publish()
        opts = dict(measures={'x':['sum','owner_credit']})
        with self.assertRaisesRegex(ValueError,'incomplete'):
            self.ask([JAN,FEB],**opts)
        self.assertEqual(self.ask(scope='matched_parent',**opts)['rows'],[[None]])
        for column in ('owner_credit','ref'):
            with self.subTest(column=column),self.assertRaisesRegex(ValueError,'type mismatches'):
                self.ask(where=[[column,'=','40']],**opts)

    def test_scope_is_explicit_and_preserves_grants(self):
        valid = dict(scope='matched_parent',measures={'n':['count','*']})
        for bad in (dict(scope=None),dict(scope='any'),dict(join=None),dict(parent=True),dict(measures={}),dict(where={}),
                    dict(group=['kind']),dict(columns=['owner_credit']),
                    dict(measures={'x':['ratio',['sum','owner_credit'],['sum','owner_units']]})):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.ask(**dict(valid,**bad))
        self.grant['nodes'] = ['lines']
        with self.assertRaisesRegex(ValueError,'granted'):
            self.ask(**valid)

    def test_policy_applies_to_reductions_before_aliasing(self):
        self.form['nodes'][0]['measures'] = {'credit':['max'],'balance':[]}
        self.form['nodes'][1]['measures'] = {'owner_units':['avg']}
        self.publish()
        for opts in (dict(node='accounts',join=None,measures={'x':['avg','credit']}),
                     dict(measures={'owner_units':['sum','owner_credit']}),
                     dict(scope='matched_parent',measures={'x':['count','owner_balance']}),
                     dict(scope='matched_parent',measures={'x':['add',['max','owner_credit'],['sum','owner_credit']]}),
                     dict(measures={'owner_credit':['sum','owner_units']})):
            with self.subTest(opts=opts),self.assertRaisesRegex(ValueError,'forbidden'):
                self.ask([FEB],**opts)
        self.assertEqual(self.ask(scope='matched_parent',measures={'x':['max','owner_credit']})['rows'],[[40]])
        self.assertEqual(self.ask(columns=['owner_balance'],order=[['owner_balance','asc']])['rows'],[[None],[0],[0]])

    def test_output_alias_sort_does_not_change_group_or_filter(self):
        r = self.ask([FEB],where=[['owner_credit','>=',10]],group=['owner_tier'],
                     measures={'owner_credit':['sum','owner_units']},order=[['owner_credit','desc']])
        self.assertEqual(r['rows'],[['A',7],['B',1]])

    def test_read_service_refusal_then_explicit_scope(self):
        q = dict(op='query',node='lines',join='owner',months=[JAN],measures={'s':['sum','owner_credit']})
        token = 'local-test-token-for-read-api'
        with api.service(lambda:(self.model,self.assets,self.grant),token) as server:
            def post(req):
                request = urllib.request.Request('http://127.0.0.1:%s/v1'%server.server_port,
                    data=json.dumps(req).encode('utf8'),headers={
                        'Authorization':'Bearer '+token,'Content-Type':'application/json'})
                with urllib.request.urlopen(request,timeout=3) as response:
                    return json.load(response)
            thread = threading.Thread(target=server.serve_forever,args=(0.05,),daemon=True)
            thread.start()
            try:
                with self.assertRaises(HTTPError) as caught:
                    post(q)
                with caught.exception as error:
                    self.assertEqual(error.code,422)
                    self.assertIn('query accounts',json.load(error)['error'])
                matched = post(dict(q,scope='matched_parent'))
                self.assertEqual(matched['source_grain'],['owner_branch','owner_account'])
                self.assertEqual(matched['rows'],[[80]])
                direct = post(dict(op='query',node='accounts',months=[JAN],measures={'s':['sum','credit']}))
                self.assertEqual(direct['rows'],[[160]])
            finally:
                server.shutdown()
                thread.join()


if __name__ == '__main__':
    unittest.main()
