"""Standalone offline business contrast and lineage check. All examples are synthetic."""
from pathlib import Path
import sys

if __package__:
    from .reviewed import setup as earlier, MONTH, o, api
else:
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from reviewed import setup as earlier, MONTH, o, api


def setup():
    original,assets,g,fetch = earlier()
    form = original['form']
    # Independent small input from the business acceptance sheet. Never snapshot the current answer.
    fixture = [[92,'test',MONTH+'-10','2026-03-05',1,2],
               [93,'test',MONTH+'-10','2026-03-06',2,9]]
    form['assurance'] = dict(concepts=[
        dict(id='allSlips',terms=['全部回执','所有回执'],node='audit',measure=['count','*'],filters=[]),
        dict(id='inTime',terms=['按期回执','准时收到的回执'],node='book',measure=['count','*'],filters=[])],
        trials=[dict(month=MONTH,rows=dict(slips=fixture),expected=dict(allSlips=2,inTime=1))])
    m = o.publish(form,assets,[MONTH])
    g.update(revision=m['revision'],contract=o.digest(form['assurance']))
    g['task']['question']='全部回执共几份？'
    end = g['expires']
    g['origins'] = dict(project=g['project'],revision=g['revision'],nodes={
        'warehouse':dict(parents=['gateway'],expires=end),
        'gateway':dict(capture='fleet-import',expires=end),
        'receiver':dict(capture='physical-mailroom',expires=end)},scopes={})
    def current(h,c,d):
        return dict(fetch(h,c,d),revision=m['revision'])
    # Simulated custody receipt recorded at collection, distinct from the copy later used for comparison.
    for key in g['controls']:
        original_record = current('receiptOffice',key,MONTH)
        claim = dict(sources=['receiver'],digest=o.digest(original_record),expires=end)
        g['origins']['scopes'][key]={MONTH:dict(primary=['warehouse'],holders={'receiptOffice':claim})}
    return m,assets,g,api.collect(g,current)


def exercise():
    m,a,g,p = setup()
    def send(q):
        return api.answer(m,a,g,q,p)
    q = g['task']['request']
    result = api.final_answer(send,dict(q,where=[['period','=',MONTH]]))
    assert result['rows']==[[3]]
    g['task']['question']='按期回执共几份？'
    try:
        send(q)
    except ValueError as err:
        assert 'business concept' in str(err)
    else:
        raise AssertionError('wrong approved concept')
    g['task']['request']=dict(q,node='book')
    assert api.final_answer(send,g['task']['request'])['rows']==[[2]]
    g['origins']['nodes']['receiver']['capture']='fleet-import'
    try:
        send(g['task']['request'])
    except ValueError as err:
        assert 'independent' in str(err)
    else:
        raise AssertionError('shared upstream')
    print('Verified 3 receipts, 2 on time. Wrong approval and common source held.')


if __name__=='__main__':
    exercise()
