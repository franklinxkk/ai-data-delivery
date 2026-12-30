from copy import deepcopy
from test_onsite_acquisition import simulate, SCOPE
import test_onsite_custody as fixtures
from scripts import ontology as o
import unittest


class CompetingRecords(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.Custody.setUpClass()
        cls.template = fixtures.Custody()
        cls.template.setUp()

    def setUp(self):
        self.c = deepcopy(self.template)
        self.a, regs, feeds = simulate(self.c.docs, backup=True)
        self.c.read = self.a.read
        self.reg, self.source = regs['hours'], feeds['hours']
        self.other = self.source['backup']['data']

    def lock(self):
        self.reg['records']['backup']['digest'] = o.digest(self.other)

    def test_total_conflict_blocks_issuance_and_delivery(self):
        self.assertEqual(self.a.inspect(*SCOPE)['checked'], ['backup'])
        self.c.issue()
        self.assertEqual(self.c.serve()['rows'], [[3]])
        self.other[0]['quantity'] = 0
        self.lock()
        status = self.a.inspect(*SCOPE)
        self.assertFalse(status['ready'])
        self.assertEqual(status['selected'], 'actions')
        self.assertIn('冲突',status['gaps'][-1]['reason'])
        self.assertRaises(ValueError,self.c.serve)
        self.assertRaises(ValueError,self.c.issue)

    def test_reversal_and_unverified_or_related_copies_do_not_veto(self):
        self.other[0]['quantity'] = 0
        self.assertTrue(self.a.inspect(*SCOPE)['ready'])
        self.lock()
        self.reg['nodes']['paper originals']['parents'] = ['vouchers']
        self.assertTrue(self.a.inspect(*SCOPE)['ready'])
        self.reg['nodes']['paper originals']['parents'] = []
        self.other[0]['at'] = self.reg['approved_at']
        self.lock()
        self.assertTrue(self.a.inspect(*SCOPE)['ready'])
        self.other[0]['at'] -= 1
        self.other.extend([dict(self.other[0],id='extra1',quantity=2),dict(self.other[0],id='extra2',quantity=-1)])
        self.lock()
        self.assertEqual(self.a.inspect(*SCOPE)['checked'], ['backup'])

    def test_withdrawal_during_challenge(self):
        old = self.a._feeds['backup']
        def change(*args):
            self.reg['nodes']['intake']['enabled'] = False
            return old(*args)
        self.a._feeds['backup'] = change
        self.assertFalse(self.a.inspect(*SCOPE)['ready'])
