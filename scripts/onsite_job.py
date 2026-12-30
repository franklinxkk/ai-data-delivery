"""Bind a fill request to the customer's consuming field, independently of the query.

Only the trusted host may install readers. No URL, routing hint, metric ID or
assertion from a message is accepted as a work order.
"""
from copy import deepcopy
import time

if __package__:
    from . import ontology as o, onsite_acquisition as acquisition
else:
    import ontology as o, onsite_acquisition as acquisition

MODE = 'connected'
require = o.require


def check_reader(read):
    require(type(getattr(read, '__self__', None)) is acquisition.Acquirer
            and getattr(read, '__func__', None) is acquisition.Acquirer.read,
            'connect the independent registry and original customer services')


def _text(value):
    return type(value) is str and 0 < len(value) <= 256 and value.strip() == value


def _get(reader, *args):
    try:
        row = deepcopy(reader(*args))
    except Exception as exc:
        raise ValueError('customer record unavailable, refresh this work item') from exc
    require(type(row) is dict and row.get('enabled') is True, 'reload the active customer record')
    return row


def _destination(read, project, entry, month):
    row = _get(read, project, entry, month)
    fields = 'project entry month form field owner version order execution'
    require(set(row) == set(fields.split()) | {'enabled'}
            and all(_text(row[k]) for k in fields.split())
            and (row['project'], row['entry'], row['month']) == (project, entry, month),
            'get the original receiving form and field for this operation and month')
    return row


def prove(cert, archive, read):
    """Link a customer's actual write history to the receipted decisions."""
    require(callable(read), 'connect the customer form history')
    out, seen = {}, set()
    orders = {v['id']: v for v in archive['orders']}
    for rec in archive['dispatch']['entries']:
        entry, month = rec['entry'], rec['month']
        row = _destination(read, cert['project'], entry, month)
        require(row['execution'] == rec['id'] and row['order'] == rec['order']
                and row['owner'] == orders[rec['order']]['owner'] == rec['owner'],
                'reconcile the original form write with its receipt for '+entry+' / '+month)
        key = (month, row['form'], row['field'])
        require(key not in seen, 'separate multiple uses of one output field for '+month)
        seen.add(key)
        out.setdefault(entry, {})[month] = dict(form=row['form'], field=row['field'], digest=o.digest(row))
    require(out and {k:set(v) for k,v in out.items()} == {k:set(v) for k,v in cert['proof']['custody'].items()},
            'obtain a real receiving field for each approved operation and month')
    return out


def binding(session, snapshot):
    """Pin the user's original turn. A corrected click needs a new turn."""
    return o.digest([snapshot, session])


class Channel(dict):
    """Private host callbacks. A serialized copy has no authority."""
    def __init__(self, read_turn, read_job, read_destination):
        super().__init__()
        require(all(callable(f) for f in (read_turn, read_job, read_destination)),
                'connect the authenticated turn, active task and original form history')
        self.turn, self.task, self.history = read_turn, read_job, read_destination

    def __deepcopy__(self, memo):
        return self

    def capture(self, cert, session, snapshot):
        p, month = session['project'], session['month']
        row = _get(self.turn, p, session['subject'], session['session'], session['epoch'], session['turn'])
        fields = 'binding kind handle receipt enabled'
        require(set(row) == set(fields.split()) and row['binding'] == binding(session, snapshot),
                'obtain the current authenticated turn for this session and snapshot')
        if row['kind'] in ('free', 'dispatch'):
            require(row['handle'] is None and row['receipt'] is None and
                    ((row['kind'] == 'free' and session['item'] is None and session['assignment'] is None)
                     or (row['kind'] == 'dispatch' and session['assignment'] is not None)),
                    'detach the old work item or reload the original dispatch')
            return dict(kind=row['kind'], use=None, receipt=None, launch=o.digest(row))
        require(row['kind'] == 'fill' and _text(row['handle']), 'obtain an explicit request to fill a named field')
        task = _get(self.task, p, row['handle'])
        fields = 'id project subject role month key form field owner version enabled expires'
        require(set(task) == set(fields.split()) and task['id'] == row['handle']
                and all(_text(task[k]) for k in ('version','form','field','owner'))
                and all(o.digest(task[k]) == o.digest(session[k])
                        for k in ('project','subject','role','month','key'))
                and o.number(task['expires']) and time.time() < task['expires']
                and o.digest(task) == row['receipt'],
                'the task expired, changed or belongs to another scope')
        records = cert['proof']['destinations']
        matches = [entry for entry, months in records.items() if month in months and all(
            task[k] == months[month][k] for k in ('form','field'))]
        require(len(matches) == 1, 'reconcile the actual receiving field for this month')
        entry = matches[0]
        dest = _destination(self.history, p, entry, month)
        require(o.digest(dest) == records[entry][month]['digest'] and dest['owner'] == task['owner'],
                'the original receiving field or responsible department changed for '+entry)
        routes = [r for r in cert['routes'] if r['entry'] == entry and month in r['months']
                  and session['role'] in r['roles']]
        require(len(routes) == 1, 'no commissioned operation for this field, role and month')
        return dict(kind='fill', use=routes[0]['use'], entry=entry,
                    receipt=row['receipt'], launch=o.digest(row))


def check(now, register, month, concept, event, assignment):
    current = now['job']
    if current['kind'] != 'fill':
        return
    use = current['use']
    require(all(x is None or x['entry'] == current['entry'] for x in (event,assignment)),
            'selected operation or dispatch differs from the receiving field, reopen the source task')
    require(use in register['uses'] and month not in register['retired'].get(use, []),
            'renew the receiving field for this period')
    require(register['uses'][use]['concept'] == concept,
            'proposed measure conflicts with receiving field for '+current['entry'])
