"""Independent custody is replayed through portable batch and public command paths."""
import copy
import hashlib
from pathlib import Path
import sys
import time
import unittest

import test_field_qualification as fixture
from test_field_delivery import read, write, question, card, SALES, REFUNDS, JAN, FEB

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import field_recheck


class Registry(unittest.TestCase):
    field=fixture.Qualification.field
    freeze=fixture.Qualification.freeze
    path=fixture.Qualification.path

    def setUp(self):
        fixture.Qualification.setUp(self)
        form=read(self.root/'模型.json')
        form['cards'][0]['registry']={'origins':['vault','branch']}
        self.app=self.root/'核验'
        self.built=self.field('pack','--file',write(self.root/'核验.json',form),'--dest',self.app)
        self.receipt['approved']['sales']=self.built['bindings']['sales@v1']
        self.freeze()
        self.trace['sales']['primary']=self.path('sales',self.proof['sales'])
        write(self.batch/'trace.json',self.trace)
        self.reg=self.root/'外部登记'
        self.reg.mkdir()
        self.tickets={t['origin']:t for t in self.field('orders','--app',self.app,'--batch',self.batch,
                                                         '--month',JAN,portable=True)}
        self.assertEqual(set(self.tickets),{'branch','vault'})
        self.assertTrue(all(t['kind']=='registry' and 'expected' not in t for t in self.tickets.values()))
        self.entries={'vault':{'status':'timeout'}}
        self.source={'project':'stores','batch':'Q1','month':JAN,'revision':'v1','capability':'sales',
                     'lines':{'sales':dict(columns=['id','posted','amount'],
                     rows=[['S12','2026-01-31',300],['S11','2026-01-01',1200],['S13','2026-02-01',1600]])}}
        self.issue('branch')
        self.questions=[question(SALES),question(REFUNDS)]
        self.rel=self.root/'交付'

    def issue(self,issuer,*,conflict=False,recycle=False):
        document=dict(copy.deepcopy(self.source),source=issuer)
        if conflict:
            rows=document['lines']['sales']['rows']
            rows[0][-1]+=10
            rows[1][-1]-=10
        trace=self.path('sales',document)
        for role in ('nodes','checks'):
            trace[role][1].update(origin=issuer,ref=role+issuer,channel=issuer+role)
        if recycle:trace['nodes'][1]['channel']='channelpaper'
        p=write(self.reg/'new.json',dict(document=document,trace=trace))
        digest=hashlib.sha256(p.read_bytes()).hexdigest()
        (self.reg/(digest+'.json')).write_bytes(p.read_bytes())
        self.entries[issuer]=dict(status='issued',ticket=self.tickets[issuer],ref='R-'+issuer,
                                  expires=time.time()+120,digest=digest)
        self.sync()

    def sync(self):
        write(self.reg/'index.json',dict(sales=self.entries))

    def run_batch(self,registered=True):
        return self.field('run','--app',self.app,'--batch',self.batch,'--request',
                          write(self.root/'q.json',self.questions),*(['--registry',self.reg] if registered else []))

    def publish(self):
        r=self.field('certify','--app',self.app,'--month',JAN,'--batch',self.batch,
                     '--registry',self.reg,'--dest',self.rel,portable=True)
        self.grant=dict(project='stores',batch='Q1',month=JAN,revision=r['revision'],allow=['sales','refunds'])
        return r

    def ask(self,registered=True,dispatch=False):
        q=self.questions
        if dispatch:
            objects=[dict(id=k,key='id',columns=['id','amount','posted']) for k in self.grant['allow']]
            metrics=[dict(id=k,name=n,revision='v1',unit='元',since=JAN) for k,n in [('sales','销售额'),('refunds','退款额')]]
            cat=dict(project='stores',objects=objects,relations=[],metrics=metrics)
            view=self.field('portal','--app',self.app,'--month',JAN,'--file',write(self.root/'cat.json',cat))
            self.grant['published']={m['id']:m for m in view['metrics']}
            q=dict(question=SALES+'，'+REFUNDS,month=JAN,segments=[
                dict(text=SALES+'，',votes=['sales','sales']),dict(text=REFUNDS,votes=['refunds','refunds'])])
        return self.field('dispatch' if dispatch else 'ask','--app',self.app,'--release',self.rel,
                          '--grant',write(self.root/'auth.json',self.grant),'--request',write(self.root/'q.json',q),
                          *(['--registry',self.reg] if registered else []),portable=True)

    def isolated(self,answers):
        a,b=answers
        self.assertEqual((a['status'],b['value']),('HOLD',90))
        self.assertNotIn('value',a)
        return a

    def test_backup_reopens_without_batch_but_cannot_outlive_revocation(self):
        self.isolated(self.run_batch(False))
        self.assertEqual(self.publish()['status'],'CHECKED')
        self.batch.rename(self.root/'不交付')
        self.isolated(self.ask(False))
        for dispatch in (False,True):
            good=self.ask(dispatch=dispatch)
            self.assertEqual([x['value'] for x in good],[1500,90])
            self.assertNotIn('S11',str(good))
        self.entries['branch']['status']='revoked'
        self.sync()
        self.isolated(self.ask())
        self.isolated(self.ask(dispatch=True))

    def test_equal_total_and_conflicting_verified_detail_do_not_pass(self):
        self.issue('vault',conflict=True)
        a=self.isolated(self.run_batch())
        self.assertEqual({i['key']['id'] for i in a['issues']},{'S11','S12'})
        self.assertEqual(self.publish()['status'],'PARTIAL')
        self.isolated(self.ask())

    def test_index_revocation_during_document_read_never_creates_a_seal(self):
        def withdraw(origin,record):
            self.entries[origin]['status']='revoked'
            self.sync()
        with self.assertRaisesRegex(ValueError,'回读期间'):
            field_recheck._registry_records(self.reg,list(self.tickets.values()),self.batch,withdraw)
        self.isolated(self.run_batch())

    def test_counterfeit_holder_wrong_month_expiry_and_changed_document(self):
        self.issue('branch',recycle=True)
        a=self.isolated(self.run_batch())
        self.assertEqual(a['issues'][0]['code'],'origin_repeat')
        self.issue('branch')
        entry=self.entries['branch']
        entry['ticket']['month']=FEB
        self.sync()
        self.isolated(self.run_batch())
        entry['ticket']['month']=JAN
        entry['expires']=time.time()-1
        self.sync()
        self.isolated(self.run_batch())
        self.issue('branch')
        self.assertEqual(self.publish()['status'],'CHECKED')
        digest=self.entries['branch']['digest']
        (self.reg/(digest+'.json')).write_bytes(b'{}')
        self.isolated(self.ask())

    def test_protection_cannot_be_dropped_in_patch_or_supplied_by_question(self):
        c=card('sales',SALES,3)
        c['replaces']='v1'
        patch=dict(project='stores',base=self.built['revision'],cards=[c])
        self.field('pack','--file',write(self.root/'patch.json',patch),'--prior',self.app,
                   '--dest',self.root/'unsafe',rc=2)
        self.publish()
        self.questions[0]['registry']='forged'
        self.isolated(self.ask())
        del self.questions[0]['registry']
        self.grant['require_registry']=['refunds']
        a,b=self.ask()
        self.assertEqual((a['value'],b['status']),(1500,'HOLD'))


if __name__=='__main__':
    unittest.main()
