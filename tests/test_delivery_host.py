"""Read-only catalog and batch behavior, separate from modelling approval."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from workbench.delivery_intake import parse_json, write_new, sha
from workbench.delivery_host import catalog, dispatch, open_release


class DeliveryService(unittest.TestCase):
    def setUp(self):
        self.release=dict(scope='authorized batch',domains={'sales':dict(
            snapshot='v2',source='batch2',holds=[])})
        proposal=dict(objects={'sales':['Sales','one per sale',['k'],'',['restricted']]},
                      metrics={'orders':['sales',['count','*',[]],None]},
                      labels={'orders':['Orders','count completed events']},terms=[],links=[],
                      fields={'sales':{'k':['code',[],''],'region':['Region',[],'']}})
        frame=dict(columns=['k','region'],rows=[[1,'North'],[2,'North'],[3,'South']],sources=['sales'])
        self.runtime={'sales':(proposal,{'sales':frame})}
        self.valid=dict(domain='sales',id='C',metrics=['orders'],group=['region'])

    def test_unknown_requests_never_turn_into_an_answer_or_block_unrelated_work(self):
        deny=[dict(self.valid,id='1',group=['restricted']),dict(self.valid,id='2',domain='secret'),
              dict(self.valid,id='3',sql='SELECT 1'),dict(self.valid,id='4',where=[['k','=','1']]),
              dict(self.valid,id='5',group=['unapproved.region']),dict(self.valid,id='6',metrics=[])]
        abstain=dict(domain='sales',id='7',refuse='cannot prove history')
        out=dispatch(self.release,self.runtime,dict(requests=deny+[abstain,self.valid]))['results']
        self.assertEqual([v['state'] for v in out],['blocked']*6+['abstained','answered'])
        self.assertTrue(all('rows' not in v for v in out[:-1]))
        self.assertEqual(out[-1]['rows'],[['North',2],['South',1]])
        self.assertEqual(out[-1]['source'],'batch2')
        self.assertNotIn('restricted',str(catalog(self.release,self.runtime)))
        self.assertNotIn('North',str(catalog(self.release,self.runtime)))

    def test_pinned_manifest_change_and_ambiguous_task_are_rejected(self):
        with TemporaryDirectory() as d:
            path=Path(d)/'release.json'
            write_new(path,self.release)
            pin=sha(path)
            self.assertEqual(open_release(Path(d),pin),self.release)
            path.write_text('{}',encoding='utf8')
            with self.assertRaises(ValueError):open_release(Path(d),pin)
        with self.assertRaises(ValueError):parse_json('{"requests":[],"requests":[1]}')
        with self.assertRaises(ValueError):
            dispatch(self.release,self.runtime,dict(requests=[self.valid,self.valid]))
