import copy
import hashlib
from pathlib import Path
import sqlite3
import tempfile
import unittest
from workbench.projection import catalog, project


@unittest.skipUnless(hasattr(sqlite3.Connection, 'deserialize'), 'adapter needs SQLite deserialize')
class ProjectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/"已授权 切片.sqlite"
        db = sqlite3.connect(self.path)
        with db:
            db.executescript("""
            CREATE TABLE records(tenant TEXT, team TEXT, task TEXT, amount REAL, extra TEXT);
            INSERT INTO records VALUES ('N','1','2',0,'private'),('N','2','2',null,'other');
            CREATE VIEW active AS SELECT * FROM records;
            """)
        db.close()
        self.table = dict(source='active', key=['team','task'], grain='team and task', required_scope=['tenant'],
                          fields={k:dict(source=k, type='REAL' if k=='amount' else 'TEXT', meaning=k)
                                  for k in ['team','task','amount']})
        self.spec = dict(namespace='unit', tables={'delivery':self.table})
        self.opts = dict(file_hash=hashlib.sha256(self.path.read_bytes()).hexdigest(),
                         scope={'tenant':'N'}, tables=['delivery'])

    def read(self):
        return project(self.path, self.spec, **self.opts)['delivery']

    def test_identity_and_projection(self):
        rows = self.read()
        self.assertEqual([x['amount'] for x in rows],[0,None])
        self.assertEqual(len({x['id'] for x in rows}),2)
        self.assertEqual(set(rows[0]),{'team','task','id','amount'})
        self.assertNotIn(b'private',catalog(self.spec))
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(),self.opts['file_hash'])

    def test_refuse_undeclared_grant(self):
        for patch in [dict(tables=['other']),dict(scope={'tenant':'S'}),dict(file_hash='stale'),dict(scope={})]:
            with self.subTest(patch=patch),self.assertRaises(ValueError):
                project(self.path,self.spec,**dict(self.opts,**patch))

    def test_ambiguous_and_renamed(self):
        self.table['key']=['task']
        with self.assertRaisesRegex(ValueError,'duplicate key'):
            self.read()
        self.table['fields']['amount']['source']='renamed'
        with self.assertRaisesRegex(ValueError,'missing source'):
            self.read()

    def test_declared_type_change(self):
        self.table['fields']['amount']['type']='TEXT'
        with self.assertRaisesRegex(ValueError,'type drift'):
            self.read()

    def test_ddl_is_metadata(self):
        for field, value in [('source','x; SELECT extra FROM records'),('grain',"bad' --")]:
            t=copy.deepcopy(self.spec)
            t['tables']['delivery'][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError):
                catalog(t)
