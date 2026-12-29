import time
import unittest
from copy import deepcopy
from examples.ontology.intent import setup,MONTH
from scripts import onsite as s, onsite_roles as roles


class FieldRole(unittest.TestCase):
    def setUp(self):
        m,a,g,p=setup()
        self.a,self.g,self.p=a,g,p
        f=m['form']
        spec=f['assurance']
        spec['intent']['dimensions']['seq']=dict(terms=['回执号'],values={})
        spec['concepts'][0]['groups'].append('seq')
        self.tasks=[dict(id='byKey',role='desk',need='按回执号独立查询',concept='allSlips',
                         group=['seq'],filters=[],lookup='seq'),
                    dict(id='byCutoff',role='supervisor',need='看按期总量',concept='inTime',
                         group=[],filters=[]),
                    dict(id='pending',role='desk',need='已退件',hold='没有原件',owner='收件人',next='调档')]
        self.f=f
        b=self.b=s.propose(a,f,[MONTH],tasks=self.tasks)
        pin=self.pin=s.fingerprint(b)
        m=s.reopen(b,pin,a)
        g.update(revision=m['revision'],contract=m['calibration'])
        g['origins']['revision']=m['revision']
        for k,months in p.items():
            for month,holders in months.items():
                for h,packet in holders.items():
                    packet['revision']=m['revision']
                    g['origins']['scopes'][k][month]['holders'][h]['digest']=s.o.digest(packet)
        q=self.q=dict(g['task']['request'],group=['seq'],order=[['seq','asc']])
        g['task'].update(question='2026年2月回执号2的全部回执有几份？',request=q)
        g['reading']=s.api.bind_reading(g,dict(g['reading']['scope'],group=['seq'],shape='grouped'))
        self.rule=dict(task=g['task'],subject='clerk',role='desk',task_id='byKey',enabled=True,
                       expires=time.time()+60,key=2,private_group_authorized=True,
                       decision=pin,revision=m['revision'])
        self.send=lambda req:s.api.answer(m,a,g,req,p)

    def serve(self):
        return roles.serve(self.b,self.pin,self.a,lambda:self.rule,self.send,self.q)

    def test_scoped(self):
        out=self.serve()
        self.assertEqual(out['rows'],[[2,1]])
        self.assertFalse(set(out)&{'receipt','evidence','population'})
        case=dict(task_id='byKey',request=self.q,basis='independent receiver',columns=['seq','received'],rows=[[2,1]])
        def check():
            return roles.accept_tasks(self.b,self.pin,self.a,[case],lambda *a:(lambda:self.rule,self.send))
        self.assertEqual(check()['unverified'],['byCutoff','pending'])
        case['rows']=[[2,3]]
        self.assertRaises(ValueError,check)

    def test_scope_and_current_authority(self):
        for k,v in [('key',1),('enabled',False),('task_id','pending'),('role','other'),
                    ('subject','another'),('private_group_authorized',False),('expires',0),('decision','stale')]:
            with self.subTest(k=k):
                original=self.rule[k]
                self.rule[k]=v
                self.assertRaises(ValueError,self.serve)
                self.rule[k]=original
        initial=self.send
        def revoke(q):
            answer=initial(q)
            if q['op']=='finalize':
                self.rule['key']=1
            return answer
        self.send=revoke
        self.assertRaises(ValueError,self.serve)

    def test_ambiguous_target(self):
        self.rule['task']['question']='2026年2月回执号2和回执号1的全部回执'
        with self.assertRaisesRegex(ValueError,'confirm the authorized subject'):
            self.serve()

    def test_impossible_promise_and_dictionary(self):
        for field,v in [('filters',['seq']),('group',['event']),('concept','unknown')]:
            task=dict(self.tasks[0],**{field:v})
            self.assertRaises(ValueError,s.propose,self.a,self.f,[MONTH],tasks=[task])
        self.f['assurance']['intent']['dimensions']['seq']['values']={'2':[]}
        self.assertRaises(ValueError,s.propose,self.a,self.f,[MONTH])

    def test_receipt_and_source(self):
        self.p.clear()
        self.assertRaises(ValueError,self.serve)
        self.assertRaises(ValueError,s.propose,self.a,self.f,[MONTH],checks=[])
        self.assertIn('按回执号',s.summary(s.review(self.b,s.reopen(self.b,self.pin,self.a))))

    def test_integrity_reopen(self):
        a=deepcopy(self.a)
        a['objects'].append(dict(id='orders',name='order',columns=['car','n'],key='car',
                              rows=[['V1',2],['V2',1]]))
        a['relations'].append(dict(left='slips',leftKey='event',right='orders',rightKey='car'))
        f=deepcopy(self.f)
        f['assurance']['trials'][0]['rows']['orders']=[['test',2]]
        check=dict(parent='orders',child='slips',foreign_key='event',count='n')
        b=s.propose(a,f,[MONTH],checks=[check])
        a['objects'][0]['rows'].pop()
        with self.assertRaisesRegex(ValueError,'integrity check'):
            s.reopen(b,s.fingerprint(b),a)

