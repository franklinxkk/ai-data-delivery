import copy
import json
from pathlib import Path
import tempfile
import time
import unittest

from scripts import ontology, ontology_api
from scripts.onsite_assets import collect
from workbench.semantic_package import build_package, read_package


MONTH = '2026-01'


def snapshot():
    return dict(project='lab', title='产量', objects=[
        dict(id='batches', name='生产批次', key='seq', columns=['seq', 'site', 'units'],
             rows=[[1, 'x', 0], [2, 'x', 15]], fields={'units': '产出件数'}),
        dict(id='sites', name='厂区', key='code', columns=['code', 'name'], rows=[['x', '内部厂名']])],
        relations=[dict(left='batches', leftKey='site', right='sites', rightKey='code')],
        documents=[dict(id='rule', title='计量', kind='policy', text='按厂区汇总批次件数', version='1', month=MONTH)])


def articles(with_statement=True, effective_from=None):
    quote = '按厂区汇总批次件数'
    entity = dict(kind='entity', id='site', name='厂区', definition='生产场地', domain='生产',
                  scope='本厂', status='confirmed', evidence=[dict(type='manual', actor='内部人员',
                  quote='每个厂区有独立编号', created='2026-01-01T00:00:00Z')])
    rule = dict(kind='rule', id='total', name='产量计算', definition=quote, domain='生产', scope='本厂',
                status='confirmed', refs=['site'] if with_statement else [], effective_from=effective_from,
                properties=dict(condition='按厂区', requirement=quote),
                evidence=[dict(source_id='policy', revision=1, fragment_id='p1', quote=quote)])
    source = dict(id='policy', name='计量办法', format='txt', domain='生产', current_revision=1,
                  revisions=[dict(revision=1, sha256='a' * 64, created='2026-01-01',
                  parsed=dict(format='txt', status='complete', fragments=[
                      dict(id='p1', location=dict(line_start=1), text=quote)]))])
    content, _ = build_package([entity, rule], [source], project_id='lab', revision=7)
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / '语义包.zip'
        path.write_bytes(content)
        return read_package(path).articles('total', MONTH)


class OnsiteAssets(unittest.TestCase):
    def test_native_and_named_rows_are_the_same_snapshot(self):
        original = snapshot()
        raw = copy.deepcopy(original)
        raw['objects'][0]['rows'] = [dict(units=0, seq=1, site='x'), dict(site='x', units=15, seq=2)]
        for data in (original, raw):
            saved = copy.deepcopy(data)
            assets, report = collect(data)
            self.assertEqual(data, saved)
            self.assertEqual(assets, original)
            self.assertEqual(report['snapshot'], ontology.digest(original))
            self.assertEqual(report['blockers'] + report['gaps'], [])
            self.assertEqual(report['objects'][0]['fields'], {'units': '产出件数'})
            self.assertEqual(report['objects'][0]['rows'], 2)
            self.assertNotIn('内部厂名', json.dumps(report, ensure_ascii=False))
            self.assertNotIn('按厂区汇总批次件数', json.dumps(report, ensure_ascii=False))
            assets['objects'][0]['rows'].clear()
            self.assertEqual(data, saved)

    def test_omitted_null_and_unmatched_are_distinct(self):
        raw = snapshot()
        row = dict(seq=1, site='未知厂名', wrong=0)
        raw['objects'][0]['rows'] = [row]
        bad, report = collect(raw)
        self.assertEqual({(i['code'], i['table'], i['field']) for i in report['blockers']},
                         {('missing_column', 'batches', 'units'), ('extra_column', 'batches', 'wrong')})
        self.assertTrue(collect(bad)[1]['blockers'])
        del row['wrong']
        row['units'] = None
        raw['relations'][0]['note'] = '私有附件'
        assets, report = collect(raw)
        self.assertFalse(report['blockers'])
        self.assertIsNone(assets['objects'][0]['rows'][0][2])
        self.assertEqual(report['objects'][0]['missing'], {'units': 1})
        gaps = {g['code']: g for g in report['gaps']}
        self.assertEqual(gaps['unmatched']['edge']['rightKey'], 'code')
        self.assertEqual(gaps['unmatched']['count'], 1)
        self.assertEqual(gaps['null_value']['field'], 'units')
        for value in ('未知厂名', '私有附件'):
            self.assertNotIn(value, json.dumps(report, ensure_ascii=False))
        raw['documents'] = []
        _, partial = collect(raw)
        self.assertEqual(partial['blockers'][0]['code'], 'no_documents')
        self.assertEqual(partial['gaps'], report['gaps'])

    def test_invalid_inputs_are_localized(self):
        for change, code in [
            (dict(rows=[[1, 'x', 1], [1, 'x', 2]]), 'invalid_key'),
            (dict(rows=[[1, 'x', False]]), 'invalid_value'),
            (dict(rows=[[1, 'x', 2**63]]), 'invalid_value'),
            (dict(rows=[[1, 'x']]), 'row_shape'),
            (dict(columns=['seq', 'Seq']), 'invalid_columns'),
            (dict(fields={'missing': '未知列'}), 'invalid_field')]:
            with self.subTest(code=code):
                raw = snapshot()
                raw['objects'][0].update(change)
                issue = collect(raw)[1]['blockers'][0]
                self.assertEqual((issue['code'], issue['table']), (code, 'batches'))
                self.assertTrue(issue['next'])
        raw = snapshot()
        raw['relations'][0]['rightKey'] = 'name'
        self.assertEqual(collect(raw)[1]['blockers'][0]['edge']['rightKey'], 'name')

    def test_real_article_group_reaches_consumer_without_authorization(self):
        bundle = articles()
        raw = snapshot()
        del raw['documents']
        assets, report = collect(raw, [bundle, bundle])
        self.assertNotIn('documents', raw)
        self.assertFalse(report['blockers'])
        self.assertEqual(assets['documents'], bundle['documents'])
        self.assertEqual(report['sources'], bundle['sources'])
        self.assertEqual({d['kind'] for d in report['articles']}, {'manual', 'document'})
        self.assertEqual([g['kind'] for g in report['gaps']], ['manual'])
        for key in ('original_verified', 'authorization_granted'):
            self.assertIs(report[key], False)
        for term in ('内部人员', '每个厂区有独立编号', '按厂区汇总批次件数'):
            self.assertNotIn(term, json.dumps(report, ensure_ascii=False))
        self.assertEqual(collect(assets, bundle)[0], assets)
        bundle = articles(with_statement=False)
        assets, report = collect(raw, bundle)
        self.assertEqual(report['blockers'] + report['gaps'], [])
        self.assertEqual(report['sources'], bundle['sources'])
        node = dict(id='production', name='产量', description='按厂区汇总', fields={'site': '厂区', 'total': '件'},
                    grain=['site'], depends=['batches'], sources=report['sources'],
                    sql='SELECT site, sum(units) AS total FROM batches GROUP BY site')
        form = dict(project='lab', nodes=[node], checks=[])
        model = ontology.publish(form, assets, [MONTH])
        self.assertEqual(ontology.materialize(form, assets, MONTH)['production']['rows'], [['x', 15]])
        grant = dict(enabled=True, project='lab', revision=model['revision'], months=[MONTH],
                     expires=time.time()+60, nodes=['production'], documents=report['sources'])
        with self.assertRaisesRegex(ValueError, 'evidence review required'):
            ontology_api.answer(model, assets, grant, dict(op='query', node='production', months=[MONTH]))

    def test_tampering_or_missing_group_member_never_silently_imports(self):
        bundle = articles()
        changed = copy.deepcopy(bundle)
        changed['documents'][0]['text'] = '变更后的规则'
        partial = copy.deepcopy(bundle)
        partial['documents'].pop()
        partial['sources'] = [partial['documents'][0]['id']]
        for bad in (changed, partial, dict(bundle, sources=[]), dict(bundle, authorization_granted=True),
                    dict(bundle, original_verified=True), dict(bundle, status='approved')):
            assets, report = collect(snapshot(), bad)
            self.assertEqual(report['blockers'][0]['code'], 'invalid_articles')
            self.assertEqual(assets, snapshot())
            self.assertFalse(report['sources'])
        raw = snapshot()
        raw['documents'] += partial['documents']
        self.assertEqual(collect(raw)[1]['blockers'][0]['code'], 'incomplete_group')

    def test_source_period_and_project_are_preserved_and_flagged(self):
        bundle = articles(with_statement=False, effective_from='2026-01-02')
        assets, report = collect(dict(snapshot(), project='other'), bundle)
        self.assertEqual(assets['documents'][-1], bundle['documents'][0])
        self.assertEqual(report['blockers'], [])
        self.assertEqual({g['code'] for g in report['gaps']}, {'source_dates', 'source_project'})
        self.assertEqual({g['document'] for g in report['gaps']}, set(bundle['sources']))
        first = articles(with_statement=False, effective_from='2026-01-01')
        self.assertEqual(collect(snapshot(), first)[1]['gaps'], [])


if __name__ == '__main__':
    unittest.main()
