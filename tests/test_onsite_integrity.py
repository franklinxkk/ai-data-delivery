import json
import unittest
from copy import deepcopy

from scripts import onsite_integrity as controls
from scripts.onsite_assets import collect


class Integrity(unittest.TestCase):
    def setUp(self):
        raw = dict(project='demo', title='封单', documents=[
            dict(id='rule', month='2026-03', title='口径', version='1', text='已过账', kind='policy')],
            objects=[
                dict(id='orders', name='封单', key='id', columns=['id', 'line_count', 'total'],
                     rows=[['privateId', 2, 0], [2, 0, 0], [3, 2, 0.3]]),
                dict(id='lines', name='明细', key='seq', columns=['seq', 'order_id', 'amount', 'state'],
                     rows=[[1, 'privateId', 7, 'posted'], [2, 'privateId', -7, 'posted'],
                           [3, 2, None, 'void'], [4, 3, 0.1, 'posted'], [5, 3, 0.2, 'posted']])],
            relations=[dict(left='lines', leftKey='order_id', right='orders', rightKey='id')])
        self.a, report = collect(raw)
        self.assertFalse(report['blockers'])
        self.parent, self.child = [obj['rows'] for obj in self.a['objects']]
        self.c = dict(parent='orders', child='lines', foreign_key='order_id', count='line_count',
                      sum=dict(parent='total', child='amount'),
                      where=dict(column='state', include=['posted'], known=['posted', 'void']))

    def fail_with(self, code):
        report = controls.validate(self.a, [self.c])
        self.assertFalse(report['ok'])
        self.assertIn(code, [x['code'] for x in report['checks'][0]['issues']])
        self.assertNotIn('privateId', json.dumps(report))
        with self.assertRaisesRegex(ValueError, code):
            controls.require_valid(self.a, [self.c])
        return report['checks'][0]['issues'][0]

    def test_exact_decimal_and_status_scope(self):
        before = deepcopy((self.a, self.c))
        report = controls.require_valid(self.a, [self.c])
        self.assertTrue(report['ok'])
        self.assertEqual(report['checks'][0]['included'], 4)
        self.assertFalse(report['independent_verified'])
        self.assertEqual(before, (self.a, self.c))
        self.child[4][2] = 0.20000000000000004
        self.fail_with('sum_mismatch')

    def test_missing_cancelling_pair(self):
        del self.child[:2]
        self.assertEqual(self.fail_with('count_mismatch')['first_row'], 1)

    def test_shift_between_orders(self):
        self.child[0][1], self.child[3][1] = 3, 'privateId'
        self.assertEqual(self.fail_with('sum_mismatch')['count'], 2)

    def test_unrelated_errors_are_reported_together(self):
        self.child[2][3] = 'unregistered'
        self.child[3][2] = None
        del self.child[:2]
        errors = controls.validate(self.a, [self.c])['checks'][0]['issues']
        self.assertEqual({e['code'] for e in errors},
                         {'count_mismatch', 'unknown_state', 'invalid_value'})

    def test_empty_requires_explicit_controls(self):
        self.child.clear()
        self.fail_with('count_mismatch')
        self.parent[:] = [[0, 0, 0]]
        controls.require_valid(self.a, [self.c])
        self.parent.clear()
        self.fail_with('no_controls')

    def test_invalid_inputs_even_on_excluded_rows(self):
        for side, row, col, value, code in [
                ('parent', 0, 1, -1, 'invalid_count'), ('parent', 1, 1, None, 'invalid_count'),
                ('parent', 1, 2, None, 'invalid_total'), ('parent', 1, 0, 3, 'invalid_key'),
                ('child', 0, 2, None, 'invalid_value'), ('child', 1, 2, '7', 'invalid_value'),
                ('child', 2, 3, None, 'unknown_state'), ('child', 2, 3, 'late', 'unknown_state'),
                ('child', 2, 0, 1, 'invalid_key'), ('child', 2, 0, ' ', 'invalid_key'),
                ('child', 2, 1, '2', 'orphan'), ('child', 2, 1, None, 'orphan')]:
            with self.subTest(code=code, value=value):
                cells = getattr(self, side)[row]
                old, cells[col] = cells[col], value
                self.fail_with(code)
                cells[col] = old

    def test_count_only_without_filter_and_invalid_specs(self):
        plain = {k: v for k, v in self.c.items() if k not in ('where', 'sum')}
        self.parent[1][1] = 1
        controls.require_valid(self.a, [plain])
        for bad in [None, {}, [], [None], [dict(plain, sql='select 1')], [dict(plain, count='id')],
                    [dict(plain, sum=None)], [dict(plain, foreign_key='seq')], [dict(plain, parent=[])],
                    [dict(plain, where=dict(self.c['where'], known=['void']))],
                    [dict(plain, where=dict(self.c['where'], include=[]))],
                    [dict(plain, where=dict(self.c['where'], known=['posted', 'posted']))]]:
            with self.subTest(bad=bad):
                self.assertRaises(ValueError, controls.require_valid, self.a, bad)
        result = controls.validate(self.a, [plain, self.c])
        self.assertEqual([r['ok'] for r in result['checks']], [True, False])
        self.assertFalse(result['ok'])

    def test_only_registered_relations(self):
        self.assertFalse(controls.candidates(self.a)[0]['confirmed'])
        self.a['relations'].clear()
        self.assertEqual(controls.candidates(self.a), [])
        self.fail_with('invalid_control')
