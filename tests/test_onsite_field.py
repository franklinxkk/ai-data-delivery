from copy import deepcopy
import unittest
from examples.ontology.intent import MONTH
from scripts import onsite, onsite_field as field, onsite_workspace as ws, ontology as o


class Field(unittest.TestCase):
    def setUp(self):
        from test_onsite_decision import Decision
        self.d=d=Decision()
        d.setUp()
        self.x=x=d.base
        c=x.c
        b=c.book
        c.book=onsite.propose(c.assets,b['form'],[MONTH],tasks=b['tasks'],work=dict(b['work'],mode='field'))
        c.pin=onsite.fingerprint(c.book)
        c.ledger['decision']=c.pin
        x.f.prev.model=onsite.reopen(c.book,c.pin,c.assets)
        x.f.reg=x.f.prev.issue(x.f.reg,[])
        x.f.choose('估算人员排班要处理多少份？')
        d.args=c.book,c.pin,x.f.reg,o.digest(x.f.reg),x.catalog
        x.review['basis']=ws.prepare(*d.args)['basis']
        data=dict(groups=[dict(field='event',term='车辆',quote='按车辆核一核')],
                  entries=[dict(id='shift99',order='105',entry='hours',owner='接件处',source='值班安排',
                                amount=3,month=MONTH,quote='本周按人员排班办理完毕',terms=[])])
        d.archive.update(dispatch=data,witness=dict(holder='floor',project='fleet',roots=['duty log'],digest=o.digest(data)))
        d.issue()
        d.read(entry=True)

    def test_reopen(self):
        self.assertEqual(self.x.answer()['rows'],[[3]])
        del self.d.archive['dispatch']
        self.assertRaises(ValueError,self.d.issue)

    def test_group_gaps(self):
        orig=deepcopy(self.x.c.book)
        groups=[dict(field='event',term='车',quote='每车多少')]
        self.assertEqual(field.group_gaps(self.x.c.book,groups)[0]['reason'],'missing')
        self.assertEqual(self.x.c.book,orig)
        self.assertTrue(field.group_gaps(orig,[]))
        self.d.archive['dispatch']['groups']=groups
        self.assertRaisesRegex(ValueError,'event',self.d.issue)

    def test_execution_scope(self):
        for k,v in [('holder','recipient'),('roots',['intake']),('digest','outdated'),('project','other')]:
            d=deepcopy(self.d.archive)
            self.d.archive['witness'][k]=v
            self.assertRaises(ValueError,self.d.issue)
            self.d.archive=d
        for k,v in [('amount',2),('order','other'),('entry','pay'),('owner','other'),('month','2000-02'),
                    ('source','岗位记录 3'),('terms',['办理完毕']),('terms',['人员排班']*9)]:
            d=deepcopy(self.d.archive)
            self.d.archive['dispatch']['entries'][0][k]=v
            self.d.archive['witness']['digest']=o.digest(self.d.archive['dispatch'])
            self.assertRaises(ValueError,self.d.issue)
            self.d.archive=d

    def choice(self):
        f=deepcopy(self.x.w)
        cert=f['certificate']
        alt=deepcopy(cert['routes'][0])
        alt.update(entry='alternate',use='separate',operation='verified')
        cert['routes'].append(alt)
        f['head']=o.digest(cert)
        target=dict(session=dict(f['session'],turn='later',item='reopen'),event=dict(f['event'],item='reopen'))
        f['event'].update(entry='alternate',operation='verified')
        adm=self.x.c.rule['admission']
        f['receipt']=ws.capture(cert,f['head'],adm,f['session'],f['event'],f['receipt']['reading'])
        return f,target,adm

    def test_select_once(self):
        source=self.choice()
        pending={field.selection(*source)}
        def consume(token):
            if token not in pending:return False
            pending.remove(token)
            return True
        new=field.resume(lambda:source,consume)
        self.assertEqual(new['session']['question'],source[0]['session']['question'])
        self.assertEqual(new['event']['entry'],'hours')
        self.assertRaises(ValueError,field.resume,lambda:source,consume)

    def test_stale_choice(self):
        for k,v in [('subject','other'),('session','moved'),('epoch','expired'),('role','other'),('month','2000-02'),
                    ('key','91563'),('question','问另一件事'),('enabled',False)]:
            original=self.choice()
            original[1]['session'][k]=v
            if k in original[1]['event']:original[1]['event'][k]=v
            self.assertRaises(ValueError,field.selection,*original)
        source=self.choice()
        self.assertRaises(ValueError,field.resume,lambda:source,lambda _:False)
        def revoked(token):
            source[1]['event']['enabled']=False
            return True
        self.assertRaises(ValueError,field.resume,lambda:source,revoked)
