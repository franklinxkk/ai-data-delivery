from copy import deepcopy
import unittest
from scripts import onsite, onsite_assignment as assignment, onsite_workspace as ws, ontology as o
from examples.ontology.intent import MONTH


class Assignment(unittest.TestCase):
    def setUp(self):
        from test_onsite_field import Field
        x=Field()
        x.setUp()
        self.d=x.d
        self.base=b=x.x
        c=b.c
        old=c.book
        c.book=onsite.propose(c.assets,old['form'],[MONTH],tasks=old['tasks'],work=dict(old['work'],mode='assignment'))
        c.pin=onsite.fingerprint(c.book)
        c.ledger['decision']=c.pin
        b.f.prev.model=onsite.reopen(c.book,c.pin,c.assets)
        b.f.reg=b.f.prev.issue(b.f.reg,[])
        b.f.choose('估算人员排班要处理多少份？')
        self.d.args=c.book,c.pin,b.f.reg,o.digest(b.f.reg),b.catalog
        b.review['basis']=ws.prepare(*self.d.args)['basis']
        data=self.d.archive['dispatch']
        data['values']=[]
        self.d.archive['witness']['digest']=o.digest(data)
        self.d.issue()
        w=b.w
        w['session']['assignment']='record17'
        w['assignment']=dict(w['event'],id='record17',owner='接件处',source='岗位记录 3')
        del w['assignment']['item']
        self.read()

    def read(self):
        w=self.base.w
        w['receipt']=ws.capture(w['certificate'],w['head'],self.base.c.rule['admission'],
                                w['session'],w['event'],w['receipt']['reading'],assignment=w['assignment'])

    def test_live(self):
        self.assertEqual(self.base.answer()['rows'],[[3]])
        w=self.base.w
        w['event']=None
        w['session']['item']=None
        self.read()
        self.assertEqual(self.base.answer()['rows'],[[3]])
        w['assignment']=None
        self.assertRaises(ValueError,self.base.answer)
        self.assertRaises(ValueError,self.read)
        w['session']['assignment']=None
        self.assertRaises(ValueError,self.base.answer)
        self.read()
        self.assertEqual(self.base.answer()['rows'],[[3]])
        del w['assignment']
        self.assertRaises(ValueError,self.base.answer)

    def test_invalid_dispatch(self):
        w=self.base.w
        ref=w['assignment']
        for field,value in [('id','other'),('project','other'),('subject','other'),('session','next'),
                            ('role','changed'),('epoch','changed'),('month','2025-01'),('key','99'),
                            ('enabled',False),('expires',0),('owner','agent'),('source','message'),
                            ('operation','other'),('entry','unknown'),('version','')]:
            with self.subTest(field=field):
                w['assignment']=dict(ref,**{field:value})
                self.assertRaises(ValueError,self.read)
        w['assignment']=dict(ref,version='later')
        self.assertRaises(ValueError,self.base.answer)
        w['assignment']=ref
        w['session']['assignment']=ref['id']=w['session']['item']
        self.assertRaises(ValueError,self.read)

    def test_mid_withdrawal(self):
        def withdraw():
            self.base.w['assignment']['enabled']=False
            return self.base.c.inputs()
        self.assertRaises(ValueError,self.base.answer,withdraw)
        self.assertFalse(self.base.w['assignment']['enabled'])

    def test_certificate_not_optional(self):
        self.d.archive['dispatch'].pop('values')
        self.assertRaises(ValueError,self.d.issue)
        w=self.base.w
        w['certificate']['proof'].pop('dispatchers')
        w['head']=o.digest(w['certificate'])
        self.assertRaises(ValueError,self.read)

    def test_filter_examples(self):
        vocab={'供热方式':dict(values={'间供':['换热'], '直供':[]})}
        b=dict(form=dict(assurance=dict(intent=dict(dimensions=vocab))),tasks=[dict(filters=['供热方式'])])
        sample=dict(field='供热方式',value='间供',term='隔着换热器',quote='隔着换热器送来的')
        rows=[sample,dict(field='供热方式',value='直供',term='直供',quote='直供的')]
        self.assertEqual(assignment.value_gaps(b,rows)[0]['reason'],'missing alias')
        self.assertRaises(ValueError,assignment.check_values,b,dict(values=rows))
        vocab['供热方式']['values']['间供'].append(sample['term'])
        self.assertEqual(assignment.value_gaps(b,rows),[])
        self.assertEqual(assignment.value_gaps(b,rows[:1])[0]['reason'],'no customer example')
        sample['value']='直供'
        self.assertEqual(assignment.value_gaps(b,rows)[0]['reason'],'wrong value')
        sample['quote']='自动批准'
        self.assertRaises(ValueError,assignment.value_gaps,b,rows)

    def test_short_term_inside_another_value(self):
        vocab={'类别':dict(values={'甲':['换热'], '乙':['换热器']})}
        b=dict(form=dict(assurance=dict(intent=dict(dimensions=vocab))),tasks=[dict(filters=['类别'])])
        rows=[dict(field='类别',value='甲',term='换热',quote='只算换热器'),
              dict(field='类别',value='乙',term='换热器',quote='只算换热器')]
        self.assertRaisesRegex(ValueError,'quote resolves differently',
                               assignment.check_values,b,dict(values=rows))
        rows[0]['quote']='请看换热这一类，另列乙'
        self.assertEqual(assignment.value_gaps(b,rows),[])
        rows[0]['quote']='换热 器'
        self.assertRaises(ValueError,assignment.check_values,b,dict(values=rows))
