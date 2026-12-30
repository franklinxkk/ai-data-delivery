"""Host-only verification of customer actions acquired outside the proposal.

Only the customer adapter can authenticate records, trace upstream systems and
establish the historical cutoff. Neither the planner nor the archive selects it.
"""
from copy import deepcopy
from decimal import Decimal, localcontext
import time

if __package__:
    from . import ontology as o, ontology_intent as intent, onsite_decision as decision
else:
    import ontology as o, ontology_intent as intent, onsite_decision as decision

MODE = 'verified'
require = o.require


class Reader(dict):
    """Private runtime handle. JSON sees only an empty object, never authority.

    The live checks in onsite_work retain a deep copy of the original rule.
    Keep its *live* reader, even when the adapter is a bound method.
    """
    def __init__(self, read):
        require(callable(read), 'connect the customer action register')
        super().__init__()
        self.read = read

    def __deepcopy__(self, memo):
        return self


def _sources(origins, archive):
    decision._fields(origins, 'batch order execution actions')
    used = set()
    for kind, label in (('batch','batch'), ('order','record'), ('execution','witness'), ('actions',None)):
        refs = origins[kind]
        require(type(refs) is list and 0 < len(refs) <= 128 and all(decision._name(x) for x in refs),
                'trace every upstream source of '+kind)
        chain = {intent.norm(x) for x in refs}
        require(used.isdisjoint(chain), 'shared upstream source for '+kind+'; obtain independent originals')
        used.update(chain)
        if label and archive is not None:
            require(all(intent.norm(x) in chain for x in archive[label]['roots']),
                    'unregistered source in the '+label+' wrapper')


def _original(reader, project, entry, month, archive=None):
    require(type(reader) is Reader, 'connect the live customer action register')
    where = entry+' / '+month
    try:
        doc = deepcopy(reader.read(project, entry, month))
    except Exception:
        raise ValueError('customer originals unavailable for '+where+'; retry with the custodian') from None
    require(type(doc) is dict and doc.get('enabled') is True,
            'missing or withdrawn customer originals for '+where+'; contact the custodian')
    decision._fields(doc, 'project entry month enabled approved_at operation batch order execution origins actions')
    scope = project, entry, month
    require((doc['project'],doc['entry'],doc['month']) == scope and type(doc['batch']) is dict
            and doc['batch'].get('project') == project, 'reload the correct customer originals for '+where)
    _sources(doc['origins'], archive)
    reviewed = doc['approved_at']
    require(type(reviewed) is int and 0 < reviewed <= time.time(), 'check the customer approval date for '+where)
    order, execution, operation = doc['order'], doc['execution'], doc['operation']
    require(all(type(row) is dict and row.get('entry') == entry and row.get('month') == month
                and decision._name(row.get('id')) and o.number(row.get('amount')) for row in (order, execution))
            and type(operation) is dict and decision._name(operation.get('owner'))
            and operation['owner'] == order.get('owner') == execution.get('owner')
            and operation.get('source') == order.get('source') and execution.get('order') == order['id'],
            'match the original operation, order and execution for '+where)
    actions = doc['actions']
    require(type(actions) is list and 0 < len(actions) <= 100000, 'retrieve the actual action vouchers for '+where)
    ids = set()
    with localcontext() as ctx:
        # Exact decimal addition across the finite range of JSON floats, including reversals.
        ctx.prec = 660
        total = Decimal(0)
        for row in actions:
            decision._fields(row, 'project entry month id at owner quantity')
            require((row['project'],row['entry'],row['month']) == scope and row['owner'] == operation['owner']
                    and decision._name(row['id']) and type(row['at']) is int and 0 < row['at'] < reviewed
                    and o.number(row['quantity']), 'check voucher scope, quantity and date before approval for '+where)
            ref = intent.norm(row['id'])
            require(ref not in ids and ref not in (intent.norm(order['id']),intent.norm(execution['id'])),
                    'obtain distinct original vouchers for '+where)
            ids.add(ref)
            total += Decimal(str(row['quantity']))
        require(total == Decimal(str(order['amount'])) == Decimal(str(execution['amount'])),
                'actual action total differs from order or execution for '+where)
    return doc, ids


def _seal(cert, concept, doc):
    return o.digest([cert['decision'],cert['meaning'],concept,doc])


def prove(book, register, catalog, cert, archive, read):
    """Run after field.prove, which requires exactly one matching concept per original batch."""
    reader = Reader(read)
    orders = {(row['entry'],row['month']):row for row in archive['orders']}
    executions = {row['order']:row for row in archive['dispatch']['entries']}
    require(orders, 'supply at least one independently verified operation')
    targets = {(r['entry'],m):register['uses'][r['use']]['concept'] for r in cert['routes'] for m in r['months']}
    used = {intent.norm(row['id']) for row in list(orders.values())+list(executions.values())}
    seals = {}
    batch = o.digest(archive['assets'])
    for (entry, month), order in orders.items():
        doc, ids = _original(reader, book['project'], entry, month, archive)
        require(used.isdisjoint(ids), 'do not reuse action vouchers across operations or months')
        used.update(ids)
        for name, given in (('operation',catalog[entry]), ('order',order), ('execution',executions[order['id']])):
            require(o.digest(doc[name]) == o.digest(given),
                    'retrieve the independently registered '+name+' for '+entry+' / '+month)
        require(o.digest(doc['batch']) == batch, 'retrieve the original calculation batch for '+entry+' / '+month)
        seals.setdefault(entry,{})[month] = _seal(cert, targets[entry,month], doc)
    return seals


def verify(book, rule, month, concept):
    """Reload just the active operation(s). Free questions need applicable verified evidence too."""
    packet = rule['workspace']
    cert = packet['certificate']
    seals = cert['proof'].get('custody')
    require(type(seals) is dict, 'recommission independent customer evidence')
    chosen = {x['entry'] for x in (packet['assignment'],packet['event']) if x is not None}
    field = packet['receipt'].get('job', {}).get('entry')
    if field is not None:
        chosen.add(field)
    uses = {u['example'] for u in book['work']['uses'] if u['concept'] == concept}
    allowed = {r['entry'] for r in book['work']['routes'] if r['example'] in uses
               and month in r['months'] and rule['role'] in r['roles']}
    require(allowed and chosen <= allowed, 'obtain verified work for this purpose, role and month')
    for entry in sorted(chosen or allowed):
        doc, _ = _original(rule.get('_custody'), book['project'], entry, month)
        record = seals.get(entry)
        require(type(record) is dict and record.get(month) == _seal(cert, concept, doc),
                'customer originals changed for '+entry+' / '+month+'; recommission before delivery')
        require(any(r['entry'] == entry and r['operation'] == o.digest(doc['operation'])
                    and month in r['months'] and rule['role'] in r['roles'] for r in cert['routes']),
                'reconcile the live operation with the customer register')
