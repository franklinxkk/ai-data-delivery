"""The independent register is held by the host, not supplied by the Agent."""
from copy import deepcopy
import time
import unittest

from scripts import ontology, ontology_api, ontology_origins
from examples.ontology.reviewed import setup, MONTH


class OriginRegister(unittest.TestCase):
    def setUp(self):
        self.end = time.time() + 3600
        self.nodes = {
            'facts': dict(parents=['ingest', 'notes'], expires=self.end),
            'ingest': dict(parents=['ERP'], expires=self.end),
            'ERP': dict(capture='ledger-2', expires=self.end),
            'notes': dict(capture='notes-primary', expires=self.end),
            'archive': dict(parents=['scan'], expires=self.end),
            'scan': dict(capture='site-docket', expires=self.end),
            'spare': dict(capture='original-paper', expires=self.end),
        }
        common = dict(project='transport', revision='r1')
        self.packet = dict(common, checkpoint='events', month='2026-02', holder='registry',
                           expires=self.end, complete=True, ref='receipt-91', roots=['archive'],
                           columns=['event','amount'], rows=[['x',2],['y',7]])
        self.spare = dict(self.packet, holder='audit', roots=['spare'])
        # These host records simulate an acquisition made before any warehouse challenge.
        self.scope = dict(primary=['facts'], holders={
            packet['holder']:dict(sources=list(packet['roots']), digest=ontology.digest(packet),
                                   expires=self.end) for packet in (self.packet,self.spare)})
        self.control = dict(primary=['facts'], holders={'registry':['archive'],'audit':['spare']})
        self.grant = dict(common, expires=self.end, controls={'events':self.control},
                          origins=dict(common, nodes=self.nodes, scopes={'events':{'2026-02':self.scope}}))

    def check(self, record=None):
        packet = self.packet if record is None else record
        return ontology_origins.verify(self.grant,'events','2026-02',packet['holder'],packet)

    def test_equal_business_values_and_earliest_deadline(self):
        self.assertEqual(self.check(), self.end)
        self.assertEqual(self.check(self.spare), self.end)
        self.nodes['ingest']['expires'] -= 100
        self.assertEqual(self.check(), self.end-100)
        self.nodes['scan']['expires'] -= 150
        self.assertEqual(self.check(), self.end-150)
        self.scope['holders']['registry']['expires'] -= 200
        self.assertEqual(self.check(), self.end-200)
        self.assertEqual(self.check(self.spare), self.end-100)

    def test_hidden_overlap_and_mixed_ancestry_leave_reserve_usable(self):
        for edge in (['scan','facts'], ['scan','ingest'], ['notes'], ['alias']):
            with self.subTest(edge=edge):
                self.nodes['alias'] = dict(capture=' ＬＥＤＧＥＲ-2 ',expires=self.end)
                self.nodes['archive']['parents'] = edge
                self.assertIsNone(self.check())
                self.assertEqual(self.check(self.spare), self.end)

    def test_untrusted_packet_cannot_supply_its_own_lineage_or_replace_the_receipt(self):
        for replacement in (dict(ref='fresh'), dict(month='2026-01'), dict(complete=1),
                            dict(project='other'), dict(revision='r2'), dict(checkpoint='another'),
                            dict(roots=['spare']), dict(rows=[['x',3],['y',6]])):
            with self.subTest(replacement=replacement):
                self.assertIsNone(self.check(dict(self.packet,**replacement)))
        self.scope['holders']['registry']['sources'] = ['spare']
        self.assertIsNone(self.check())

    def test_incomplete_primary_cannot_be_rescued_by_an_unrelated_witness(self):
        for invalid in (dict(parents=['unknown']),dict(parents=['facts']),dict(parents=[]),
                        dict(parents=[' ']),dict(capture='erp',parents=['notes']),dict(revoked=True),
                        dict(capture='erp',expires=1),dict(capture='erp',expires=float('inf'))):
            with self.subTest(invalid=invalid):
                self.nodes['ingest'] = {'expires':self.end,**invalid}
                with self.assertRaisesRegex(ValueError, 'events 2026-02'):
                    self.check(self.spare)

    def test_primary_coverage_and_register_cannot_be_weakened(self):
        original = deepcopy(self.grant)
        for patch in (dict(scopes={}),dict(project='another'),dict(revision='obsolete'),
                      dict(revoked=True),dict(expires=0),dict(nodes={})):
            with self.subTest(patch=patch):
                self.grant['origins'] = dict(original['origins'],**patch)
                with self.assertRaises(ValueError):
                    self.check()
        self.grant = original
        self.grant['controls']['events']['primary'].append('notes')
        with self.assertRaises(ValueError):
            self.check()
        del self.grant['origins']
        with self.assertRaises(ValueError):
            self.check()

    def test_bad_alternative_is_not_an_independent_origin(self):
        for invalid in (dict(parents=['archive']),dict(parents=['unknown']),dict(capture=''),
                        dict(capture='one',revoked=True),dict(capture='two',expires=0),
                        dict(capture='three',expires=True)):
            with self.subTest(invalid=invalid):
                self.nodes['scan'] = {'expires':self.end,**invalid}
                self.assertIsNone(self.check())
                self.assertEqual(self.check(self.spare), self.end)
        self.nodes['scan'] = dict(capture='scan', expires=self.end)
        self.nodes['ScAn'] = dict(capture='fake', expires=self.end)
        self.assertIsNone(self.check())

    def test_revocation_after_a_valid_read(self):
        self.assertEqual(self.check(),self.end)
        self.scope['holders']['registry']['revoked'] = True
        self.assertIsNone(self.check())
        self.assertEqual(self.check(self.spare),self.end)
        self.scope['revoked'] = True
        with self.assertRaises(ValueError):
            self.check(self.spare)

    def test_bounded_graph_and_legitimate_diamond(self):
        self.nodes['paper'] = dict(parents=['scan'],expires=self.end)
        self.nodes['archive']['parents'].append('paper')
        self.assertEqual(self.check(), self.end)
        self.nodes['archive']['parents'] = ['n0']
        for i in range(80):
            self.nodes['n'+str(i)] = dict(parents=['n'+str(i+1)],expires=self.end)
        self.nodes['n80'] = dict(capture='secondary',expires=self.end)
        self.assertIsNone(self.check())
        self.assertEqual(self.check(self.spare),self.end)

    def test_service_rechecks_ancestry_at_finalization_and_compares_every_good_reserve(self):
        m,a,g,fetch = setup()
        q = g['task']['request']
        packets = ontology_api.collect(g,fetch)
        office = packets['auditCheck'][MONTH]['receiptOffice']
        register = dict(primary=['warehouse'], holders={
            'receiptOffice':dict(sources=['receiver'],digest=ontology.digest(office),expires=self.end)})
        nodes = {'warehouse':dict(parents=['ingest'],expires=self.end),
                 'ingest':dict(capture='dispatcher',expires=self.end),
                 'receiver':dict(parents=['scans'],expires=self.end),
                 'scans':dict(capture='paper',expires=self.end)}
        g['origins'] = dict(project=g['project'],revision=g['revision'],nodes=nodes,
                            scopes={'auditCheck':{MONTH:register}})
        def send(request):
            return ontology_api.answer(m,a,g,request,packets)
        stage = send(q)
        self.assertNotIn('rows',stage)
        nodes['scans']['capture'] = 'dispatcher'
        with self.assertRaisesRegex(ValueError, 'no current independent record'):
            send(dict(op='finalize',request=q,receipt=stage['receipt'],revision=m['revision']))
        nodes['archive'] = dict(capture='archive',expires=self.end)
        g['controls']['auditCheck']['holders']['backup'] = ['archive']
        reserve = dict(office,holder='backup',roots=['archive'])
        packets['auditCheck'][MONTH]['backup'] = reserve
        register['holders']['backup'] = dict(sources=['archive'],digest=ontology.digest(reserve),expires=self.end)
        self.assertEqual(ontology_api.final_answer(send,q)['rows'],[[3]])
        nodes['scans']['capture'] = 'paper'
        reserve['rows'] = deepcopy(reserve['rows'])
        reserve['rows'][0][2] += 1
        register['holders']['backup']['digest'] = ontology.digest(reserve)
        with self.assertRaisesRegex(ValueError, 'disagree'):
            send(q)


if __name__ == '__main__':
    unittest.main()
