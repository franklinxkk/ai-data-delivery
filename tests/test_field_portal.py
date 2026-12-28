"""Portable commands with a hostile late change and an unaffected capability."""
import unittest
from copy import deepcopy
import test_field_finality as f
from test_field_finality import read,write,digest,JAN


class Portal(unittest.TestCase):
    for name in ('field','freeze','evaluate','publish','ask','path','update'):
        locals()[name]=getattr(f.FieldFinality,name)

    def setUp(self):
        f.FieldFinality.setUp(self)
        model=read(self.root/'交付.json')
        c=model['cards'][0]
        c.update(recheck={'origins':['clerk','issuer']},calendar={JAN:{'lag_sales_posted':1}})
        c['assets']['sales']['lag_days']={'posted':0}
        node=c['model']['nodes']['entries']
        node[2]=node[2].replace('posted<:end',"posted<date(:end,'+'||:lag_sales_posted||' days')")
        self.app=self.root/'接线'
        b=self.field('pack','--file',write(self.root/'接线.json',model),'--dest',self.app)
        binding=b['bindings']['sales@v1']
        self.receipt['approved']['sales']=binding
        self.seal.update(binding=binding,through='2026-02-02')
        self.proof['sales']['expected']['value']=3100
        self.freeze()
        self.trace['sales']['primary']=self.path('sales',self.proof['sales'])
        self.record['binding']=binding
        self.update()
        self.docs={}
        for ticket in self.field('orders','--app',self.app,'--month',JAN,'--batch',self.batch):
            o=ticket['origin']
            rec=deepcopy(self.record)
            for k in ('nodes','checks'):
                rec[k][1].update(origin=o,ref=k+o,channel=o+k)
            self.docs[o]=dict(ticket=ticket,status='issued',ref='case'+o,document=deepcopy(self.witness),trace=rec)
        self.sync()

    def sync(self):
        write(self.batch/'originals.json',dict(sales=self.docs))

    def test_independent_alternate_current_and_mixed(self):
        self.docs['clerk']={'status':'timeout'}
        self.sync()
        rel,g=self.publish('CHECKED')
        g.update(seals=dict(sales=digest(self.seal)),confirmations=dict(sales=dict(issuer=digest(self.docs['issuer']))))
        self.assertEqual(self.ask(rel,g,self.q)[0]['value'],3100)
        g['confirmations']['sales'].clear()
        a,b=self.ask(rel,g,self.q)
        self.assertEqual((a['status'],b['value']),('HOLD',90))
        self.docs['issuer']['status']='unavailable'
        self.sync()
        self.assertEqual(self.evaluate(self.q)[0]['issues'][0]['code'],'pull_unavailable')

    def test_mixed_and_wrong_ticket(self):
        doc=self.docs['issuer']
        rows=doc['document']['lines']['sales']['rows']
        rows[1][1]+=12
        rows[0][1]-=12
        doc['trace']['proof_hash']=digest(doc['document'])
        self.sync()
        a,b=self.evaluate(self.q)
        self.assertEqual(({i['key']['id'] for i in a['issues']},b['value']),({'S11','S12'},90))
        doc['ticket']['batch']='prior'
        self.sync()
        self.assertEqual(self.evaluate(self.q)[0]['issues'][0]['code'],'pull_scope')

    def test_catalog_to_user_and_uncovered_scope(self):
        rel,g=self.publish('CHECKED')
        g.update(seals=dict(sales=digest(self.seal)),confirmations=dict(sales={k:digest(d) for k,d in self.docs.items()}))
        cat=dict(project='stores',objects=[dict(id=k,key='id',columns=['id','amount','posted']) for k in ['sales','refunds']],
                 relations=[],metrics=[dict(id=k,name=n,unit='元',revision='v1',since=JAN) for k,n in [('sales','销售额'),('refunds','退款额')]])
        def portal(rc=0):
            return self.field('portal','--app',self.app,'--month',JAN,'--file',write(self.root/'cat.json',cat),rc=rc)
        g['published']={k['id']:k for k in portal()['metrics']}
        cat['objects'][0]['columns'].pop()
        portal(2)
        def dispatch(parts,raw=None):
            req=dict(month=JAN,question=raw or ''.join(x[0] for x in parts),segments=[dict(text=a,votes=[b,b]) for a,b in parts])
            return self.field('dispatch','--app',self.app,'--release',rel,'--grant',write(self.root/'g.json',g),
                              '--request',write(self.root/'q.json',req))
        parts=[('销售额是多少，','sales'),('退款额是多少','refunds')]
        self.assertEqual([x['value'] for x in dispatch(parts)],[3100,90])
        self.assertEqual(dispatch(parts,'只算西区销售额是多少，退款额是多少')['status'],'HOLD')
        for q in ('只算西区销售额','2月销售额','退款额是多少'):
            a,b=dispatch([(q,'sales'),parts[1]])
            self.assertNotIn('value',a)
            self.assertEqual(b['value'],90)
        for q in ('分门店销售额是多少','提成是多少','销售额是多少美元','2026-01-15销售额是多少','不包括作废的销售额'):
            self.assertNotIn('value',dispatch([(q,'sales')])[0],q)
        for broken in [
            [parts[0],('退款额是多少，两项都只算西区','refunds')],
            [('只看西区，','sales'),*parts],
            [('上个月，','sales'),*parts],
            [*parts,('两项都用万元','refunds')]]:
            self.assertFalse(any('value' in x for x in dispatch(broken)))
        def held():
            a,b=dispatch(parts)
            self.assertEqual((a['status'],b['value']),('HOLD',90))
            self.assertNotIn('value',a)
            self.assertNotIn('value',self.ask(rel,g,self.q)[0])
        g['allow']=['refunds']
        held()
        g['allow']=['sales','refunds']
        g['package']='other'
        self.assertTrue(all(i['status']=='HOLD' for i in dispatch(parts)))
        self.assertNotIn('value',self.ask(rel,g,self.q)[0])
        del g['package']
        view=g['published'].pop('sales')
        held()
        for field,value in [('id','refunds'),('binding','prior'),('since','2027-01'),('definition','扣除退款'),('unit','万美元'),('revision','v0'),('name','退款额')]:
            g['published']['sales']=dict(view,**{field:value})
            held()
        g['published']['sales']=view
        self.assertEqual([x['value'] for x in dispatch(parts)],[3100,90])
        g['published']['sales']['binding']='old'
        self.assertNotIn('value',dispatch(parts)[0])

    def test_period_coverage(self):
        self.seal['through']='2026-02-01'
        self.update()
        self.assertEqual(self.evaluate(self.q)[0]['issues'][0]['code'],'closure_window')
        self.receipt['tables']['sales']['through']['posted']='2026-02-01'
        self.freeze()
        self.assertEqual(self.evaluate(self.q)[0]['status'],'DATA_GAP')
