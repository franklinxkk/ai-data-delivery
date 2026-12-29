"""Check independently administered source registrations for a reviewed delivery."""
import hashlib
import json
import math
import time
import unicodedata


def _id(value):
    if type(value) is str and 0 < len(value) <= 256:
        value = unicodedata.normalize('NFKC', value).strip().casefold()
        if value and all(not unicodedata.category(c).startswith('C') for c in value):
            return value
    raise ValueError('invalid source identifier')


def _ids(values):
    if type(values) is not list or not 0 < len(values) <= 256:
        raise ValueError('missing or oversized lineage')
    result = {_id(s) for s in values}
    if len(result) != len(values):
        raise ValueError('duplicate source identifier')
    return result


def _deadline(entry, now, default=None):
    if type(entry) is not dict or entry.get('revoked', False) is not False:
        raise ValueError('missing or revoked source')
    expiry = entry.get('expires', default)
    if type(expiry) not in (float, int) or not math.isfinite(expiry) or expiry <= now:
        raise ValueError('missing or expired registration')
    return expiry


def _upstream(nodes, starts, now):
    # A node without a parent is not automatically an independently acquired origin.
    # Every branch must terminate in an explicit capture, including mixed-source views.
    active, seen, roots = set(), set(), set()
    def visit(key):
        if key in active or len(active) >= 64:
            raise ValueError('cyclic or overly deep lineage')
        if key in seen:
            return
        item = nodes[key]
        expires.append(_deadline(item, now))
        active.add(key)
        if 'capture' in item and 'parents' not in item:
            roots.add(_id(item['capture']))
        elif 'parents' in item and 'capture' not in item:
            for parent in _ids(item['parents']):
                visit(parent)
        else:
            raise ValueError('expected either explicit capture or its upstream records')
        active.remove(key)
        seen.add(key)
    expires = []
    for start in starts:
        visit(start)
    return roots, min(expires)


def verify(grant, checkpoint, month, holder, record):
    """Return earliest validity bound. An ineligible holder cannot replace a good reserve.

    An unverified primary affects *every* alternative at that checkpoint. Raise ValueError
    in that case. The caller separately compares business keys, values and conflicting
    qualified records and rejects the result if no qualified witness remains.
    """
    now = time.time()
    try:
        origins = grant['origins']
        scope = origins['scopes'][checkpoint][month]
        primary_expiry = _deadline(grant, now)
        primary_expiry = min(primary_expiry, _deadline(origins, now, primary_expiry),
                             _deadline(scope, now, primary_expiry))
        if origins['project'] != grant['project'] or origins['revision'] != grant['revision']:
            raise ValueError('origin register belongs to another project or release')
        registry = origins['nodes']
        if type(registry) is not dict or not 0 < len(registry) <= 4096:
            raise ValueError('missing or oversized source register')
        nodes = {}
        for name, entry in registry.items():
            key = _id(name)
            # Ignore invalid duplicate bindings outside the selected paths.
            nodes[key] = entry if key not in nodes else None
        control = grant['controls'][checkpoint]
        primary = _ids(scope['primary'])
        if primary != _ids(control['primary']):
            raise ValueError('primary source coverage differs')
        roots, primary_path_expiry = _upstream(nodes, primary, now)
    except (LookupError, TypeError, AttributeError, OverflowError, ValueError) as error:
        raise ValueError(f'{checkpoint} {month}: verify primary origins, release and validity') from error

    try:
        claim = scope['holders'][holder]
        verified = _deadline(claim, now)
        record_expiry = _deadline(record, now)
        starts = _ids(claim['sources'])
        if (starts != _ids(control['holders'][holder]) or starts != _ids(record['roots'])
                or record['complete'] is not True or record['project'] != grant['project']
                or record['revision'] != grant['revision'] or record['checkpoint'] != checkpoint
                or record['month'] != month or record['holder'] != holder):
            return None
        witness, witness_expiry = _upstream(nodes, starts, now)
        if roots & witness:
            return None
        # Compare with the trusted acquisition receipt. Never infer independence merely
        # because two documents differ, or dependence because their row values match.
        raw = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        if claim['digest'] != hashlib.sha256(raw.encode()).hexdigest():
            return None
        expiry = min(primary_expiry, primary_path_expiry, verified, record_expiry, witness_expiry)
        return expiry if expiry > time.time() else None
    except (LookupError, TypeError, AttributeError, OverflowError, ValueError, RecursionError):
        return None
