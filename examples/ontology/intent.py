"""Offline example. In production the host owns the review and authenticated releases."""
from pathlib import Path
import sys

if __package__:
    from .assured import setup as earlier, MONTH, o, api
else:
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from assured import setup as earlier, MONTH, o, api


def setup():
    previous,a,g,p = earlier()
    form = previous['form']
    spec = form['assurance']
    spec['intent'] = dict(dimensions={'event':dict(terms=['车辆','车牌'],values={'V1':[],'V2':[]})})
    for c in spec['concepts']:
        c.update(filters=['event'],groups=['event'])
    m = o.publish(form,a,[MONTH])
    # Synthetic fixtures stand in for the independently pinned registry and collection service.
    g.update(revision=m['revision'],contract=o.digest(spec))
    g['origins']['revision'] = m['revision']
    for key,months in p.items():
        for month,receipts in months.items():
            for holder,record in receipts.items():
                record['revision'] = m['revision']
                g['origins']['scopes'][key][month]['holders'][holder]['digest'] = o.digest(record)
    g['task']['question'] = '迟到的也带上，总共收了几份？'
    reading = dict(concepts=['allSlips'],months=[MONTH],group=[],where=[],shape='total')
    g['reading'] = api.bind_reading(g,reading)
    return m,a,g,p


def exercise():
    m,a,g,p = setup()
    def send(q):
        return api.answer(m,a,g,q,p)
    q = g['task']['request']
    assert api.final_answer(send,q)['rows']==[[3]]
    # Even a jointly approved extra restriction must not silently change this answer.
    wrong = dict(q,where=[['event','=','V1']])
    g['task']['request'] = wrong
    try:
        send(wrong)
    except ValueError as err:
        assert 'filter differs' in str(err)
    else:
        raise AssertionError('approved an extra filter')
    print('Unregistered paraphrase accepted. An unrequested restriction was stopped.')


if __name__=='__main__':
    exercise()
