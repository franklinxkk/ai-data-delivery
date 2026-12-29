"""Controlled examples, consumer behavior and counterexamples for assured metric handoff."""
from copy import deepcopy
import unittest

from examples.ontology.assured import setup, MONTH, o, api


class Assured(unittest.TestCase):
    def setUp(self):
        self.m,self.a,self.g,self.p = setup()
        self.q = self.g['task']['request']

    def send(self,q):
        return api.answer(self.m,self.a,self.g,q,self.p)

    def final(self,q):
        return api.final_answer(self.send,q)

    def test_synthetic_controls_disagree_and_hold_publication(self):
        f = deepcopy(self.m['form'])
        t = f['assurance']['trials'][0]
        for expected in ({'inTime':2,'allSlips':2},{'inTime':2,'allSlips':1},{'inTime':1}):
            t['expected'] = expected
            with self.assertRaisesRegex(ValueError,'business example'):
                o.publish(f,self.a,[MONTH])
        t['expected'] = {'inTime':1,'allSlips':2}
        f['nodes'][0]['population']['slips']='all'
        with self.assertRaisesRegex(ValueError,'business example'):
            o.publish(f,self.a,[MONTH])

    def test_duplicate_terms_and_lost_registration(self):
        f = deepcopy(self.m['form'])
        f['assurance']['concepts'][0]['terms'].append(' 按期回执 ')
        with self.assertRaisesRegex(ValueError,'ambiguous'):
            o.publish(f,self.a,[MONTH])
        for key in ('origins','contract'):
            prior = self.g.pop(key)
            with self.assertRaises(ValueError):
                self.send(self.q)
            self.g[key]=prior

    def test_catalog_and_handoff(self):
        cat = self.send({'op':'catalog'})
        self.assertTrue(all(n['concepts'] for n in cat['nodes']))
        self.assertNotIn('trials',str(cat))
        self.assertNotIn('receiver',str(cat))
        self.g['task']['question']='所有回执有多少？'
        self.assertEqual(self.final(self.q)['concepts'],['allSlips'])
        for question in ('按期回执有多少？','准时收到的回执数量','不要全部回执','没见过的要求','全部回执和按期回执'):
            self.g['task']['question']=question
            with self.assertRaises(ValueError):
                self.send(self.q)

    def test_redundant_comparisons_only_in_selected_months(self):
        for op,v in [('=',MONTH),('>=','2026-01'),('<','2026-03'),('!=','2026-04')]:
            self.assertEqual(self.final(dict(self.q,where=[['period',op,v]]))['rows'],[[3]])
        for wrong in [['period','=','2026-01'],['period','>','2026-02'],['period','<=','2026-01'],['period','=','2026-02 ']]:
            with self.assertRaisesRegex(ValueError,'authorized business intent'):
                self.send(dict(self.q,where=[wrong]))

    def test_same_approved_mistake_may_not_add_filters_or_measures(self):
        for q in (dict(self.q,where=[['units','>',0]]),dict(self.q,measures={'x':['sum','units']})):
            self.g['task']['request']=q
            with self.assertRaisesRegex(ValueError,'business'):
                self.send(q)

    def test_conjunction_duplicate_and_value_type(self):
        q=dict(self.q,where=[['units','>=',2]])
        for v in (2.0,'2'):
            self.assertNotEqual(api._intent(q,'x'),api._intent(dict(q,where=[['units','>=',v]]),'x'))
        self.assertRaises(ValueError,api._intent,dict(q,where=[['units','>=',True]]),'x')
        self.assertEqual(api._intent(q,'x'),api._intent(dict(q,where=q['where']+q['where']),'x'))
        x=dict(self.q,months=['2026-01',MONTH])
        self.assertNotEqual(api._intent(x,'x'),api._intent(dict(x,where=[['period','=',MONTH]]),'x'))

    def test_unmeasured_grain_and_dated_question(self):
        for text in ('二月有几份','2月有几份','2026年２月有几份','2026-02报表'):
            api._calendar(api._canonical(text),[MONTH],[MONTH])
        for text in ('一月','2025年2月','二月到三月','上个月','2月前','2025年第二月','2月15日'):
            with self.assertRaises(ValueError):
                api._calendar(text,[MONTH],[MONTH])
        with self.assertRaises(ValueError):
            api._calendar('二月',[MONTH],[MONTH,'2025-02'])
        with self.assertRaises(ValueError):
            api._calendar('2026-01至2026-03',['2026-01','2026-03'],['2026-01',MONTH,'2026-03'])
        f=deepcopy(self.m['form'])
        f['assurance']['concepts'][0]['groups']=[]
        f['assurance']['calendar']='explicit'
        self.m=o.publish(f,self.a,[MONTH])
        self.g.update(contract=o.digest(f['assurance']),revision=self.m['revision'])
        self.g['task']['question']='一月全部回执有多少？'
        with self.assertRaisesRegex(ValueError,'calendar'):
            self.send(self.q)
        self.g['task']['question']='二月全部回执有多少？'
        self.q['group']=['event']
        with self.assertRaisesRegex(ValueError,'grouping'):
            self.send(self.q)

    def test_stale_record_and_registered_same_source(self):
        stage=self.send(self.q)
        self.g['origins']['nodes']['receiver']['capture']='fleet-import'
        with self.assertRaisesRegex(ValueError,'independent'):
            self.send(dict(op='finalize',request=self.q,receipt=stage['receipt']))
        self.g['origins']['nodes']['receiver']['capture']='physical-mailroom'
        self.p['auditCheck'][MONTH]['receiptOffice']['ref']='not registered'
        with self.assertRaisesRegex(ValueError,'independent'):
            self.send(self.q)

    def test_known_boundary_false_host_identity(self):
        self.g['origins']['nodes']['receiver']['capture']='wrongly-labelled-distinct'
        self.assertEqual(self.final(self.q)['rows'],[[3]])


if __name__=='__main__':
    unittest.main()
