"""The same receipt table supports both a closing balance and a complete audit."""
import copy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts import ontology as o


JAN, FEB, MAR = MONTHS = ['2026-01','2026-02','2026-03']


class PopulationTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            [1,'a',1,'2026-01-31','2026-02-04',4],
            [2,'b',1,'2026-02-21','2026-03-05',3],
            [3,'b',1,'2026-02-21','2026-03-05',3],
            [4,'b',2,'2026-02-21','2026-03-06',8],
            [5,'c',1,'2026-03-01','2026-03-03',7]]
        self.assets = dict(project='desk',title='Receipts',relations=[],objects=[
            dict(id='slips',name='Arrival log',key='seq',rows=self.rows,
                 columns=['seq','item','rev','day','received','qty'])],documents=[
            dict(id='terms',title='Terms',month=JAN,text='Use day 5',version='1',kind='policy'),
            dict(id='ledger',title='Ledger',month=JAN,text='Sales log',version='1',kind='original')])
        self.close = dict(id='settlement',name='Pay',description='Latest eligible line',sources=['ledger'],
            depends=['slips'],population={'slips':'cutoff'},grain=['item'],independent='closeBook',
            fields={'item':'Item','qty':'Units'},sql="""
            SELECT item,qty FROM (SELECT *,row_number() OVER
            (PARTITION BY item ORDER BY rev DESC, seq) AS pos FROM slips) WHERE pos=1""")
        self.audit = dict(id='audit',name='Log',description='Every receipt including resends',
            sources=['ledger'],depends=['slips'],population={'slips':'all'},grain=['seq'],independent='inbox',
            fields={'seq':'Arrival','item':'Item'},sql='SELECT seq,item FROM slips ORDER BY seq')
        self.f = dict(project='desk',delivery='reviewed',conflicts='isolate',
            parameters={'close_day':[dict(since=JAN,source='terms',value=5)]},
            evidence={'slips':dict(key=['item'],revision='rev',values=['day','qty'],
                calendar=dict(table='slips',on={'seq':'seq'},date='day'),
                received='received',cutoff='close_day')},
            nodes=[self.close,self.audit,dict(id='counts',name='Log size',description='Count every receipt',
                depends=['audit'],sources=['ledger'],grain=['item'],fields={'item':'Item','n':'Receipts'},
                sql='SELECT item,count(*) AS n FROM audit GROUP BY item')])

    def test_siblings_share_storage_not_population_or_cutoff_citations(self):
        result = o.materialize(self.f,self.assets,FEB)
        self.assertEqual(result['settlement']['rows'],[['b',3]])
        self.assertEqual(result['audit']['rows'],[[2,'b'],[3,'b'],[4,'b']])
        self.assertEqual(result['counts']['rows'],[['b',3]])
        self.assertEqual(result['settlement']['sources'],['ledger','terms'])
        self.assertEqual(result['counts']['sources'],['ledger'])
        self.assertEqual(o.populations(self.f)['counts'],{'slips':'all'})
        self.f['nodes'] = [self.audit,self.close,self.f['nodes'][2]]
        self.assertEqual(result,o.materialize(self.f,self.assets,FEB))
        for k in result:
            self.assertEqual(result[k],o.materialize(self.f,self.assets,FEB,k)[k])

    def test_cutoff_change_stays_local_and_export_roundtrips(self):
        original = o.publish(self.f,self.assets,MONTHS)
        change = dict(id='extra',title='Extension',text='Allow day 6',month=FEB,version='1',kind='policy')
        updated,m,impact = o.amend(original,self.assets,change,'close_day',6,[],until=FEB)
        self.assertEqual(impact['affected'],['settlement'])
        self.assertEqual(impact['replayed'],{JAN:[],FEB:['settlement'],MAR:[]})
        self.assertEqual(o.materialize(m['form'],updated,FEB)['settlement']['rows'],[['b',8]])
        self.assertEqual(o.lineage(m['form'],FEB)['counts']['parameters'],{})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'agent'
            o.deliver(m,updated,path)
            saved = o.read(path/'model.json')
            o.verify(saved,updated)
            self.assertEqual(o.populations(saved['form']),o.populations(self.f))
            saved['form']['nodes'][1]['population']['slips']='cutoff'
            with self.assertRaisesRegex(ValueError,'changed model'):
                o.verify(saved,updated)

    def test_audit_that_references_cutoff_still_needs_its_policy(self):
        self.audit['requires']={':close_day':'policy'}
        with self.assertRaisesRegex(ValueError,'invalid evidence requirement'):
            o.publish(self.f,self.assets,MONTHS)
        self.audit['sql']='SELECT seq,item,:close_day AS active_day FROM slips'
        self.audit['fields']['active_day']='Closing day used for classification'
        data=o.materialize(self.f,self.assets,FEB)
        self.assertEqual(len(data['audit']['rows']),3)
        self.assertEqual(data['counts']['sources'],['ledger','terms'])
        self.assertIn('close_day',o.lineage(self.f,FEB)['audit']['parameters'])

    def test_conflict_respects_both_populations_and_downstream_holds(self):
        self.rows.append([6,'b',2,'2026-02-21','2026-03-06',12])
        m = o.publish(self.f,self.assets,MONTHS)
        self.assertEqual(set(m['holds'][FEB]),{'audit','counts'})
        self.assertEqual(m['holds'][FEB]['counts']['slips'][0]['population'],'all')
        self.assertEqual(o.materialize(self.f,self.assets,FEB)['settlement']['rows'],[['b',3]])
        self.assertFalse(m['holds'][MAR])
        with self.assertRaisesRegex(ValueError,'conflicting'):
            o.materialize(self.f,self.assets,FEB,'counts')
        with self.assertRaisesRegex(ValueError,'conflicting'):
            o.publish(dict(self.f,conflicts='stop'),self.assets,MONTHS)
        # A later revision in the audit must not erase a conflict at closing.
        self.rows.pop()
        self.rows[2][-1]=99
        self.assertEqual(set(o.conflicts(self.f,self.assets,FEB)),{'settlement'})
        self.rows[3][-2]='2026-03-05'
        self.assertFalse(o.conflicts(self.f,self.assets,FEB))

    def test_mixed_node_and_link_must_each_be_reviewed(self):
        mixed = dict(id='joined',name='Both',description='Closed quantity and all arrivals',
            grain=['item'],fields={'item':'Item','qty':'Closed quantity','n':'Arrivals'},
            sources=['ledger'],depends=['settlement','counts'],
            sql='SELECT a.item,a.qty,c.n FROM settlement a JOIN counts c ON a.item=c.item')
        self.f['nodes'].append(mixed)
        report=o.review_populations(self.f,self.assets)
        self.assertEqual(report['node_reviews'][0]['tables'],['slips'])
        self.assertFalse(report['link_reviews'])
        with self.assertRaisesRegex(ValueError,'combined populations joined'):
            o.publish(self.f,self.assets,MONTHS)
        mixed['combine']=['slips']
        edge = dict(id='paid',name='Matched settlement',left='counts',right='settlement',on={'item':'item'})
        self.f['links']=[edge]
        report=o.review_populations(self.f,self.assets)
        self.assertEqual(report['link_reviews'][0]['id'],'paid')
        self.assertFalse(report['node_reviews'])
        with self.assertRaisesRegex(ValueError,'combined populations paid'):
            o.publish(self.f,self.assets,MONTHS)
        edge['combine']=['slips']
        m = o.publish(self.f,self.assets,MONTHS)
        self.assertEqual(o.populations(m['form'])['joined'],{'slips':'mixed'})
        self.assertEqual(o.materialize(self.f,self.assets,FEB)['joined']['rows'],[['b',3,3]])
        self.rows.append([6,'b',2,'2026-02-21','2026-03-06',12])
        self.assertIn('joined',o.conflicts(self.f,self.assets,FEB))
        self.assertNotIn('settlement',o.conflicts(self.f,self.assets,FEB))

    def test_legacy_default_and_review_command(self):
        self.close.pop('population')
        self.audit.pop('population')
        self.close.pop('independent')
        self.audit.pop('independent')
        with self.assertRaisesRegex(ValueError,'unconfirmed population'):
            o.publish(self.f,self.assets,MONTHS)
        self.f.pop('delivery')
        self.audit['sql']='SELECT seq,item FROM slips WHERE day>=:start AND day<:end ORDER BY seq'
        before = o.materialize(self.f,self.assets,FEB)
        self.assertEqual(before['audit']['rows'],[[2,'b'],[3,'b']])
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)
            o.create(path/'a.json',self.assets)
            o.create(path/'f.json',self.f)
            subprocess.run([sys.executable,'-B',str(Path(o.__file__).resolve()),'review','a.json','r.json',
                            '--form','f.json'],cwd=path,check=True,timeout=15)
            report = o.read(path/'r.json')
            self.assertEqual(report['snapshot'],o.digest(self.assets))
            self.assertEqual(report['gaps'][0]['nodes'],['settlement','audit'])
            self.assertEqual(report['gaps'][0]['reason'],'shared_receipt_table')

    def test_formal_model_without_any_checkpoint_cannot_be_delivered(self):
        self.close.pop('independent')
        self.audit.pop('independent')
        with self.assertRaisesRegex(ValueError,'independent checkpoint'):
            o.publish(self.f,self.assets,MONTHS)
        self.close['independent']='closeBook'
        self.assertTrue(o.publish(self.f,self.assets,MONTHS)['results'][FEB])

    def test_event_calendar_before_sql_can_reference_a_parent_table(self):
        self.assets['objects'].append(dict(id='events',name='Events',key='code',columns=['code','date'],
            rows=[['a','2026-01-02'],['b','2026-02-28'],['c','2026-03-07']]))
        spec = self.f['evidence']['slips']
        spec['calendar']=dict(table='events',on={'item':'code'},date='date')
        self.rows[1][3] = self.rows[2][3] = '2026-01-12'
        self.assertEqual(o.materialize(self.f,self.assets,FEB)['counts']['rows'],[['b',3]])
        self.assertEqual(o.materialize(self.f,self.assets,JAN)['counts']['rows'],[['a',1]])

    def test_typo_relabeling_and_anonymous_checks_fail_before_export(self):
        for index,change in [(0,dict(population={'slips':'al'})),(1,dict(population={'wrong':'all'})),
                             (2,dict(population={'slips':'cutoff'})),(0,dict(combine=['slips'])),
                             (0,dict(independent='desk',grain=[])),(0,dict(independent='bad name'))]:
            form = copy.deepcopy(self.f)
            form['nodes'][index].update(change)
            with self.subTest(change=change),self.assertRaises(ValueError):
                o.publish(form,self.assets,MONTHS)
        self.close['independent']='desk'
        self.audit['independent']='DESK'
        with self.assertRaisesRegex(ValueError,'duplicate independent'):
            o.publish(self.f,self.assets,MONTHS)
        with self.assertRaisesRegex(ValueError,'unsupported delivery'):
            o.publish(dict(self.f,delivery='raw'),self.assets,MONTHS)
