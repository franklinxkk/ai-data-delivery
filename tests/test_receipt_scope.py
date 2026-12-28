import time
import unittest

from scripts import ontology as o, ontology_api as api


JAN, FEB, MAR = MONTHS = ['2026-01', '2026-02', '2026-03']


class ReceiptScope(unittest.TestCase):
    def setUp(self):
        self.rows = [
            [1, 'A', 1, '2026-01-31', JAN, 2, '2026-01-31'],
            [2, 'B', 1, '2026-02-01', FEB, 3, '2026-02-02'],
            [3, 'C', 1, '2026-03-10', MAR, 4, '2026-03-11'],
        ]
        self.assets = dict(project='hire', title='Hire', relations=[], objects=[
            dict(id='slips', key='seq', name='Receipts', rows=self.rows,
                 columns=['seq', 'voucher', 'rev', 'day', 'service_month', 'days', 'received']),
            dict(id='calendar', key='m', name='Months', columns=['m'], rows=[[m] for m in MONTHS])],
            documents=[dict(id='terms', month=JAN, version='1', title='Rent',
                            text='8 per day. Accept receipts through day 5 of the next month.')])
        self.evidence = dict(key=['voucher'], revision='rev', values=['day', 'days'],
                             calendar=dict(table='slips', on={'seq': 'seq'}, date='day'))
        self.bill = dict(id='bill', name='Rent', description='One bill per receipt',
                         depends=['slips'], sources=['terms'], grain=['voucher'],
                         fields={'voucher': 'Receipt', 'cost': 'Rent'}, sql="""
            SELECT voucher, days * :rate AS cost FROM (
                SELECT voucher, days, row_number() OVER (
                    PARTITION BY voucher ORDER BY rev DESC, seq
                ) AS rn FROM slips WHERE day >= :start AND day < :end
            ) WHERE rn = 1""")
        self.form = dict(project='hire', evidence={'slips': self.evidence},
                         parameters={'rate': [dict(since=JAN, value=8, source='terms')]},
                         nodes=[self.bill, dict(id='months', name='Months', description='Calendar',
                             depends=['calendar'], sources=['terms'], grain=['m'], fields={'m': 'Month'},
                             sql='SELECT m FROM calendar WHERE m = :month')])

    def query(self, model, months=MONTHS, node='bill', assets=None):
        assets = assets or self.assets
        grant = dict(enabled=True, expires=time.time() + 60, project='hire', months=MONTHS,
                     revision=model['revision'], nodes=[node],
                     documents=[d['id'] for d in assets['documents']])
        return api.answer(model, assets, grant, dict(op='query', node=node, months=months))

    def test_same_revision_cannot_move_to_another_month_unnoticed(self):
        self.rows[1][1] = 'A'
        with self.assertRaisesRegex(ValueError, 'conflict'):
            o.publish(self.form, self.assets, MONTHS)

    def test_isolate_both_disputed_months_but_keep_independent_results(self):
        self.rows[1][1] = 'A'
        model = o.publish(dict(self.form, conflicts='isolate'), self.assets, MONTHS)
        for month in [JAN, FEB]:
            with self.subTest(month=month):
                self.assertIn('bill', model['holds'][month])
                self.assertCountEqual(model['holds'][month]['bill']['slips'][0]['records'], [1, 2])
                with self.assertRaisesRegex(ValueError, 'conflict'):
                    self.query(model, [month])
        self.assertEqual(self.query(model, [MAR])['rows'], [[MAR, 'C', 32]])
        self.assertEqual(self.query(model, node='months')['rows'], [[m, m] for m in MONTHS])

    def test_number_reuse_when_month_is_part_of_business_key(self):
        self.rows[1][1] = 'A'
        self.evidence['key'].append('service_month')
        model = o.publish(self.form, self.assets, MONTHS)
        self.assertEqual(self.query(model)['rows'], [[JAN, 'A', 16], [FEB, 'A', 24], [MAR, 'C', 32]])

    def test_event_date_alone_can_conflict_even_on_a_single_month_request(self):
        self.evidence['values'] = ['days']
        self.rows.append([4, 'A', 1, '2026-02-01', FEB, 2, '2026-02-02'])
        model = o.publish(dict(self.form, conflicts='isolate'), self.assets, [JAN])
        self.assertEqual(model['holds'][JAN]['bill']['slips'][0]['fields'], ['day'])

    def test_parent_calendar_conflicts_reach_dependent_nodes_only(self):
        self.evidence.update(values=['service_month','days'],
                             calendar=dict(table='calendar', on={'service_month':'m'}, date='first'))
        months = self.assets['objects'][1]
        months.update(columns=['m','first'], rows=[[m,m+'-01'] for m in MONTHS])
        self.rows[1][1] = 'A'
        self.form['nodes'].append(dict(id='totals', name='Total', description='Total rent',
            depends=['bill'], sources=['terms'], grain=[], fields={'cost':'Total rent'},
            sql='SELECT sum(cost) AS cost FROM bill'))
        model = o.publish(dict(self.form, conflicts='isolate'), self.assets, MONTHS)
        for m in [JAN,FEB]:
            self.assertEqual(set(model['holds'][m]), {'bill','totals'})
        self.assertFalse(model['holds'][MAR])
        self.assertEqual(self.query(model, [MAR], 'totals')['rows'], [[MAR,32]])

    def test_only_bound_parameters_can_be_amended(self):
        self.form['parameters']['legacy'] = [dict(since=JAN, value=7, source='terms')]
        sql = self.bill['sql']
        doc = dict(id='sale', month=FEB, title='Offer', version='1', text='6 per day in February')
        for fragment in ('/* :legacy */', '-- :legacy\n', "AND 'old '' :legacy' <> ''"):
            with self.subTest(fragment=fragment):
                self.bill['sql'] = sql + ' ' + fragment
                model = o.publish(self.form, self.assets, MONTHS)
                with self.assertRaisesRegex(ValueError, 'no consumer'):
                    o.amend(model, self.assets, doc, 'legacy', 6, [], until=FEB)
                assets, updated, _ = o.amend(model, self.assets, doc, 'rate', 6, [], until=FEB)
                result = self.query(updated, assets=assets)
                self.assertEqual(result['rows'], [[JAN, 'A', 16], [FEB, 'B', 18], [MAR, 'C', 32]])
                self.assertEqual(set(result['evidence'][FEB]['parameters']), {'rate'})

    def test_cutoff_filters_input_before_revision_selection_including_last_day(self):
        self.rows.extend([
            [4, 'B', 2, '2026-02-01', FEB, 5, '2026-03-05'],
            [5, 'B', 3, '2026-02-01', FEB, 9, '2026-03-06'],
        ])
        self.evidence.update(received='received', cutoff='closing')
        self.form['parameters']['closing'] = [dict(since=JAN, value=5, source='terms')]
        model = o.publish(self.form, self.assets, MONTHS)
        self.assertEqual(self.query(model, [FEB])['rows'], [[FEB, 'B', 40]])
        doc = dict(id='extension', month=FEB, title='Extension', version='1',
                   text='Accept February receipts through March 6.')
        assets, updated, _ = o.amend(model, self.assets, doc, 'closing', 6, [], until=FEB)
        result = self.query(updated, assets=assets)
        self.assertEqual(result['rows'], [[JAN, 'A', 16], [FEB, 'B', 72], [MAR, 'C', 32]])
        self.assertEqual(result['evidence'][FEB]['parameters']['closing']['value'], 6)


if __name__ == '__main__':
    unittest.main()
