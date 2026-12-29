from copy import deepcopy
import unittest
import time
from scripts import onsite as site, onsite_purpose as purpose, onsite_work as w, ontology as o
from examples.ontology.intent import MONTH


class PurposeTests(unittest.TestCase):
    def setUp(self):
        from test_onsite_work import Commissioned
        c=self.c=Commissioned()
        c.setUp()
        b=c.book
        probe=dict(trial=0,table='slips',row=1,column='arrived',to='2026-03-05',
                   source='rule',quote='Close on the fifth',
                   question='只将一笔原本逾期的回执提前到关账日前收到。其他记录不变。',
                   expected=dict(inTime=2,allSlips=2))
        b['work']['probes']=[probe]
        c.book=site.propose(c.assets,b['form'],[MONTH],tasks=b['tasks'],work=b['work'])
        c.pin=site.fingerprint(c.book)
        c.ledger['decision']=c.pin
        c.configure('all','2026年2月来一份就记一份，有多少份？')
        self.m=site.reopen(c.book,c.pin,c.assets)
        self.e=dict(binding=purpose.binding(c.book,c.pin,self.m,c.g['task']),
                    expires=time.time()+100,effects=[dict(span='来一份就记一份',effect='same')])
        c.rule['observation']=self.e

    def test_neutral_question_and_true_alternative(self):
        c=self.c
        self.assertEqual(set(purpose.challenge(c.book,c.g['task']['question'])),{'question','scenarios'})
        self.assertEqual(c.answer()['purpose']['method'],'change')
        self.assertEqual(c.answer()['rows'],[[3]])
        self.assertIsNone(purpose.challenge(c.book,'看看全部回执'))
        del c.rule['observation']
        self.assertRaises(ValueError,c.answer)
        c.configure('all','2026年2月全部回执有多少份？')
        self.assertEqual(c.answer()['purpose']['method'],'literal')

    def test_recheck_source_and_fact_after_correction(self):
        from test_onsite import Commissioning
        v=Commissioning()
        v.setUp()
        v.a2['documents'][0]['text']='Close on the fifth is no longer in force. Close on day four.'
        b=deepcopy(self.c.book)
        b['work']['probes'][0]['to']='2026-03-04'
        pin=site.fingerprint(b)
        patch=dict(v.patch,probe_expected=[dict(index=0,expected=dict(inTime=1))])
        with self.assertRaisesRegex(ValueError,'review the current passage'):
            site.correct(b,pin,v.a2,patch)
        patch['probe_review']=[dict(index=0,quote='Close on day four',reason='new signed effective date')]
        fixed=site.correct(b,pin,v.a2,patch)
        site.reopen(fixed,site.fingerprint(fixed),v.a2)
        self.assertEqual(fixed['changes'][0]['reviewedProbes'][0]['prior'],'Close on the fifth')
        self.assertEqual(fixed['changes'][0]['previousProbes']['0']['inTime'],2)
        self.assertEqual(fixed['work']['probes'][0]['expected']['inTime'],1)
        b['work']['cues']['inTime'].append('全部回执')
        self.assertRaises(ValueError,site.reopen,b,site.fingerprint(b),self.c.assets)

    def test_stale_or_circular(self):
        c=self.c
        for key,value in [('binding','old'),('expires',1),('effects',[]),
                          ('effects',[dict(span='入库',effect='same')]),
                          ('effects',[dict(span='来一份',effect='up')]),
                          ('effects',[dict(span='来一份',effect='unknown')])]:
            c.rule['observation']=dict(self.e,**{key:value})
            with self.subTest(key=key):
                self.assertRaises(ValueError,c.answer)
        c.rule['observation']=self.e
        c.rule['task']['question']+='换个口径'
        self.assertRaises(ValueError,c.answer)

    def test_final_check(self):
        c=self.c
        def withdraw():
            c.rule['observation']['expires']=1
            return c.inputs()
        self.assertRaises(ValueError,c.answer,withdraw)
        c.rule['observation']=dict(self.e,expires=time.time()+90)
        c.proposal['observation']=self.e
        self.assertRaises(ValueError,c.answer)

    def test_bad_controls(self):
        c=self.c
        for field,bad in [('trial',True),('row',80),('column','seq'),('to','2026-03-06'),
                          ('expected',dict(inTime=0,allSlips=2)),('quote','made up'),
                          ('source','interview')]:
            b=deepcopy(c.book)
            b['work']['probes'][0][field]=bad
            with self.subTest(field=field):
                self.assertRaises(ValueError,site.reopen,b,site.fingerprint(b),c.assets)
        b=deepcopy(c.book)
        b['work']['probes'][0].update(column='units',to=15,expected=dict(inTime=1,allSlips=2))
        self.assertRaises(ValueError,site.reopen,b,site.fingerprint(b),c.assets)

    def test_qualified_vocabulary_and_real_grouping(self):
        c=self.c
        for phrase in ('全部回执里，扣掉迟到的有几份','全部回执不用算，只算按时的'):
            c.configure('all','2026年2月'+phrase)
            self.assertIsNotNone(purpose.challenge(c.book,c.g['task']['question']))
            self.assertRaises(ValueError,c.answer)
        for phrase in ('V1和V2加三号车的全部回执各有多少','V1和V2外的全部回执各有多少'):
            c.configure('roll','2026年2月'+phrase)
            self.assertRaises(ValueError,c.answer)
        c.configure('roll','2026年2月V1和V2的全部回执分别有多少？')
        self.assertEqual(c.answer()['rows'],[['V1',2],['V2',1]])

    def test_list_is_not_a_filter(self):
        dims=dict(club=dict(terms=['场馆'],values={'东馆':[],'西馆':[]}))
        def collapse(s):
            return w._enumeration(s,dims,['club'],[],labels=['到场人数'])
        self.assertIn('按场馆',collapse('东馆和西馆的到场人数分别是多少'))
        for s in ('东馆、另一个馆和西馆分别','东馆和西馆及南馆分别','东馆和西馆的其余馆分别',
                  '东馆和西馆不分别','只要东馆','排除东馆和西馆分别'):
            self.assertEqual(s,collapse(s))
