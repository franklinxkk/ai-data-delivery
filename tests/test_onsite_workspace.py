from copy import deepcopy
import json
import time
import unittest
from examples.ontology.intent import MONTH
from scripts import onsite, onsite_work as work, onsite_workspace as ws, ontology as o


class Workspace(unittest.TestCase):
    def setUp(self):
        from test_onsite_focus import Focus
        f=self.f=Focus()
        f.setUp()
        c=self.c=f.c
        b=c.book
        routes=[dict(entry='hours',example='柜台登记工时',roles=['desk'],months=[MONTH])]
        c.book=onsite.propose(c.assets,b['form'],[MONTH],tasks=b['tasks'],
                              work=dict(b['work'],mode='workbench',routes=routes))
        c.pin=onsite.fingerprint(c.book)
        c.ledger['decision']=c.pin
        f.prev.model=onsite.reopen(c.book,c.pin,c.assets)
        f.reg=f.prev.issue(f.reg,[])
        f.choose('估算人员排班要处理多少份？')
        self.catalog={'hours':dict(owner='接件处',action='为全部收件排班',excluded='考核是否及时',source='岗位记录 3')}
        self.args=c.book,c.pin,f.reg,o.digest(f.reg),self.catalog
        mat=ws.prepare(*self.args)
        self.review=dict(basis=mat['basis'],holder='independent',effects={'hours':dict(action=['same'],excluded=['up'])})
        cert=ws.commission(*self.args,self.review)
        rule=c.rule
        s=dict(project=c.book['project'],subject=rule['subject'],session='login',epoch='epoch1',role='desk',
               turn=rule['task']['id'],question=rule['task']['question'],month=MONTH,key=None,item='id49',
               enabled=True,expires=time.time()+60)
        e=dict(s,entry='hours',version='V1',operation=o.digest(self.catalog['hours']))
        for k in ('turn','question'):e.pop(k)
        self.w=dict(certificate=cert,head=o.digest(cert),session=s,event=e)
        self.start()

    def start(self,span='',effect='unknown'):
        w=self.w
        w['receipt']=ws.capture(w['certificate'],w['head'],self.c.rule['admission'],
                                w['session'],w['event'],dict(span=span,effects=[effect]))

    def answer(self,ins=None):
        c=self.c
        return work.serve(c.book,c.pin,c.assets,ws.provider(lambda:c.rule,lambda:self.w),ins or c.inputs,c.proposal)

    def test_workbench_and_reopen(self):
        self.w=json.loads(json.dumps(self.w))
        answer=self.answer()
        self.assertEqual(answer['rows'],[[3]])
        self.assertEqual(answer['purpose']['purpose']['workbench']['channel'],'entry')
        self.assertNotIn('id49',str(answer))

    def test_free_reading_and_unknown(self):
        self.w['event']=None
        self.w['session']['item']=None
        self.start()
        self.assertEqual(self.answer()['rows'],[[3]])
        self.start('人员排班','same')
        self.assertEqual(self.answer()['rows'],[[3]])
        self.start('人员排班','up')
        self.assertRaisesRegex(ValueError,'contradicts',self.answer)
        self.assertRaises(ValueError,self.start,'考核','same')
        self.start('人员排班','same')
        self.c.rule['focus']['marks']['aside']=['人员排班']
        self.assertRaisesRegex(ValueError,'active purpose',self.answer)

    def test_changed_source_or_spoofed_scope(self):
        before=deepcopy(self.w)
        for k in ['subject','session','epoch','project','role','item','entry','version','month','key','operation']:
            self.w=deepcopy(before)
            self.w['event'][k]='changed'
            with self.subTest(k=k):self.assertRaises(ValueError,self.answer)
        for name in ('receipt','session','event','certificate','head'):
            self.w=deepcopy(before)
            self.w.pop(name)
            self.assertRaises(ValueError,self.answer)

    def test_revocation_during_execution(self):
        calls=[]
        def changed():
            calls.append(True)
            if len(calls)==2:self.w['event']['enabled']=False
            return self.c.inputs()
        self.assertRaises(ValueError,self.answer,changed)
        self.assertGreaterEqual(len(calls),2)
        self.w['event']['enabled']=True
        self.assertEqual(self.answer()['rows'],[[3]])

    def test_never_downgrade_or_accept_user_authority(self):
        self.assertRaises(ValueError,self.c.answer)
        self.c.proposal['workspace']=self.w
        self.assertRaises(ValueError,self.answer)
        self.c.proposal.pop('workspace')
        self.w['event']=None
        self.assertRaises(ValueError,self.start)
        self.w['session']['item']=None
        self.assertRaises(ValueError,self.answer)
        self.start()
        self.c.rule['origin_use']={}
        self.assertRaises(ValueError,self.answer)

    def test_reject_coordinated_wrong_route_and_unreviewed_change(self):
        self.review['effects']['hours']['action']=['up']
        self.assertRaises(ValueError,ws.commission,*self.args,self.review)
        self.catalog['hours']['source']='another system'
        self.assertRaises(ValueError,ws.commission,*self.args,self.review)
        b=deepcopy(self.c.book)
        b['work']['routes']*=2
        self.assertRaises(ValueError,ws.validate,b)

    def test_stale_context(self):
        before=deepcopy(self.w)
        for k in ['question','turn','session','subject','role','month','epoch','item','key']:
            self.w=deepcopy(before)
            self.w['session'][k]='other'
            self.assertRaises(ValueError,self.answer)
        for field in ['event','session']:
            self.w=deepcopy(before)
            self.w[field]['expires']=1
            self.assertRaises(ValueError,self.answer)
