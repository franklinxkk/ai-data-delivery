"""Consumer checks through the existing serve entry, without any new query operator."""
import unittest
import json
from copy import deepcopy
from scripts import ontology as o, onsite_workspace as ws, onsite_job as job, onsite_field as field


class Workbench(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_onsite_custody import Custody
        Custody.setUpClass()
        cls.fixture = Custody()
        cls.fixture.setUp()
        cls.fixture.setup_book(job.MODE)

    def setUp(self):
        from test_onsite_acquisition import simulate
        c = self.c = deepcopy(self.fixture)
        self.a, self.registers, self.records = simulate(c.docs)
        self.w = w = c.x.w
        self.rec = c.c.rule['admission']
        self.dest = {}
        for name, doc in c.docs.items():
            self.dest[name] = dict(project='fleet', entry=name, month=doc['month'], form='表2', field=name,
                                   owner=doc['order']['owner'], version='a', order=doc['order']['id'],
                                   execution=doc['execution']['id'], enabled=True)
        self.lookup = lambda p,e,m: self.dest[e]
        self.issue()
        self.turns = {}
        self.channel = job.Channel(lambda *k: self.turns[k[-1]], lambda p,h: self.item, self.lookup)
        s = w['session']
        self.item = {k:s[k] for k in ('project','subject','role','month','key','enabled','expires')}
        self.item.update(id='taskA', form='表2', field='hours', owner=self.dest['hours']['owner'], version='7')
        self.bind(s)
        self.capture()

    def issue(self):
        c = self.c
        cert = ws.commission(*c.args, c.x.review, archive=c.ar, custody=self.a.read, destinations=self.lookup)
        self.w.update(certificate=cert, head=o.digest(cert))

    def bind(self, session, kind='fill'):
        self.turns[session['turn']] = dict(enabled=True, binding=job.binding(session,self.rec['snapshot']),
              kind=kind, handle=self.item['id'] if kind=='fill' else None,
              receipt=o.digest(self.item) if kind=='fill' else None)

    def capture(self):
        w = self.w
        w['receipt'] = ws.capture(w['certificate'],w['head'],self.rec,w['session'],w['event'],
                                  w['receipt']['reading'],assignment=w['assignment'],channel=self.channel)

    def answer(self, inp=None):
        return self.c.serve(inp, ws.provider(lambda:self.c.c.rule,lambda:self.w,
                                            custody=self.a.read,channel=self.channel))['rows']

    def detach(self):
        self.w.update(event=None, assignment=None)
        self.w['session'].update(item=None, assignment=None)
        self.bind(self.w['session'])

    def test_cold_consumer(self):
        self.w = json.loads(json.dumps(self.w))
        self.assertEqual(self.answer(), [[3]])
        self.detach()
        self.capture()
        self.assertEqual(self.answer(), [[3]])
        self.item.update(field='audit', owner=self.dest['audit']['owner'])
        self.bind(self.w['session'])
        self.capture()
        self.assertRaisesRegex(ValueError, 'receiving field', self.answer)

    def test_no_silent_fallback(self):
        self.detach()
        self.capture()
        self.bind(self.w['session'], 'free')
        self.assertRaises(ValueError, self.answer)
        self.capture()
        self.assertEqual(self.answer(), [[3]])
        self.turns.clear()
        self.assertRaises(ValueError, self.answer)

    def test_revocation_in_flight(self):
        def inputs():
            self.item.update(enabled=False)
            return self.c.c.inputs()
        self.assertRaises(ValueError, self.answer, inputs)
        self.item.update(enabled=True)
        self.dest['audit'].update(enabled=False)
        self.assertEqual(self.answer(), [[3]])
        self.dest['hours'].update(version='2')
        self.assertRaises(ValueError, self.answer)

    def test_wrong_task_or_turn(self):
        old = deepcopy(self.item)
        for changes in [dict(subject='x'),dict(role='viewer'),dict(month='2001-02'),dict(key='x'),
                        dict(expires=0),dict(owner='a'),dict(concept='allSlips'),dict(form='bad')]:
            self.item = dict(old, **changes)
            self.bind(self.w['session'])
            self.assertRaises(ValueError,self.capture)
        self.item = old
        self.bind(self.w['session'])
        self.w['session']['session'] = 'changed'
        self.assertRaises(ValueError,self.capture)

    def test_no_planner_originals(self):
        c = self.c
        self.assertRaises(ValueError,ws.commission,*c.args,c.x.review,archive=c.ar,
                          custody=c.read,destinations=self.lookup)
        self.dest['audit']['field'] = 'hours'
        self.assertRaises(ValueError,self.issue)
        self.dest['audit'].update(field='audit', order='bogus')
        self.assertRaises(ValueError,self.issue)
        self.assertRaises(ValueError,c.serve)

    def test_reselect_checks_real_field(self):
        w = self.w
        new = deepcopy(dict(event=w['event'],session=w['session']))
        w['session']['item'] = w['event']['item'] = 'other'
        w['event'].update(entry='audit',operation=o.digest(self.c.x.catalog['audit']))
        self.bind(w['session'])
        self.capture()
        self.assertRaises(ValueError,self.answer)
        new['session']['turn'] += 'new'
        self.bind(new['session'])
        token = field.selection(w,new,self.rec,channel=self.channel)
        result = field.resume(lambda:(w,new,self.rec),lambda x:x==token,channel=self.channel)
        self.assertEqual(result['receipt']['job']['entry'], 'hours')
        self.item.update(version='9')
        self.assertRaises(ValueError,field.resume,lambda:(w,new,self.rec),lambda x:x==token,channel=self.channel)
