"""Offline example. In production fetch each holder from its own authenticated system."""
import json
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
import ontology as o
import ontology_api as api

MONTH = '2026-02'


def setup():
    policy = dict(id='rule',month=MONTH,title='Fleet reporting',version='1',kind='policy',
                  text='Close on the fifth of the next month. Keep all receipt attempts for audit.')
    ledger = dict(id='slips',name='Receipt stream',key='seq',
                  columns=['seq','event','day','arrived','rev','units'],
                  rows=[[1,'V1','2026-02-14','2026-03-03',1,3],
                        [2,'V1','2026-02-14','2026-03-06',2,8],
                        [3,'V2','2026-02-20','2026-02-25',1,4]])
    assets = dict(project='fleet',title='Monthly receipts',objects=[ledger],relations=[],documents=[policy])
    form = dict(project='fleet',delivery='reviewed',conflicts='isolate',
                parameters={'close_day':[dict(since=MONTH,source='rule',value=5)]},
                evidence={'slips':dict(key=['event'],revision='rev',values=['units','day'],
                    calendar=dict(table='slips',on={'seq':'seq'},date='day'),
                    received='arrived',cutoff='close_day')},nodes=[])
    for name,pop in [('book','cutoff'),('audit','all')]:
        form['nodes'].append(dict(id=name,name=name,description='Receipt details '+pop,
            grain=['seq'],fields={'seq':'receipt id','event':'vehicle','units':'units reported'},
            depends=['slips'],population={'slips':pop},independent=name+'Check',
            sources=['rule'],requires={'rule':'policy'},sql='SELECT seq,event,units FROM slips'))
    model = o.publish(form,assets,[MONTH])
    q = dict(op='query',node='audit',months=[MONTH],measures={'received':['count','*']})
    until = time.time()+300
    grant = dict(project='fleet',revision=model['revision'],enabled=True,expires=until,
        nodes=['book','audit'],tables=[],months=[MONTH],documents=['rule'],
        attestations={'rule':dict(months=[MONTH],kind='policy',reference='P-74',digest=o.digest(policy))},
        task=dict(id='Q1',subject='clerk',question='How many receipts, including late revisions?',request=q),
        controls={k+'Check':dict(primary=['warehouse'],holders={'receiptOffice':['receiver']})
                  for k in ('book','audit')})
    # Synthetic incoming originals, independent of the SQL output. Do not derive these from the model.
    log = {'auditCheck':[[3,'V2',4],[1,'V1',3],[2,'V1',8]],'bookCheck':[[3,'V2',4],[1,'V1',3]]}
    def fetch(holder,checkpoint,month):
        return dict(project='fleet',revision=model['revision'],holder=holder,roots=['receiver'],
                    month=month,checkpoint=checkpoint,ref='registration-44',expires=until,complete=True,
                    columns=['seq','event','units'],rows=log[checkpoint])
    return model,assets,grant,fetch


def exercise():
    model,assets,grant,fetch = setup()
    def send(request):
        return api.answer(model,assets,grant,request,api.collect(grant,fetch))
    query = grant['task']['request']
    audit = api.final_answer(send,query)
    assert audit['rows']==[[3]]
    grant['task'] = dict(id='Q2',subject='clerk',question='How many were on time?',request=dict(query,node='book'))
    stage = send(grant['task']['request'])
    assert 'rows' not in stage
    book = api.final_answer(send,grant['task']['request'])
    assert book['rows']==[[2]]
    grant['withdrawn'] = ['rule']
    try:
        send(dict(op='finalize',receipt=stage['receipt'],request=grant['task']['request']))
    except ValueError as err:
        assert 'unavailable' in str(err)
    else:
        raise AssertionError('stale answer displayed')
    return dict(all_receipts=audit['rows'],on_time_receipts=book['rows'],
                sources=book['citations'],after_withdrawal='blocked')


if __name__=='__main__':
    print(json.dumps(exercise(),ensure_ascii=False))
