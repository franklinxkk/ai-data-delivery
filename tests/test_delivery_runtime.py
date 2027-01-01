"""Exercise intake, review, publication and execution on one real local extract."""
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from zipfile import ZipFile

import yaml

from scripts.ontology import digest
from workbench.delivery_author import recover
from workbench.delivery_intake import intake, read_json, sha, write_new
from workbench.delivery_review import inspect, deliver
from workbench.delivery_runtime import snapshot, execute
from workbench.semantic_package import read_package


DDL = """CREATE TABLE teams (team_id TEXT PRIMARY KEY, region TEXT);
CREATE TABLE orders (number TEXT PRIMARY KEY, team_id TEXT, alternate_id TEXT, ordered TEXT, status INTEGER, amount REAL, fee REAL, other_amount REAL, private_note TEXT);"""
ROWS = """
INSERT INTO teams VALUES ('T1','北'),('T2','南');
INSERT INTO orders VALUES
 ('O1','T1','T2','2027-01-01',1,10,1,90,'private row 1'),
 ('O2','T1','T2','2027-01-02',1,20,2,0,'private row 2'),
 ('O3','T2','T1','2027-01-03',2,100,5,0,'private row 3'),
 ('O4','T2','T1','2027-01-04',3,0,3,40,'private row 4'),
 ('O5','T2','T1','2027-01-05',3,0,1,0,'private row 5');
"""


def dictionary():
    def metric(key, kind, expr, note, **extra):
        return dict(id=key, name=note, caliber=dict(note=note), type=kind, expr=expr,
                    dataset='orders', **extra)
    return dict(
        datasets=[
            dict(name='teams',source='teams',primary_key='team_id',
                 fields=[dict(name='team_id',cn='团队编号'),dict(name='region',cn='服务区')]),
            dict(name='orders',source='orders',primary_key='number',
                 fields=[dict(name='number',cn='单号'),dict(name='team_id',cn='承办团队'),
                         dict(name='alternate_id',cn='复核团队'),dict(name='ordered',cn='下单日'),
                         dict(name='status',cn='状态',enum=[1,2,3]),dict(name='amount',cn='实收金额'),
                         dict(name='fee',cn='手续费'),dict(name='other_amount',cn='原价'),
                         dict(name='private_note',cn='内部备注',sensitive=True)])],
        relationships=[{'from':'orders','to':'teams','join_key':'team_id',
                        'cardinality':'N:1','traversable':True}],
        concepts=[dict(term='已完成',synonyms=['办结'],
                       expand=dict(dataset='orders',field='status',values=[1]))],
        metrics=[
            metric('income','sum','SUM(amount)','全部实收金额'),
            metric('done','count','COUNT(*)','状态一的笔数',filters=[dict(field='status',values=[1])]),
            metric('mean','avg','AVG(amount)','状态一和二的平均实收',
                   filters=[dict(field='status',values=[1,2])]),
            metric('total','sum','SUM(amount)+SUM(fee)','状态一和二的实收加手续费',
                   filters=[dict(field='status',values=[1,2])]),
            metric('share','ratio',None,'完成笔数占全部订单的比例',
                   numerator=dict(expr='SUM(CASE WHEN status=1 THEN 1 ELSE 0 END)'),
                   denominator=dict(expr='COUNT(*)')),
            metric('cost','ratio',None,'合计手续费占实收的比例',
                   numerator=dict(expr='SUM(fee)'),denominator=dict(expr='SUM(amount)')),
        ])


def proposed():
    return dict(
        objects={'teams':['团队','每个承办团队一行',['team_id'],'',[]],
                 'orders':['订单','每笔订单一行',['number'],'ordered',['private_note']]},
        links=[['orders','team_id','teams','team_id','多对一','由其承办','按下单时承办团队']],
        metrics={
            'income':['orders',['sum','amount',[]],None],
            'done':['orders',['count','*',[['status','=',1]]],None],
            'mean':['orders',['avg','amount',[['status','in',[1,2]]]],None],
            'total':['orders',['sum',['amount','fee'],[['status','in',[1,2]]]],None],
            'share':['orders',['count','*',[['status','=',1]]],['count','*',[]]],
            'cost':['orders',['sum','fee',[]],['sum','amount',[]]],
        })


@unittest.skipUnless(hasattr(sqlite3.Connection,'deserialize'), 'requires SQLite deserialize')
class DeliveryRuntime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scripts = str(Path(__file__).resolve().parents[1]/'scripts')
        sys.path.insert(0,scripts)
        cls.addClassCleanup(sys.path.remove,scripts)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='交付 工作区 ')
        self.addCleanup(tmp.cleanup)
        self.workspace = Path(tmp.name)/'资料'
        self.out = Path(tmp.name)/'交付'
        self.folder = self.workspace/'sales'
        self.folder.mkdir(parents=True)
        self.schema = self.folder/'schema.sql'
        self.schema.write_text(DDL,encoding='utf8')
        self.db = self.folder/'domain.db'
        self.change(DDL+ROWS)
        self.source = dictionary()
        self.yaml = self.folder/'semantic.yaml'
        self.refresh()
        self.raw = proposed()

    def change(self, sql):
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript(sql)

    def refresh(self):
        self.yaml.write_text(yaml.safe_dump(self.source,allow_unicode=True),encoding='utf8')

    def review(self, proposal=None):
        return inspect(self.workspace,{'sales':self.raw if proposal is None else proposal})

    def accepted(self):
        report = self.review()
        self.assertEqual(report['errors'],{})
        self.assertEqual(report['approval'],digest(report['results']))
        return report

    def refused(self, proposal=None):
        report = self.review(proposal)
        self.assertIn('sales',report['errors'])
        self.assertIsNone(report['approval'])
        self.assertFalse(self.out.exists())
        return report

    def publish(self, report, **args):
        decision = dict(approval=report['approval'], actor='项目业务负责人',
                        scope='销售演练账套',reason='模拟核对承办团队和收入')
        return deliver(self.workspace,report,self.out,**dict(decision,**args))

    def test_intake_excludes_rows_and_formulae_and_uses_create_only_output(self):
        brief = intake(self.workspace)
        domain = brief['domains']['sales']
        self.assertEqual(domain['fields']['orders']['private_note'][2],'禁出')
        self.assertEqual(domain['terms'][0]['expand']['values'],[1])
        self.assertEqual(domain['ddl'].splitlines(),DDL.splitlines())
        for hidden in ('private row 1','SUM(amount)','CASE WHEN','COUNT(*)'):
            self.assertNotIn(hidden,json.dumps(brief))
        path = self.folder/'brief.json'
        write_new(path,brief)
        self.assertEqual(read_json(path),brief)
        with self.assertRaises(FileExistsError):
            write_new(path,{'override':True})
        self.assertEqual(read_json(path),brief)
        path.write_text('{"metrics":{},"metrics":{}}',encoding='utf8')
        with self.assertRaises(ValueError):
            read_json(path)

    def test_review_release_recover_and_consume_parent_dimensions(self):
        report = self.accepted()
        item = report['results']['sales']
        self.assertEqual(item['sizes'],{'orders':5,'teams':2})
        self.assertEqual(len(item['checks']),6)
        release = self.publish(report)
        self.assertEqual(read_json(self.out/'release.json'),release)
        entry = release['domains']['sales']
        self.assertEqual(entry['source'],sha(self.db))
        package = read_package(self.out/'sales/model.zip')
        self.assertEqual(entry['snapshot'],package.manifest['snapshot_id'])
        self.assertFalse(package.manifest['draft'])
        with ZipFile(self.out/'sales/graph.zip') as graph:
            self.assertEqual(json.loads(graph.read('export-manifest.json'))['purpose'],'delivery')
        restored = recover(list(package.index.values()))
        self.assertEqual(restored,item['proposal'])
        tables = snapshot(self.folder,restored,source_check=True)
        self.assertNotIn('private_note',tables['orders']['columns'])
        self.assertNotIn('private row 1',str(tables))
        result = execute(restored,tables,dict(metrics=['income','share','cost'],group=['teams.region']))
        self.assertEqual(result['columns'],['teams.region','income','share','cost'])
        self.assertEqual(sorted(result['rows']),sorted([['北',30,1,3/30],['南',100,0,9/100]]))
        self.assertEqual(result['relation'],restored['links'][0])
        # An IN filter on an average must aggregate the three source rows together.
        request = dict(metrics=['mean','total'],where=[['status','in',[2,1]],['ordered','<','2027-01-04']])
        self.assertEqual(execute(restored,tables,request)['rows'],[[130/3,138]])
        self.assertEqual(execute(restored,tables,dict(metrics=['income'],where=[['teams.region','=','北']]))['rows'],[[30]])
        before = sha(self.out/'release.json')
        with self.assertRaises(ValueError):
            self.publish(report)
        self.assertEqual(sha(self.out/'release.json'),before)

    def test_omissions_and_wrong_parent_role_even_when_both_keys_match(self):
        for case in ('object','metric','wrong_clock','secret','hidden_predicate','grain','missing_link',
                     'reviewer_instead_of_owner','not_a_pk','reversed','duplicate'):
            p = proposed()
            obj = p['objects']['orders']
            link = p['links'][0]
            if case=='object': del p['objects']['teams']
            elif case=='metric': del p['metrics']['income']
            elif case=='wrong_clock': obj[3]='missing'
            elif case=='secret': obj[4]=[]
            elif case=='hidden_predicate': p['metrics']['done'][1][2]=[['private_note','=','private row 1']]
            elif case=='grain': obj[2]=['team_id']
            elif case=='missing_link': p['links']=[]
            elif case=='reviewer_instead_of_owner': link[1]='alternate_id'
            elif case=='not_a_pk': link[3]='region'
            elif case=='reversed': link[:4]=['teams','team_id','orders','team_id']
            elif case=='duplicate': p['links'].append(deepcopy(link))
            with self.subTest(case=case):
                self.refused(p)
        self.change("UPDATE orders SET team_id='missing' WHERE number='O1';")
        self.refused()

    def test_missing_dictionary_field_and_duplicate_cannot_cancel_a_restriction(self):
        fields = self.source['datasets'][1]['fields']
        original = fields.pop(2)
        self.refresh()
        self.refused()
        fields.insert(2,original)
        fields.append(dict(name='private_note',cn='公开备注'))
        self.refresh()
        self.raw['objects']['orders'][4]=[]
        self.refused()

    def test_ddl_is_not_executed_and_an_uncheckpointed_snapshot_is_not_admitted(self):
        before = sha(self.db)
        self.schema.write_text(DDL+'\nDROP TABLE orders;',encoding='utf8')
        self.refused()
        self.assertEqual(sha(self.db),before)
        self.schema.write_text(DDL,encoding='utf8')
        for suffix in ('-wal','-journal'):
            marker = Path(str(self.db)+suffix)
            marker.write_bytes(b'pending')
            with self.subTest(suffix=suffix):
                self.refused()
            marker.unlink()
        self.accepted()

    def test_equal_total_does_not_authorize_swapping_sources_or_conditions(self):
        # other_amount also totals 130. Status 1 and status 3 each occur twice,
        # but they give opposite answers when grouped by the approved parent.
        for case in ('wrong_field','wrong_status','wrong_operation','missing_measure'):
            p = proposed()
            if case=='wrong_field': p['metrics']['income'][1][1]='other_amount'
            if case=='wrong_status': p['metrics']['done'][1][2][0][-1]=3
            if case=='wrong_operation': p['metrics']['income'][1][0]='avg'
            if case=='missing_measure': p['metrics']['income'][1][1]='unknown'
            with self.subTest(case=case):
                report=self.refused(p)
                if case=='wrong_status':
                    check,=report['errors']['sales']
                    self.assertEqual(check['metric'],'done')
                    self.assertEqual(check['observed'],check['control'])
                    self.assertEqual(check['contributions'],dict(part='measure',grain=['number'],different_rows=4))

    def test_zero_net_amount_does_not_make_sum_an_average(self):
        self.change("UPDATE orders SET amount=-30 WHERE number='O3';")
        # Keep the independent ratio defined even when total income is zero.
        self.raw['metrics'].pop('cost')
        self.source['metrics'].pop()
        self.refresh()
        self.accepted()
        self.raw['metrics']['income'][1][0]='avg'
        self.refused()

    def test_matching_ratios_cannot_hide_swapped_amounts_or_filtered_outcomes(self):
        self.source['metrics'][-1]['numerator']['expr']='SUM(amount)'
        self.source['metrics'][-1]['denominator']['expr']='SUM(other_amount)'
        self.raw['metrics']['cost']=['orders',['sum','amount',[]],['sum','other_amount',[]]]
        self.refresh()
        # Two rows have a zero denominator. Only the entire group's ratio is
        # defined. Both sums are 130, so exchanging their roles still gives 1.
        self.accepted()
        reversed_roles=deepcopy(self.raw)
        reversed_roles['metrics']['cost'][1:]=self.raw['metrics']['cost'][1:][::-1]
        check,=self.refused(reversed_roles)['errors']['sales']
        self.assertEqual(check['contributions']['part'],'numerator')
        self.assertEqual(check['control'],check['observed'])
        self.raw['metrics']['cost'][2][1]='amount'
        self.raw['metrics']['cost'][2][2]=[['other_amount','>=',0]]
        check,=self.refused()['errors']['sales']
        self.assertEqual(check['contributions']['part'],'denominator')
        self.raw['metrics']['cost'][2]=['sum','other_amount',[]]
        self.raw['metrics']['share'][1][2][0][2]=3
        check,=self.refused()['errors']['sales']
        self.assertEqual(check['contributions']['part'],'numerator')

    def test_scope_and_aggregation_types_fail_before_returning_values(self):
        p = self.accepted()['results']['sales']['proposal']
        tables = snapshot(self.folder,p)
        for req in (dict(metrics='income'),dict(metrics=['income','income']),
                    dict(metrics=['income'],query='SELECT 1'),dict(metrics=['unregistered']),
                    dict(metrics=['income'],group='status'),dict(metrics=['income'],group=['private_note']),
                    dict(metrics=['income'],group=['other.region']),
                    dict(metrics=['income'],where=[['teams.region','=',1]]),
                    dict(metrics=['income'],where=[['status','=','1']]),
                    dict(metrics=['income'],where=[['status','in',[1,'2']]]),
                    dict(metrics=['income'],where=[['status','in',[1,1]]]),
                    dict(metrics=['income'],where=[['status','in',[]]]),
                    dict(metrics=['income'],where=[['status','=',True]]),
                    dict(metrics=['income'],where=[['private_note','=',0]]),
                    dict(metrics=['cost'],where=[['status','=',3]])):
            with self.subTest(request=req),self.assertRaises(ValueError):
                execute(p,tables,req)
        self.assertEqual(execute(p,tables,dict(metrics=['income'],where=[['status','=',3]]))['rows'],[[0]])
        p['metrics']['teams_count']=['teams',['count','*',[]],None]
        with self.assertRaises(ValueError):
            execute(p,tables,dict(metrics=['income','teams_count']))
        for bad in (['count','status',[]],['avg','ordered',[]],['sum',['amount','amount'],[]],
                    ['sum','*',[]],['avg',['amount','fee'],[]],['sum','private_note',[]],
                    ['count','*',[['status','unsupported',1]]]):
            p['metrics']['income'][1]=bad
            with self.subTest(formula=bad),self.assertRaises(ValueError):
                execute(p,tables,dict(metrics=['income']))

    def test_approval_binds_exact_data_dictionary_ddl_and_proposal(self):
        report = self.accepted()
        for changed in (dict(actor=' '),dict(reason=''),dict(scope=123),dict(scope=['sales']),dict(approval='stale')):
            with self.subTest(decision=changed),self.assertRaises(ValueError):
                self.publish(report,**changed)
            self.assertFalse(self.out.exists())
        rewritten = deepcopy(report)
        rewritten['results']['sales']['proposal']['links'][0][-1]='按当前组织'
        with self.assertRaises(ValueError):
            self.publish(rewritten)
        for source in (self.yaml,self.schema):
            before = source.read_bytes()
            source.write_bytes(before+b'\n')
            with self.subTest(source=source.name),self.assertRaises(ValueError):
                self.publish(report)
            self.assertFalse(self.out.exists())
            source.write_bytes(before)
        # A row changes but all six aggregate totals remain exactly the same.
        self.change("UPDATE orders SET team_id='T2' WHERE number='O1';")
        current = self.accepted()
        self.assertEqual(current['results']['sales']['checks'],report['results']['sales']['checks'])
        self.assertNotEqual(current['approval'],report['approval'])
        with self.assertRaises(ValueError):
            self.publish(report)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.publish(current)['approved'],current['approval'])


if __name__=='__main__':
    unittest.main()
