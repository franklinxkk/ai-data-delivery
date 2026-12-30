"""Field acceptance and a host-only, explicitly selected change of active work item.

The host owns independently acquired originals, user identity, live grants and
an atomic one-use confirmation store. No client-supplied record is authority.
"""
from copy import deepcopy

if __package__:
    from . import ontology as o, ontology_intent as intent, onsite_decision as decision, onsite_assignment as assignment
else:
    import ontology as o, ontology_intent as intent, onsite_decision as decision, onsite_assignment as assignment

MODE = 'field'
require = o.require


def _workspace():
    if __package__:
        from . import onsite_workspace
    else:
        import onsite_workspace
    return onsite_workspace


def _quoted(row, word, minimum):
    require(decision._name(word) and minimum <= len(word) <= 48 and
            any(c.isalpha() for c in word) and decision._name(row['quote']) and
            row['quote'].count(word) == 1, 'quote one exact, unambiguous phrase from the original')
    return intent.norm(word)


def group_gaps(book, examples):
    """Compare confirmed group names in real utterances with the delivered form.
    Diagnostics only. Never mutate a model or auto-approve a new alias.
    """
    dims = book['form']['assurance']['intent']['dimensions']
    needed = {key for task in book['tasks'] if 'lookup' not in task and 'hold' not in task
              for key in task['group']}
    require(type(examples) is list and len(examples) <= 256, 'limit the grouping sample')
    gaps = []
    seen = set()
    for sample in examples:
        decision._fields(sample, 'field term quote')
        key = sample['field']
        require(type(key) is str and key in needed, 'choose a visible grouping field')
        term = _quoted(sample, sample['term'], 1)
        owners = {k for k, dim in dims.items() if term in {intent.norm(t) for t in dim['terms']}}
        if owners != {key}:
            gaps.append(dict(field=key, term=sample['term'], reason='ambiguous' if owners else 'missing'))
        seen.add(key)
    gaps.extend(dict(field=k, term=None, reason='no customer example') for k in sorted(needed-seen))
    return gaps


def prove(book, pin, register, catalog, certificate, archive):
    """Bind field utterances and actual downstream execution to signed recipient orders."""
    decision._fields(archive, 'assets batch orders record dispatch witness')
    proof = decision.prove(book, pin, register, catalog, certificate,
                           {k: archive[k] for k in ('assets', 'batch', 'orders', 'record')})
    data = archive['dispatch']
    linked = book['work']['mode'] in (assignment.MODE, 'verified', 'connected')
    decision._fields(data, 'groups entries values' if linked else 'groups entries')
    if linked:
        assignment.check_values(book, data)
        proof['dispatchers'] = assignment.sources(catalog)
    rows = data['entries']
    orders = {v['id']: v for v in archive['orders']}
    require(type(rows) is list and len(rows) == len(orders) > 0,
            'obtain a downstream execution for every recipient decision')
    gaps = group_gaps(book, data['groups'])
    if gaps:
        gap = gaps[0]
        raise ValueError('check customer grouping '+gap['field']+' ('+gap['reason']+'): '+str(gap['term']))
    witness = archive['witness']
    roots = decision._custody(witness, book['project'], data)
    for kind in ('batch', 'record'):
        prior = archive[kind]
        require(roots.isdisjoint(intent.norm(x) for x in prior['roots']) and
                intent.norm(witness['holder']) != intent.norm(prior['holder']),
                'get independent execution records from the acting department')
    used = set()
    ids = set()
    names = {(v['month'], v['term']): v['target'] for v in proof['terms']}
    targets = {(r['entry'], month): register['uses'][r['use']]['concept']
               for r in certificate['routes'] for month in r['months']}
    for row in rows:
        decision._fields(row, 'id order entry month owner source amount quote terms')
        require(all(decision._name(row[k]) for k in ('id','order','entry','month','source','owner','quote'))
                and row['id'] not in ids and row['id'] not in orders and row['order'] in orders
                and row['order'] not in used, 'match unique execution and original recipient references')
        used.add(row['order'])
        ids.add(row['id'])
        order = orders[row['order']]
        require(all(row[k] == order[k] for k in ('entry','month','owner')) and
                intent.norm(row['source']) != intent.norm(order['source']) and
                o.number(row['amount']) and row['amount'] == order['amount'],
                'reconcile the actual execution and recipient decision for '+row['order'])
        month = row['month']
        cid = targets[row['entry'], month]
        terms = row['terms']
        require(type(terms) is list and len(terms) <= 8, 'limit the confirmed language per execution')
        for phrase in terms:
            word = _quoted(row, phrase, 2)
            previous = register['words'].get(word, {})
            require(previous.get('targets', {}).get(month) == cid and
                    names.setdefault((month, word), cid) == cid,
                    'check the execution phrase against dated accepted and withdrawn terms')
            require(all(word not in intent.norm(other['action']) and word not in intent.norm(other['owner'])
                        for code,other in catalog.items() if code != row['entry']),
                    'separate the expression shared with another operation')
            # Execution prose cannot create a runtime alias or anchor.
    proof['execution'] = o.digest(witness)
    return proof


def _transition(old, replacement, admission, *, channel=None):
    ws = _workspace()
    require(type(old) is dict, 'reload the selected work item')
    linked = 'assignment' in old
    decision._fields(old, 'certificate head session event receipt'+(' assignment' if linked else ''))
    decision._fields(replacement, 'session event')
    cert = old['certificate']
    receipt = old['receipt']
    require(type(cert) is dict and type(cert.get('proof')) is dict and
            'execution' in cert['proof'] and type(receipt) is dict, 'reload the verified field receipt')
    prior = old['session']
    read = receipt.get('reading')
    require(linked == ('dispatchers' in cert['proof']), 'reload the original assignment')
    order = old.get('assignment')
    check = ws.capture(cert, old['head'], admission, prior, old['event'], read, assignment=order, channel=channel)
    require(o.digest(check) == o.digest(receipt) and check['use'] is not None,
            'reload the active work item before changing it')
    current = replacement['session']
    event = replacement['event']
    new = ws.capture(cert, old['head'], admission, current, event, read, assignment=order, channel=channel)
    if linked:
        require(prior['assignment'] == current['assignment'] and new['assigned'] in (None, new['use']),
                'select an operation consistent with the original dispatch')
    require(new['use'] is not None and new['use'] != check['use'] and
            current['item'] != prior['item'] and current['turn'] != prior['turn'] and
            event['entry'] != old['event']['entry'],
            'select another authorized operation and start a fresh turn')
    require(all(o.digest(prior[k]) == o.digest(current[k]) for k in
                ('project','session','epoch','subject','role','month','key','question')),
            'identity, authorization, question or object changed; restart from current scope')
    if 'job' in check:
        require(check['job']['receipt'] == new['job']['receipt'] and check['job']['kind'] == new['job']['kind']
                and new['job'].get('entry', event['entry']) == event['entry'],
                'the receiving field changed or does not match the new operation')
    token = o.digest([check, new, admission])
    packet = dict(certificate=cert, head=old['head'], session=current, event=event, receipt=new)
    if linked:
        packet['assignment'] = order
    return token, packet


def selection(old, replacement, admission, *, channel=None):
    """Only for the host after the user selects an existing authorized item."""
    return _transition(old, replacement, admission, channel=channel)[0]


def resume(read_current, consume, *, channel=None):
    """Re-read both grants, then atomically consume a host-held user choice.

    read_current() returns (old_packet, new_session_and_event, current_admission).
    consume(binding) must check live authority, expiry and one-use status in one
    transaction and return True only after commit. This grants no data access.
    """
    original = deepcopy(read_current())
    token, packet = _transition(*original, channel=channel)
    require(consume(token) is True, 'explicit reselection missing, expired or already used')
    again, _ = _transition(*deepcopy(read_current()), channel=channel)
    require(again == token, 'authorization changed during reselection; choose again')
    return deepcopy(packet)
