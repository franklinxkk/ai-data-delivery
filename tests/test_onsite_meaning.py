import time
import unittest
from copy import deepcopy
from scripts import onsite, onsite_acceptance as ac, onsite_meaning as m, ontology as o
from examples.ontology.intent import MONTH


class Meaning(unittest.TestCase):
    def setUp(self):
        from test_onsite_acceptance import Acceptance
        base=Acceptance()
        base.setUp()
        self.c=c=base.c
        b=c.book
        uses=[dict(concept='allSlips',when=['柜台','工时'],unless=['考核'],example='柜台登记工时',contrast='考核及时办理'),
              dict(concept='inTime',when=['考核'],unless=['绩效'],example='用于及时率考核',contrast='估算收件工作量')]
        c.book=onsite.propose(c.assets,b['form'],[MONTH],tasks=b['tasks'],work=dict(b['work'],mode='continuity',uses=uses))
        c.pin=onsite.fingerprint(c.book)
        self.model=onsite.reopen(c.book,c.pin,c.assets)
        c.ledger['decision']=c.pin
        self.d=dict(base.record['effects'])
        self.d.update({'柜台登记工时':['same'],'考核及时办理':['up'],'用于及时率考核':['up'],'估算收件工作量':['same']})
        self.change=dict(before=None,after='inTime',word='限期办结',source='客户原单12',reason='截止日内',months=[MONTH])
        self.activate(self.issue(None,[]))

    def issue(self,prior,events):
        c=self.c
        current=o.digest(prior) if prior else None
        plan=m.prepare(c.book,c.pin,prior,current,events)
        answers={k:{p:self.d[k] for p in periods} for k,periods in plan['sheet']['items'].items()}
        self.record=dict(basis=plan['basis'],holder='customer',effects=answers)
        return m.seal(c.book,c.pin,c.assets,self.record,prior,current,events)

    def activate(self,reg,q='2026年2月估算柜台的工时，收到几份？'):
        c=self.c
        self.reg=reg
        c.configure('all',q)
        h=o.digest(reg)
        c.rule.update(meanings=reg,meaning_head=h,admission=m.admit(c.book,c.pin,c.assets,reg,h),
            review=dict(expires=time.time()+120,binding=ac.binding(c.book,c.pin,self.model,c.rule['task'],'desk'),
                        goal=dict(c.proposal,concept='allSlips')))

    def test_customer_terms_survive_reload_and_withdrawal(self):
        import json
        c=self.c
        self.d['限期办结']=['up']
        first=self.issue(self.reg,[self.change])
        later=self.issue(json.loads(json.dumps(first)),[])
        self.activate(later,'2026年2月限期办结的回执几份？')
        self.assertRaisesRegex(ValueError,'original purpose',c.answer)
        with self.assertRaises(ValueError):
            m.prepare(c.book,c.pin,first,o.digest(later))
        revoked=self.issue(later,[dict(self.change,before='inTime',after=None)])
        self.activate(revoked,'2026年2月限期办结的回执几份？')
        self.assertRaisesRegex(ValueError,'retired',c.answer)
        self.activate(revoked)
        self.assertEqual(c.answer()['rows'],[[3]])
        self.d['限期办结']=['same']
        rebound=self.issue(revoked,[dict(self.change,after='allSlips')])
        self.activate(rebound,'2026年2月限期办结的回执几份？')
        self.assertEqual(c.answer()['rows'],[[3]])
        self.assertEqual(m.guide(c.book,c.pin,rebound,o.digest(rebound),'desk',MONTH)['限期办结'],'allSlips')
        self.assertRaises(ValueError,m.guide,c.book,c.pin,rebound,o.digest(rebound),'other',MONTH)

    def test_independent_of_plan_and_reader(self):
        c=self.c
        self.assertEqual(c.answer()['rows'],[[3]])
        for text in ('做专项考核用的有几份？','不用给柜台估工时，考核有几份？'):
            self.activate(self.reg,'2026年2月'+text)
            self.assertRaisesRegex(ValueError,'original purpose',c.answer)
        self.activate(self.reg,'2026年2月总共收到几份？')
        self.assertIsNone(c.answer()['purpose']['purpose']['owner'])
        self.assertRaises(ValueError,ac.admit,c.book,c.pin,c.assets,self.record)

    def test_failures_do_not_change_history(self):
        c=self.c
        head=o.digest(self.reg)
        for change in [dict(self.change,before='other'),dict(self.change,months=['2029-03']),
                       dict(self.change,source=''),dict(self.change,word='含迟到')]:
            self.assertRaises(ValueError,m.prepare,c.book,c.pin,self.reg,head,[change])
        self.d['限期办结']=['same']
        self.assertRaises(ValueError,self.issue,self.reg,[self.change])
        self.assertEqual(o.digest(self.reg),head)
        rogue=deepcopy(self.reg)
        rogue['project']='other'
        self.assertRaises(ValueError,m.admit,c.book,c.pin,c.assets,rogue,o.digest(rogue))
        self.assertRaises(ValueError,m.seal,c.book,c.pin,c.assets,self.record,self.reg,head,[])
        self.assertRaises(ValueError,m.inspect,self.reg,'文'*4097,MONTH)

    def test_host_selected_use(self):
        c=self.c
        self.activate(self.reg,'2026年2月收到几份？')
        for k,x in self.reg['uses'].items():
            c.rule['origin_use']=dict(use=k,expires=time.time()+120,
                binding=m.origin_binding(o.digest(self.reg),c.rule['admission']['snapshot'],c.rule['task'],'desk',MONTH,k))
            if x['concept']=='allSlips':
                self.assertEqual(c.answer()['rows'],[[3]])
            else:self.assertRaisesRegex(ValueError,'workflow',c.answer)
            c.rule['origin_use']['binding']='stale'
            self.assertRaises(ValueError,c.answer)

    def test_live_changes_no_delegated_write(self):
        c=self.c
        def changed():
            c.rule['meaning_head']='withdrawn'
            return c.inputs()
        self.assertRaises(ValueError,c.answer,changed)
        self.activate(self.reg)
        c.proposal['meaning_head']=c.rule['meaning_head']
        self.assertRaises(ValueError,c.answer)
        self.activate(self.reg)
        c.rule['meanings']['edits'].append(self.change)
        self.assertRaises(ValueError,c.answer)



    def test_retirement_preserves_other_uses(self):
        c=self.c
        key=next(k for k,x in self.reg['uses'].items() if x['concept']=='allSlips')
        change=dict(retire=key,months=[MONTH],source='work order',reason='discontinued')
        retired=self.issue(self.reg,[change])
        self.activate(retired)
        self.assertRaisesRegex(ValueError,'retired',c.answer)
        self.activate(retired,'2026年2月一共收到几份？')
        self.assertEqual(c.answer()['rows'],[[3]])
        self.assertRaises(ValueError,self.issue,retired,[change])
