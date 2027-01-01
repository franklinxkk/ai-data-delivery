"""Host-only adapter for approved SQLite extracts. No operator-supplied SQL."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

from scripts.ontology import digest, ident, require, number
from workbench.sheet_bridge import rehearsal


def _label(s):
    require(isinstance(s, str) and 0 < len(s) <= 210 and
            not re.search(r"['`\\;\r\n\x00]|/\*|\*/|--", s), 'unsafe catalog label')
    return s


def catalog(spec, *, per_table=False):
    """Stable bytes for the existing workbench DDL import. Metadata only."""
    tables = spec['tables']
    require(0 < len(tables) <= 100 and len(set(k.lower() for k in tables)) == len(tables), 'invalid tables')
    _label(spec['namespace'])
    text = ['-- projection ' + digest(spec)]
    for name, t in sorted(tables.items()):
        ident(name)
        ident(t['source'])
        fields = t['fields']
        require(0 < len(fields) <= 79 and len(set(k.lower() for k in fields)) == len(fields), 'invalid columns')
        require(t['key'] and set(t['key']) <= fields.keys(), 'key outside projection')
        note = _label(t['grain']) + " / " + '+'.join(t['key'])
        if per_table:
            note += ' ADD_BIND_'+digest(dict(namespace=spec['namespace'],table=name,definition=t))
        cols = ["  `id` TEXT PRIMARY KEY COMMENT '" + note + "'"]
        for f, col in sorted(fields.items()):
            ident(f)
            ident(col['source'])
            require(f.lower() != 'id' or (f == 'id' and t['key']==['id'] and col['type']=='TEXT'), 'id collision')
            require(f.lower() != 'period' and not f.lower().startswith(('test_', 'ref_')), 'reserved column')
            require(col['type'] in ('TEXT','INTEGER','REAL'), 'invalid projection type')
            if f != 'id':
                cols.append("  `" + f + "` " + col['type'] + " COMMENT '" + _label(col['meaning']) + "'")
        text.append("CREATE TABLE `" + name + "` (\n" + ",\n".join(cols) + "\n);")
    return ('\n'.join(text) + '\n').encode('utf8')


def _inventory(db, query, stream, contracted, known):
    """Discover physical stream inputs even when a view projects away the stream key."""
    seen = set()

    def note(op, table, column, database, caller):
        if op == sqlite3.SQLITE_READ and table:
            seen.add(table)
        return sqlite3.SQLITE_OK

    db.set_authorizer(note)
    try:
        # Prepare only. No data or grouping from the view is evaluated until validation.
        db.execute('EXPLAIN '+query).close()
    finally:
        db.set_authorizer(None)
    found = set()
    for name in seen:
        if name not in known:
            kind = db.execute("SELECT type FROM sqlite_schema WHERE name=?", (name,)).fetchone()
            known[name] = set()
            if kind == ('table',):
                known[name] = {c[0].lower() for c in db.execute("SELECT name FROM pragma_table_xinfo(?)", (name,))}
        # Losing the stream column must not turn a registered input into an
        # ordinary table. Recheck its declared columns against the contract.
        if name.lower() in contracted or stream.lower() in known[name] or 'feed' in known[name]:
            found.add(name)
    return found


def _authorize_stream(db, scope, policy, cutoff, *, check_stream):
    """Validate a host-supplied, single-stream input contract against the pinned bytes."""
    require(type(policy) is dict and set(policy)=={'stream','batch','registry','inputs'},
            'single stream requires a trusted input policy and cutoff')
    require(type(cutoff) is int and 0 <= cutoff <= 2**63-1, 'missing or invalid authorized cutoff')
    stream = policy['stream']
    ident(stream)
    require(not check_stream or stream in scope, 'missing authorized stream')
    covered, tables, loaded = set(), set(), 0
    rules = [('batch',policy['batch'])]
    if check_stream:
        rules.append(('registry',policy['registry']))
        rules.extend(('input', src) for src in policy['inputs'])
    for role, rule in rules:
        keys = {'source','match'}
        if role=='batch':
            keys.update(('active','cutoff'))
        elif role=='input' and isinstance(rule,dict) and 'loaded' in rule:
            keys.add('loaded')
        require(type(rule) is dict and set(rule)==keys,'invalid '+role+' policy')
        name, match = rule['source'], rule['match']
        quoted = ident(name)
        require(name not in tables and db.execute(
            'SELECT type FROM sqlite_schema WHERE name=?',(name,)).fetchone()==('table',),
            'missing or repeated physical input: '+name)
        tables.add(name)
        require(type(match) is list and 0<len(match)<=len(scope) and
                all(isinstance(k,str) and k in scope for k in match) and len(set(match))==len(match),
                'invalid or missing input scope: '+name)
        require(stream in match or role=='batch','missing stream binding: '+name)
        names = {c[0] for c in db.execute('SELECT name FROM pragma_table_xinfo(?)',(name,))}
        # SQLite resolves ASCII identifiers without regard to case. A renamed
        # Tenant column must not make a binding optional in a reviewed policy.
        declared = {c.lower() for c in names}
        require(set(match)=={k for k in scope if k.lower() in declared}, 'unbound physical source: '+name)
        covered.update(match)
        stamp = 'cutoff' if role=='batch' else 'loaded' if 'loaded' in keys else None
        columns = list(match)
        if stamp:
            columns.append(rule[stamp])
        if role=='batch':
            columns.append(rule['active'])
        sql='SELECT '+','.join(ident(c) for c in columns)+' FROM '+quoted
        require(set(columns)<=names and len(set(columns))==len(columns),'missing input fields: '+name)
        if role=='batch':
            sql+=' WHERE '+ident(rule['active'])+'=1'
        expected = tuple(scope[k] for k in match)
        count=0
        for row in db.execute(sql):
            count+=1
            require(row[:len(match)]==expected, 'input outside authorized slice: '+name)
            if stamp:
                t=row[len(match)]
                require(type(t) is int and 0<=t<=cutoff and (role!='batch' or t==cutoff),
                        'missing or inconsistent cutoff: '+name)
            if role!='input':
                require(count==1, 'ambiguous '+role+': '+name)
        if role!='input':
            require(count==1, 'missing '+role+': '+name)
        if stamp=='loaded':
            loaded+=1
    if check_stream:
        require(covered==set(scope) and loaded, 'incomplete stream scope or missing load-time check')
    return tables


def project(path, spec, *, file_hash, scope, tables, scope_policy=None, cutoff_ms=None):
    """Scoped, immutable local rehearsal extracts only. Reject mixed slices."""
    rows, _ = _project(path, spec, file_hash=file_hash, scope=scope, tables=tables,
                       scope_policy=scope_policy, cutoff_ms=cutoff_ms)
    return rows


def _project(path, spec, *, file_hash, scope, tables, scope_policy, cutoff_ms):
    catalog(spec)
    require(tables and set(tables) <= spec['tables'].keys(), 'unapproved table')
    p = Path(path).resolve(strict=True)
    require(p.is_file() and p.stat().st_size <= 128*1024*1024, 'invalid or oversized database')
    require(not any(Path(str(p)+s).exists() for s in ('-wal','-journal')), 'checkpoint before granting')
    require(type(scope) is dict and scope and all(isinstance(v, str) and v.strip() for v in scope.values()), 'require slice scope')
    for k in scope:
        ident(k)
    require(len(scope)==len({k.lower() for k in scope}), 'ambiguous slice scope')
    data = p.read_bytes()
    require(len(data) <= 128*1024*1024 and sha256(data).hexdigest() == file_hash, 'snapshot differs from grant')
    out = {}
    with closing(sqlite3.connect(':memory:')) as db:
        # Read precisely the host-approved bytes, with no second open by path.
        require(hasattr(db, 'deserialize'), 'adapter needs sqlite3.deserialize (Python 3.11+)')
        db.deserialize(data)
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 2_000_000)
        db.set_progress_handler(iter([0]*10000 + [1]).__next__, 10000)
        require(scope_policy is None or type(scope_policy) is dict, 'invalid input policy')
        stream = 'feed' if scope_policy is None else scope_policy.get('stream')
        ident(stream)
        contracted = set()
        if scope_policy is not None:
            inputs = scope_policy.get('inputs')
            require(type(inputs) is list and 0 < len(inputs) <= 100, 'invalid source contracts')
            for rule in [scope_policy.get('registry'), *inputs]:
                require(type(rule) is dict and isinstance(rule.get('source'), str), 'invalid stream source')
                contracted.add(rule['source'].lower())
        known, plans = {}, {}
        # Discover the physical inputs for the requested roots before running
        # any aggregate. Independent grants still check the common batch.
        for name in sorted(tables):
            t = spec['tables'][name]
            table = ident(t['source'])
            source_cols = {c[1] for c in db.execute('PRAGMA table_info('+table+')')}
            wanted = [col['source'] for col in t['fields'].values()]
            require(set(wanted) <= source_cols, 'missing source fields: '+name)
            source_names = {c.lower() for c in source_cols}
            checks = sorted(k for k in scope if k.lower() in source_names)
            query = 'SELECT '+','.join(ident(f) for f in wanted+checks)+' FROM '+table
            physical = _inventory(db,query,stream,contracted,known)
            plans[name] = (query,wanted,checks,physical)
        check_stream = any(physical for _,_,_,physical in plans.values())
        approved = (_authorize_stream(db,scope,scope_policy,cutoff_ms,check_stream=check_stream)
                    if scope_policy is not None or cutoff_ms is not None else set())
        for name, (query,wanted,checks,physical) in plans.items():
            t = spec['tables'][name]
            require(physical <= approved and (physical or stream not in checks),
                    'unverified stream inputs: '+name)
            require(checks and t.get('required_scope') and not set(t['required_scope'])-set(checks),
                    'unbound source: '+name)
        for name, (query,wanted,checks,_) in plans.items():
            t = spec['tables'][name]
            rows, seen = [], set()
            for source in db.execute(query):
                require(len(rows) < 10000, 'use a smaller rehearsal slice')
                require(list(source[len(wanted):]) == [scope[k] for k in checks], 'wrong tenant or slice: '+name)
                r = dict(zip(t['fields'], source))
                for k, v in r.items():
                    if v is None:
                        continue
                    expected = t['fields'][k]['type']
                    valid = (isinstance(v, str) and len(v) <= 4096 if expected == 'TEXT' else
                             type(v) is int if expected == 'INTEGER' else number(v))
                    require(valid, 'type drift: '+name+'.'+k)
                parts = [r[k] for k in t['key']]
                require(all(v is not None and str(v).strip() for v in parts), 'missing key: '+name)
                key = str(parts[0]) if len(parts)==1 else json.dumps(parts, ensure_ascii=False, separators=(',', ':'))
                require(key not in seen, 'duplicate key: '+name)
                seen.add(key)
                r['id'] = key
                rows.append(r)
            out[name] = sorted(rows, key=lambda r:r['id'])
    return out, check_stream


def attach(package, graph, spec, database, *, month, model_snapshot, roots, file_hash, scope, tables,
           scope_policy=None, cutoff_ms=None):
    """Separately authorized tables and roots. Re-bind each new data grant."""
    require(package.manifest == graph['manifest'] and
            package.manifest['snapshot_id'] == model_snapshot and
            len(graph['items']) == len(package.index) and
            package.index == {item['id']: item for item in graph['items']}, 'different graph or package')
    sources = package.source_records
    require(len(sources) == 1 and sources[0]['format'] == 'ddl' and len(sources[0]['revisions'])==1,
            'catalog drift, reopen the mappings')
    stamp = sources[0]['revisions'][0]['sha256']
    require(any(sha256(catalog(spec,per_table=flag)).hexdigest()==stamp for flag in (False, True)),
            'catalog drift, reopen the mappings')
    require(roots and set(roots) <= set(package.manifest['scope']['root_ids']), 'root not granted')
    needs = set()
    for key in roots:
        form = package.index[key]['properties']['worksheet']
        needs.add(form['table'])
        if form.get('parent'):
            needs.add(form['parent'])
    require(needs <= spec['tables'].keys(), 'unmapped source')
    authorized, stream_checked = _project(database, spec, file_hash=file_hash, scope=scope,
                                          tables=needs.intersection(tables),
                                          scope_policy=scope_policy, cutoff_ms=cutoff_ms)
    model, assets = rehearsal(package.manifest, graph['items'], authorized, month,
                              expected_snapshot=model_snapshot, allowed_roots=roots)
    receipt = dict(snapshot=model_snapshot, database=file_hash, catalog=stamp, scope=scope,
                   count={k:len(v) for k,v in authorized.items()}, roots=sorted(roots),
                   revision=model['revision'], gaps=model['form']['gaps'])
    if scope_policy is not None:
        receipt.update(policy=digest(scope_policy),cutoff_ms=cutoff_ms,stream_checked=stream_checked)
    return model, assets, receipt
