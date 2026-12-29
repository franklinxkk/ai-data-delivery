"""The receipt cutoff selects rows before SQL, but is still a reviewed rule."""
import time
import unittest

from scripts import ontology as model, ontology_api as api


JAN, FEB, MAR = MONTHS = ['2026-01', '2026-02', '2026-03']


class CutoffAttestation(unittest.TestCase):
    def setUp(self):
        self.assets = dict(project='cash', title='Monthly settlement', relations=[], documents=[
            dict(id='ledger', kind='original', month=JAN, version='1', title='Ledger', text='Receipts A-C'),
            dict(id='terms', kind='policy', month=JAN, version='1', title='Terms',
                 text='12 per unit. Accept through day 5 of the following month.')], objects=[
            dict(id='slips', key='seq', name='Receipts',
                 columns=['seq', 'item', 'day', 'received', 'rev', 'qty'], rows=[
                     [1, 'A', '2026-01-31', '2026-02-05', 1, 3],
                     [2, 'B', '2026-02-10', '2026-03-05', 1, 3],
                     [3, 'B', '2026-02-10', '2026-03-06', 2, 8],
                     [4, 'C', '2026-03-01', '2026-03-02', 1, 4]]),
            dict(id='calendar', key='m', name='Months', columns=['m'], rows=[[m] for m in MONTHS])])
        self.form = dict(project='cash', parameters={'closing': [dict(since=JAN, value=5, source='terms')]},
            evidence={'slips': dict(key=['item'], revision='rev', values=['day', 'qty'],
                                    calendar=dict(table='slips', on={'seq': 'seq'}, date='day'),
                                    received='received', cutoff='closing')}, nodes=[
                dict(id='accepted', name='Accepted', description='Latest eligible revision',
                     grain=['item'], depends=['slips'], sources=['ledger'], requires={'ledger': 'original'},
                     fields={'item': 'Item', 'qty': 'Units'}, sql="""
                     SELECT item, qty FROM (SELECT item, qty,
                         row_number() OVER (PARTITION BY item ORDER BY rev DESC) AS rn
                         FROM slips WHERE day>=:start AND day<:end) WHERE rn=1"""),
                dict(id='amount', name='Settlement', description='Amount by item',
                     grain=['item'], depends=['accepted'], sources=['terms'], requires={'terms': 'policy'},
                     fields={'item': 'Item', 'fee': 'Amount'}, sql='SELECT item, qty*12 AS fee FROM accepted'),
                dict(id='months', name='Months', description='Calendar', grain=['m'], depends=['calendar'],
                     sources=['terms'], fields={'m': 'Month'}, sql='SELECT m FROM calendar WHERE m=:month')])
        self.query = dict(op='query', node='amount', months=[FEB])

    def amend(self, kind):
        original = model.publish(self.form, self.assets, MONTHS)
        doc = dict(id='extension', kind=kind, month=FEB, version='1', title='Extension',
                   text='Accept February receipts through March 6.')
        self.data, self.release, impact = model.amend(original, self.assets, doc, 'closing', 6, [], until=FEB)
        self.assertEqual(impact['replayed'], {JAN: [], FEB: ['accepted', 'amount'], MAR: []})
        self.grant = dict(enabled=True, project='cash', revision=self.release['revision'],
                          expires=time.time()+60, nodes=['amount', 'months'], months=MONTHS, tables=[],
                          documents=[d['id'] for d in self.data['documents']], attestations={
                              d['id']: dict(kind=d['kind'], digest=model.digest(d), reference='approval',
                                            months=[FEB] if d['id']=='extension' else MONTHS)
                              for d in self.data['documents']})

    def ask(self, q):
        return api.answer(self.release, self.data, self.grant, q)

    def check_scope(self):
        with self.assertRaisesRegex(ValueError, 'extension.*policy'):
            self.ask(self.query)
        self.assertEqual(self.ask(dict(self.query, months=[JAN, MAR]))['rows'], [[JAN, 'A', 36], [MAR, 'C', 48]])
        self.assertEqual(self.ask(dict(self.query, node='months'))['rows'], [[FEB, FEB]])
        nodes = {n['id']: n for n in self.ask(dict(op='catalog'))['nodes']}
        self.assertFalse(nodes['amount']['availability'][FEB]['available'])

    def test_published_cutoff_policy_reaches_downstream_amount(self):
        self.form['nodes'][0]['requires'][':closing'] = 'policy'
        self.amend('manual')
        self.check_scope()
        self.amend('policy')
        result = self.ask(self.query)
        self.assertEqual(result['rows'], [[FEB, 'B', 96]])
        self.assertEqual(result['evidence'][FEB]['parameters']['closing']['source'], 'extension')
        self.assertEqual(result['claims'][FEB]['extension'], 'policy')

    def test_grant_tightening_invalidates_previous_receipt(self):
        self.amend('manual')
        result = self.ask(self.query)
        self.assertEqual(result['claims'][FEB]['extension'], 'manual')
        proof = dict(op='validate', request=self.query, receipt=result['receipt'],
                     citations={FEB: result['evidence'][FEB]['sources']}, claims=result['claims'])
        self.assertTrue(self.ask(proof)['ok'])
        self.grant['requires'] = {'accepted': {':closing': 'policy'}}
        self.check_scope()
        with self.assertRaisesRegex(ValueError, 'extension.*policy'):
            self.ask(proof)
