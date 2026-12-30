"""Two operations. Three receipts came in, only two of them on time."""
from copy import deepcopy
import json
import unittest

from examples.ontology.intent import MONTH
from scripts import onsite, onsite_work as work, onsite_workspace as ws, ontology as o


class Custody(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_onsite_assignment import Assignment
        cls.fixture = Assignment()
        cls.fixture.setUp()

    def setUp(self):
        self.a = a = deepcopy(self.fixture)
        self.x = x = a.base
        self.c = x.c
        self.ar = ar = a.d.archive
        x.catalog['audit'] = dict(owner='复核处',action='考核有几份及时',excluded='估算排班',source='复核登记')
        x.review['effects']['audit'] = dict(action=['up'],excluded=['same'])
        ar['orders'].append(dict(id='106',entry='audit',month=MONTH,owner='复核处',source='复核登记',
                                 amount=2,caption='考核签单',terms=[]))
        ar['dispatch']['entries'].append(dict(id='duty2',entry='audit',month=MONTH,owner='复核处',
                    order='106',source='值班复核',amount=2,quote='考核结案',terms=[]))
        self.wrap()
        self.docs = {}
        self.log = []
        for n, (entry, amounts) in enumerate((('hours',[1,1,1]),('audit',[1,1]))):
            scope = dict(project='fleet',entry=entry,month=MONTH)
            acts = [dict(scope,id=entry+'-voucher-'+str(i),owner=x.catalog[entry]['owner'],
                         at=100+i,quantity=v) for i,v in enumerate(amounts)]
            self.docs[entry] = deepcopy(dict(scope,enabled=True,approved_at=200,operation=x.catalog[entry],
                 batch=ar['assets'],order=ar['orders'][n],execution=ar['dispatch']['entries'][n],
                 origins=dict(batch=['intake'],order=['signed rota'],execution=['duty log'],actions=['vouchers']),
                 actions=acts))
        self.setup_book()

    def wrap(self):
        self.ar['record']['digest'] = o.digest(self.ar['orders'])
        self.ar['witness']['digest'] = o.digest(self.ar['dispatch'])

    def setup_book(self, mode='verified', swapped=False):
        c, x = self.c, self.x
        b = c.book
        routes = [dict(entry=k,example=b['work']['uses'][i]['example'],months=[MONTH],roles=['desk'])
                  for i,k in enumerate(('hours','audit'))]
        if swapped:
            routes[0]['example'],routes[1]['example'] = routes[1]['example'],routes[0]['example']
        tasks = [t for t in b['tasks'] if t['id']!='timely']
        tasks.append(dict(id='timely',concept='inTime',role='desk',need='及时办理回执',group=[],filters=[]))
        c.book = onsite.propose(c.assets,b['form'],[MONTH],tasks=tasks,work=dict(b['work'],mode=mode,routes=routes))
        c.ledger['decision'] = c.pin = onsite.fingerprint(c.book)
        x.f.prev.model = onsite.reopen(c.book,c.pin,c.assets)
        x.f.reg = x.f.prev.issue(x.f.reg,[])
        x.f.choose('估算人员排班要处理多少份？')
        self.args = c.book,c.pin,x.f.reg,o.digest(x.f.reg),x.catalog
        x.review['basis'] = ws.prepare(*self.args)['basis']

    def read(self, project, entry, month):
        self.log.append((project,entry,month))
        return self.docs[entry]

    def issue(self):
        cert = ws.commission(*self.args,self.x.review,archive=self.ar,custody=self.read)
        self.x.w.update(certificate=cert,head=o.digest(cert))
        self.a.read()

    def serve(self, inputs=None, provider=None):
        c = self.c
        return work.serve(c.book,c.pin,c.assets,provider or ws.provider(lambda:c.rule,lambda:self.x.w,
                          custody=self.read),inputs or c.inputs,c.proposal)

    def test_business_exclusions_require_two_independent_quotes(self):
        from scripts import onsite_focus as focus
        c=self.c
        self.x.f.choose('所有回执先搁一边，查及时的件数。',rejected=['所有回执'])
        def read():
            return focus.verify(c.book,c.rule,MONTH,'allSlips')
        self.assertIsNone(read()['owner'])
        self.assertEqual(read()['rejected'],[])
        c.rule['review']['exclusions']={'所有回执':'所有回执先搁一边'}
        self.assertRaisesRegex(ValueError,'explicitly excludes',read)
        c.rule['review']['exclusions']={'所有回执':'所有回执不要'}
        self.assertRaisesRegex(ValueError,'unique predicate',read)
        self.x.f.choose('所有回执不要漏掉，合计几份？')
        c.rule['review']['exclusions']={'所有回执':'所有回执不要漏掉'}
        self.assertEqual(read()['owner'],'allSlips')
        self.x.f.choose('所有回执不含东站，合计几份？',rejected=['所有回执'])
        c.rule['review']['exclusions']={'所有回执':'所有回执不含东站'}
        self.assertIn('不含东站',read()['presentation'])

    def test_reopen_live_scope_and_revoke(self):
        self.issue()
        self.x.w = json.loads(json.dumps(self.x.w))
        self.log.clear()
        self.docs['audit']['enabled'] = False
        result = self.serve()
        self.assertEqual(result['rows'],[[3]])
        self.assertNotIn('voucher',str(result))
        self.assertGreaterEqual(len(self.log),2)
        self.assertEqual(set(self.log),{('fleet','hours',MONTH)})
        def revoke():
            self.docs['hours']['enabled'] = False
            return self.c.inputs()
        self.assertRaisesRegex(ValueError,'withdrawn',self.serve,revoke)
        self.assertFalse(self.docs['hours']['enabled'])
        self.assertRaisesRegex(ValueError,'withdrawn',self.serve)
        self.docs['hours']['enabled'] = True
        self.assertEqual(self.serve()['rows'],[[3]])
        self.docs['hours']['actions'][0]['id'] = 'other'
        self.assertRaisesRegex(ValueError,'changed',self.serve)

    def test_free_and_no_serialized_authority(self):
        self.issue()
        w = self.x.w
        w['session']['item'] = w['session']['assignment'] = w['event'] = w['assignment'] = None
        self.a.read()
        self.assertEqual(self.serve()['rows'],[[3]])
        self.assertRaises(ValueError,self.x.answer)
        raw = ws.provider(lambda:self.c.rule,lambda:w,custody=self.read)()
        self.assertRaises(ValueError,self.serve,None,lambda:json.loads(json.dumps(raw)))
        self.c.proposal['custody'] = self.docs
        self.assertRaises(ValueError,self.serve)
        del self.c.proposal['custody']
        self.docs.clear()
        self.assertRaisesRegex(ValueError,'unavailable',self.serve)

    def test_concealed_shared_source(self):
        # The old protocol accepts wrong routes, readings, orders and executions together.
        for pair in self.x.review['effects'].values():
            pair['action'],pair['excluded'] = pair['excluded'],pair['action']
        for rows in (self.ar['orders'],self.ar['dispatch']['entries']):
            for row in rows:
                row.update(terms=[],amount=5-row['amount'])
        self.wrap()
        self.setup_book('assignment',True)
        ws.commission(*self.args,self.x.review,archive=self.ar)
        self.setup_book('verified',True)
        self.assertRaisesRegex(ValueError,'registered order',self.issue)
        # Even if both departments copied the wrong amount, the action register did not.
        for i,d in enumerate(self.docs.values()):
            d.update(order=self.ar['orders'][i],execution=self.ar['dispatch']['entries'][i])
        self.assertRaisesRegex(ValueError,'action total',self.issue)

    def test_common_ancestor_and_repackaging(self):
        doc = self.docs['hours']
        doc['origins']['execution'].append('same export')
        doc['origins']['order'].append('Same Export')
        self.assertRaisesRegex(ValueError,'shared upstream',self.issue)
        doc['origins']['order'].pop()
        self.ar['witness']['roots'] = ['fresh sticker']
        self.assertRaisesRegex(ValueError,'unregistered source',self.issue)
        self.ar['witness']['roots'] = ['duty log']
        doc['origins']['actions'].append('intake')
        self.assertRaisesRegex(ValueError,'shared upstream',self.issue)

    def test_missing_and_bad_vouchers(self):
        self.assertRaises(ValueError,ws.commission,*self.args,self.x.review,archive=self.ar)
        original = deepcopy(self.docs['hours'])
        for key, value in [('project','wrong'),('entry','other'),('month','2001-01'),('owner','复核处'),
                           ('id','105'),('at',200),('quantity',True),('quantity',0)]:
            with self.subTest(key=key):
                self.docs['hours'] = deepcopy(original)
                self.docs['hours']['actions'][0][key] = value
                self.assertRaises(ValueError,self.issue)
        for key,value in [('enabled',False),('actions',[]),('approved_at',0),('entry','audit'),
                          ('batch',{'project':'fleet'}),('actions',original['actions'][:1]*3)]:
            self.docs['hours'] = dict(original,**{key:value})
            self.assertRaises(ValueError,self.issue)

    def test_coincident_totals_do_not_prove_purpose(self):
        # Bring the late receipt forward so both definitions produce three.
        ar = self.ar
        ar['assets'] = deepcopy(ar['assets'])
        ar['assets']['objects'][0]['rows'][1][3] = '2026-03-05'
        ar['batch']['digest'] = o.digest(ar['assets'])
        ar['orders'][1]['amount'] = ar['dispatch']['entries'][1]['amount'] = 3
        self.wrap()
        for doc in self.docs.values():
            doc['batch'] = ar['assets']
        audit = self.docs['audit']
        audit['order']['amount'] = audit['execution']['amount'] = 3
        audit['actions'].append(dict(audit['actions'][0],id='audit-third'))
        self.assertRaisesRegex(ValueError,'uniquely',self.issue)
