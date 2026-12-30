"""Commission customer filter values and verify independently assigned work.

Host-only. Source authentication, selection and revocation stay in the workbench.
The planner supplies neither a purpose nor any of these records.
"""
if __package__:
    from . import ontology as o, ontology_intent as intent, onsite_decision as decision
else:
    import ontology as o, ontology_intent as intent, onsite_decision as decision

MODE = 'assignment'
require = o.require


def _in_context(quote, word, target, dims, owners):
    """Use the frozen reader's longest-match semantics at the quoted occurrence."""
    text, term = intent.norm(quote), intent.norm(word)
    start = text.find(term)
    if start < 0 or text.find(term, start + 1) >= 0:
        return False
    end = start + len(term)
    # Index only values present in this quotation, including neighbouring longer
    # aliases. Keep each matched value's full vocabulary for the original reader.
    active = {}
    for i in range(len(text)):
        for j in range(i+1, min(len(text), i+96)+1):
            for field, value in owners.get(text[i:j], ()):
                active.setdefault(field, {})[value] = dims[field]['values'][value]
    matches = {(field, value) for field, vocab in active.items()
               for a, b, value in intent._mentions(text, vocab) if a < end and start < b}
    return matches == {target}


def value_gaps(book, samples):
    """Report missing or conflicting customer terms. Never edit or approve the model."""
    dims = book['form']['assurance']['intent']['dimensions']
    filters = {k for t in book['tasks'] if 'hold' not in t for k in t.get('filters', [])}
    require(type(samples) is list and len(samples) <= 8192, 'bound the approved filter vocabulary')
    needed = {(k, v) for k in filters for v in dims[k]['values']}
    owners = {}
    for k, dim in dims.items():
        for value, aliases in dim['values'].items():
            for term in [value]+aliases:
                owners.setdefault(intent.norm(term), set()).add((k, value))
    gaps = []
    seen = set()
    for row in samples:
        decision._fields(row, 'field value term quote')
        k, v, word = row['field'], row['value'], row['term']
        require(all(decision._name(x) for x in row.values()) and len(word) <= 96 and
                row['quote'].count(word) == 1, 'quote one exact customer expression with its original value')
        target = (k, v)
        hits = owners.get(intent.norm(word), set())
        if k not in filters:
            reason = 'outside authorized filters'
        elif target not in needed:
            reason = 'unknown value'
        elif not hits:
            reason = 'missing alias'
        elif len(hits) > 1:
            reason = 'ambiguous'
        elif target not in hits:
            reason = 'wrong value'
        elif not _in_context(row['quote'], word, target, dims, owners):
            reason = 'quote resolves differently; verify the complete expression'
        else:
            seen.add(target)
            continue
        gaps.append(dict(field=k, value=v, term=word, reason=reason))
    gaps.extend(dict(field=k, value=v, term=None, reason='no customer example')
                for k, v in sorted(needed-seen))
    return gaps


def check_values(book, data):
    gaps = value_gaps(book, data['values'])
    if gaps:
        x = gaps[0]
        raise ValueError('review customer filter {field}={value} ({term}): {reason}'.format(**x))


def sources(catalog):
    return {code: o.digest([item['owner'], item['source']]) for code, item in catalog.items()}


def assigned(cert, session, order, current):
    """Cross-check the original dispatch independently of any clicked operation."""
    ref = session['assignment']
    if ref is None:
        require(order is None, 'do not attach a previous assignment to a free turn')
        return None
    decision._fields(order, 'id project session epoch subject role month key entry operation '
                     'owner source version enabled expires')
    current(order)
    require(all(decision._name(order[k]) for k in ('id','entry','owner','source','version')) and
            ref == order['id'] and ref != session['item'] and all(
                o.digest(order[k]) == o.digest(session[k]) for k in
                ('project','session','epoch','subject','role','month','key')),
            'reload the separate dispatch original for this caller, period and object')
    require(cert['proof']['dispatchers'].get(order['entry']) == o.digest([order['owner'], order['source']]),
            'verify the issuing department and its original record')
    match = [r for r in cert['routes'] if order['entry'] == r['entry'] and
             order['operation'] == r['operation'] and order['role'] in r['roles']
             and order['month'] in r['months']]
    require(len(match) == 1, 'reopen the assigned operation under its current authorization')
    return match[0]['use']
