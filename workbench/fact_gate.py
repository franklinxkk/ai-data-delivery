"""Host-owned evidence for list-sheet rehearsals. No authorization is created here.

Only the host may supply the live policy and retrieve original records. No file,
operator statement, model answer or graph attribute is a source of trust.
"""
from collections import Counter
import time

from scripts.ontology import digest, number, require
from scripts import ontology_api
from workbench.projection import attach


def context(options):
    """Bind each decision to the exact source grant, scope, semantics and period."""
    return digest(dict(snapshot=options['model_snapshot'], database=options['file_hash'],
                       scope=options['scope'], month=options['month'], spec=options['spec'],
                       policy=options.get('scope_policy'), cutoff=options.get('cutoff_ms')))


def _cells(columns, rows):
    require(type(columns) is list and 1 <= len(columns) <= 160 and
            all(type(c) is str and c for c in columns) and
            len(set(columns)) == len(columns), 'missing or duplicate field')
    require(type(rows) is list and 0 < len(rows) <= 10000, 'empty or oversized fact set')
    for row in rows:
        require(type(row) is list and len(row) == len(columns) and
                all(x is None or (type(x) is str and len(x) <= 4096) or number(x) for x in row),
                'invalid fact cell')
    # Preserve types, repeated records and nulls. Sort only the comparison, not the answer.
    return Counter(digest(row) for row in rows)


def _labels(seq):
    require(type(seq) is list and 1 <= len(seq) <= 256 and
            all(type(s) is str and s.strip() == s and 0 < len(s) <= 200 for s in seq)
            and len(set(seq)) == len(seq), 'missing or ambiguous provenance')
    return {s.casefold() for s in seq}


def verify(claim, original, *, binding, subject, columns, rows, now):
    """Check a full approved result against independently registered evidence.

    The expiry, provenance graph and content pin are read from host custody;
    labels in the observed result cannot override them. An upstream control
    checks transformations only. It cannot establish independent truth.
    """
    require(type(claim) is dict and type(original) is dict, 'missing decision or original')
    require(claim.get('binding') == binding and claim.get('subject') == subject and
            original.get('subject') == subject and original.get('binding') == binding,
            'different decision, batch or subject')
    require(claim.get('active') is True and number(now) and number(claim.get('until')) and
            number(claim.get('since')) and claim['since'] <= now < claim['until'],
            'withdrawn or outside effective interval')
    require(claim.get('pin') == digest(original), 'original changed or unregistered')
    require(original.get('kind') == 'original' and type(original.get('ref')) is str and
            0 < len(original['ref'].strip()) <= 300, 'original reference required')
    observed = _labels(claim.get('observed_lineage'))
    evidence = _labels(claim.get('original_lineage'))
    mode = claim.get('mode')
    require(mode in ('independent', 'recompute'), 'unknown assurance scope')
    require(not observed.intersection(evidence) if mode == 'independent'
            else claim['observed_lineage'][0].casefold() not in evidence,
            'evidence shares the asserted source')
    require(original.get('columns') == columns, 'observed field roles changed')
    actual = _cells(columns, rows)
    expected = _cells(columns, original.get('rows'))
    require(len(rows) == claim.get('population') and type(claim['population']) is int,
            'population changed')
    if actual != expected:
        surplus = actual - expected
        wrong = next((r for r in rows if digest(r) in surplus), None)
        keys = claim.get('keys') or []
        require(type(keys) is list and set(keys) <= set(columns), 'unavailable business key')
        if wrong and keys:
            pos = [columns.index(k) for k in keys]
            matches = [r for r in original['rows'] if all(r[i] == wrong[i] for i in pos)]
            if len(matches) == 1:
                diff = [c for c,x,y in zip(columns,wrong,matches[0]) if digest(x) != digest(y)]
                raise ValueError('check original by ' + ','.join(keys) + ' [' +
                                 digest([wrong[i] for i in pos])[:12] + '], fields ' + ','.join(diff))
        raise ValueError('result differs from original: missing, extra or conflicting rows')
    # A required witness must actually separate the approved and competing roles.
    contrasts = claim.get('distinguish')
    require(type(contrasts) is list, 'distinguishing cases not assessed')
    for pair in contrasts:
        require(type(pair) is list and len(pair) == 2 and pair[0] != pair[1] and
                all(k in columns for k in pair), 'missing comparison fields')
        a,b = map(columns.index, pair)
        require(any(r[a] is not None and r[b] is not None and r[a] != r[b]
                    for r in rows), 'same-value sample cannot distinguish ' + '/'.join(pair))
    return dict(subject=subject, mode=mode, binding=binding, pin=claim['pin'],
                rows=len(rows), decision=digest(claim))


def checked_attach(options, *, policy, originals, now=None):
    """Validate *before* handing any rows to a consumer. Partial holds are local.

    A trusted host loads current policy, source pins and original evidence on each
    handoff. Use the returned restricted model; never fall back to raw attach.
    """
    live = now is None
    now = time.time() if live else now
    key = context(options)
    require(type(policy) is dict and type(originals) is dict and
            policy.get('binding') == key and type(policy.get('roots')) is dict and
            policy.get('active') is True, 'missing or stale independent registration')
    require(policy.get('level') in ('independent','recompute'), 'missing assurance level')
    items = policy['roots']
    model,assets,receipt = attach(**options)
    by_id = {n['id']:n for n in model['form']['nodes']}
    kept,held = {},{}
    for root in options['roots']:
        claim = items.get(root)
        try:
            require(type(claim) is dict and (policy['level'] == 'recompute' or
                    claim.get('mode') == 'independent'), 'required original unavailable')
            node = options['package'].index[root]['properties']['chain_id']
            require(node in by_id, 'authorized input incomplete')
            # Internal isolated read of the exact frozen API relation, no raw grant.
            local = dict(project=assets['project'], revision=model['revision'], enabled=True,
                         expires=time.time()+30, nodes=[node], months=[options['month']],
                         documents=by_id[node]['sources'], tables=[])
            ans = ontology_api.answer(model, assets, local, dict(op='query',node=node,
                                       months=[options['month']]))
            kept[root] = verify(claim, originals.get(root), binding=key, subject=root,
                                columns=ans['columns'], rows=ans['rows'], now=now)
        except (ValueError,KeyError,TypeError,IndexError,OverflowError,AttributeError,RecursionError) as exc:
            held[root] = str(exc)[:240] if isinstance(exc,ValueError) else 'invalid original or registration'
    # Recheck the handoff time even after rebuilding a smaller model.
    # Each retry eliminates at least one root. A held parent removes its dependents.
    selected = set(options['roots'])
    while True:
        end = time.time() if live else now
        for root in list(kept):
            if not items[root]['since'] <= end < items[root]['until']:
                del kept[root]
                held[root] = 'withdrawn or outside effective interval'
        ready = set()
        while True:
            new = {r for r in kept.keys()-ready if type(items[r].get('requires')) is list and
                   all(type(k) is str and k in ready for k in items[r]['requires'])}
            if not new:
                break
            ready.update(new)
        for root in kept.keys()-ready:
            del kept[root]
            held[root] = 'dependent evidence missing or cyclic'
        if not kept:
            raise ValueError('no verified scope: '+str(held)[:600])
        if ready == selected:
            receipt.update(verified=kept, held=held, level=policy['level'],
                           valid_until=min(items[r]['until'] for r in kept))
            return model,assets,receipt
        selected = ready
        model,assets,receipt = attach(**dict(options,roots=sorted(kept)))


def checked_provider(load):
    """Local service provider. The host reloads a coherent grant and its evidence.

    A grant covers whole named sheets including their review notes, never raw tables.
    The frozen HTTP service reads this provider both before and after each answer.
    """
    def provide():
        options, policy, originals, access = load()
        require(type(access) is dict and access.get('active') is True and
                access.get('binding') == context(options) and
                number(access.get('until')) and time.time() < access['until'],
                'missing or expired sheet access')
        roots = access.get('roots')
        require(type(roots) is list and all(type(k) is str for k in roots) and
                set(options['roots']) <= set(roots), 'sheet outside grant')
        model, assets, receipt = checked_attach(options, policy=policy, originals=originals)
        expires = min(access['until'], receipt['valid_until'])
        require(time.time() < expires, 'sheet access expired')
        # Evidence may change while rows stay equal. Include the pins in the
        # provider stamp so a staged result cannot survive a replaced decision.
        grant = dict(project=assets['project'], revision=model['revision'], enabled=True,
                     expires=expires, nodes=[n['id'] for n in model['form']['nodes']],
                     months=[options['month']], documents=[d['id'] for d in assets['documents']],
                     tables=[], custody=digest([access, receipt['level'], receipt['verified']]))
        return model, assets, grant
    return provide
