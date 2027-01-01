import csv
from copy import deepcopy
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from scripts.ontology import digest
from workbench.delivery_author import publish, recover
from workbench.neo4j_export import export_project_neo4j
from workbench.semantic_package import SemanticPackage
from workbench.serve import ModelWorkspace


DDL = b"""
CREATE TABLE teams (team_id TEXT PRIMARY KEY, area TEXT, private_ref TEXT);
CREATE TABLE orders (number TEXT PRIMARY KEY, team_id TEXT, amount REAL, fee REAL, ordered TEXT, status INTEGER);
CREATE TABLE stats (
    department TEXT NOT NULL,
    month TEXT NOT NULL,
    total INTEGER NOT NULL
    ,PRIMARY KEY (department, month)
);
CREATE TABLE unrelated (secret_id TEXT PRIMARY KEY, never_export REAL);
"""


class DeliveryAuthor(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name)/'正式 交接'
        self.proposal = dict(
            domain='sales',
            objects={'teams': ['业务团队', '每个团队一行', ['team_id'], '', ['private_ref']],
                     'orders': ['订单', '每张订单一行', ['number'], 'ordered', []],
                     'stats': ['科室月报', '每个科室每月一行', ['department', 'month'], 'month', []]},
            links=[['orders', 'team_id', 'teams', 'team_id', '多对一', '经办团队', '按下单时所属团队']],
            metrics={'income': ['orders', ['sum', ['amount', 'fee'], [['status', 'in', [1, 2]]]], None],
                     'ratio': ['orders', ['count', '*', [['status', '=', 1]]], ['count', '*', []]],
                     'average': ['stats', ['avg', 'total', []], None]},
            labels={'income': ['合计收入', '已受理或已完成订单的金额及手续费之和'],
                    'ratio': ['受理占比', '已受理订单数占全部订单的比例'],
                    'average': ['月报平均数', '按科室月报行对总数求平均']})
        self.dictionary = dict(
            orders=dict(number=['单号', [], ''], team_id=['经办团队编号', [], ''], amount=['金额', [], ''],
                        fee=['手续费', [], ''], status=['订单状态', [0, 1, 2], ''], ordered=['下单时间', [], '']),
            teams=dict(team_id=['团队编号', [], ''], area=['服务区域', ['甲区','乙区'], '']),
            stats=dict(department=['科室', [], ''], month=['月份', [], ''], total=['合计', [], '']))

    def decision(self, ddl=DDL):
        return dict(actor='业务经理', scope='模拟经营部', reason='核实订单口径及团队归属',
                    approved=True, digest=digest([sha256(ddl).hexdigest(), self.proposal]))

    def build(self, ddl=DDL):
        result = publish(self.project, ddl, self.proposal, self.decision(ddl))
        with ZipFile(io.BytesIO(result['model'])) as z:
            package = SemanticPackage({k: z.read(k) for k in z.namelist()})
        self.assertTrue(package.verify()['complete'])
        self.assertFalse(package.manifest['draft'])
        self.assertEqual(package.manifest['snapshot_id'], result['snapshot'])
        self.assertTrue(all(a['status']=='confirmed' for a in package.index.values()))
        self.assertEqual(ModelWorkspace(self.project).knowledge.download(result['snapshot']), result['model'])
        self.assertEqual(export_project_neo4j(self.project, result['snapshot'])[0], result['graph'])
        return package, result

    def test_approved_model_graph_and_real_column_bindings(self):
        self.project.mkdir()
        self.proposal['notes'] = '不对外交付'
        package, result = self.build()
        with ZipFile(io.BytesIO(result['graph'])) as z:
            def rows(k):
                return list(csv.DictReader(io.StringIO(z.read(k+'.csv').decode())))
            self.assertEqual(rows('snapshots')[0]['export_purpose'], 'delivery')
            assets = [json.loads(r['asset_json']) for r in rows('assets')]
            relationships = rows('relationships')
        self.assertEqual(package.index, {a['id']: a for a in assets})
        self.assertEqual(recover(list(reversed(assets))), {k:v for k,v in self.proposal.items() if k!='notes'})
        edge, = [e for e in relationships if e['relation_type']=='business']
        self.assertEqual(package.index[edge['from_id']]['name'], '订单')
        self.assertEqual(package.index[edge['to_id']]['name'], '业务团队')
        self.assertEqual(package.index[edge['id']]['predicate'], '经办团队')
        source, = package.source_records
        self.assertEqual(source['revisions'][0]['sha256'], sha256(DDL).hexdigest())
        self.assertNotIn('private_ref', json.dumps(source))
        self.assertNotIn('unrelated', json.dumps(package.model))
        self.assertNotIn('never_export', json.dumps(source))
        self.assertFalse(any(a['name']=='teams.private_ref' for a in assets))
        self.assertNotIn('不对外交付', json.dumps(assets, ensure_ascii=False))
        for metric in (a for a in assets if a['kind']=='metric'):
            plan = metric['properties']['aggregation_plan']
            for part in [plan['numerator'], plan['denominator']]:
                if part is None:
                    continue
                for fid in part['field_ids']+[f['field_id'] for f in part['filters']]:
                    self.assertIn(fid, metric['refs'])
                    self.assertEqual(package.index[fid]['refs'], [plan['dataset_id']])
            self.assertTrue(any(e.get('fragment_id') for e in metric['evidence']))
            self.assertTrue(any(e.get('actor')=='业务经理' for e in metric['evidence']))

    def test_confirmation_is_bound_to_input_and_cannot_overwrite(self):
        decision = self.decision()
        for change in ({'approved': 1}, {'scope': ''}, {'reason': ' '}, {'actor': ''}, {'digest': 'stale'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                publish(self.project, DDL, self.proposal, dict(decision, **change))
        with self.assertRaises(ValueError):
            publish(self.project, DDL+b' ', self.proposal, decision)
        self.assertFalse(self.project.exists())
        self.build()
        db = self.project/'project.sqlite'
        before = db.read_bytes()
        with self.assertRaises(ValueError):
            publish(self.project, DDL, self.proposal, decision)
        self.assertEqual(db.read_bytes(), before)

    def test_dictionary_and_terminology_are_bound_to_real_fields(self):
        self.proposal.update(
            fields=self.dictionary,
            terms=[dict(term='已受理', synonyms=['接单', '已收件'],
                        expand=dict(dataset='orders', field='status', values=[1])),
                   dict(term='城区', expand=dict(dataset='teams', field='area', values=['甲区']))])
        package, _ = self.build()
        items = list(package.index.values())
        self.assertEqual(recover(items), self.proposal)
        term = next(a for a in items if a['name']=='已受理')
        field = package.index[term['properties']['field_id']]
        self.assertIn(field['id'], term['refs'])
        self.assertEqual(field['definition'], '订单状态')
        self.assertEqual(field['properties']['enum'], [0,1,2])
        term['aliases'] = ['发货']
        with self.assertRaises(ValueError):
            recover(items)

    def test_quoted_table_and_column_names_and_composite_key(self):
        ddl = 'CREATE TABLE "部门 月表" ("科室 编号" TEXT, "月 份" TEXT, "合计" REAL, PRIMARY KEY ("科室 编号", "月 份"));'.encode()
        self.proposal = dict(domain='monthly',
                             objects={'部门 月表':['科室月报','每科室每月一行',['科室 编号','月 份'],'月 份',[]]},
                             links=[], metrics={'sales':['部门 月表',['sum','合计',[]],None]},
                             labels={'sales':['销售额','按月报加总销售额']},
                             fields={'部门 月表':{'合计':['销售额', [], ''], '科室 编号':['科室', [], ''],
                                            '月 份':['月份', [], '']}},terms=[])
        package, _ = self.build(ddl)
        self.assertEqual(recover(list(package.index.values())), self.proposal)

    def test_no_dictionary_or_formula_for_excluded_fields(self):
        self.proposal.update(fields=self.dictionary, terms=[])
        self.dictionary['teams']['private_ref'] = ['内部号', ['只在本地'], '']
        with self.assertRaisesRegex(ValueError, '禁出列'):
            self.build()
        del self.dictionary['teams']['private_ref']
        self.proposal['metrics']['income'] = ['teams', ['count', '*', [['private_ref', '=', 1]]], None]
        with self.assertRaisesRegex(ValueError, 'private_ref'):
            self.build()
        self.assertFalse(self.project.exists())

    def test_invalid_plan_and_nonunique_parent_stay_out_of_delivery(self):
        for bad in (['count', 'status', []], ['sum', ['amount', 'amount'], []],
                    ['sum', 'amount', [['status', 'unsupported', 0]]],
                    ['sum', 'amount', [['status', 'in', []]]]):
            self.proposal['metrics']['income'][1] = bad
            with self.subTest(spec=bad), self.assertRaises(ValueError):
                self.build()
            self.assertFalse(self.project.exists())
        self.proposal['metrics']['income'][1] = ['sum', 'amount', []]
        self.proposal['links'][0][3] = 'area'
        with self.assertRaisesRegex(ValueError, '父表唯一键'):
            self.build()
        self.assertFalse(self.project.exists())

    def test_no_partial_project_on_rejection_or_export_failure(self):
        with patch('workbench.delivery_author.export_project_neo4j', side_effect=RuntimeError('export')):
            with self.assertRaises(RuntimeError):
                self.build()
        self.assertFalse(self.project.exists())
        self.proposal['objects']['teams'][4].append('team_id')
        with self.assertRaisesRegex(ValueError, 'team_id'):
            self.build()
        self.assertFalse(self.project.exists())

    def test_incomplete_or_rebound_items_do_not_restore_a_decision(self):
        package, _ = self.build()
        for kind in ('link', 'predicate', 'mapping', 'filter', 'grain', 'draft', 'evidence'):
            assets = deepcopy(list(package.index.values()))
            edge = next(a for a in assets if a['kind']=='relation')
            metric = next(a for a in assets if a['kind']=='metric' and a['name']=='合计收入')
            plan = metric['properties']['aggregation_plan']
            if kind=='link':
                edge['from'], edge['to'] = edge['to'], edge['from']
            elif kind=='predicate':
                edge['predicate'] = '归属销售'
            elif kind=='mapping':
                assets.remove(next(a for a in assets if a['kind']=='mapping'))
            elif kind=='filter':
                plan['numerator']['filters'][0]['value'] = [2]
            elif kind=='grain':
                plan['grain_ids'] = []
            elif kind=='draft':
                metric['status'] = 'draft'
            else:
                metric['evidence'] = []
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                recover(assets)
