import unittest
from copy import deepcopy
from examples.ontology.intent import setup, MONTH, api, o


class IntentReview(unittest.TestCase):
    def setUp(self):
        self.m,self.a,self.g,self.p = setup()
        self.q = self.g['task']['request']
        self.r = self.g['reading']['scope']

    def send(self,q):
        return api.answer(self.m,self.a,self.g,q,self.p)

    def change(self,text,request,**reading):
        self.g['task'].update(question=text,request=request)
        self.g['reading'] = api.bind_reading(self.g,dict(self.r,**reading))

    def test_user_language_and_identity(self):
        self.assertEqual(api.final_answer(self.send,self.q)['rows'],[[3]])
        c = self.send(dict(op='catalog'))
        self.assertEqual(set(c['nodes'][0]['dimensions']),{'event'})
        group = dict(self.q,group=['event'],order=[['event','asc']])
        self.change('按车辆分别数，晚收的也别漏',group,group=['event'],shape='grouped')
        self.assertEqual(api.final_answer(self.send,group)['rows'],[['V1',2],['V2',1]])
        e = ['count','*']
        other = dict(group,measures={'received':['add',e,['subtract',e,e]]})
        self.assertEqual(api.final_answer(self.send,other)['rows'],[['V1',2],['V2',1]])
        for operator,text,value in [('!=','除了V1之外，晚到的也算',1),('=','只看V1，总共交过几份',2)]:
            filters = [['event',operator,'V1']]
            q = dict(self.q,where=filters)
            self.change(text,q,where=filters)
            self.assertEqual(api.final_answer(self.send,dict(q,where=filters*2))['rows'],[[value]])

    def test_common_mistakes(self):
        f = [['event','=','V1']]
        for text,changes,reading in [
            ('只看V1，所有回执呢',{},{}),
            ('所有回执',dict(where=f),dict(where=f)),
            ('不含V1的全部回执',dict(where=f),dict(where=f)),
            ('按车辆分别统计所有回执',{},{}),
            ('只给总数',dict(group=['event']),dict(group=['event'],shape='grouped')),
            ('逐条列出所有回执',{},{}),
            ('按期回执',{},{}),
            ('所有回执',dict(order=[['received','asc']],limit=1),{})]:
            q = dict(self.q,**changes)
            self.change(text,q,**reading)
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.send(q)

    def test_reader_is_separate_and_never_supplied_by_client(self):
        staged = self.send(self.q)
        for key in ('question','subject','id'):
            self.g['task'][key] += '!'
            with self.assertRaises(ValueError):
                self.send(dict(op='finalize',request=self.q,receipt=staged['receipt']))
            self.g['task'][key] = self.g['task'][key][:-1]
        self.g['reading']['scope']['concepts'] = ['inTime']
        with self.assertRaises(ValueError):
            self.send(self.q)
        r = self.g.pop('reading')
        with self.assertRaises(ValueError):
            self.send(dict(self.q,reading=r))
        with self.assertRaises(ValueError):
            self.send(self.q)

    def test_ambiguity_and_permission(self):
        self.g['reading'] = api.bind_reading(self.g,dict(clarify='grain'))
        with self.assertRaises(api.intent.Clarification):
            self.send(dict(self.q,group=['event']))
        self.g['enabled'] = False
        with self.assertRaisesRegex(ValueError,'inactive'):
            self.send(self.q)

    def test_untrusted_vocabulary(self):
        for values in ({},{'V1':['V2'],'V2':[]},{'V1':['x'*100]}):
            form = deepcopy(self.m['form'])
            form['assurance']['intent']['dimensions']['event']['values'] = values
            with self.assertRaises(ValueError):
                o.publish(form,self.a,[MONTH])
