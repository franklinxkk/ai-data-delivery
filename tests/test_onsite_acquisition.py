"""Local customer services. The simulated register is frozen before fault injection."""
from copy import deepcopy
import json
import unittest

from examples.ontology.intent import MONTH
from scripts import ontology as o
from scripts.onsite_acquisition import Acquirer


SCOPE = 'fleet', 'hours', MONTH


def connect(registers, records, calls=None):
    def callback(name):
        def load(project, entry, month):
            if calls is not None:
                calls.append((name,project,entry,month))
            return records[entry][name]
        return load
    feeds = {k: callback(k) for k in next(iter(records.values()))}
    return Acquirer(lambda project,entry,month:registers[entry], feeds)


def simulate(docs, backup=False):
    registers, records = {}, {}
    for entry, doc in docs.items():
        scope = {k:doc[k] for k in ('project','entry','month','enabled')}
        reg = registers[entry] = dict(scope, approved_at=doc['approved_at'], records={}, nodes={})
        originals = records[entry] = {}
        sources = dict(operation='operations', **{k:v[0] for k,v in doc['origins'].items()})
        if backup:
            sources['backup'] = 'paper originals'
        for feed, key in sources.items():
            data = deepcopy(doc['actions' if feed == 'backup' else feed])
            originals[feed] = dict(scope, version='v1', data=data)
            reg['records'][feed] = dict(source=key, version='v1', digest=o.digest(data))
            reg['nodes'][key] = dict(enabled=True, parents=[])
    return connect(registers, records), registers, records


class Acquisition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_onsite_custody import Custody
        Custody.setUpClass()
        cls.fixture = Custody()
        cls.fixture.setUp()

    def setUp(self):
        self.c = deepcopy(self.fixture)
        self.a, self.regs, self.sources = simulate(self.c.docs, backup=True)
        self.reg, self.rows = self.regs['hours'], self.sources['hours']
        self.nodes = self.reg['nodes']
        self.c.read = self.a.read

    def test_issue_reopen_and_local_revocation(self):
        self.c.issue()
        self.c.x.w = json.loads(json.dumps(self.c.x.w))
        self.regs['audit']['enabled'] = False
        self.rows['backup']['enabled'] = False
        self.c.read = connect(self.regs,self.sources).read
        self.assertEqual(self.c.serve()['rows'], [[3]])
        def revoke():
            self.rows['actions']['enabled'] = False
            return self.c.c.inputs()
        self.assertRaises(ValueError, self.c.serve, revoke)
        self.assertRaises(ValueError, self.c.serve)
        self.rows['actions']['enabled'] = True
        self.assertEqual(self.c.serve()['rows'], [[3]])

    def test_backup_chosen_without_reading_shared_copy(self):
        self.nodes['vouchers']['parents'] = ['renamed']
        self.nodes['renamed'] = dict(enabled=True, parents=['old export'])
        self.nodes['old export'] = dict(enabled=True, parents=['intake'])
        calls = []
        a = connect(self.regs,self.sources,calls)
        status = a.inspect(*SCOPE)
        self.assertTrue(status['ready'])
        self.assertEqual(status['selected'], 'backup')
        self.assertIn('batch',status['gaps'][0]['reason'])
        self.assertNotIn(('actions', *SCOPE), calls)
        self.assertIn(('backup', *SCOPE), calls)
        self.c.read = a.read
        self.c.issue()
        self.assertEqual(self.c.serve()['rows'], [[3]])
        self.nodes['vouchers']['parents'].clear()
        self.assertEqual(a.inspect(*SCOPE)['selected'], 'backup')
        self.assertEqual(self.c.serve()['rows'], [[3]])

    def test_no_fallback_after_selection_or_restart(self):
        self.c.issue()
        self.nodes['vouchers']['enabled'] = False
        self.assertRaises(ValueError,self.a.read,*SCOPE)
        other = connect(self.regs,self.sources)
        self.assertEqual(other.inspect(*SCOPE)['selected'], 'backup')
        self.c.read = other.read
        self.assertRaisesRegex(ValueError, 'changed', self.c.serve)

    def test_bad_total_cannot_choose_a_better_match(self):
        self.rows['actions']['data'][0]['quantity'] = 0
        self.reg['records']['actions']['digest'] = o.digest(self.rows['actions']['data'])
        calls = []
        status = connect(self.regs,self.sources,calls).inspect(*SCOPE)
        self.assertFalse(status['ready'])
        self.assertEqual(status['selected'], 'actions')
        self.assertIn('合计',status['gaps'][0]['reason'])
        self.assertNotIn(('backup',*SCOPE), calls)
        self.assertRaises(ValueError,self.c.issue)

    def test_equal_totals_do_not_choose_the_meaning(self):
        self.c.ar['assets'] = deepcopy(self.c.ar['assets'])
        batch = self.c.ar['assets']
        batch['objects'][0]['rows'][1][3] = '2026-03-05'
        self.c.ar['batch']['digest'] = o.digest(batch)
        self.c.ar['orders'][1]['amount'] = self.c.ar['dispatch']['entries'][1]['amount'] = 3
        self.c.wrap()
        for doc in self.c.docs.values():
            doc['batch'] = batch
        d = self.c.docs['audit']
        d['order']['amount'] = d['execution']['amount'] = 3
        d['actions'].append(dict(d['actions'][0], id='third'))
        adapter, _, _ = simulate(self.c.docs)
        self.c.read = adapter.read
        self.assertTrue(adapter.inspect(*SCOPE)['ready'])
        self.assertTrue(adapter.inspect('fleet','audit',MONTH)['ready'])
        self.assertRaisesRegex(ValueError, 'uniquely', self.c.issue)

    def test_all_parents_and_diamond(self):
        self.nodes['signed rota']['parents'] = ['left','right']
        for side in ('left','right'):
            self.nodes[side] = dict(enabled=True, parents=['common'])
        self.nodes['common'] = dict(enabled=True, parents=[])
        doc = self.a.read(*SCOPE)
        self.assertEqual(doc['origins']['order'], ['common','left','right','signed rota'])
        self.nodes['signed rota']['parents'].reverse()
        self.assertEqual(doc, self.a.read(*SCOPE))
        for parent, why in [('intake','共用'),('INTAKE','共用'),('missing','未登记'),('left','循环')]:
            with self.subTest(parent=parent):
                self.nodes['common']['parents'] = [parent]
                if parent == 'INTAKE':
                    self.nodes[parent] = dict(enabled=True, parents=[])
                status = self.a.inspect(*SCOPE)
                self.assertFalse(status['ready'])
                self.assertIn(why,status['gaps'][0]['reason'])
        self.nodes['common']['parents'] = []
        self.nodes['common']['enabled'] = False
        self.assertRaisesRegex(ValueError, '撤回', self.a.read, *SCOPE)

    def test_no_independent_candidate_and_no_trust_in_wrapper(self):
        self.reg['records']['actions']['source'] = 'intake'
        self.nodes['paper originals']['parents'] = ['duty log']
        status = self.a.inspect(*SCOPE)
        self.assertFalse(status['ready'])
        self.assertEqual([g['feed'] for g in status['gaps']], ['actions','backup'])
        self.assertTrue(all(g['owner'] and g['next'] for g in status['gaps']))
        self.assertRaises(ValueError, self.c.issue)
        self.nodes['paper originals']['parents'].clear()
        self.c.ar['record']['roots'] = ['renamed by the planner']
        self.assertRaisesRegex(ValueError, 'unregistered source', self.c.issue)

    def test_mismatched_envelopes_and_missing_originals(self):
        for feed in ('operation','batch','order','execution','actions'):
            original = self.rows[feed]
            for name,value in [('version','v2'),('project','foreign'),('month','2024-04'),
                               ('entry','other'),('enabled',1),('roots',['paper originals'])]:
                with self.subTest(feed=feed,name=name):
                    self.rows[feed] = dict(original, **{name:value})
                    status = self.a.inspect(*SCOPE)
                    self.assertFalse(status['ready'])
                    self.assertEqual(status['gaps'][0]['feed'],feed)
            self.rows[feed] = original
        del self.rows['order'], self.rows['execution']
        report = self.a.inspect(*SCOPE)
        self.assertEqual([g['feed'] for g in report['gaps']], ['order','execution'])
        self.assertFalse(self.a.inspect('fleet','hours','2025-04')['ready'])
        self.assertFalse(self.a.inspect('other','hours',MONTH)['ready'])

    def test_changed_content_despite_equal_amount(self):
        self.rows['operation']['data']['action'] = 'new use'
        self.rows['batch']['data']['objects'][0]['rows'][1][3] = '2026-03-05'
        self.rows['order']['data']['caption'] = 'new caption'
        self.rows['execution']['data']['quote'] = 'new quote'
        self.rows['actions']['data'][0]['id'] = 'substituted'
        status = self.a.inspect(*SCOPE)
        self.assertFalse(status['ready'])
        self.assertEqual(len(status['gaps']), 5)
        self.assertTrue(all('摘要' in g['reason'] for g in status['gaps']))
        self.assertNotIn('substituted',str(status))

    def test_equal_content_new_version_or_lineage(self):
        self.c.issue()
        self.reg['records']['operation']['version'] = self.rows['operation']['version'] = 'v2'
        self.assertRaisesRegex(ValueError,'operation',self.a.read,*SCOPE)
        self.c.read = connect(self.regs,self.sources).read
        self.assertRaisesRegex(ValueError,'changed',self.c.serve)
        self.reg['records']['operation']['version'] = self.rows['operation']['version'] = 'v1'
        self.nodes['operations']['parents'] = ['signed rota']
        self.c.read = connect(self.regs,self.sources).read
        self.assertRaisesRegex(ValueError,'changed',self.c.serve)

    def test_during_read_and_sanitized_exception(self):
        def registry(*scope):
            return self.reg
        def withdraw(*scope):
            self.nodes['intake']['enabled'] = False
            return self.rows['actions']
        feeds = {k:(lambda *scope, key=k:self.rows[key]) for k in self.rows}
        feeds['actions'] = withdraw
        self.assertRaisesRegex(ValueError, '期间', Acquirer(registry,feeds).read,*SCOPE)
        self.nodes['intake']['enabled'] = True
        def unavailable(*scope):
            raise RuntimeError('private customer details')
        feeds['actions'] = unavailable
        adapter = Acquirer(registry, feeds)
        feeds['actions'] = lambda *scope:self.rows['actions']
        report = adapter.inspect(*SCOPE)
        self.assertFalse(report['ready'])
        self.assertNotIn('private',str(report))
        self.assertRaises(ValueError, Acquirer, 'not a callback', feeds)
        self.assertRaises(ValueError, Acquirer, registry, dict(feeds, batch=self.rows['batch']))

    def test_reversals_and_invalid_vouchers(self):
        rows = self.rows['actions']['data']
        def inspect():
            self.reg['records']['actions']['digest'] = o.digest(rows)
            return self.a.inspect(*SCOPE)['ready']
        rows.extend([dict(rows[0],quantity=v,id='extra'+str(i)) for i,v in enumerate((0,.1,.2,-.3))])
        self.assertTrue(inspect())
        original = rows[0]
        for k,v in [('id','105'),('id',rows[1]['id']),('at',200),('quantity',True),('owner','other'),
                    ('entry','audit'),('project','another'),('month','2025-01')]:
            with self.subTest(k=k):
                rows[0] = dict(original, **{k:v})
                self.assertFalse(inspect())

    def test_bounded_invalid_material(self):
        for i in range(129):
            self.nodes[str(i)] = dict(enabled=True, parents=[str(i-1)] if i else [])
        self.nodes['intake']['parents'] = ['128']
        self.assertRaisesRegex(ValueError,'上限',self.a.read,*SCOPE)
        self.nodes['intake']['parents'] = []
        for amount in (10**400, True, '3', None):
            self.rows['order']['data']['amount'] = amount
            self.reg['records']['order']['digest'] = o.digest(self.rows['order']['data'])
            status = self.a.inspect(*SCOPE)
            self.assertFalse(status['ready'])
            self.assertEqual(status['gaps'][0]['feed'], 'order')

    def test_same_ancestors_but_changed_edges(self):
        self.nodes['duty log']['parents'] = ['sheet','desk']
        for node in ('sheet','desk'):
            self.nodes[node] = dict(enabled=True, parents=[])
        self.c.issue()
        self.nodes['duty log']['parents'] = ['sheet']
        self.nodes['sheet']['parents'] = ['desk']
        self.c.read = connect(self.regs, self.sources).read
        self.assertRaisesRegex(ValueError, 'changed', self.c.serve)
