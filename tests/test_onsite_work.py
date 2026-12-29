import time
from copy import deepcopy
import unittest
from examples.ontology.intent import setup, MONTH
from scripts import onsite as site, onsite_work as w, onsite_roles as roles
from scripts import ontology as o, ontology_api as api


class Commissioned(unittest.TestCase):
    def setUp(self):
        old,a,g,p=setup()
        self.assets,self.g,self.pk=a,g,p
        f=old['form']
        spec=f['assurance']
        spec['intent']['dimensions']['seq']=dict(terms=['回执号','回执'],values={})
        spec['concepts'][0]['groups'].append('seq')
        tasks=[dict(id='one',role='desk',need='核一份',concept='allSlips',group=['seq'],filters=[],lookup='seq'),
               dict(id='roll',role='desk',need='分车辆统计',concept='allSlips',group=['event'],filters=[]),
               dict(id='all',role='desk',need='全部回执',concept='allSlips',group=[],filters=[])]
        work=dict(cues=dict(allSlips=['不分早晚','含迟到'],inTime=['按期到','赶上关账']),
                  facts=[dict(id='log',table='slips',state='event',include=['V1'],outside=['V2'],time='day',
                              concepts=['allSlips','inTime'],owner='登记人')])
        b=self.book=site.propose(a,f,[MONTH],tasks=tasks,work=work)
        pin=self.pin=site.fingerprint(b)
        m=site.reopen(b,pin,a)
        g.update(revision=m['revision'],contract=m['calibration'])
        g['origins']['revision']=m['revision']
        for key,months in p.items():
            for month,holders in months.items():
                for h,packet in holders.items():
                    packet['revision']=m['revision']
                    g['origins']['scopes'][key][month]['holders'][h]['digest']=o.digest(packet)
        self.ledger=dict(project=b['project'],fact='log',decision=pin,snapshot=m['schema']['snapshot'],complete=True,
                         expires=time.time()+90,rows=[[r[0],r[1],r[2] if r[1]=='V1' else None] for r in a['objects'][0]['rows']])
        self.configure('one','2026年2月那张2号回执合起来不分早晚有几份？')
    def configure(self,task,text):
        group=['event'] if task=='roll' else []
        self.proposal=dict(task=task,month=MONTH,where=[],group=group)
        self.g['task'].update(question=text,request=w.request(self.book,task,MONTH,[],group))
        self.rule=dict(role='desk',enabled=True,subject='clerk',revision=self.g['revision'],decision=self.pin,
                       task_id=task,expires=time.time()+90,task=self.g['task'],registers={'log':o.digest(self.ledger)})
        scope=dict(months=[MONTH],concepts=['allSlips'],group=group,where=[],shape='grouped' if group else 'total')
        if task=='one':
            self.rule.update(key=2,private_group_authorized=True)
            self.proposal['key']=2
            scope['key']=2
        self.g['reading']=api.bind_reading(self.g,scope)
    def inputs(self):
        return self.g,self.pk,{'log':self.ledger}
    def answer(self,ins=None):
        return w.serve(self.book,self.pin,self.assets,lambda:self.rule,ins or self.inputs,self.proposal)
    def test_single_and_reject_late(self):
        self.assertEqual(self.answer()['rows'],[[2,1]])
        for text in ('回执号1和回执号2','回执号12','回执号2赶上关账','排除回执号2','2号回执，按车辆分开','回执号2和另一单','另一个3号'):
            self.configure('one','2026年2月'+text)
            with self.subTest(text=text):
                self.assertRaises(ValueError,self.answer)
    def test_intent_counterexamples(self):
        self.configure('one','2026年2月回执号2这笔，不要分组，只给总数')
        self.assertEqual(self.answer()['rows'],[[2,1]])
        for question in ('除了2号回执，余下合计','不包括回执号2，余下合计','回执号2不计入合计'):
            self.configure('one','2026年2月'+question)
            self.assertRaises(ValueError,self.answer)
        w._contrast({},dict(a=['实占']),'两站分别实占了几分钟','a')
        self.configure('all','2026年2月不含迟到的有几份')
        self.assertRaises(ValueError,self.answer)
        for question in ('V1和V2分别收了几份，另外V3也要列出','按V1和V2以及V3分别统计'):
            self.configure('roll','2026年2月'+question)
            self.assertRaises(ValueError,self.answer)

    def test_partition(self):
        self.assertTrue(self.answer())
        self.ledger['rows'][0][2]=None
        self.rule['registers']['log']=o.digest(self.ledger)
        self.assertRaises(ValueError,self.answer)
        r=w.reconcile(self.book['work']['facts'][0],self.assets,self.ledger['rows'],[MONTH])
        self.assertEqual(r['issues'],[dict(key=1,field='day')])
        self.ledger['rows'].pop()
        self.rule['registers']['log']=o.digest(self.ledger)
        self.assertRaises(ValueError,self.answer)
    def test_full_enumeration(self):
        self.configure('roll','2026年2月V1和V2分别收了几份全部回执？')
        self.assertEqual(self.answer()['rows'],[['V1',2],['V2',1]])
        for text in ('V1分别','不含V1和V2分别','V1和V2合起来','V1或V2分别','V1和V2分别，不算V1'):
            self.configure('roll','2026年2月'+text+'收了几份？')
            with self.subTest(text=text):
                self.assertRaises(ValueError,self.answer)
    def test_refresh(self):
        for k in ['complete','decision','snapshot','expires']:
            saved=self.ledger[k]
            self.ledger[k]=0
            self.rule['registers']['log']=o.digest(self.ledger)
            self.assertRaises(ValueError,self.answer)
            self.ledger[k]=saved
        self.rule['registers']['log']=o.digest(self.ledger)
        calls=[]
        def revoked():
            if calls:self.ledger['rows'].pop()
            calls.append(True)
            return self.inputs()
        self.assertRaises(ValueError,self.answer,revoked)
        self.assertEqual(len(calls),2)
    def test_legacy_entry(self):
        self.assertRaises(ValueError,roles.serve,self.book,self.pin,self.assets,lambda:self.rule,None,self.g['task']['request'])
        self.g['reading']['scope']['key']=1
        self.assertRaises(ValueError,self.answer)
    def test_independent_acceptance(self):
        r=dict(id='Q1',subject='clerk',question=self.rule['task']['question'],basis='dispatch log A2',decision=self.pin,
               snapshot=self.ledger['snapshot'],task='one',proposal=self.proposal,columns=['seq','v'],rows=[[2,1]],alternative=[[2,2]])
        def check():
            return w.accept(self.book,self.pin,self.assets,'Q1',lambda _:r,lambda _:(lambda:self.rule,self.inputs))
        self.assertEqual(check()['task'],'one')
        r['alternative']=r['rows']
        self.assertRaises(ValueError,check)
        r['rows']=[[2,3]]
        self.assertRaises(ValueError,check)
