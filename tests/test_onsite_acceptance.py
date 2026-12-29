from copy import deepcopy
import unittest
from unittest.mock import patch
import time

from scripts import onsite, onsite_work as work, onsite_acceptance as ac, onsite_purpose as purpose
from examples.ontology.intent import MONTH


class Acceptance(unittest.TestCase):
    def setUp(self):
        from test_onsite_purpose import PurposeTests
        prev=PurposeTests()
        prev.setUp()
        c=self.c=prev.c
        b=c.book
        c.book=onsite.propose(c.assets,b['form'],[MONTH],tasks=b['tasks'],work=dict(b['work'],mode='acceptance'))
        c.pin=onsite.fingerprint(c.book)
        c.ledger['decision']=c.pin
        self.m=onsite.reopen(c.book,c.pin,c.assets)
        self.record=dict(basis=ac.reference(c.book,c.pin),holder='external records team',
                         effects={s:['same'] for s in ['全部回执','所有回执','不分早晚','含迟到']})
        self.record['effects'].update({s:['up'] for s in ['准时收到的回执','按期回执','按期到','赶上关账']})
        self.confirmed=ac.admit(c.book,c.pin,c.assets,self.record)
        self.configure()
    def configure(self,task='all',text='2026年2月所有来件，总共收到几份？'):
        c=self.c
        c.configure(task,text)
        c.rule.update(admission=deepcopy(self.confirmed),
                      review=dict(expires=time.time()+120,binding=ac.binding(c.book,c.pin,self.m,c.rule['task'],'desk'),
                                  goal=dict(c.proposal,concept='allSlips')))
    def test_no_live_scenarios(self):
        with patch.object(purpose,'validate',side_effect=AssertionError),patch.object(purpose,'challenge',side_effect=AssertionError):
            self.assertEqual(self.c.answer()['rows'],[[3]])
            self.assertEqual(self.c.answer()['purpose']['method'],'review')
    def test_wrong_term_and_stale_release(self):
        c=self.c
        req=ac.worksheet(c.book)
        self.assertEqual(set(req),{'words','scenarios'})
        for effects in [dict(self.record['effects'],含迟到=['up']),{},dict(self.record['effects'],补记=['same'])]:
            with self.assertRaises(ValueError):
                ac.admit(c.book,c.pin,c.assets,dict(self.record,effects=effects))
        b=deepcopy(c.book)
        b['work']['cues']['allSlips'].remove('含迟到')
        b['work']['cues']['inTime'].append('含迟到')
        pin=onsite.fingerprint(b)
        with self.assertRaisesRegex(ValueError,'含迟到'):
            ac.admit(b,pin,c.assets,dict(self.record,basis=ac.reference(b,pin)))
        with self.assertRaises(ValueError):
            ac.admit(b,pin,c.assets,self.record)
        c.rule['admission']['snapshot']='old'
        self.assertRaises(ValueError,c.answer)
    def test_refuse_changed_scope_or_reading(self):
        c=self.c
        for kw in [dict(expires=1),dict(binding='x'),dict(goal=dict(c.proposal,concept='inTime')),dict(goal=dict(c.proposal,key=2,concept='allSlips'))]:
            self.configure()
            c.rule['review'].update(kw)
            self.assertRaises(ValueError,c.answer)
        self.configure()
        def changed():
            c.rule['admission']['revision']='stale'
            return c.inputs()
        self.assertRaises(ValueError,c.answer,changed)
        self.configure()
        c.proposal['review']=c.rule['review']
        self.assertRaises(ValueError,c.answer)
    def test_period_and_private_scope(self):
        self.configure('one','2026年2月回执号2本月记录合计几份？')
        self.assertEqual(self.c.answer()['rows'],[[2,1]])
        for q in ['回执号2和回执号3','除了2号回执','回执号2以及当月另一张','回执号2跟本月比较','回执号2和3月','3月回执号2','回执号2按车辆分别报']:
            self.configure('one','2026年2月'+q)
            with self.subTest(q=q):
                self.assertRaises(ValueError,self.c.answer)
    def test_presentation_only(self):
        def one(q):
            return ac.presentation('2026年2月'+q,'8935',['回执号'])
        self.assertIn('回执号8935',one('那张8935合格吗？请用1表示可以，0表示不行。'))
        for suffix in ['请用1表示可以,0表示不行。','能就回1,不能回0。','算记1,不算记0。','该留写1,否则写0。']:
            self.assertIn('二值作答',one('那张8935合格吗?'+suffix))
        for q in ['那张8935和8936各几件','那张8935另查1号和0号','另查1号和那张8935','那张8935元',
                  '那张8935再查2026年3月的8936','那张8935，不查1和0']:
            with self.subTest(q=q):
                self.assertRaises(ValueError,one,q)
    def test_membership(self):
        for q in ['V1和V2承接的作业各自多少全部回执','V1和V2各自有几份全部回执']:
            self.configure('roll','2026年2月'+q)
            self.assertEqual(self.c.answer()['rows'],[['V1',2],['V2',1]])
        for q in ['V1和V2还有V3各自多少','V1和V2及外地分别','V1和V2只看V2','除了V1和V2各自']:
            self.configure('roll','2026年2月'+q+'全部回执')
            with self.subTest(q=q):
                self.assertRaises(ValueError,self.c.answer)
