"""Black-box checks on a portable unattended job. Temporary synthetic data only."""
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest

CLOSE = Path(__file__).resolve().parents[1]/'scripts/close.py'


def save(p,value):
    p.write_text(json.dumps(value,ensure_ascii=False),'utf8')
    return p


def read(p):
    return json.loads(p.read_text('utf8'))


class CloseTests(unittest.TestCase):
    def cmd(self,*args,fail=None):
        r=subprocess.run([sys.executable,'-X','utf8','-B',*map(str,args)],cwd=self.d,
                         encoding='utf8',capture_output=True,timeout=45)
        if fail:
            self.assertNotEqual(r.returncode,0)
            self.assertIn(fail,r.stderr)
        else:
            self.assertEqual(r.returncode,0,r.stderr)
            return json.loads(r.stdout)

    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix='交接 临时 ')
        self.addCleanup(tmp.cleanup)
        self.d=Path(tmp.name)
        self.db=self.d/'ledger.db'
        con=sqlite3.connect(self.db)
        with con:
            con.executescript("""CREATE TABLE tickets(id TEXT PRIMARY KEY,day TEXT,price INTEGER,team TEXT);
                INSERT INTO tickets VALUES ('a','2026-01-01',100,'X'),('b','2026-02-22',120,'Z'),
                ('c','2026-03-19',135,'Y'),('d','2026-04-17',150,'X');""")
        con.close()
        (self.d/'owner.txt').write_text('票面按开票月。先扣五元。二月起扣七元。','utf8')
        self.spec={'scope':'test','evidence':{'s':['owner.txt','票面按开票月。'],'t':['owner.txt','先扣五元。']},
            'params':{'fee':5},
            'nodes':{'src':{'sql':'select id,price,team from tickets where day>=:start and day<:end','cite':['s'],'key':['id'],'definition':'票面'},
                     'net':{'sql':'select *,price-:fee amt from src','cite':['t'],'definition':'扣除'},
                     'pay':{'sql':'select * from net','cite':['s'],'definition':'支付'}},
            'outputs':{'month':'$month','total':{'from':'src','value':'sum price'},
                       'items':{'from':'pay','by':'id','value':['team','amt']}},
            'reconcile':{'face':['one','total']},
            'views':{'cash':['month','total'],'settle':['month','items'],
                     'question':{'fields':['month','items'],'exclude':['items','team','Z']}}}
        self.cmd(CLOSE,'pack','--start','2026-01','--file',save(self.d/'first.json',self.spec),'--dest','a')
        self.month(1)
        self.month(2)

    def month(self,i,app='a',fail=None,skip=False):
        m=f'2026-{i:02}'
        expect={m:[[["total"],[100,120,135,150][i-1]]]}
        if i==3 and app=='b':
            expect["2026-02"]=[[["items","b","amt"],113]]
        c=save(self.d/'ctl.json',dict(month=m,face=expect[m][0][1],expect=expect))
        cmd=[app+'/close.py','--db',self.db,'--control',c,'--month',m,'--dest',i]
        if i>1 and not skip:cmd+=['--prior',i-1]
        if i==3 and app=='b':cmd+=['--policy','policy.json']
        result=self.cmd(*cmd,fail=fail)
        if fail:self.assertFalse((self.d/str(i)).exists())
        return result

    def test_bound_sources_and_incremental_release(self):
        for folder in ('1','2'):
            shutil.rmtree(self.d/folder)
        (self.d/'原.sql').write_text('CREATE TABLE tickets(id TEXT PRIMARY KEY,day TEXT,price INTEGER,team TEXT);','utf8')
        fields=self.d/'标签.tsv'
        fields.write_text('表名\t字段名\t释义\t单位\ntickets\tprice\t票价\t元\n','utf-8-sig')
        header='规则编号,名称,类型,值,状态,生效日,说明\n'
        (self.d/'价.csv').write_text(header+'fee,手续费,int,5,已确认,2026-01-01,逐票扣除\n','utf8')
        self.spec.pop('nodes')
        self.spec.pop('params')
        self.spec.update(sources=dict(ddl='原.sql',dictionary=fields.name,rules='价.csv',headers=dict(label='释义')),
            objects=dict(src={'from':'tickets x','where':'start <= x.day < end','key':'@pk',
                              'keep':'id price team','fields':{'face':'x.票价'}},
                         pay={'from':'src','keep':'id team','fields':{'amt':'face - p.fee'}}))
        pack=[CLOSE,'pack','--start','2026-01','--file',save(self.d/'one.json',self.spec),'--dest','bound']
        self.cmd(*pack)
        self.month(1,'bound')
        self.month(2,'bound')
        self.assertEqual(read(self.d/'2/2026-02.json')['items']['b']['amt'],115)
        with fields.open('a',encoding='utf8') as f:f.write('tickets\tday\t票价\t元\n')
        self.cmd(*pack[:-1],'error',fail='ambiguous')
        fields.unlink()
        (self.d/'原.sql').unlink()
        (self.d/'价.csv').unlink()
        (self.d/'owner.txt').unlink()
        query=[CLOSE,'delta','--prior','2']
        selected=self.cmd(*query,'src.fields.face')
        self.assertEqual(selected['selected'],{'src.fields.face':'x.票价'})
        rate=self.d/'新.csv'
        rate.write_text(header+'fee,手续费,int,7,待确认,2026-02-01,逐票扣除','utf8')
        self.cmd(*query,'--file',rate,fail='reviewed')
        rate.write_text(header+'fee,手续费,int,7,已确认,2026-02-01,逐票扣除','utf8')
        delta=self.cmd(*query,'--file',rate)
        self.assertEqual(delta['affected'],['items'])
        self.assertEqual(delta['changes'],{'fee':[5,7]})
        amend=[CLOSE,'pack','--prior','2','--file',rate,'--dest','b','--allow','items','--base']
        self.cmd(*amend,'stale',fail='stale')
        self.cmd(*amend,delta['base'])
        save(self.d/'policy.json',{'effective_from':'2026-02-01'})
        self.month(3,'b')
        self.assertEqual(read(self.d/'3/2026-01.json')['items']['a']['amt'],95)
        self.cmd(CLOSE,'delta','--prior','3','--file',rate,fail='stale')
        shutil.copyfile(self.db,self.d/'trusted.db')
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE tickets SET price=1 WHERE id='a'")
        conn.close()
        incident=['--prior','3','--db',self.db,'--against','trusted.db']
        t=self.cmd('b/close.py','ticket',*incident,'--dest','t.json','--html','t.html')
        self.assertIn('票价',(self.d/'t.html').read_text('utf8'))
        self.assertEqual(read(self.d/'t.json')['review']['feeds'],
                         {'cash':['total'],'settle':['items'],'question':['items']})
        approve=dict(ticket=t['ticket'],approve=True,reviewer='Li',basis='回查票面记录')
        self.cmd('b/close.py','restore',*incident,'--ticket','t.json','--approval',
                 save(self.d/'approval.json',approve),'--dest','corrected.db')
        self.db=self.d/'corrected.db'
        self.month(4,'b')

    def test_vintage_and_provenance(self):
        for folder in ('1','2'):
            shutil.rmtree(self.d/folder)
        self.spec.pop('nodes')
        self.spec.update(aliases={'pay.amt':['实收款']},
            objects=dict(src={'from':'tickets x','where':'start <= x.day < end','key':'id','keep':'id price team','cite':'s'},
                         pay={'from':'src','keep':'id team','fields':{'amt':'price - p.fee'},'cite':'t'}))
        self.cmd(CLOSE,'pack','--project','华东','--start','2026-01','--file',save(self.d/'one.json',self.spec),'--dest','launch')
        self.month(1,'launch')
        self.month(2,'launch')
        patch=dict(on=read(self.d/'2/state.json')['revision'],since='2026-02',allow=['items'],
                   put={'pay.amt':'PREVIOUS - 2'},notice='owner.txt',aliases={'pay.amt':['到账额']})
        pack=[CLOSE,'pack','--prior','2','--file',save(self.d/'p.json',patch),'--dest','b']
        self.cmd(*pack,'--project','华北',fail='wrong project')
        self.cmd(*pack)
        save(self.d/'policy.json',{'effective_from':'2026-02-01'})
        args=['b/close.py','--db',self.db,'--control',save(self.d/'c.json',dict(month='2026-03',face=135,
                expect={'2026-02':[[['items','b','amt'],113]],'2026-03':[[['total'],135]]})),
                '--month','2026-03','--dest','3','--prior','2','--policy','policy.json','--issued']
        self.cmd(*args,'2026-04-13',fail='issue date')
        self.cmd(*args,'2026-03-13')
        self.month(4,'b')
        for folder in ('1','2','3'):
            shutil.rmtree(self.d/folder)
        look=['b/close.py','resume','--prior','4','--period','2026-02','--path','items','b','amt']
        before=self.cmd(*look,'--question','实收款','--proof','--project','华东','--as-of','first')
        after=self.cmd(*look,'--question','到账额','--as-of','latest')
        self.assertNotIn('on',before)
        self.assertEqual(before['lookup']['status'],'matched')
        self.assertEqual(len(before['decisions']),1)
        self.assertEqual(after['lookup']['status'],'matched')
        self.assertEqual(before['receipt']['value'],115)
        self.assertEqual(after['receipt']['value'],113)
        self.assertNotEqual(before['historical_model'],after['historical_model'])
        for date,value in [('2026-03-12',115),('2026-03-13',113),('2026-02',115),('2026-04',113)]:
            self.assertEqual(self.cmd(*look,'--as-of',date)['receipt']['value'],value)
        self.cmd(*look,'--as-of','2026-01',fail='not retained')
        self.cmd(*look,'--as-of','2026-04-01',fail='issue day unknown')
        self.cmd(*look,'--as-of','2026-06',fail='not retained')
        self.cmd(*look,'--project','华北',fail='project mismatch')
        files=list((self.d/'4/superseded').glob('*.json'))
        self.assertEqual(len(files),1)
        save(files[0],{})
        self.cmd(*look,'--as-of','first',fail='altered period evidence')

    def test_diagnose_direct_and_irrelevant(self):
        shutil.copyfile(self.db, self.d/'trusted.db')
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE tickets SET team='Q' WHERE id in ('a','d')")
        conn.close()
        original = self.db.read_bytes()
        self.month(3, fail='diagnose')
        call = ['a/close.py','diagnose','--prior','2','--db',self.db,'--against']
        self.cmd(*call,self.db,fail='exact prior snapshot')
        result = self.cmd(*call,'trusted.db')
        self.assertEqual(result['history']['2026-01']['consumers'], ['question','settle'])
        changed, ignored = result['probes']
        self.assertEqual(changed['key'], {'id':'a'})
        self.assertEqual(changed['effects'][0]['examples'][0]['path'],['items','a','team'])
        self.assertEqual(changed['effects'][0]['routes']['items'],['@tickets.team','src','net','pay','/items'])
        self.assertEqual(ignored['effects'], [])
        self.assertTrue(self.cmd(*call,'trusted.db','--limit','1')['truncated'])
        self.assertEqual(original,self.db.read_bytes())
        with sqlite3.connect(self.db) as conn:
            conn.execute('ALTER TABLE tickets RENAME COLUMN price TO unit')
            conn.execute('ALTER TABLE tickets ADD COLUMN units INTEGER')
        conn.close()
        issue = self.cmd(*call,'trusted.db')['schema'][0]
        self.assertEqual(issue['compare'][0]['equal'], {'unit':4, 'units':0})
        self.assertEqual(issue['compare'][0]['routes']['total'], ['@tickets.price','src','/total'])

    def test_compact_authoring_and_bounded_patch(self):
        (self.d/'proof.txt').write_text('票面\n手续费另加二元\n','utf8')
        self.spec['evidence']['s'] = ['proof.txt',1]
        src = self.spec['nodes']['src']
        self.spec['nodes']['src'] = ['票面','s',src['sql'],'id']
        first = save(self.d/'small.json',self.spec)
        self.cmd(CLOSE,'pack','--start','2026-01','--file',first,'--dest','small')
        self.assertEqual(read(self.d/'small/job.json')['spec']['nodes']['src'],src)
        brief = self.cmd('a/close.py','card','--prior','2','net')
        self.assertEqual(list(brief['rules']), ['net'])
        self.assertNotIn('quotes',brief)
        amend = dict(base=brief['base'], since='2026-02',allow=['items'],
            evidence={'u':['proof.txt',2]}, edits={'net':['额外扣费','u','price-:fee','price-:fee-2']})
        cmd = [CLOSE,'pack','--prior','2','--file','edit.json','--dest','b']
        save(self.d/'edit.json',amend)
        self.cmd(*cmd)
        save(self.d/'policy.json',{'effective_from':'2026-02-01'})
        self.month(3,'b')
        self.assertEqual(read(self.d/'3/2026-02.json')['items']['b']['amt'],113)
        amend['edits']['net'][2]='e'
        save(self.d/'edit.json',amend)
        self.cmd(*cmd,fail='unique changed SQL')
        amend['evidence']['u'][1]=0
        save(self.d/'edit.json',amend)
        self.cmd(*cmd,fail='nonempty line')

    def test_objects_to_computation_and_restatement(self):
        del self.spec['nodes']
        del self.spec['params']
        self.spec['objects'] = {
            "src":{"from":"tickets t","where":"start <= t.day < end","key":"id","cite":"s"},
            "last":{"from":"tickets","latest":["team","day id"],"keep":"team id","cite":"s"},
            "agg":{"from":"src","by":"team","fields":{"qty":"sum(price)"},"cite":"s"},
            "pay":{"from":"src x","join":{"agg y":"x.team == y.team","last l":"l.team == x.team"},
                   "keep":"id team","fields":{"amt":"x.price-5 if y.qty>0 else 0",
                     "top":"first(x.team,x.price,x.id)","q":"total(x.price,x.team)"},"cite":"t","key":"id"}}
        saved=save(self.d/'objects.json',self.spec)
        self.cmd(CLOSE,'pack','--start','2026-01','--file',saved,'--dest','obj')
        original=self.d
        scratch=original/'swap'
        scratch.mkdir()
        shutil.copytree(original/'obj',scratch/'a')
        self.d=scratch
        self.month(1)
        self.month(2)
        card=self.cmd('a/close.py','card','--prior','2','pay')
        self.assertNotIn('sql',card['rules']['pay'])
        patch=dict(base=card['base'],since='2026-02',allow=['items'],
            evidence={'fee':['../owner.txt','二月起扣七元。']},**{'set':{'pay.fields.amt':'x.price-7'}})
        self.cmd(CLOSE,'pack','--prior','2','--file',save(self.d/'patch.json',patch),'--dest','b')
        save(self.d/'policy.json',{'effective_from':'2026-02-01'})
        answer=self.month(3,'b')
        self.assertEqual(answer['delta']['2026-02']['evaluated'],['pay'])
        self.assertEqual(read(self.d/'3/2026-01.json')['items']['a']['amt'],95)
        self.assertEqual(read(self.d/'3/2026-02.json')['items']['b']['amt'],113)
        self.assertEqual(read(self.d/'3/model.json')['objects']['pay']['fields']['amt'],'x.price-7')
        for bad in ('x.price; delete from tickets','sum(x.price) over ()','exec(42)','x.price == None'):
            patch['set']['pay.fields.amt']=bad
            self.cmd(CLOSE,'pack','--prior','2','--file',save(self.d/'patch.json',patch),
                     '--dest','bad',fail='formula')
            self.assertFalse((self.d/'bad').exists())

    def test_cold_handoff_and_structural_links(self):
        self.spec.pop('nodes')
        self.spec.pop('params')
        self.spec['objects']={
            'src':{'from':'tickets t','where':'start <= t.day < end','key':'id'},
            'fees':{'from':'src','by':'team','fields':{'qty':'sum(price)'}},
            'pay':{'from':'src x','join':{'fees y':'x.team == y.team'},'keep':'id team',
                   'fields':{'amt':'x.price-5 if y.qty>0 else 0'}}}
        self.cmd(CLOSE,'pack','--start','2026-01','--file',save(self.d/'obj.json',self.spec),'--dest','obj')
        source=self.d
        self.d=source/'新接手者'
        self.d.mkdir()
        shutil.copytree(source/'obj',self.d/'a')
        self.month(1)
        self.month(2)
        self.assertIsNone(read(self.d/'2/verification.json')['compile'])
        cli=['a/close.py','resume','--prior','2']
        brief=self.cmd(*cli,'amt')
        self.assertEqual(set(brief['objects']),{'pay'})
        self.assertNotIn('sql',json.dumps(brief))
        notice=self.d/'决议.md'
        notice.write_bytes('二月起\r\n有当期票则额外扣两元。'.encode('utf8'))
        patch=dict(on=brief['on'],since='2026-02',notice=notice.name,allow=['items'],
                   objects={'receipt':{'from':'src','keep':'id','key':'id'}},
                   links={'pay':{'receipt r':'r.id == x.id'}},
                   put={'pay.amt':'PREVIOUS - (2 if r.id is not None else 0)'})
        amend=['a/close.py','pack','--file',save(self.d/'patch.json',patch),'--dest']
        self.cmd(*amend,'old','--prior','1',fail='stale handoff')
        self.cmd(*amend,'b','--prior','2')
        job=read(self.d/'b/job.json')
        self.assertEqual(job['compilation']['compiled'],['pay','receipt'])
        self.assertEqual(job['compilation']['reused'],['fees','src'])
        self.assertEqual(list(job['objects']['pay']['join']),['fees y','receipt r'])
        save(self.d/'policy.json',{'effective_from':'2026-02-01'})
        self.month(3,'b')
        self.assertEqual(read(self.d/'3/2026-02.json')['items']['b']['amt'],113)
        self.assertEqual(read(self.d/'3/handoff.json')['decisions'][-1]['restated'],['items'])
        self.month(4,'b')
        latest=self.cmd('b/close.py','resume','--prior','4','amt')
        self.assertEqual(len(latest['decisions']),2)
        self.assertIn('r.id',latest['objects']['pay']['fields']['amt'])
        historical=self.cmd('b/close.py','resume','--prior','4','--period','2026-01','amt')
        self.assertNotIn('on',historical)
        self.assertNotIn('r.id',historical['objects']['pay']['fields']['amt'])
        shutil.copyfile(self.d/'2/handoff.json',self.d/'4/handoff.json')
        self.cmd('b/close.py','resume','--prior','4',fail='handoff does not match')

    def test_draft_then_review_changes_only_copy(self):
        shutil.copyfile(self.db,self.d/'trusted.db')
        with sqlite3.connect(self.db) as conn:
            conn.execute("update tickets set team='Q' where id in ('a','d')")
        conn.close()
        cli=['--prior','2','--db',self.db,'--against','trusted.db']
        job=self.cmd('a/close.py','ticket',*cli,'--dest','ticket.json')
        self.assertEqual(job['plan'],{'updates':[['tickets','id','a','team','Q','X']]})
        approval=dict(ticket=job['ticket'],approve=False,reviewer='财务',basis='原票')
        restore=['a/close.py','restore',*cli,'--ticket','ticket.json','--approval','approve.json',
                 '--dest','new.db']
        save(self.d/'approve.json',approval)
        self.cmd(*restore,fail='explicit review')
        self.assertFalse((self.d/'new.db').exists())
        save(self.d/'approve.json',dict(approval,approve=True))
        self.cmd(*restore)
        self.cmd(*restore,fail='new destination')
        for file,val in ((self.db,'Q'),(self.d/'new.db','X')):
            c=sqlite3.connect(file)
            self.assertEqual(c.execute("select team from tickets where id in ('a','d') order by id").fetchall(),
                             [(val,),('Q',)])
            c.close()
        c=sqlite3.connect(self.db)
        with c:c.execute("update tickets set team='A' where id='d'")
        c.close()
        self.cmd(*restore[:-1],'other.db',fail='stale')

    def test_mapping_confirmation_and_ambiguity(self):
        shutil.copyfile(self.db,self.d/'trusted.db')
        c=sqlite3.connect(self.db)
        with c:
            c.execute("alter table tickets rename column price to actual")
            c.execute("alter table tickets add column estimate integer")
            c.execute("update tickets set estimate=actual")
        cli=['--prior','2','--db',self.db,'--against','trusted.db']
        self.cmd('a/close.py','ticket',*cli,'--dest','ticket.json',fail='ambiguous')
        with c:c.execute("update tickets set estimate=10 where id='b'")
        c.close()
        job=self.cmd('a/close.py','ticket',*cli,'--dest','ticket.json')
        approval=dict(ticket=job['ticket'],approve=True,reviewer='业务',basis='字典')
        restore=['a/close.py','restore',*cli,'--ticket','ticket.json','--approval','ok.json','--dest','new.db']
        save(self.d/'ok.json',approval)
        self.cmd(*restore,fail='confirm mapping')
        save(self.d/'ok.json',dict(approval,confirm_mapping_and_exclusions=True))
        self.cmd(*restore)
        self.db=self.d/'new.db'
        self.month(3)

    def test_two_consumers_and_incremental(self):
        focus=self.cmd('a/close.py','focus','--prior','2','net')
        self.assertEqual(list(focus['rules']),['net'])
        patch=dict(base=focus['revision'],since='2026-02',allow=['items'],
            evidence={'new':['owner.txt','二月起扣七元。']},params={'fee':7})
        self.cmd(CLOSE,'pack','--prior','2','--file',save(self.d/'patch.json',patch),'--dest','b')
        save(self.d/'policy.json',{'effective_from':'2026-01-01'})
        self.month(3,'b',fail='effective_from')
        save(self.d/'policy.json',{'effective_from':'2026-02-01'})
        result=self.month(3,'b')
        self.assertEqual(result['dispatch'],{'cash':['2026-03'],'settle':['2026-02','2026-03'],'question':['2026-03']})
        self.assertEqual(result['delta']['2026-02'],{'evaluated':['net','pay'],'reused':['src']})
        self.assertNotIn('2026-01',result['delta'])
        self.assertEqual(self.month(4,'b')['checks'],5)
        self.assertEqual(read(self.d/'4/2026-01.json')['items']['a']['amt'],95)
        self.assertEqual(read(self.d/'4/2026-04.json')['items']['d']['amt'],143)

    def test_prior_and_input_refusals(self):
        self.month(3,skip=True,fail='missing prior')
        file=self.d/'2/cash/2026-02.json'
        original=file.read_bytes()
        save(file,{})
        self.month(3,fail='prior cash altered')
        file.write_bytes(original)
        c=sqlite3.connect(self.db)
        with c:c.execute("UPDATE tickets SET team='Q' WHERE id='a'")
        self.month(3,fail='history drift')
        with c:c.execute("ALTER TABLE tickets RENAME COLUMN price TO vintage")
        self.month(3,fail='schema drift')
        c.close()

    def test_independent_failure_no_destination(self):
        ctl=save(self.d/'bad.json',{'month':'2026-03','face':135,'expect':{'2026-03':[[['total'],134]]}})
        self.cmd('a/close.py','--db',self.db,'--control',ctl,'--month','2026-03',
                 '--dest','3','--prior','2',fail='independent check failed')
        self.assertFalse((self.d/'3').exists())
        self.month(3)
        self.assertIn('2026-03',read(self.d/'3/state.json')['periods'])
