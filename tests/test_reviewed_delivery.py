"""Verify the formal path through public calls, including changes between the two HTTP requests."""
import copy
import json
import secrets
import threading
import time
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from examples.ontology.reviewed import setup, MONTH
from scripts import ontology as o, ontology_api as api


class Reviewed(unittest.TestCase):
    def setUp(self):
        self.m,self.a,self.g,self.fetch = setup()
        self.q = copy.deepcopy(self.g['task']['request'])
        self.control = self.g['controls']['auditCheck']
        self.p = api.collect(self.g,self.fetch)
        self.record = self.p['auditCheck'][MONTH]['receiptOffice']

    def send(self,q):
        return api.answer(self.m,self.a,self.g,q,self.p)

    def finish(self,q=None):
        return api.final_answer(self.send,q or self.q)

    def test_external_collection_same_total_different_events(self):
        self.record['rows'][0][-1],self.record['rows'][1][-1] = 3,4
        with self.assertRaisesRegex(ValueError,'disagree'):
            self.finish()
        self.g['task']['request']['node']='book'
        self.assertEqual(self.finish(dict(self.q,node='book'))['rows'],[[2]])

    def test_primary_copy_and_replayed_scope_do_not_count_as_witnesses(self):
        self.control['holders']['receiptOffice']=[' Warehouse ','corp']
        self.record['roots']=['warehouse','corp']
        with self.assertRaisesRegex(ValueError,'no current'):
            self.finish()
        self.control['holders']['receiptOffice']=['receiver']
        backup = self.fetch('receiptOffice','auditCheck',MONTH)
        for change in (dict(expires=0),dict(ref=''),dict(month='2026-03'),dict(complete=1),
                       dict(holder='other'),dict(checkpoint='bookCheck'),dict(roots=['warehouse']),
                       dict(project='another'),dict(revision='prior'),dict(rows=[])):
            with self.subTest(change=change):
                self.p['auditCheck'][MONTH]['receiptOffice']=dict(backup,**change)
                with self.assertRaises(ValueError):
                    self.finish()

    def test_reserve_is_checked_even_when_first_record_agrees(self):
        self.control['holders']['reserve']=['archives']
        def reserve(holder,key,month):
            if holder!='reserve':
                raise OSError('no record')
            return dict(self.fetch(holder,key,month),roots=['archives'])
        self.p=api.collect(self.g,reserve)
        self.assertEqual(self.finish()['rows'],[[3]])
        self.p['auditCheck'][MONTH]['receiptOffice']=self.record
        self.record['rows'][0][2]=500
        with self.assertRaisesRegex(ValueError,'disagree'):
            self.finish()

    def test_receipt_must_match_current_identity_task_and_payload(self):
        staged=self.send(self.q)
        self.assertFalse({'columns','rows','claims','evidence'} & staged.keys())
        q=dict(op='finalize',request=self.q,receipt=staged['receipt'])
        for extra in (dict(rows=[[91]]),dict(claims={}),dict(comment='override'),dict(packets=self.p)):
            with self.assertRaises(ValueError):
                self.send(dict(q,**extra))
        for change in (dict(subject='next'),dict(question='换个问题'),dict(id='new')):
            saved=self.g['task'].copy()
            self.g['task'].update(change)
            with self.assertRaisesRegex(ValueError,'stale'):
                self.send(q)
            self.g['task']=saved
        self.record['ref']='new-check'
        with self.assertRaisesRegex(ValueError,'stale'):
            self.send(q)
        self.assertEqual(self.finish()['rows'],[[3]])

    def test_catalog_and_intent_cannot_bypass_release(self):
        cat=self.send(dict(op='catalog'))
        self.assertEqual(cat['tables'],[])
        self.assertEqual([n['population'] for n in cat['nodes']],[['cutoff'],['all']])
        self.assertNotIn('slips',json.dumps(cat))
        for q in (dict(self.q,op='data'),dict(self.q,node='book'),dict(self.q,months=['2026-03']),
                  dict(self.q,measures={'wrong':['sum','units']}),dict(self.q,where=[['seq','>',0]]),
                  dict(op='validate',request=self.q),dict(self.q,packets=self.p)):
            with self.assertRaises(ValueError):
                self.send(q)
        del self.g['task']
        with self.assertRaises(ValueError):
            self.send(self.q)
        self.g['tables']=['slips']
        with self.assertRaises(ValueError):
            self.send(dict(op='data',id='slips'))

    def test_order_of_conjunction_and_independent_columns(self):
        self.record['columns']=['units','event','seq']
        self.record['rows']=[r[::-1] for r in reversed(self.record['rows'])]
        filters=[['units','>',3],['event','=','V2']]
        self.g['task']['request']['where']=filters
        self.assertEqual(self.finish(dict(self.q,where=filters[::-1]))['rows'],[[1]])

    def test_consumer_rejects_tampering_and_legacy_rows(self):
        for patch in (dict(rows=[[5]]),dict(citations={}),dict(claims={}),dict(grain=['event'])):
            def altered(q):
                r=self.send(q)
                if q['op']=='finalize':
                    r.update(patch)
                return r
            with self.assertRaisesRegex(ValueError,'reviewed output'):
                api.final_answer(altered,self.q)
        with self.assertRaisesRegex(ValueError,'not staged'):
            api.final_answer(lambda _:dict(ok=True,rows=[[3]]),self.q)

    def test_every_input_and_dimension_is_covered(self):
        form=copy.deepcopy(self.m['form'])
        form['nodes'].append(dict(id='amount',name='adjusted',description='units',grain=['seq'],
            fields={'seq':'seq','units':'units'},depends=['audit'],sources=['rule'],
            sql='SELECT seq,units*2 AS units FROM audit'))
        form['links']=[dict(id='detail',name='event',left='amount',right='audit',on={'seq':'seq'})]
        self.m=o.publish(form,self.a,[MONTH])
        self.g['revision']=self.m['revision']
        self.record['revision']=self.m['revision']
        self.g['nodes'].append('amount')
        self.q=dict(self.q,node='amount',join='detail')
        self.g['task']['request']=self.q
        self.assertEqual(self.finish()['rows'],[[3]])
        self.record['rows'].pop()
        with self.assertRaisesRegex(ValueError,'disagree'):
            self.finish()
        del form['nodes'][1]['independent']
        self.m=o.publish(form,self.a,[MONTH])
        self.g['revision']=self.m['revision']
        with self.assertRaisesRegex(ValueError,'uncovered'):
            self.finish()

    def test_post_audit_change_denies_response(self):
        def revoke(q,r):
            if q['op']=='finalize':
                self.g['withdrawn']=['rule']
        token=secrets.token_hex(20)
        with api.service(lambda:(self.m,self.a,self.g,self.p),token,revoke) as svc:
            t=threading.Thread(target=svc.serve_forever,kwargs={'poll_interval':0.02},daemon=True)
            t.start()
            def send(q):
                req=Request('http://127.0.0.1:%d/v1'%svc.server_port,json.dumps(q).encode(),
                            headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
                with urlopen(req,timeout=3) as response:
                    return json.load(response)
            try:
                with self.assertRaises(HTTPError) as err:
                    api.final_answer(send,self.q)
                with err.exception as response:
                    self.assertEqual(response.code,422)
                    self.assertNotIn('rows',json.load(response))
            finally:
                svc.shutdown()
                t.join()
