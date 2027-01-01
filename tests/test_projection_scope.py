"""Business neutral checks for a governed event stream plus optional evidence."""
import copy
from hashlib import sha256
from pathlib import Path
import sqlite3
import tempfile
import unittest

from workbench.projection import catalog, project


@unittest.skipUnless(hasattr(sqlite3.Connection, 'deserialize'), 'adapter needs SQLite deserialize')
class ScopedInputs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/"admitted.sqlite"
        self.change("""
            CREATE TABLE deliveries(tenant TEXT, lot TEXT, active INTEGER, cutoff INTEGER);
            INSERT INTO deliveries VALUES ('n','e',1,900), ('n','c',0,200);
            CREATE TABLE registry(tenant TEXT, feed TEXT);
            INSERT INTO registry VALUES ('n','west');
            CREATE TABLE events(tenant TEXT, feed TEXT, item TEXT, seen INTEGER, entered INTEGER);
            INSERT INTO events VALUES ('n','west','X',100,800),('n','west','X',100,900),('n','west','Y',200,900);
            CREATE VIEW grouped AS
             SELECT tenant,item,max(seen) AS latest,CASE WHEN count(*)=1 THEN min(feed) END AS evidence_stream
             FROM events GROUP BY tenant,item;
            CREATE VIEW latest_view AS SELECT * FROM grouped;
            CREATE TABLE unrelated(tenant TEXT,item TEXT,latest INTEGER,evidence_stream TEXT);
            INSERT INTO unrelated VALUES ('n','B',1,NULL);
        """)
        table=dict(source='latest_view', key=['item'], grain='one per item', required_scope=['tenant'],
                   fields={k:dict(source=k,type='INTEGER' if k=='latest' else 'TEXT',meaning=k)
                           for k in ['item','latest','evidence_stream']})
        self.spec=dict(namespace='review', tables={'latest':table})
        self.scope=dict(tenant='n',feed='west',lot='e')
        self.policy=dict(stream='feed', batch=dict(source='deliveries',match=['tenant','lot'],active='active',cutoff='cutoff'),
                         registry=dict(source='registry',match=['tenant','feed']),
                         inputs=[dict(source='events',match=['tenant','feed'],loaded='entered')])

    def change(self, sql):
        db=sqlite3.connect(self.path)
        try:
            db.executescript(sql)
        finally:
            db.close()
        self.pin=sha256(self.path.read_bytes()).hexdigest()

    def load(self, **changes):
        opts=dict(scope=self.scope,tables=['latest'],file_hash=self.pin,scope_policy=self.policy,cutoff_ms=900)
        return project(self.path,self.spec,**dict(opts,**changes))['latest']

    def test_available_item_survives_missing_evidence_in_another_item(self):
        self.assertEqual([(x['item'],x['evidence_stream']) for x in self.load()],[('X',None),('Y','west')])

    def test_undisclosed_feed_in_nested_view_requires_policy_even_without_grant_dimension(self):
        with self.assertRaisesRegex(ValueError,'unverified stream inputs'):
            self.load(scope={'tenant':'n'},scope_policy=None,cutoff_ms=None)
        self.spec['tables']['latest']['source']='unrelated'
        self.assertEqual(self.load(scope_policy=None,cutoff_ms=None)[0]['id'],'B')

    def test_preaggregate_contamination_is_rejected_even_if_max_unchanged(self):
        self.change("INSERT INTO events VALUES ('n','east','X',20,400)")
        with self.assertRaisesRegex(ValueError,'outside authorized slice'):
            self.load()

    def test_independent_table_keeps_batch_checks_without_consuming_other_streams(self):
        self.change("INSERT INTO events VALUES ('n','east','X',20,400)")
        self.spec['tables']['plain'] = dict(self.spec['tables']['latest'], source='unrelated')
        with self.assertRaisesRegex(ValueError, 'outside authorized slice: events'):
            self.load(tables=['latest', 'plain'])
        self.spec['tables']['latest']['source'] = 'unrelated'
        self.assertEqual(self.load()[0]['id'], 'B')
        self.assertEqual(self.load(scope={'tenant':'n','lot':'e'})[0]['id'], 'B')
        with self.assertRaisesRegex(ValueError, 'outside authorized slice: deliveries'):
            self.load(scope=dict(self.scope,lot='c'))
        with self.assertRaisesRegex(ValueError, 'inconsistent cutoff: deliveries'):
            self.load(cutoff_ms=901)

    def test_mixed_case_column_must_not_bypass_tenant_scope(self):
        self.change("""
            ALTER TABLE events RENAME COLUMN tenant TO Tenant;
            INSERT INTO events VALUES ('m','west','X',300,900);
            DROP VIEW latest_view;
            CREATE VIEW latest_view AS SELECT 'n' AS tenant,item,max(seen) latest,
                min(feed) evidence_stream FROM events GROUP BY item;
        """)
        self.policy['inputs'][0]['match'] = ['feed']
        with self.assertRaisesRegex(ValueError, 'unbound physical source: events'):
            self.load()

    def test_stream_column_drift_is_not_an_independent_grant(self):
        self.change("""
            ALTER TABLE events RENAME COLUMN feed TO origin;
            UPDATE events SET origin='east', entered=901 WHERE item='Y';
        """)
        with self.assertRaisesRegex(ValueError, 'unbound physical source: events'):
            self.load()

    def test_scope_label_in_a_view_is_not_verified_stream_data(self):
        self.change("""
            DROP VIEW latest_view;
            CREATE VIEW latest_view AS SELECT *, 'west' AS feed FROM unrelated;
        """)
        self.spec['tables']['latest']['required_scope'].append('feed')
        with self.assertRaisesRegex(ValueError, 'unverified stream inputs: latest'):
            self.load()

    def test_scope_of_coordinates_and_bindings_even_without_matching_events(self):
        self.change("""
            CREATE TABLE coordinates(tenant TEXT, feed TEXT);
            CREATE TABLE bindings(tenant TEXT, feed TEXT);
            INSERT INTO coordinates VALUES('n','west');
            INSERT INTO bindings VALUES('n','west');
        """)
        for name in ['coordinates','bindings']:
            self.policy['inputs'].append(dict(source=name,match=['tenant','feed']))
        for name in ['coordinates','bindings']:
            self.change("INSERT INTO "+name+" VALUES ('n',NULL)")
            with self.subTest(name=name),self.assertRaisesRegex(ValueError,'outside authorized slice: '+name):
                self.load()
            self.change('DELETE FROM '+name+' WHERE feed IS NULL')
            self.assertEqual(len(self.load()), 2)

    def test_unverified_or_duplicated_registry(self):
        self.change("INSERT INTO registry VALUES ('n','west')")
        with self.assertRaisesRegex(ValueError,'ambiguous registry'):
            self.load()
        self.change('DELETE FROM registry')
        with self.assertRaisesRegex(ValueError,'missing registry'):
            self.load()

    def test_single_grant_excludes_future_or_unreported_arrivals(self):
        for entered in ['NULL','901','-10']:
            with self.subTest(entered=entered),self.assertRaisesRegex(ValueError,'cutoff'):
                self.change('UPDATE events SET entered='+entered+' WHERE item=\'Y\'')
                self.load()

    def test_missing_or_mismatched_authority(self):
        for changes in [dict(scope=dict(self.scope,lot='c')),dict(scope=dict(self.scope,tenant='m')),
                        dict(scope=dict(self.scope,feed=' ')),dict(scope=dict(self.scope,feed='north')),
                        dict(scope={'tenant':'n','lot':'e'}),dict(scope_policy={}),dict(scope_policy=None),
                        dict(cutoff_ms=None),dict(cutoff_ms=901),dict(cutoff_ms=True),dict(file_hash='0'*64)]:
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                self.load(**changes)

    def test_unlisted_source_cannot_supply_rollup(self):
        self.change("""
            CREATE TABLE recent AS SELECT * FROM events;
            DROP VIEW latest_view;
            CREATE VIEW latest_view AS SELECT tenant,item,max(seen) latest,min(feed) evidence_stream
                FROM recent GROUP BY tenant,item;
        """)
        with self.assertRaisesRegex(ValueError,'unverified stream inputs'):
            self.load()

    def test_key_and_column_coverage_requires_real_physical_tables(self):
        for patch in [dict(source='unknown'),dict(source='grouped'),dict(match=['feed']),
                      dict(match=['tenant']),dict(loaded='not_present'),dict(loaded='seen; DROP TABLE events'),
                      dict(match=['tenant','feed','tenant'])]:
            rule=copy.deepcopy(self.policy)
            rule['inputs'][0].update(patch)
            with self.subTest(patch=patch),self.assertRaises(ValueError):
                self.load(scope_policy=rule)

    def test_table_fingerprint_covers_nonvisible_binding_change(self):
        before=catalog(self.spec,per_table=True).splitlines()
        self.assertNotIn(b'ADD_BIND_',catalog(self.spec))
        self.spec['tables']['latest']['fields']['latest']['source']='other'
        after=catalog(self.spec,per_table=True).splitlines()
        self.assertIn(b'ADD_BIND_',before[2])
        self.assertNotEqual(before[2],after[2])
        self.assertEqual(before[3:],after[3:])
