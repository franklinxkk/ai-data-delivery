"""A distinct event custodian is required even when every other copy agrees."""
from contextlib import closing
from copy import deepcopy
import sqlite3
import unittest

from test_field_delivery import card, JAN, SALES, read, write
import test_field_finality as fixture
from test_field_finality import digest


class EventAnchor(unittest.TestCase):
    for name in ('field','freeze','evaluate','publish','ask','path','update'):
        locals()[name]=getattr(fixture.FieldFinality,name)

    def setUp(self):
        fixture.FieldFinality.setUp(self)
        model=read(self.root/'交付.json')
        model['cards'][0].update(recheck=dict(origins=['issuer','partner'],anchor='event_log'))
        self.app=self.root/'事件核对'
        self.built=self.field('pack','--file',write(self.root/'带事件.json',model),'--dest',self.app)
        binding=self.built['bindings']['sales@v1']
        self.receipt['approved']['sales']=binding
        self.seal['binding']=binding
        self.record['binding']=binding
        self.prepare()

    def prepare(self):
        self.freeze()
        for key,control in self.proof.items():
            self.trace[key]['primary']=self.path(key,control)
        for rec in self.record,self.seal:rec['snapshot']=self.receipt['snapshot']
        self.update()
        tickets=self.field('orders','--app',self.app,'--month',JAN,'--batch',self.batch)
        self.assertEqual([t['origin'] for t in tickets],['issuer','partner','event_log'])
        self.docs={}
        for ticket in tickets:
            source=ticket['origin']
            proof=deepcopy(self.witness)
            proof['source']=source
            if source=='event_log':
                # Independent event records, in different column and row order.
                proof['lines']['sales']=dict(columns=['posted','id','amount'],
                      rows=[['2026-01-31','S12',300],['2026-02-01','S13',1600],['2026-01-01','S11',1200]])
            rec=self.path('sales',proof)
            for k in ('nodes','checks'):
                rec[k][1].update(origin=source,ref=k+source,channel=source+k)
            self.docs[source]=dict(status='issued',ref='case-'+source,ticket=ticket,document=proof,trace=rec)
        self.sync()

    def sync(self):
        write(self.batch/'originals.json',dict(sales=self.docs))

    def assert_paused(self,code):
        self.sync()
        result,other=self.evaluate(self.q)
        self.assertEqual((result['status'],other['value']),('HOLD',90))
        self.assertNotIn('value',result)
        self.assertEqual(result['issues'][0]['code'],code)
        return result

    def test_agreeing_contamination_and_offsetting_errors(self):
        for first,second in [(1300,300),(1300,200)]:
            with self.subTest(first=first,second=second):
                with closing(sqlite3.connect(self.db)) as db, db:
                    db.executemany('UPDATE sales SET amount=? WHERE id=?',[(first,'S11'),(second,'S12')])
                for p in (self.proof['sales'],self.witness):
                    rows=p['lines']['sales']['rows']
                    rows[0][1],rows[1][1]=first,second
                self.proof['sales']['expected']['value']=first+second
                self.prepare()
                result=self.assert_paused('line_mismatch')
                self.assertTrue(all(x['verified'] for x in result['checks'][:-1]))
                self.assertFalse(result['checks'][-1]['verified'])
                self.assertEqual({(x['owner'],x['channel'],x['field'],x['key']['id']) for x in result['issues']},
                                 {('event_log','anchor','amount',k) for k in
                                  (['S11','S12'] if second==200 else ['S11'])})
        rel,g=self.publish('PARTIAL')
        a,b=self.ask(rel,g,self.q)
        self.assertNotIn('value',a)
        self.assertNotIn('S11',str(a))
        self.assertEqual(b['value'],90)

    def test_valid_backup_issuance_and_current_recall(self):
        self.trace['sales']['primary']['checks'][-1]['origin']='other'
        alt=dict(self.proof['sales'],source='spare')
        self.trace['sales']['reserve']=self.path('sales',alt)
        write(self.batch/'reserve.json',dict(sales=alt))
        self.update()
        self.docs['issuer']=dict(status='timeout')
        self.sync()
        rel,g=self.publish('CHECKED')
        g['seals']=dict(sales=digest(self.seal))
        live={k:digest(doc) for k,doc in self.docs.items() if doc['status']=='issued'}
        g['confirmations']={'sales':live}
        a,b=self.ask(rel,g,self.q,portable=True)
        self.assertEqual((a['channel'],a['value'],b['value']),('reserve',1500,90))
        self.batch.rename(self.root/'移交归档')
        event=live.pop('event_log')
        a,b=self.ask(rel,g,self.q,portable=True)
        self.assertEqual((a['status'],b['value']),('HOLD',90))
        self.assertNotIn('value',a)
        live['event_log']=digest({'new':'revision'})
        self.assertEqual(self.ask(rel,g,self.q,portable=True)[0]['status'],'HOLD')
        live['event_log']=event
        self.assertEqual(self.ask(rel,g,self.q,portable=True)[0]['value'],1500)

    def test_unavailable_mixed_and_stale(self):
        self.docs['ISSUER']={'status':'withdrawn'}
        self.assert_paused('pull_scope')
        del self.docs['ISSUER']
        self.docs['partner']['ref']='CASE-ISSUER'
        self.assert_paused('pull_repeat')
        self.docs['partner']['ref']='case-partner'
        event=self.docs.pop('event_log')
        self.assert_paused('anchor_unavailable')
        self.docs['event_log']={'status':'timeout'}
        self.assert_paused('anchor_unavailable')
        self.docs['event_log']=deepcopy(event)
        self.docs['event_log']['ticket']['batch']='stale'
        self.assert_paused('anchor_scope')
        self.docs['event_log']=event
        for malformed in ([],{},None,{'status':'timeout','document':{'state':'withdrawn'}}):
            self.docs['issuer']=malformed
            self.assert_paused('pull_scope')
        self.docs['issuer']={'status':'timeout'}
        self.docs['partner']={'status':'unavailable'}
        self.assert_paused('pull_unavailable')

    def test_same_source_or_reviewer_is_not_independent(self):
        event=self.docs['event_log']
        event['trace']['checks'][-1]['channel']='issuERchecks'
        self.assert_paused('origin_repeat')
        event['trace']['checks'][-1]['channel']='event_logchecks'
        event['trace']['nodes'][-1]['channel']='channeldb'
        self.assert_paused('origin_repeat')
        event['trace']['nodes'][-1]['channel']='event_lognodes'
        event['ref']='CASE-PARTNER'
        self.assert_paused('anchor_repeat')
        event['ref']='event_ref'
        event['document']['source']='partner'
        event['trace']['proof_hash']=digest(event['document'])
        self.assert_paused('anchor_scope')

    def test_external_collector_and_archive_cannot_reuse_ledger(self):
        # An honest second issuer and independent event log do not cure
        # a false assertion of independent custody by a different channel.
        for record in (self.docs['issuer']['trace'],self.record):
            for where,column,bad in [('nodes','channel','CHANNELdb'),('checks','ref','checkdb')]:
                with self.subTest(where=where,column=column):
                    row=record[where][-1]
                    original=row[column]
                    row[column]=bad
                    self.update()
                    self.assert_paused('origin_repeat')
                    row[column]=original
        self.update()
        self.sync()
        self.assertEqual(self.evaluate(self.q)[0]['value'],1500)

    def test_configuration_alias_and_handoff_downgrade(self):
        model=read(self.root/'带事件.json')
        for origin in ['ISSUER','ｖａｕｌｔ','CLOSE_TEAM','unknown']:
            model['cards'][0]['recheck']['anchor']=origin
            self.field('pack','--file',write(self.root/'无效.json',model),'--dest',self.root/'冲突',rc=2)
        revision=dict(card('sales',SALES,3),replaces='v1')
        change=dict(project='stores',base=self.built['revision'],cards=[revision])
        self.field('pack','--file',write(self.root/'修订.json',change),'--prior',self.app,
                   '--dest',self.root/'意外降级',rc=2)
