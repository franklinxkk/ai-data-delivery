"""Compile reviewed, dated semantic relations. Standard library. No server or model dependency."""
import argparse
import copy
import datetime
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import shutil
import tempfile
from contextlib import closing

FORMAT = 'ai-data-delivery/relations/1'
SYSTEM = {'month', 'start', 'end'}


def require(value, why):
    if not value:
        raise ValueError(why)


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def digest(obj):
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def ident(s):
    require(isinstance(s, str) and re.fullmatch('[A-Za-z][A-Za-z0-9_]{0,79}', s)
            and not s.lower().startswith('sqlite_'), 'invalid identifier: '+str(s))
    return '"'+s+'"'


def period(m):
    require(isinstance(m, str) and re.fullmatch(r'[12]\d{3}-(0[1-9]|1[0-2])', m), 'require YYYY-MM')
    start = datetime.date.fromisoformat(m+'-01')
    return dict(month=m, start=str(start), end=str((start+datetime.timedelta(days=32)).replace(day=1)))


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def items(rows):
    require(isinstance(rows, list), 'expected records')
    out = {}
    for obj in rows:
        key = obj['id']
        ident(key)
        require(key.lower() not in {x.lower() for x in out}, 'duplicate '+key)
        out[key] = obj
    return out


def inspect(assets):
    """Preserve source identities, surface unusable edges and nulls before commissioning."""
    ident(assets['project'])
    objects = items(assets['objects'])
    docs = items(assets['documents'])
    require(objects and docs, 'missing authorized catalog or knowledge')
    for key, d in docs.items():
        period(d['month'])
        require(all(isinstance(d[k], str) and d[k].strip() for k in ('title','text','version')), 'empty clause '+key)
    schema = []
    gaps = []
    for key, t in objects.items():
        cols = t['columns']
        for c in cols:
            ident(c)
        require(t['key'] in cols and len(set(c.lower() for c in cols)) == len(cols), 'invalid columns '+key)
        rows = t['rows']
        require(all(len(r)==len(cols) and all(x is None or number(x) or type(x) is str for x in r) for r in rows), 'invalid rows '+key)
        ids = [r[cols.index(t['key'])] for r in rows]
        require(len(set(ids))==len(ids) and not set(ids).intersection((None,'')), 'missing/duplicate key '+key)
        nulls = {c:sum(r[i] is None for r in rows) for i,c in enumerate(cols)}
        if not rows:
            gaps.append(dict(table=key, reason='no rows'))
        schema.append(dict(id=key,name=t['name'],key=t['key'],columns=cols,rows=len(rows),
                           missing={k:v for k,v in nulls.items() if v}))
    seen = set()
    for edge in assets['relations']:
        a,b = objects[edge['left']],objects[edge['right']]
        src,dst = edge['leftKey'],edge['rightKey']
        pair = (a['id'],src,b['id'],dst)
        require(pair not in seen and src in a['columns'] and dst==b['key'], 'invalid or repeated edge '+str(pair))
        seen.add(pair)
        targets = {r[b['columns'].index(dst)] for r in b['rows']}
        unmatched = sum(r[a['columns'].index(src)] not in targets for r in a['rows'])
        if unmatched:
            gaps.append(dict(edge=edge,unmatched=unmatched))
    return dict(project=assets['project'], title=assets['title'], objects=schema, relations=assets['relations'],
                articles=[dict(id=k,title=d['title'],month=d['month'],version=d['version'],digest=digest(d)) for k,d in docs.items()],
                gaps=gaps, snapshot=digest(assets))


def statement(node):
    if 'sql' in node:
        require(not set(node).intersection({'source','select','where','group'}), 'choose one mapping mode')
        return node['sql']
    exprs = node['select']
    src = node['source']
    require(node['depends']==[src] and list(exprs)==list(node['fields']), 'projection differs from contract')
    sql = 'SELECT '+', '.join('('+e+') AS '+ident(k) for k,e in exprs.items())+' FROM '+ident(src)
    if 'where' in node:
        sql += ' WHERE ('+node['where']+')'
    if node.get('group'):
        sql += ' GROUP BY '+','.join(ident(c) for c in node['group'])
    return sql


def plan(form, assets):
    require(set(form)<={'project','nodes','parameters','checks','gaps','notes','links','entities'} and form['project']==assets['project'], 'project or form mismatch')
    nodes = items(form['nodes'])
    tables = items(assets['objects'])
    docs = items(assets['documents'])
    require(nodes and not {x.lower() for x in tables}.intersection(x.lower() for x in nodes), 'node absent or shadows asset')
    params = form.get('parameters', {})
    for key, rows in params.items():
        ident(key)
        require(key not in SYSTEM and rows, 'invalid parameter '+key)
        prev = ''
        for r in rows:
            period(r['since'])
            require(r['since']>prev and number(r['value']) and docs[r['source']]['month']<=r['since'], 'invalid parameter revision '+key)
            prev = r['since']
    known = set(tables)
    for key, n in nodes.items():
        require(set(n)<={'id','name','description','grain','fields','sources','depends','sql','source','select','where','group'},
                'unsupported mapping property '+key)
        require(n['name'] and n['description'] and n['fields'] and n['sources'] and set(n['sources'])<=docs.keys(), 'missing meaning/source '+key)
        require(n['depends'] and set(n['depends'])<=known, 'forward or missing dependency '+key)
        require(isinstance(n['grain'],list) and set(n['grain'])<=n['fields'].keys(), 'unknown grain '+key)
        for c, meaning in n['fields'].items():
            ident(c)
            require(c.lower()!='period' and isinstance(meaning,str) and meaning.strip(), 'missing field meaning or reserved period')
        sql = statement(n)
        require(re.match(r'\s*(SELECT|WITH)\b',sql,re.I) and len(sql)<30000, 'expected reviewed SELECT '+key)
        known.add(key)
    for k,meaning in form.get('entities',{}).items():
        require(k in tables and type(meaning) is str and meaning.strip(), 'unknown or empty object '+k)
    for k,edge in items(form.get('links',[])).items():
        left,right = nodes[edge['left']],nodes[edge['right']]
        require(edge['name'] and edge['on'] and set(edge['on'])<=set(left['fields']) and
                list(edge['on'].values())==right['grain'], 'join must reference one full business key '+k)
    return nodes


def put(db, table, cols, rows):
    db.execute('CREATE TABLE '+ident(table)+' ('+','.join(map(ident,cols))+')')
    db.executemany('INSERT INTO '+ident(table)+' VALUES ('+','.join('?' for _ in cols)+')',rows)


def run_node(db, n, env):
    """Allow reads of declared inputs only. Materialize at a checked grain before downstream joins."""
    seen = set()
    def authorize(action, table, column, database, trigger):
        if action==sqlite3.SQLITE_READ and table in n['depends']:
            seen.add(table)
            return sqlite3.SQLITE_OK
        if action==sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action==sqlite3.SQLITE_FUNCTION and column.lower() in {
            'row_number','dense_rank','rank','lag','lead','first_value','last_value',
            'sum','min','max','count','avg','total','round','abs','coalesce','ifnull','nullif',
            'iif','substr','substring','length','lower','upper','trim','replace','instr','printf',
            'date','julianday','strftime','datetime','unixepoch','floor','ceil','mod','typeof','glob','like'}:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    db.set_authorizer(authorize)
    budget = 10000
    def progress():
        nonlocal budget
        budget -= 1
        return int(budget<0)
    db.set_progress_handler(progress,1000)
    try:
        cur = db.execute(statement(n),env)
        names = [c[0] for c in cur.description]
        require(names==list(n['fields']), n['id']+' output columns '+str(names))
        rows = [list(r) for r in cur.fetchmany(50001)]
    except sqlite3.Error as exc:
        raise ValueError(n['id']+' mapping: '+str(exc)) from exc
    finally:
        db.set_progress_handler(None,0)
        db.set_authorizer(None)
    require(len(rows)<=50000 and seen==set(n['depends']), n['id']+' row limit or unused dependency '+str(set(n['depends'])-seen))
    keys = [tuple(r[names.index(k)] for k in n['grain']) for r in rows]
    require(len(set(keys))==len(keys) and all(v is not None and v!='' for key in keys for v in key), 'duplicate/null grain '+n['id'])
    require(all(x is None or isinstance(x,str) or number(x) for r in rows for x in r),'invalid output '+n['id'])
    return dict(columns=names,rows=rows)


def materialize(form, assets, month, target=None):
    nodes = plan(form,assets)
    env = period(month)
    docs = items(assets['documents'])
    lineage = {}
    for k,revs in form.get('parameters',{}).items():
        choices = [r for r in revs if r['since']<=month]
        if choices:
            env[k] = choices[-1]['value']
            lineage[k] = choices[-1]['source']
    wanted = set(nodes) if target is None else {target}
    require(wanted<=nodes.keys(), 'unknown capability')
    for k,n in reversed(list(nodes.items())):
        if k in wanted:
            wanted.update(n['depends'])
    data = {}
    with closing(sqlite3.connect(':memory:',cached_statements=0)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        if hasattr(db,'setlimit'):
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 2000000)
        for t in assets['objects']:
            if t['id'] in wanted:
                put(db,t['id'],t['columns'],t['rows'])
        for k,n in nodes.items():
            if k not in wanted:
                continue
            used = set(re.findall(r':([A-Za-z]\w*)',statement(n)))-SYSTEM
            require(used<=lineage.keys(), 'inactive parameter '+str(used-lineage.keys()))
            sources = set(n['sources'])|{lineage[p] for p in used}
            for parent in n['depends']:
                if parent in data:
                    sources.update(data[parent]['sources'])
            require(all(docs[d]['month']<=month for d in sources), k+' cites future documents')
            result = run_node(db,n,env)
            put(db,k,result['columns'],result['rows'])
            data[k] = dict(result,sources=sorted(sources))
    return data


def linked(left, right, edge):
    """A business role is directional. Never silently fan out or drop left rows."""
    keys = list(edge['on'])
    refs = list(edge['on'].values())
    targets = {tuple(r[right['columns'].index(c)] for c in refs):r for r in right['rows']}
    require(len(targets)==len(right['rows']), 'non-unique target '+edge['id'])
    combined = list(left['columns'])+[edge['id']+'_'+c for c in right['columns']]
    require(len({c.lower() for c in combined})==len(combined), 'ambiguous projection '+edge['id'])
    for c in combined:
        ident(c)
    out = []
    for row in left['rows']:
        key = tuple(row[left['columns'].index(c)] for c in keys)
        require(key in targets, 'unknown target '+edge['id'])
        out.append(list(row)+list(targets[key]))
    return dict(columns=combined,rows=out,sources=sorted(set(left['sources'])|set(right['sources'])))


def evaluate(form, assets, months):
    require(months and len(set(months))==len(months), 'missing/duplicate periods')
    history = {m:materialize(form,assets,m) for m in months}
    for m,data in history.items():
        for edge in form.get('links',[]):
            linked(data[edge['left']],data[edge['right']],edge)
    outcomes = []
    for test in form.get('checks',[]):
        frame = history[test['month']][test['node']]
        col = frame['columns'].index(test['column'])
        values = [r[col] for r in frame['rows']]
        op = test['op']
        require(op in ('sum','min','max','count') and values and all(v is not None for v in values), 'unusable control')
        result = {'sum':sum,'min':min,'max':max,'count':len}[op](values)
        require(result==test['equals'],'failed control '+str(test)+' observed '+str(result))
        outcomes.append(dict(test,observed=result))
    return history,outcomes


def publish(form, assets, months, prior=None):
    survey = inspect(assets)
    used = {k for node in form['nodes'] for k in node['depends']}
    affected = [g for g in survey['gaps'] if g.get('table') in used or
                'edge' in g and {g['edge']['left'],g['edge']['right']}<=used]
    require(not affected, 'resolve missing rows or unmatched relationships '+str(affected))
    history,checks = evaluate(form,assets,months)
    model = dict(format=FORMAT,schema=survey,form=form,months=months,checks=checks,
                 results={m:{k:digest(r) for k,r in frame.items()} for m,frame in history.items()})
    if prior:
        model['prior'] = prior
    model['revision'] = digest(model)
    return model


def verify(model,assets):
    require(model['format']==FORMAT and model['revision']==digest({k:v for k,v in model.items() if k!='revision'}),'changed model')
    require(model['schema']['snapshot']==digest(assets),'source or data changed, rebuild and reapprove')


def amend(model, original, doc, parameter, value, checks):
    verify(model,original)
    key = doc['id']
    form = copy.deepcopy(model['form'])
    assets = copy.deepcopy(original)
    require(key not in items(assets['documents']), 'do not overwrite knowledge')
    assets['documents'].append(doc)
    effective = doc['month']
    require(effective in model['months'], 'no batch available for correction')
    revisions = form['parameters'][parameter]
    require(effective>revisions[-1]['since'] and number(value) and revisions[-1]['value']!=value,'expected forward change')
    revisions.append(dict(since=effective,value=value,source=key))
    nodes = plan(form,assets)
    changed = set()
    for k,n in nodes.items():
        if parameter in re.findall(r':([A-Za-z]\w*)',statement(n)) or changed.intersection(n['depends']):
            changed.add(k)
    require(changed, 'parameter has no consumer')
    archived = [c for c in form.get('checks',[]) if c['node'] in changed and c['month']>=effective]
    form['checks'] = [c for c in form.get('checks',[]) if c not in archived]+checks
    require(not archived or all(any(all(c[k]==t[k] for k in ('node','month','column','op')) for t in checks) for c in archived),
            'replace affected control with a newly reviewed expectation')
    newer = publish(form,assets,model['months'],model['revision'])
    diffs = {}
    for m,frames in model['results'].items():
        diffs[m] = [k for k,v in frames.items() if newer['results'][m][k]!=v]
        require(not set(diffs[m])-changed and (m>=effective or not diffs[m]),'unrelated or historical result changed')
    return assets,newer,dict(affected=sorted(changed),replayed=diffs,prior_checks=archived,source=key)


def create(path,value):
    with Path(path).open('x',encoding='utf-8',newline='\n') as f:
        json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False)


def deliver(model, assets, dest):
    """Install the reviewed graph and its two-file runtime without customer data, keys or grants."""
    verify(model, assets)
    rebuilt = publish(model['form'], assets, model['months'], model.get('prior'))
    require(rebuilt==model, 'replay differs from published graph')
    dest = Path(dest)
    require(not dest.exists(),'choose a fresh delivery path')
    with tempfile.TemporaryDirectory(dir=dest.parent) as scratch:
        work = Path(scratch)/'package'
        work.mkdir()
        create(work/'model.json',model)
        for name in ['ontology.py','ontology_api.py']:
            shutil.copyfile(Path(__file__).with_name(name),work/name)
        create(work/'manifest.json',{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in work.iterdir()})
        work.rename(dest)


if __name__=='__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action',choices=['inspect','build','amend','deliver'])
    ap.add_argument('assets')
    ap.add_argument('output',type=Path)
    ap.add_argument('--form')
    ap.add_argument('--months',nargs='+')
    ap.add_argument('--model')
    ap.add_argument('--patch')
    args = ap.parse_args()
    src = read(args.assets)
    if args.action=='inspect':
        create(args.output,inspect(src))
    elif args.action=='deliver':
        deliver(read(args.model),src,args.output)
    elif args.action=='build':
        create(args.output,publish(read(args.form),src,args.months))
    else:
        dataset,package,changes = amend(read(args.model),src,**read(args.patch))
        args.output.mkdir(exist_ok=False)
        for name,obj in [('assets',dataset),('model',package),('impact',changes)]:
            create(args.output/(name+'.json'),obj)
