import unittest
import time
from copy import deepcopy
from scripts import onsite, onsite_focus as focus, onsite_meaning as mem, onsite_work as work, ontology as o
from examples.ontology.intent import MONTH


class Focus(unittest.TestCase):
    def setUp(self):
        from test_onsite_meaning import Meaning
        prev=Meaning()
        prev.setUp()
        self.prev=prev
        c=self.c=prev.c
        b=c.book
        c.book=onsite.propose(c.assets,b['form'],[MONTH],tasks=b['tasks'],
                              work=dict(b['work'],mode='focus'))
        c.pin=onsite.fingerprint(c.book)
        c.ledger['decision']=c.pin
        prev.model=onsite.reopen(c.book,c.pin,c.assets)
        self.reg=prev.issue(prev.reg,[])

    def choose(self,text,aside=(),rejected=(),reg=None):
        c=self.c
        self.prev.activate(reg or self.reg,'2026年2月'+text)
        rule=c.rule
        note=dict(aside=list(aside),rejected=list(rejected),lists=[])
        rule['focus']=dict(marks=note,expires=time.time()+60,binding=focus.binding(
            rule['meaning_head'],rule['admission']['snapshot'],rule['task'],'desk',MONTH))

    def test_current_goal_only(self):
        for text,quote in [('考核已经交了。全部回执几份？','考核已经交了。'),
                           ('有人说“按期回执”。我问所有回执有几份？','有人说“按期回执”。')]:
            self.choose(text,[quote])
            res=self.c.answer()
            self.assertEqual(res['rows'],[[3]])
            self.assertEqual(res['purpose']['purpose']['owner'],'allSlips')
            self.assertNotIn('presentation',res['purpose']['purpose'])
        self.choose('已有“所有回执”。按期回执几份？',['已有“所有回执”。'])
        self.assertRaisesRegex(ValueError,'original purpose',self.c.answer)

    def test_negation_and_no_evidence(self):
        self.choose('排除按期回执这个口径，全部回执几份？',rejected=['按期回执'])
        self.assertEqual(self.c.answer()['rows'],[[3]])
        self.choose('不问所有回执，只查及时的件数。',rejected=['所有回执'])
        self.assertRaisesRegex(ValueError,'explicitly excludes',self.c.answer)
        self.choose('所有回执几份？',rejected=['所有回执'])
        self.assertEqual(self.c.answer()['rows'],[[3]])
        self.choose('柜台（材料已交）统计工时，共几份？',['（材料已交）'])
        self.assertEqual(self.c.answer()['purpose']['purpose']['owner'],'allSlips')
        self.choose('考核（材料已交）只作绩效演练，共几份？',['（材料已交）'])
        self.assertIsNone(self.c.answer()['purpose']['purpose']['owner'])
        self.choose('合计几份？')
        self.assertIsNone(self.c.answer()['purpose']['purpose']['owner'])

    def test_rejected_target_is_not_positive_support(self):
        for q in ('所有回执先别报','所有回执就不用报了','所有回执我不要','我不要所有回执','我不看所有回执'):
            with self.subTest(q=q):
                self.choose(q+'，查及时的件数。',rejected=['所有回执'])
                self.assertRaisesRegex(ValueError,'explicitly excludes',self.c.answer)
                self.choose(q.replace('所有回执','按期回执')+'，全部回执几份？',rejected=['按期回执'])
                r=self.c.answer()
                self.assertEqual(r['rows'],[[3]])
                self.assertEqual(r['purpose']['purpose']['rejected'],['inTime'])

    def test_negation_scope(self):
        self.choose('不要漏掉所有回执，合计几份？')
        self.assertEqual(self.c.answer()['rows'],[[3]])
        self.choose('所有回执不要漏掉，合计几份？',rejected=['所有回执'])
        result=self.c.answer()['purpose']['purpose']
        self.assertFalse(result['rejected'])
        self.assertIsNone(result['owner'])
        self.assertEqual(result['uncorroborated'],1)
        self.choose('所有回执，排除东站，合计几份？', rejected=['所有回执'])
        note=focus.verify(self.c.book,self.c.rule,MONTH,'allSlips')
        self.assertIn('排除东站',note['presentation'])
        self.assertFalse(note['rejected'])

    def test_scope_integrity(self):
        self.choose('所有回执和按期回执各几份？')
        self.assertRaises(ValueError,self.c.answer)
        for quotes in (['伪造背景'],['全部回执','回执'],['全部回执','全部回执'],['全部']):
            self.choose('全部回执几份？',quotes)
            self.assertRaises(ValueError,self.c.answer)
        self.choose('全部回执几份？')
        self.c.rule['focus']['marks']['concept']='allSlips'
        self.assertRaises(ValueError,self.c.answer)
        self.choose('全部回执几份？')
        self.c.proposal['focus']=self.c.rule['focus']
        self.assertRaises(ValueError,self.c.answer)

    def test_host_binding_and_reread(self):
        for name in ('binding','expires','missing'):
            self.choose('所有回执几份？')
            if name=='missing':self.c.rule.pop('focus')
            else:self.c.rule['focus'][name]=0
            self.assertRaises(ValueError,self.c.answer)
        self.choose('所有回执几份？')
        def changed():
            self.c.rule['focus']['marks']['lists']=['全部']
            return self.c.inputs()
        self.assertRaises(ValueError,self.c.answer,changed)

    def test_alias_reopen_and_revoke(self):
        prev=self.prev
        prev.d['限期办结']=['up']
        reg=prev.issue(self.reg,[prev.change])
        before=o.digest(reg)
        self.choose('限期办结几份？',reg=reg)
        self.assertRaisesRegex(ValueError,'original purpose',self.c.answer)
        gone=prev.issue(reg,[dict(prev.change,before='inTime',after=None)])
        self.choose('限期办结几份？',reg=gone)
        self.assertRaisesRegex(ValueError,'retired',self.c.answer)
        self.choose('限期办结已下架，所有回执几份？',['限期办结已下架'],reg=gone)
        self.assertEqual(self.c.answer()['rows'],[[3]])
        self.assertEqual(o.digest(reg),before)

    def test_closed_list_only(self):
        dims={'site':dict(terms=['站点'],values={'东站':[],'西站':[]})}
        def check(text,marked):
            return work._enumeration(text,dims,['site'],[],lists=[marked],reviewed=True)
        self.assertIn('按站点',check('东站和西站,这批数字请分别列出','东站和西站'))
        for s in ['东站,请分别列出','排除东站和西站,请分别列出','东站和西站和北站,请分别列出','东站和西站,北站也请分别列出']:
            self.assertEqual(check(s,'东站和西站'),s)
        dims['site']['values']['北站']=[]
        text='东站和西站,这批数字请分别列出'
        self.assertEqual(check(text,'东站和西站'),text)
