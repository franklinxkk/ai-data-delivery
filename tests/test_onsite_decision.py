"""Receiver decisions must distinguish outputs. An uncorroborated reader is not an authorization."""
from copy import deepcopy
import unittest
from examples.ontology.intent import MONTH
from scripts import onsite, onsite_workspace as ws, ontology as o


class Decision(unittest.TestCase):
    def setUp(self):
        from test_onsite_workspace import Workspace
        self.base=x=Workspace()
        x.setUp()
        f=x.f
        c=x.c
        b=c.book
        c.book=onsite.propose(c.assets,b['form'],[MONTH],tasks=b['tasks'],work=dict(b['work'],mode='decisions'))
        c.pin=onsite.fingerprint(c.book)
        c.ledger['decision']=c.pin
        f.prev.model=onsite.reopen(c.book,c.pin,c.assets)
        f.reg=f.prev.issue(f.reg,[])
        f.choose('估算人员排班要处理多少份？')
        self.args=c.book,c.pin,f.reg,o.digest(f.reg),x.catalog
        x.review['basis']=ws.prepare(*self.args)['basis']
        orders=[dict(id='105',entry='hours',month=MONTH,owner='接件处',amount=3,
                     caption='收件排班实签单',terms=['收件排班'],source='岗位记录 3')]
        self.archive=dict(assets=c.assets,orders=orders,
                          batch=dict(project='fleet',holder='registry',roots=['intake'],digest=o.digest(c.assets)),
                          record=dict(project='fleet',holder='recipient',roots=['signed rota'],digest=o.digest(orders)))
        self.issue()

    def issue(self):
        self.cert=ws.commission(*self.args,self.base.review,archive=self.archive)
        self.base.w.update(certificate=self.cert,head=o.digest(self.cert))

    def read(self, effect='same', dest='hours', entry=False):
        w=self.base.w
        if not entry:
            w['session']['item']=None
            w['event']=None
        w['receipt']=ws.capture(self.cert,w['head'],self.base.c.rule['admission'],w['session'],w['event'],
                              dict(span='人员排班',effects=[effect],
                                   destination=dict(entry=dest,span='人员排班' if dest else '')))

    def test_original_delivery_and_reader_dissent(self):
        self.read('up',entry=True)
        r=self.base.answer()
        self.assertEqual(r['rows'],[[3]])
        self.assertTrue(r['purpose']['purpose']['workbench']['decision']['disputed'])
        self.read('up',None)
        self.assertEqual(self.base.answer()['rows'],[[3]])
        self.base.w['receipt']['reading']['effects']=['same']
        # Receipt storage and retrieval belong to the host; change live state independently.
        self.base.w['session']['epoch']='changed'
        self.assertRaises(ValueError,self.base.answer)

    def test_only_recipient_wording_can_be_registered(self):
        for word in ('实签','依据','收件排班  '):
            self.archive['orders'][0]['terms']=[word]
            self.archive['record']['digest']=o.digest(self.archive['orders'])
            self.assertRaises(ValueError,self.issue)

    def test_independently_wrong_source(self):
        self.archive['orders'][0]['amount']=2
        self.assertRaises(ValueError,self.issue)
        self.archive['record']['digest']=o.digest(self.archive['orders'])
        self.assertRaisesRegex(ValueError,'uniquely',self.issue)

    def test_custody_and_coverage(self):
        backup=deepcopy(self.archive)
        for k,v in [('roots',['intake']),('holder','registry'),('project','other')]:
            self.archive=deepcopy(backup)
            self.archive['record'][k]=v
            self.assertRaises(ValueError,self.issue)
        self.archive=backup
        self.archive['orders']=[]
        self.archive['record']['digest']=o.digest([])
        self.assertRaises(ValueError,self.issue)

    def test_no_silent_legacy_downgrade(self):
        self.assertRaises(ValueError,ws.commission,*self.args,self.base.review)
        self.read()
        self.base.w['certificate'].pop('proof')
        self.base.w['head']=o.digest(self.cert)
        self.base.start()
        self.assertRaisesRegex(ValueError,'recommission',self.base.answer)

    def test_nonpurpose_disagreement(self):
        self.read()
        self.base.c.rule['review']['goal']['month']='1990-01'
        self.assertRaisesRegex(ValueError,'scope',self.base.answer)

    def test_changed_head_in_flight(self):
        self.read(entry=True)
        def changed():
            self.base.w['head']='withdrawn'
            return self.base.c.inputs()
        self.assertRaises(ValueError,self.base.answer,changed)

