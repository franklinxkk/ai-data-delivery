"""Offline CLI exercises against real monthly decisions with deliberately unequal groups."""
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest


TOOLS = Path(__file__).resolve().parents[1] / 'scripts'
JAN, FEB = '2026-01', '2026-02'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def put(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), 'utf8')
    return path


def read(path):
    return json.loads(path.read_text('utf8'))


class Assurance(unittest.TestCase):
    def cmd(self, *args, rc=0):
        p = subprocess.run([sys.executable, '-X', 'utf8', '-B', *map(str, args)],
                           cwd=self.root, capture_output=True, encoding='utf8', timeout=40)
        self.assertEqual(p.returncode, rc, p.stdout + p.stderr)
        return json.loads(p.stderr if rc == 2 else p.stdout)

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix='离线 证据 ')
        cls.addClassCleanup(tmp.cleanup)
        cls.root = r = Path(tmp.name)
        db = sqlite3.connect(r/'cases.db')
        with db:
            db.executescript("""
                CREATE TABLE work(id TEXT PRIMARY KEY, owner TEXT, team TEXT, amount INTEGER, qty INTEGER, day TEXT);
                INSERT INTO work VALUES ('A','L','X',40,1,'2026-01-01'),
                ('B','M','X',20,2,'2026-01-02'), ('C','L','Y',60,3,'2026-02-01');
            """)
        db.close()
        (r/'proof.md').write_text('按工单归组', 'utf8')
        model = dict(scope='工单', evidence={'s':['proof.md',1]},
            nodes={'bill':['工单','s','SELECT * FROM work WHERE day >= :start AND day < :end','id']},
            outputs={'month':'$month','total':{'from':'bill','value':'sum amount'},
                     'items':{'from':'bill','by':'id','value':['owner','team','amount','qty']},
                     'groups':{'from':'bill','by':'team','value':{'by':'owner',
                               'fields':{'n':'count','money':'sum amount'}}}},
            views={'ops':{'fields':['month','items'],'exclude':['items','owner','M']},
                   'cash':['month','total']}, reconcile={'money':['one','total']})
        run = cls().cmd
        run(TOOLS/'close.py', 'pack', '--start', JAN, '--file', put(r/'model.json',model), '--dest','app')
        for m, out, more in [(JAN,'first',[]),(FEB,'last',['--prior','first'])]:
            ctl = dict(month=m, money=60, expect={m:[[["total"],60]]})
            run('app/close.py','--db','cases.db','--month',m,'--dest',out,
                '--control',put(r/'c.json',ctl),*more)
        cls.state=read(r/'last/state.json')
        cls.check=dict(detail='items', key=['id'], groups={'groups':{'by':['team','owner'],
                       'fields':{'n':'count','money':'sum amount'}}}, totals={'total':'sum amount'})

    def call(self, mode, *args, **kwargs):
        return self.cmd(TOOLS/'assure.py',mode,'--prior','last',*args,**kwargs)

    def test_grain_and_coverage(self):
        path = self.root/'roll.json'
        pop = self.root/'population.json'
        span = dict(source='委托方复算',periods=[JAN,FEB],metrics={'distinct owner':2,'ratio amount qty':20.0,
                                                               'mean amount':40.0})
        put(path,dict(self.check,across=span))
        self.assertEqual(self.call('rollup','--file',path)['population'],'unknown')
        args = ['rollup','--file',path,'--population',pop]
        put(pop,{JAN:[['A'],['B']],FEB:[['C']]})
        self.assertEqual(self.call(*args)['population'],'matched')
        for expr, wrong in [('distinct owner',3), ('mean amount',45.0)]:
            put(path,dict(self.check,across=dict(span,metrics={expr:wrong})))
            self.assertIn('across',self.call(*args,rc=2)['error'])
        put(path,dict(self.check,key=['team']))
        self.assertIn('duplicate grain',self.call(*args,rc=2)['error'])
        put(path,dict(self.check,totals={'total':'sum qty'}))
        self.assertIn('mismatch',self.call(*args,rc=2)['error'])
        put(path,self.check)
        put(pop,{JAN:[['A'],['B']],FEB:[['D']]})
        self.assertIn('missing 1, extra 1',self.call(*args,rc=2)['error'])

    def test_recipient_projection_and_action_are_bound(self):
        state=self.state
        grant=dict(issuer='模拟方',basis='仅限客服',state=state['revision'],period=JAN,actor='接手人',
                   consumer='ops',actions=['read'],view=state['views']['ops'],
                   payload=state['periods'][JAN]['feeds']['ops'])
        path=put(self.root/'grant.json',grant)
        dest=self.root/'recipient.json'
        args=['consume','--period',JAN,'--consumer','ops','--actor','接手人']
        export=['--action','export','--dest',dest]
        def pin():
            return ['--grant',path,'--grant-sha256',sha(path)]
        self.assertEqual(self.call(*args,*export,rc=1)['status'],'unknown')
        answer=self.call(*args,'--action','read',*pin())
        self.assertEqual(list(answer['data']['items']),['A'])
        self.assertIn('action',self.call(*args,*export,*pin(),rc=2)['error'])
        old=pin()
        grant.update(actions=['read','export'])
        put(path,grant)
        self.assertIn('changed',self.call(*args,*export,*old,rc=2)['error'])
        self.assertIn('actor',self.call(*args[:-1],'新同事',*export,*pin(),rc=2)['error'])
        for key,val in [('view',['month','items']),('payload','other'),('state','stale')]:
            put(path,{**grant,key:val})
            self.call(*args,*export,*pin(),rc=2)
        self.assertFalse(dest.exists())
        put(path,grant)
        self.assertTrue(self.call(*args,*export,*pin())['readback'])
        self.assertEqual(read(dest),answer['data'])
        self.call(*args,*export,*pin(),rc=2)

    def test_blind_categories_and_independent_evidence(self):
        ver=self.state['periods'][JAN]['version']
        cases={k:dict(kind=k,source=k+'原件',question='业务问题 '+k)
               for k in ('private','public','prompt','missing')}
        cases['private'].update(period=JAN,path=['items','A','amount'])
        facts={k+'原件':dict(kind=k,version=ver if k=='private' else 'v1',value=40)
               for k in cases if k!='missing'}
        actual={k:dict(status='answered',source=k+'原件',version=v['version'],value=40)
                for v in facts.values() for k in [v['kind']]}
        actual['missing']=dict(status='refused',reason='missing_evidence')
        evidence=put(self.root/'facts.json',facts)
        suite=put(self.root/'suite.json',dict(evidence_sha256=sha(evidence),cases=cases))
        new=put(self.root/'new.json',actual)
        old=put(self.root/'old.json',{**actual,'private':dict(actual['private'],version='wrong')})
        args=['compare','--file',suite,'--evidence',evidence,'--answers',new,'--baseline',old]
        self.assertEqual(self.call(*args)['summary']['private']['recoveries'],['private'])
        put(new,dict(actual,missing=dict(actual['missing'],value=0)))
        bad=self.call(*args,rc=1)
        self.assertEqual(bad['summary']['missing']['regressions'],['missing'])
        self.assertEqual(bad['cases']['missing']['candidate'],'refusal_with_extra_data')
        facts['private原件']['value']=41
        put(evidence,facts)
        self.assertIn('changed',self.call(*args,rc=2)['error'])
        put(suite,dict(evidence_sha256=sha(evidence),cases=cases))
        self.assertIn('conflicts',self.call(*args,rc=2)['error'])


if __name__ == '__main__':
    unittest.main()
