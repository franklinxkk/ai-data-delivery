"""Exercise-only worksheet handoff through real project storage."""
import base64
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from workbench.projection import catalog
from workbench.serve import ModelWorkspace
from workbench.store import Conflict
from workbench.worksheet import inventory, transact, SCOPE


class WorksheetReuse(unittest.TestCase):
    def setUp(self):
        self.spec = dict(namespace='training', tables={
            'attendance': dict(source='attendance', grain='one row per attendee', key=['person'],
                               fields={name: dict(source=name, type='INTEGER', meaning=label)
                                       for name, label in [('person', 'employee'), ('status', 'completed'),
                                                           ('plan_status', 'enabled'), ('team_id', 'owner')]}),
            'team': dict(source='team', grain='one team', key=['number'],
                         fields={'number': dict(source='number', type='INTEGER', meaning='team number')})})
        self.form = dict(name='training list', question='Which training is complete?', actor='simulated',
                         scope=SCOPE[1], context='bounded', table='attendance', key='id',
                         fields='person,status,plan_status',
                         cards=[dict(title='completed', field='status', op='属于', value='1',
                                     case='D2', yes='incomplete', no='complete', quote='only status 1'),
                                dict(title='plan', field='id', op='说明', value='',
                                     case='D2', yes='enabled', no='disabled', quote='plan_status 1')])

    def project(self, spec=None, *, per_table=True, **options):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        service = ModelWorkspace(Path(temp.name)).knowledge
        ddl = catalog(spec or self.spec, per_table=per_table)
        service.import_material(dict(operation_id='initial', revision=0, filename='sample.sql', seed_draft=True,
                                     content_base64=base64.b64encode(ddl).decode(), **options))
        return service

    @staticmethod
    def accepted(service, **req):
        preview = transact(service, req)
        return dict(req, token=preview['token'], operation_id='operation'+str(req['revision']),
                    accepted={c['id']: c['proposal'] for c in preview['cards'] if c['id'] in preview['changed']})

    def export(self, service):
        req = self.accepted(service, form=deepcopy(self.form), revision=1)
        saved = transact(service, req, True)
        return transact(service, dict(form=req['form'], revision=2, editing=saved['root'],
                                      export_record=True))['record']

    def test_matching_records_create_only_drafts_and_repeated_import_is_a_noop(self):
        entry = self.export(self.project())
        other = deepcopy(self.spec)
        other['tables']['extra'] = deepcopy(other['tables']['team'])
        other['tables']['attendance']['fields'] = dict(reversed(other['tables']['attendance']['fields'].items()))
        service = self.project(other)
        req = self.accepted(service, form=self.form, revision=1, reuse=entry)
        partial = dict(req, accepted={'r1': req['accepted']['r1']})
        with self.assertRaisesRegex(ValueError, '逐项核对'):
            transact(service, partial, True)
        saved = transact(service, req, True)
        self.assertEqual(inventory(service)['sheets'], [dict(id=saved['root'], form=self.form)])
        review = transact(service, dict(form=self.form, revision=2, reuse=entry, editing=saved['root']))
        self.assertEqual((review['changed'], review['writes']), ([], []))
        self.assertEqual(review['inherited'], ['r1', 'r2'])
        with self.assertRaises(Conflict):
            transact(service, req, True)
        self.assertEqual(inventory(service)['revision'], 2)
        with self.assertRaises(ValueError):
            service.publish(dict(asset_ids=[saved['root']], revision=2, operation_id='issue', draft=False))

    def test_recheck_even_with_unchanged_labels_and_partial_projection(self):
        entry = self.export(self.project())
        for kind in ('swap', 'meaning', 'type', 'key', 'grain', 'namespace', 'remove'):
            variant = deepcopy(self.spec)
            table = variant['tables']['attendance']
            fields = table['fields']
            if kind == 'swap':
                fields['status']['source'], fields['plan_status']['source'] = 'plan_status', 'status'
            elif kind == 'meaning':
                fields['status']['meaning'] = 'enabled'
            elif kind == 'type':
                fields['status']['type'] = 'TEXT'
            elif kind == 'key':
                table['key'] = ['team_id', 'person']
            elif kind == 'grain':
                table['grain'] = 'one row per training plan'
            elif kind == 'namespace':
                variant['namespace'] = 'another source'
            else:
                del fields['status']
            service = self.project(variant)
            with self.subTest(kind=kind):
                with self.assertRaisesRegex(ValueError, 'attendance.status' if kind == 'remove' else '重新核对'):
                    transact(service, dict(revision=1, form=self.form, reuse=entry))
                self.assertEqual(inventory(service)['sheets'], [])

    def test_lookups_track_physical_origins_by_role(self):
        self.form.update(parent='team', target='id', via='team_id', relation='member of', extra='number')
        entry = self.export(self.project())
        self.assertEqual(entry['bindings']['ref']['columns']['ref_number']['column'], 'number')
        self.assertIn('team_id', entry['bindings']['row']['columns'])
        variant = deepcopy(self.spec)
        variant['tables']['team']['source'] = 'archived_teams'
        service = self.project(variant)
        with self.assertRaisesRegex(ValueError, 'team 来源或映射改变'):
            transact(service, dict(revision=1, form=self.form, reuse=entry))

    def test_legacy_file_fallback_and_registered_source_scope(self):
        entry = self.export(self.project(per_table=False))
        self.assertTrue(entry['bindings']['row']['origin'].startswith('file:'))
        req = dict(revision=1, form=self.form, reuse=entry)
        self.assertEqual(transact(self.project(per_table=False), req)['changed'], ['r1', 'r2'])
        other = deepcopy(self.spec)
        other['tables']['team']['source'] = 'other'
        with self.assertRaisesRegex(ValueError, '来源或映射改变'):
            transact(self.project(other, per_table=False), req)
        for option in (dict(scope='other'), dict(source_key='separate'), dict(effective_to='2020-05-01')):
            with self.subTest(option=option), self.assertRaisesRegex(ValueError, '来源身份'):
                transact(self.project(per_table=False, **option), req)

    def test_modified_answer_scope_or_binding_and_switched_save_context(self):
        entry = self.export(self.project())
        service = self.project()
        original = self.accepted(service, form=self.form, revision=1, reuse=entry)
        for key in ('actor', 'scope', 'answer', 'bindings'):
            changed = deepcopy(entry)
            if key == 'answer':
                changed['form']['cards'][0]['yes'] = 'revised'
            elif key == 'bindings':
                changed['bindings']['row']['columns']['status']['label'] = 'rewritten'
            else:
                changed['form'][key] = SCOPE[0] if key=='scope' else 'other'
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, '改动'):
                transact(service, dict(original, form=changed['form'], reuse=changed), True)
        with self.assertRaisesRegex(ValueError, '逐项核对'):
            transact(service, dict(original, reuse=None), True)
        self.assertEqual(inventory(service)['revision'], 1)

    def test_unbound_text_needs_preview_and_current_column_check(self):
        service = self.project()
        self.form['cards'][1]['quote'] += ' number'
        req = dict(revision=1, form=self.form, input_mode='table_text')
        info = transact(service, req)
        self.assertEqual(info['outside'], ['number'])
        self.assertEqual(info['bindings']['row']['columns']['status']['label'], 'completed')
        write = self.accepted(service, **req)
        with self.assertRaisesRegex(ValueError, '八栏'):
            transact(service, write, True)
        with self.assertRaisesRegex(ValueError, '八栏'):
            transact(service, dict(write, checked_binding='stale'), True)
        with self.assertRaisesRegex(ValueError, '只能从当前已保存'):
            transact(service, dict(req, export_record=True))
        saved = transact(service, dict(write, checked_binding=info['binding_check']), True)
        self.assertEqual(saved['revision'], 2)

    def test_descriptions_reopen_on_output_change_and_single_correction_is_local(self):
        service = self.project()
        self.export(service)
        root = inventory(service)['sheets'][0]['id']
        self.form['fields'] += ',team_id'
        req = dict(form=self.form, revision=2, editing=root)
        self.assertEqual(transact(service, req)['changed'], ['r2'])
        with self.assertRaisesRegex(ValueError, '单项纠正'):
            transact(service, dict(req, focus='r2'))
        with self.assertRaisesRegex(ValueError, '只能从当前已保存'):
            transact(service, dict(req, export_record=True))
        transact(service, self.accepted(service, **req), True)
        self.form['cards'][0]['quote'] = 'only completed records'
        req.update(revision=3, focus='r1')
        preview = transact(service, req)
        self.assertEqual((preview['changed'], preview['inherited']), (['r1'], ['r2']))
        transact(service, self.accepted(service, **req), True)
        self.assertEqual(inventory(service)['sheets'][0]['form'], self.form)

    def test_bulk_cannot_use_editing_id_to_revert_newer_answers(self):
        service = self.project()
        entry = self.export(service)
        root = inventory(service)['sheets'][0]['id']
        self.form['cards'][0]['quote'] = 'updated note'
        transact(service, self.accepted(service, form=self.form, revision=2, editing=root), True)
        for kind in (dict(reuse=entry), dict(input_mode='table_text')):
            req = dict(form=entry['form'], revision=3, editing=root, **kind)
            for save in (False, True):
                with self.subTest(mode=next(iter(kind)), save=save), self.assertRaisesRegex(ValueError, '同名清单'):
                    transact(service, req, save)
        self.assertEqual(inventory(service)['revision'], 3)
        self.assertEqual(inventory(service)['sheets'][0]['form']['cards'][0]['quote'], 'updated note')
