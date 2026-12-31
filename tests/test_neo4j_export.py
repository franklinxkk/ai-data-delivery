import csv
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import uuid
import zipfile

from tests.test_semantic_package import asset
from workbench.semantic_package import SemanticPackage, build_package
from workbench.neo4j_export import export_neo4j,export_project_neo4j,CYPHER
from workbench.serve import make_server,ModelWorkspace


def example(project='one',draft=False):
    hostile='名称 "quoted"\r\nC:\\path\\"; MATCH (n) DETACH DELETE n; //'
    items=[asset('a','entity',hostile),asset('b','entity','Other'),asset('edge','relation',hostile,
           **{'from':'a','to':'b','predicate':hostile,'relation_type':'business'})]
    items[0]['properties']['typed']={'zero':0,'false':False,'null':None,'list':['0',0]}
    if draft:items[0]['status']='draft'
    raw,_=build_package(items,[],project_id=project,revision=1,asset_ids=['edge'],draft=draft)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        return raw,SemanticPackage({n:z.read(n) for n in z.namelist()})


class Neo4jExportTests(unittest.TestCase):
    def test_mapping_keeps_directed_edge_and_its_asset_and_dependencies(self):
        items = [asset('rule', 'rule', 'Business rule', properties={'condition':'H1', 'requirement':'Review'}),
                 asset('column', 'field', 'renamed_measure', properties={'value_type':'decimal'}),
                 asset('mapping', 'mapping', 'Reviewed mapping',
                       **{'from':'rule', 'to':'old_column', 'predicate':'maps to', 'relation_type':'maps_to'})]
        raw, _ = build_package(items, [], project_id='mapping-test', revision=2, asset_ids=['mapping'], redirects={'old_column':'column'})
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            package = SemanticPackage({n:z.read(n) for n in z.namelist()})
        exported, manifest = export_neo4j(package)
        with zipfile.ZipFile(io.BytesIO(exported)) as z:
            rows = list(csv.DictReader(io.StringIO(z.read('relationships.csv').decode())))
            self.assertEqual([(r['id'], r['from_id'], r['to_id'], r['relation_type']) for r in rows],
                             [('mapping', 'rule', 'column', 'maps_to')])
            assets = list(csv.DictReader(io.StringIO(z.read('assets.csv').decode())))
            self.assertEqual({r['id']:json.loads(r['asset_json']) for r in assets}, package.index)
            refs = list(csv.DictReader(io.StringIO(z.read('references.csv').decode())))
            self.assertEqual({(r['from_id'], r['to_id']) for r in refs}, {('mapping','rule'), ('mapping','column')})
        self.assertEqual(manifest['counts']['relationships'], 1)

    def test_json_and_direction_survive_csv_without_code_interpolation(self):
        _,package=example();raw,manifest=export_neo4j(package)
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            rows=list(csv.DictReader(io.StringIO(z.read('assets.csv').decode())))
            self.assertEqual({r['id']:json.loads(r['asset_json']) for r in rows},package.index)
            relations=list(csv.DictReader(io.StringIO(z.read('relationships.csv').decode())))
            self.assertEqual([(r['from_id'],r['to_id']) for r in relations],[('a','b')])
            self.assertEqual(z.read('import.cypher').decode(),CYPHER)
            self.assertNotIn('DETACH DELETE',CYPHER)
            snapshot=next(csv.DictReader(io.StringIO(z.read('snapshots.csv').decode())))
            self.assertEqual(json.loads(snapshot['model_json']),package.model)
        self.assertEqual(raw,export_neo4j(package)[0])

    def test_draft_stays_draft_and_separate_projects_never_merge(self):
        _,first=example('one',True);_,second=example('two',True)
        left,right=export_neo4j(first)[1],export_neo4j(second)[1]
        self.assertTrue(left['draft']);self.assertFalse(left['complete'])
        self.assertNotEqual(left['namespace'],right['namespace'])


class Neo4jDeliveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='语义 project ')
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name)
        self.workspace = ModelWorkspace(self.project)
        self.knowledge = self.workspace.knowledge
        self.call(self.knowledge.edit, asset=asset('a'), confirm=True)

    def call(self, action, **data):
        req = dict(data, operation_id=uuid.uuid4().hex, revision=self.knowledge.state()['revision'])
        return action(req)['result']

    def publish(self, **options):
        return self.call(self.knowledge.publish, **options)['snapshot_id']

    def test_project_checks_supersession_against_scope_and_revision(self):
        self.call(self.knowledge.edit, asset=asset('b'), confirm=True)
        first = self.publish(asset_ids=['a'])
        second = self.publish(asset_ids=['b'])
        self.publish(asset_ids=['a'], draft=True)
        self.assertEqual(export_project_neo4j(self.project,first)[1]['purpose'],'delivery')
        current = self.publish(asset_ids=['a'])
        with self.assertRaisesRegex(ValueError,'Refresh'):
            export_project_neo4j(self.project,first)
        self.assertEqual(export_project_neo4j(self.project,second)[1]['purpose'],'delivery')
        content, formal = export_project_neo4j(self.project,current)
        review = export_project_neo4j(self.project,current,review=True)[1]
        self.assertNotEqual(formal['namespace'],review['namespace'])
        self.assertEqual(review['purpose'],'review_only')
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            row = next(csv.DictReader(io.StringIO(z.read('snapshots.csv').decode())))
            self.assertEqual(row['export_purpose'],'delivery')
            self.assertIn('授权',z.read('README.md').decode())
        self.call(self.knowledge.edit,asset=asset('c'),confirm=True)
        with self.assertRaisesRegex(ValueError,'Refresh'):
            export_project_neo4j(self.project,current)
        self.assertEqual(export_project_neo4j(self.project,current,review=True)[1]['purpose'],'review_only')

    def test_publication_bookkeeping_is_not_a_user_edit(self):
        # A dirty-id cleanup is committed by publication itself. Its receipt binds the revision.
        self.workspace.store.change(1, 'local', 'test', lambda d: d['knowledge'].update(
            connections=[{'id':'test','dirty_asset_ids':['a'],'asset_tables':[]}]))
        sid = self.publish()
        self.assertEqual(self.knowledge.state()['revision'],3)
        self.assertEqual(export_project_neo4j(self.project,sid)[1]['purpose'],'delivery')
        with self.workspace.store.connect() as db:
            db.execute('DELETE FROM operations WHERE instr(result,?)>0', (sid,))
        with self.assertRaisesRegex(ValueError,'Refresh'):
            export_project_neo4j(self.project,sid)

    def test_explicit_gap_is_not_hidden_by_package_completeness(self):
        self.call(self.knowledge.edit,asset=asset('b',properties={'knowledge_gaps':['Missing effective date']}),confirm=True)
        sid = self.publish()
        with self.assertRaisesRegex(ValueError,'knowledge gaps'):
            export_project_neo4j(self.project,sid)
        self.assertEqual(export_project_neo4j(self.project,sid,review=True)[1]['knowledge_gap_ids'],['b'])

    def test_cli_draft_offline_and_current_project_modes(self):
        script = Path(__file__).resolve().parents[1]/'scripts'/'neo4j_export.py'
        source = self.project/'source.zip'
        output = self.project/'out.zip'
        def invoke(*options):
            proc = subprocess.run([sys.executable,'-B','-X','utf8',str(script),'--out',str(output),*map(str,options)],
                                  capture_output=True, encoding='utf-8')
            return proc.returncode, json.loads(proc.stdout)
        sid = self.publish(draft=True)
        source.write_bytes(self.knowledge.download(sid))
        self.assertEqual(invoke('--package',source)[0],2)
        self.assertFalse(output.exists())
        self.assertEqual(invoke('--package',source,'--review')[1]['purpose'],'review_only')
        prior = output.read_bytes()
        sid = self.publish()
        source.write_bytes(self.knowledge.download(sid))
        self.assertEqual(invoke('--package',source)[0],2)
        self.assertEqual(output.read_bytes(),prior)
        output.unlink()
        self.assertEqual(invoke('--package',source)[1]['purpose'],'checked_offline')
        output.unlink()
        self.assertEqual(invoke('--project',self.project,'--snapshot',sid)[1]['purpose'],'delivery')

    def test_http_enforces_freshness_even_after_page_load(self):
        draft = self.publish(draft=True)
        sid = self.publish()
        server = make_server(self.workspace)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        root = f'http://127.0.0.1:{server.server_port}'
        with urllib.request.urlopen(root, timeout=5) as page:
            token = re.search('name="session-token" content="([^"]+)"',page.read().decode())[1]
        def get(path, code=200, auth=True):
            request = urllib.request.Request(root+'/api/knowledge/'+path,headers={'X-Workbench-Token':token} if auth else {})
            try:
                response = urllib.request.urlopen(request,timeout=5)
            except urllib.error.HTTPError as err:
                response = err
            with response:
                self.assertEqual(response.status,code)
                return response.read()
        endpoint = 'download/'+sid+'?format=neo4j'
        get(endpoint,403,auth=False)
        get('download/'+draft+'?format=neo4j',400)
        get(endpoint+'&purpose=review&purpose=delivery',400)
        self.assertEqual(json.loads(get('state'))['neo4j_current'],[sid])
        self.assertEqual(get('download/'+sid), self.knowledge.download(sid))
        self.assertEqual(get(endpoint),export_project_neo4j(self.project,sid)[0])
        self.call(self.knowledge.edit,asset=asset('b'),confirm=True)
        get(endpoint,400)
        with zipfile.ZipFile(io.BytesIO(get(endpoint+'&purpose=review'))) as z:
            self.assertEqual(json.loads(z.read('export-manifest.json'))['purpose'],'review_only')


if __name__=='__main__':unittest.main()
