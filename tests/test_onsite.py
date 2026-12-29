import json
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from examples.ontology.intent import setup, MONTH
from scripts import onsite as s


class Commissioning(unittest.TestCase):
    def setUp(self):
        model,self.a,self.g,self.p=setup()
        self.f=model['form']
        self.b=s.propose(self.a,self.f,[MONTH])
        self.pin=s.fingerprint(self.b)
        self.a2=deepcopy(self.a)
        self.a2['documents'][0].update(version='2',text='Close on day four')
        self.trial=dict(month=MONTH, rows=dict(slips=[
            [1,'V1',MONTH+'-01','2026-03-04',1,3],
            [2,'V2',MONTH+'-01','2026-03-05',1,3],
            [3,'V2',MONTH+'-01','2026-03-06',1,3]]),
            expected=dict(allSlips=3,inTime=1))
        self.patch=dict(parameter='close_day',value=4,reason='第4天结算',source='rule',months=[MONTH],
            trial=self.trial,replacements=[dict(index=0,expected=dict(inTime=0))])

    def test_complete(self):
        out=s.correct(self.b,self.pin,self.a2,self.patch)
        m=s.reopen(out,s.fingerprint(out),self.a2)
        self.assertEqual(self.pin,s.fingerprint(self.b))
        self.assertEqual(m['prior'],self.pin)
        self.assertEqual(out['changes'][0]['nodes'],['book'])
        self.assertEqual(out['changes'][0]['before']['inTime'],2)
        self.assertIn('第4天',s.summary(s.review(out,m)))
        self.assertEqual(s.verify_deployment(out,s.fingerprint(out),self.a2,m),m['calibration'])
        self.assertRaises(ValueError,s.verify_deployment,out,s.fingerprint(out),self.a2,
                          s.reopen(self.b,self.pin,self.a))
        self.assertRaises(ValueError,s.reopen,out,self.pin,self.a2)
        self.assertRaises(ValueError,s.reopen,self.b,self.pin,self.a2)
        m['revision']='wrong'
        self.assertRaises(ValueError,s.verify_deployment,out,s.fingerprint(out),self.a2,m)

    def test_wrong_and_weak_example(self):
        bad=deepcopy(self.patch)
        bad['trial']['rows']['slips'][1][3]='2026-03-06'
        with self.assertRaisesRegex(ValueError,'same answer'):
            s.correct(self.b,self.pin,self.a2,bad)
        self.assertRaises(ValueError,s.correct,self.b,self.pin,self.a,self.patch)
        for kw in [dict(trial=None),dict(replacements=[]),dict(value=5),dict(source='absent'),
                   dict(months=['2027-01']),dict(policy_cell=dict(table='wrong',column='missing'))]:
            self.assertRaises(ValueError,s.correct,self.b,self.pin,self.a2,dict(self.patch,**kw))

    def test_drift(self):
        newer=deepcopy(self.a)
        newer['objects'][0]['rows'].append([77,'V3',MONTH+'-01','2026-03-05',1,3])
        with self.assertRaisesRegex(ValueError,'unregistered'):
            s.reopen(self.b,self.pin,newer)
        newer=deepcopy(self.a)
        newer['objects'][0]['fields']={'seq':'新含义'}
        self.assertRaises(ValueError,s.reopen,self.b,self.pin,newer)
        newer=deepcopy(self.a)
        newer['objects'][0]['rows'][0][-1]=42
        model=s.reopen(self.b,self.pin,newer)
        self.assertTrue(any(v['changed'] for v in s.review(self.b,model)['scope']))
        for kind in ['manual','inference','unclassified']:
            newer['documents'][0]['kind']=kind
            self.assertRaises(ValueError,s.propose,newer,self.f,[MONTH])

    def test_partial(self):
        holds=[dict(months=['2026-03'],issue='<iframe>[read](file)',next='补附件',owner='签发方')]
        b=s.propose(self.a,self.f,[MONTH,'2026-03'],holds)
        m=s.reopen(b,s.fingerprint(b),self.a)
        self.assertEqual(m['months'],[MONTH])
        card=s.summary(s.review(b,m))
        self.assertIn('签发方',card)
        self.assertNotIn('<iframe>',card)
        self.assertNotIn('[read]',card)
        self.assertRaises(ValueError,s.propose,self.a,self.f,['2026-03'],holds)

    def test_accept_real_api(self):
        m=s.reopen(self.b,self.pin,self.a)
        g=self.g
        g.update(revision=m['revision'],contract=m['calibration'])
        g['origins']['revision']=m['revision']
        for k,months in self.p.items():
            for month,holders in months.items():
                for h,packet in holders.items():
                    packet['revision']=m['revision']
                    g['origins']['scopes'][k][month]['holders'][h]['digest']=s.o.digest(packet)
        scope=g['reading']['scope']
        def call(text,columns=['received']):
            g['task']['question']=text
            g['reading']=s.api.bind_reading(g,scope)
            cases=[dict(request=g['task']['request'],columns=columns,rows=[[3]])]
            return s.accept(self.b,self.pin,self.a,lambda q:s.api.answer(m,self.a,g,q,self.p),cases)
        self.assertEqual(len(call('2026年2月的全部回执共几份？')['tested']),1)
        self.assertRaises(ValueError,call,'2026年1月的全部回执共几份？')
        self.assertRaises(ValueError,call,'2026年2月的全部回执共几份？',['bad'])
        g['withdrawn']=['rule']
        self.assertRaises(ValueError,call,'2026年2月的全部回执共几份？')

    def test_cli(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td)
            a,f,b=(d/x for x in ('a.json','f.json','第一 版'))
            s.o.create(a,self.a)
            s.o.create(f,self.f)
            s.main(['draft',str(a),str(b),'--form',str(f),'--months',MONTH])
            self.assertFalse((b/'runtime').exists())
            args=['reopen',str(a),str(d/'result'),'--book',str(b/'decision.json'),'--pin']
            self.assertRaises(ValueError,s.main,args+['bad'])
            self.assertFalse((d/'result').exists())
            s.main(args+[self.pin])
            self.assertTrue((d/'result/runtime/model.json').exists())
            self.assertRaises(ValueError,s.main,args+[self.pin])
            dup=d/'repeat'
            dup.write_text('{"id": 0,"id": 1}',encoding='utf8')
            self.assertRaises(ValueError,s.read,dup)

