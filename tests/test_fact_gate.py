"""Host custody and consumer-visible scope of the list-sheet rehearsal."""
import base64
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from scripts import ontology_api as api
from scripts.ontology import digest
from workbench import fact_gate
from workbench.fact_gate import checked_attach, context, verify
from workbench.projection import catalog
from workbench.semantic_package import read_package
from workbench.serve import ModelWorkspace
from workbench.worksheet import transact


def decision(original):
    return dict(binding=original['binding'], subject=original['subject'], pin=digest(original),
                active=True, since=10, until=20, population=len(original['rows']),
                mode='independent', observed_lineage=['report', 'warehouse'],
                original_lineage=['book'], keys=['id'], distinguish=[['due', 'paid']], requires=[])


class VerifyFacts(unittest.TestCase):
    def setUp(self):
        self.record = dict(binding='batch1', subject='invoices', ref='ledger/418', kind='original',
                           columns=['id', 'due', 'paid'], rows=[['S-1', 8, 0], ['S-2', 2, None]])
        self.claim = decision(self.record)
        self.observation = dict(binding='batch1', subject='invoices', now=10,
                                columns=list(self.record['columns']), rows=deepcopy(self.record['rows']))

    def test_whole_multiset_preserves_duplicate_counts_nulls_and_types(self):
        a, b = self.record['rows']
        self.record['rows'] = [a, a, b]
        claim = decision(self.record)
        receipt = verify(claim, self.record, **dict(self.observation, rows=[b, a, a]))
        self.assertEqual(receipt['rows'], 3)
        self.assertEqual(receipt['decision'], digest(claim))
        self.assertNotIn('S-1', str(receipt))
        for rows in ([a, b], [a, b, b], [a, a, ['S-2', 2, 0]], [a, a, ['S-2', 2.0, None]]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                verify(claim, self.record, **dict(self.observation, rows=rows))

    def test_counterbalancing_errors_name_field_without_exposing_record(self):
        rows = [['S-1', 7, 0], ['S-2', 3, None]]
        with self.assertRaisesRegex(ValueError, 'due') as caught:
            verify(self.claim, self.record, **dict(self.observation, rows=rows))
        self.assertNotIn('S-1', str(caught.exception))
        self.assertNotIn(self.record['ref'], str(caught.exception))

    def test_registration_is_scoped_active_and_time_bounded(self):
        for change in (dict(active=False), dict(active=1), dict(since=11), dict(until=10),
                       dict(binding='batch2'), dict(subject='refunds'), dict(population=1),
                       dict(population=2.0), dict(mode='guess'), dict(distinguish=None),
                       dict(distinguish=[['paid', 'missing']])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify(dict(self.claim, **change), self.record, **self.observation)
        for change in (dict(now=float('nan')), dict(now=True), dict(columns=['id', 'paid', 'due']),
                       dict(rows=[]), dict(rows=[['S-1', 8]]), dict(rows=[['S-1', 8, False]])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify(self.claim, self.record, **dict(self.observation, **change))

    def test_origin_and_custody_cannot_be_replaced_by_identical_values(self):
        for change in (dict(kind='inference'), dict(kind='manual'), dict(ref=' '),
                       dict(subject='refunds'), dict(binding='batch2')):
            source = dict(self.record, **change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify(dict(self.claim, pin=digest(source)), source, **self.observation)
        with self.assertRaises(ValueError):
            verify(self.claim, dict(self.record, ref='another book'), **self.observation)
        for lineage in ([], [' '], ['book', 'WAREHOUSE']):
            with self.subTest(lineage=lineage), self.assertRaises(ValueError):
                verify(dict(self.claim, original_lineage=lineage), self.record, **self.observation)
        upstream = dict(self.claim, mode='recompute', original_lineage=['warehouse'])
        self.assertEqual(verify(upstream, self.record, **self.observation)['mode'], 'recompute')
        with self.assertRaises(ValueError):
            verify(dict(upstream, original_lineage=['REPORT']), self.record, **self.observation)

    def test_equal_numbers_or_missing_amounts_cannot_settle_a_role_swap(self):
        for due, paid in ((7, 7), (1, 1.0), (0.0, -0.0), (2, None), (None, None)):
            source = dict(self.record, rows=[['S-1', due, paid]])
            with self.subTest(due=due, paid=paid), self.assertRaisesRegex(ValueError, 'distinguish'):
                verify(decision(source), source, **dict(self.observation, rows=deepcopy(source['rows'])))


@unittest.skipUnless(hasattr(sqlite3.Connection, 'deserialize'), 'adapter needs SQLite deserialize')
class CheckedHandoff(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name)
        database = root / 'test.sqlite'
        with closing(sqlite3.connect(database)) as db:
            db.executescript("""
                CREATE TABLE invoices(tenant TEXT, id TEXT, due INTEGER, paid INTEGER);
                INSERT INTO invoices VALUES ('N','S-1',8,0),('N','S-2',2,NULL);
                CREATE TABLE refunds(tenant TEXT, id TEXT, due INTEGER, paid INTEGER);
                INSERT INTO refunds VALUES ('N','R-1',4,4),('N','R-2',8,5);
            """)
        tables = ['invoices', 'refunds']
        fields = {k: dict(source=k, type='TEXT' if k == 'id' else 'INTEGER', meaning=k)
                  for k in ['id', 'due', 'paid']}
        spec = dict(namespace='billing', tables={
            name: dict(source=name, key=['id'], grain='bill', required_scope=['tenant'], fields=fields)
            for name in tables})
        service = ModelWorkspace(root).knowledge
        service.import_material(dict(operation_id='initial', revision=0, filename='catalog.sql',
                                     seed_draft=True, content_base64=base64.b64encode(catalog(spec)).decode()))
        roots = []
        for revision, table in enumerate(tables, 1):
            form = dict(name=table, actor='exercise', question='Fully paid?', scope='本批授权对象 · 快照时点',
                        context='bounded', table=table, key='id', fields='id,due,paid',
                        cards=[dict(title='settled', field='paid', op='同列值', value='due',
                                    case='full payment', yes='closed', no='open', quote='amounts match')])
            req = dict(operation_id='create_' + table, revision=revision, form=form)
            preview = transact(service, req)
            req.update(token=preview['token'], accepted={c['id']: c['proposal'] for c in preview['cards']})
            transact(service, req, True)
            roots.append(preview['root'])
        published = service.publish(dict(asset_ids=roots, revision=3, operation_id='export', draft=True))
        bundle = root / 'snapshot.zip'
        bundle.write_bytes(service.download(published['result']['snapshot_id']))
        package = read_package(bundle)
        graph = dict(manifest=package.manifest, items=list(package.index.values()))
        cls.options = dict(package=package, graph=graph, spec=spec, database=database, month='2026-10',
                           model_snapshot=package.manifest['snapshot_id'], roots=roots, tables=tables,
                           scope={'tenant': 'N'}, file_hash=sha256(database.read_bytes()).hexdigest())
        cls.invoice, cls.refund = roots

    def setUp(self):
        binding = context(self.options)
        # Independent expected rows, including the null outcome. Never seed from an API response.
        expected = {self.invoice: [['S-1', 8, 0, 0], ['S-2', 2, None, None]],
                    self.refund: [['R-1', 4, 4, 1], ['R-2', 8, 5, 0]]}
        self.originals = {
            key: dict(binding=binding, subject=key, kind='original', ref='ledger/' + key,
                      columns=['period', 'id', 'due', 'paid', 'test_1'],
                      rows=[['2026-10', *r] for r in rows])
            for key, rows in expected.items()}
        self.policy = dict(active=True, binding=binding, level='independent',
                           roots={key: decision(src) for key, src in self.originals.items()})

    def handoff(self, now=10):
        return checked_attach(self.options, policy=self.policy, originals=self.originals, now=now)

    def test_live_http_rechecks_replacement_withdrawal_and_expiry(self):
        from http.client import HTTPConnection
        import json
        import secrets
        from threading import Thread
        from workbench.fact_gate import checked_provider

        deadline = time.time() + 90
        for decision in self.policy['roots'].values():
            decision.update(since=0, until=deadline)
        access = dict(active=True, roots=[self.invoice, self.refund],
                      until=deadline+30, binding=context(self.options))
        provider = checked_provider(lambda: (self.options, self.policy, self.originals, access))
        self.assertEqual(provider()[2]['expires'], deadline)
        token = secrets.token_hex(24)
        def replace_on_first_read(*_):
            # Different original reference, same rows and time window.
            original = self.originals[self.invoice]
            original['ref'] = 'ledger/reissued'
            self.policy['roots'][self.invoice]['pin'] = digest(original)

        with api.service(provider, token, audit=replace_on_first_read) as server:
            thread = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
            thread.start()
            def read(root, expected):
                node = self.options['package'].index[root]['properties']['chain_id']
                with closing(HTTPConnection(*server.server_address, timeout=5)) as client:
                    body = json.dumps(dict(op='query', node=node, months=['2026-10']))
                    client.request('POST', '/v1', body, {'Authorization': 'Bearer '+token,
                                                       'Content-Type': 'application/json'})
                    response = client.getresponse()
                    value = json.loads(response.read())
                    self.assertEqual(response.status, expected)
                    self.assertEqual('rows' in value, expected == 200)
            try:
                read(self.invoice, 422)
                read(self.invoice, 200)
                self.policy['roots'][self.invoice]['active'] = False
                read(self.invoice, 422)
                read(self.refund, 200)
                access['until'] = time.time()-1
                read(self.refund, 422)
                access.update(until=deadline, roots=[self.invoice])
                read(self.refund, 422)
            finally:
                server.shutdown()
                thread.join(2)

    def test_missing_original_isolated_through_consumer_query_and_restoration(self):
        missing = self.originals.pop(self.invoice)
        model, assets, receipt = self.handoff()
        self.assertEqual(receipt['roots'], [self.refund])
        self.assertEqual(set(receipt['held']), {self.invoice})
        self.assertEqual(set(receipt['verified']), {self.refund})
        self.assertEqual([a['id'] for a in assets['objects']], ['refunds'])
        node, = model['form']['nodes']
        grant = dict(project=assets['project'], revision=model['revision'], enabled=True,
                     expires=time.time()+60, nodes=[node['id']], months=model['months'],
                     documents=node['sources'], tables=[])
        query = dict(op='query', node=node['id'], months=model['months'])
        answer = api.answer(model, assets, grant, query)
        self.assertEqual(answer['columns'], self.originals[self.refund]['columns'])
        self.assertEqual(sorted(answer['rows']), self.originals[self.refund]['rows'])
        invoice_node = self.options['package'].index[self.invoice]['properties']['chain_id']
        with self.assertRaises(ValueError):
            api.answer(model, assets, grant, dict(query, node=invoice_node))
        self.originals[self.invoice] = missing
        self.assertEqual(set(self.handoff()[2]['verified']), {self.invoice, self.refund})

    def test_renewal_withdrawal_and_dependencies(self):
        claims = self.policy['roots']
        claims[self.refund].update(until=30)
        self.assertEqual(self.handoff(20)[2]['roots'], [self.refund])
        claims[self.invoice].update(since=20, until=30)
        self.assertEqual(len(self.handoff(20)[2]['verified']), 2)
        claims[self.refund]['requires'] = [self.invoice]
        self.assertEqual(len(self.handoff(20)[2]['verified']), 2)
        claims[self.invoice]['active'] = False
        with self.assertRaisesRegex(ValueError, 'dependent'):
            self.handoff(20)
        claims[self.invoice].update(active=True, requires=[self.refund])
        with self.assertRaisesRegex(ValueError, 'cyclic'):
            self.handoff(20)

    def test_expiry_during_handoff_is_local_to_the_expired_sheet(self):
        start = time.time()
        for claim in self.policy['roots'].values():
            claim.update(since=start-10, until=start+60)
        self.policy['roots'][self.invoice]['until'] = start+1
        # Leave the frozen query API and its grant clock untouched.
        with patch.object(fact_gate, 'time') as clock:
            clock.time.return_value = start

            def finish_read(*args, **kwargs):
                result = verify(*args, **kwargs)
                if kwargs['subject'] == self.refund:
                    clock.time.return_value = start+2
                return result

            with patch.object(fact_gate, 'verify', side_effect=finish_read):
                model, assets, receipt = self.handoff(now=None)
        self.assertEqual(receipt['roots'], [self.refund])
        self.assertEqual(set(receipt['held']), {self.invoice})
        self.assertEqual([a['id'] for a in assets['objects']], ['refunds'])
        self.assertEqual([n['name'] for n in model['form']['nodes']], ['refunds'])

    def test_weak_or_changed_evidence_cannot_reuse_previous_success(self):
        self.assertEqual(len(self.handoff()[2]['verified']), 2)
        claim = self.policy['roots'][self.invoice]
        claim.update(mode='recompute', original_lineage=['warehouse'])
        self.assertEqual(self.handoff()[2]['roots'], [self.refund])
        self.policy['level'] = 'recompute'
        receipt = self.handoff()[2]
        self.assertEqual(receipt['verified'][self.invoice]['mode'], 'recompute')
        self.originals[self.invoice]['rows'][0][2] = 7
        self.assertEqual(self.handoff()[2]['roots'], [self.refund])
        claim['pin'] = digest(self.originals[self.invoice])
        self.assertEqual(self.handoff()[2]['roots'], [self.refund])

    def test_unreadable_original_does_not_disclose_it_or_block_unrelated_work(self):
        self.originals[self.invoice]['rows'][0][2] = b'private unparsed receipt'
        _, _, receipt = self.handoff()
        self.assertEqual(receipt['roots'], [self.refund])
        self.assertIn(self.invoice, receipt['held'])
        self.assertNotIn('private unparsed receipt', str(receipt))

    def test_new_batch_or_policy_revocation_requires_fresh_registration(self):
        for change in (dict(month='2026-11'), dict(file_hash='new'), dict(scope={'tenant': 'S'}),
                       dict(cutoff_ms=42), dict(model_snapshot='new')):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'stale'):
                checked_attach(dict(self.options, **change), policy=self.policy, originals=self.originals, now=10)
        self.policy['active'] = False
        with self.assertRaises(ValueError):
            self.handoff()

    def test_reauthorization_requires_matching_original_and_new_decision_per_sheet(self):
        november = dict(self.options, month='2026-11')
        self.policy['binding'] = context(november)

        def reopen():
            return checked_attach(november, policy=self.policy, originals=self.originals, now=10)

        with self.assertRaises(ValueError):
            reopen()
        source = self.originals[self.invoice]
        source['binding'] = self.policy['binding']
        for row in source['rows']:
            row[0] = '2026-11'
        with self.assertRaises(ValueError):
            reopen()
        self.policy['roots'][self.invoice] = decision(source)
        model, _, receipt = reopen()
        self.assertEqual(model['months'], ['2026-11'])
        self.assertEqual(receipt['roots'], [self.invoice])
        self.assertEqual(set(receipt['held']), {self.refund})
