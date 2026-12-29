"""Portable read service. Deploy with the complete runtime, a separately approved model, assets and host grants."""
import argparse
import calendar
import hmac
import json
import operator
import re
import unicodedata
import os
from http.server import BaseHTTPRequestHandler,HTTPServer
import sqlite3
import time
from contextlib import closing
if __package__:
    from . import ontology as o, ontology_intent as intent
else:
    import ontology as o
    import ontology_intent as intent

bind_reading = intent.bind_reading


def fields(seq, available):
    o.require(type(seq) is list and len(seq)==len(set(seq)) and all(k in available for k in seq),'unknown or repeated column')
    return ','.join(o.ident(k) for k in seq)


def project(frames, request, role=None, policy=None):
    """Aggregate a checked relation, retaining the native keys of both sides of a role."""
    allowed = {'op','node','months','columns','where','group','measures','order','limit','revision','join','scope'}
    o.require(not set(request)-allowed,'unsupported scope: '+str(sorted(set(request)-allowed)))
    o.require(('join' in request)==(role is not None),'join requires a verified role')
    cols = ['period']+next(iter(frames.values()))['columns']
    data = [[m]+row for m,r in frames.items() for row in r['rows']]
    o.require(all(v['columns']==cols[1:] for v in frames.values()),'incompatible revisions')
    group = request.get('group',[])
    measures = request.get('measures',{})
    o.require(isinstance(measures,dict),'expected named measures')
    matched = 'scope' in request
    if matched:
        o.require(request['scope']=='matched_parent' and role and measures,
                  'scope must be matched_parent with a join and parent measures')
    # Use the actual role schema. Left columns may start with the very same prefix.
    parent = []
    mapped = {}
    rules = dict(policy or {})
    if role:
        edge,parents = role
        o.require(edge['id']==request['join'] and parents.keys()==frames.keys(),'incompatible join scope')
        names = next(iter(parents.values()))['columns']
        parent = [edge['id']+'_'+name for name in names]
        o.require(all(v['columns']==names for v in parents.values()) and cols[-len(parent):]==parent,
                  'incompatible parent columns')
        mapped = {left:edge['id']+'_'+right for left,right in edge['on'].items()}
        rules.update({edge['id']+'_'+name:ops for name,ops in edge.get('measures',{}).items()})
    parent_cols = ['period',*parent]
    reductions = set()
    extra = []
    group_sql = fields(group,cols)
    o.require(not matched or all(c in parent_cols for c in group),
              'matched_parent can group by period and parent fields only')
    def col(k):
        o.require(k in cols,'unknown column '+str(k))
        return o.ident(k)
    def expr(arg, level=0):
        o.require(type(arg) is list and len(arg) in (2,3) and level<6,'invalid aggregation')
        op,key = arg[:2]
        if len(arg)==2:
            o.require(op in ('sum','min','max','avg','count','distinct'), 'unknown reduction')
            if op=='count' and key=='*':
                return 'count(*)'
            source = col(key)
            o.require(not matched or key in parent,'matched_parent requires a parent measure or count(*)')
            if key in rules:
                o.require(op in rules[key],op+' forbidden on '+key+'; allowed: '+(', '.join(rules[key]) or 'detail only'))
            if key in parent and op!='distinct':
                reductions.add(op)
            # SQLite silently coerces a text minimum/maximum to zero in arithmetic.
            if op in ('avg','sum') or (level and op in ('min','max')):
                pos = cols.index(key)
                o.require(all(r[pos] is None or o.number(r[pos]) for r in data),'non-numeric measure '+key)
            if op=='distinct':
                return 'count(DISTINCT '+source+')'
            return op+'('+source+')'
        a,b = expr(key,level+1),expr(arg[2],level+1)
        if op=='ratio':
            return '(1.0*'+a+'/nullif('+b+',0))'
        o.require(op in ('add','subtract'), 'unknown combination')
        return '('+a+('+' if op=='add' else '-')+b+')'
    if measures:
        o.require('columns' not in request and not set(group)&set(measures),'column/group mismatch')
        output = group+list(measures)
        sql = 'SELECT '+','.join([col(c) for c in group]+[expr(v)+' AS '+o.ident(k) for k,v in measures.items()])
        fields(output,output)
    else:
        output = request.get('columns',cols)
        o.require(not group and output,'declare measures for grouping')
        sql = 'SELECT '+fields(output,cols)
    o.require(len(set(c.lower() for c in output))==len(output),'ambiguous output')
    predicates = []
    parent_predicates = []
    parent_args = []
    filters = request.get('where',[])
    o.require(isinstance(filters,(list,tuple)) and all(isinstance(p,(list,tuple)) and len(p)==3 for p in filters),
              'expected a list of filters')
    for field,op,v in filters:
        o.require(op in ('=','!=','>','>=','<','<='),'unsupported filter')
        o.require(type(v) is str or o.number(v),'expected non-null comparison value')
        col(field)
        pos = cols.index(field)
        samples = (r[pos] for r in data)
        ref = mapped.get(field,field)
        if ref=='period':
            samples = frames.keys()
        elif ref in parent and (reductions or matched):
            # Even a month with no children can have parents that the filter must cover.
            index = parent.index(ref)
            samples = (r[index] for frame in parents.values() for r in frame['rows'])
        o.require(all(x is None or o.number(x)==o.number(v) for x in samples),'filter value type mismatches field '+field)
        predicates.append(col(field)+' '+op+' ?')
        extra.append(v)
        # Only a parent attribute, period or equivalent foreign key can narrow
        # the parent baseline. Child-only predicates prove no such equivalence.
        if ref in parent_cols:
            parent_predicates.append(col(ref)+' '+op+' ?')
            parent_args.append(v)
    where = ' WHERE '+' AND '.join(predicates) if predicates else ''
    if reductions or matched:
        keys = fields(['period',*mapped.values()],parent_cols)
        hits = 'SELECT '+keys+' FROM "input"'+where
    if matched:
        # A semijoin selects original parent rows, including equal-valued siblings.
        sql += ' FROM "parents" WHERE ('+keys+') IN ('+hits+')'
    else:
        sql += ' FROM "input"'+where
    if group:
        sql += ' GROUP BY '+group_sql
    order = []
    for key,direction in request.get('order',[]):
        o.require(key in output and direction in ('asc','desc'),'invalid ordering')
        order.append(str(output.index(key)+1)+' '+direction)
    if order:
        sql += ' ORDER BY '+','.join(order)
    limit = request.get('limit')
    if limit is not None:
        o.require(order and type(limit) is int and 1<=limit<=10000,'rank needs order and 1..10000 limit')
        sql += ' LIMIT '+str(limit)
    with closing(sqlite3.connect(':memory:')) as db:
        o.put(db,'input',cols,data)
        if reductions or matched:
            o.put(db,'parents',parent_cols,([m]+row for m,r in parents.items() for row in r['rows']))
        if reductions and not matched:
            baseline = 'SELECT '+keys+' FROM "parents"'
            if parent_predicates:
                baseline += ' WHERE '+' AND '.join(parent_predicates)
            expected = set(db.execute(baseline,parent_args))
            seen = set()
            duplicate = False
            for key in db.execute(hits,extra):
                duplicate |= key in seen
                seen.add(key)
            repeated = duplicate and reductions.intersection({'sum','avg','count'})
            issues = (['repeated'] if repeated else [])+(['incomplete'] if seen!=expected else [])
            o.require(not issues,'parent grain '+edge['right']+' '+', '.join(issues)+
                      ' after filtering; query '+edge['right']+' directly or use scope=matched_parent for matching keys only')
        rows = [list(r) for r in db.execute(sql,extra).fetchmany(10001)]
    o.require(len(rows)<=10000,'too many rows, narrow scope')
    o.require(all(x is None or type(x) is str or o.number(x) for row in rows for x in row),'non-finite projection')
    result = dict(columns=output,rows=rows,sources=sorted(set().union(*(r['sources'] for r in frames.values()))))
    if matched:
        result['scope'] = 'matched_parent'
    return result


def reviewed(form, grant):
    """A grant can require formal delivery for a legacy model, never opt out of a published policy."""
    o.require('delivery' not in grant or grant['delivery']=='reviewed', 'unknown delivery policy')
    return ('delivery' in form or 'delivery' in grant or 'controls' in grant or 'task' in grant or
            'contract' in grant or 'origins' in grant or 'reading' in grant or
            any('independent' in n for n in form['nodes']))


def collect(grant, fetch):
    """Host adapter. Read authorized holders independently, including reserves. Never accept a URL from a request."""
    packets = {}
    for checkpoint,rule in grant['controls'].items():
        for month in grant['months']:
            for holder in rule['holders']:
                try:
                    record = fetch(holder, checkpoint, month)
                except (OSError, LookupError):
                    continue
                if record is not None:
                    packets.setdefault(checkpoint,{}).setdefault(month,{})[holder] = record
    return packets


def _origins(values):
    o.require(type(values) is list and values and all(type(x) is str and x.strip() for x in values),
              'need registered source lineage')
    return {v.strip().casefold() for v in values}


def _reconcile(checkpoint, grain, frame, month, grant, packets):
    """Compare the exact business population, not a count, a digest supplied by a caller, or a matching sum."""
    rule = grant.get('controls',{}).get(checkpoint)
    o.require(type(rule) is dict and type(rule.get('holders')) is dict, 'missing independent registry')
    main = _origins(rule['primary'])
    records = packets.get(checkpoint,{}).get(month,{})
    proof = []
    columns = frame['columns']
    o.require(grain, 'independent comparison needs business keys')
    def indexed(rows, names):
        o.require(type(rows) is list and len(rows)<=50000 and type(names) is list
                  and len(names)==len(columns) and set(names)==set(columns), 'invalid independent projection')
        pos = [names.index(k) for k in columns]
        ids = [names.index(k) for k in grain]
        out = {}
        for row in rows:
            o.require(type(row) is list and len(row)==len(columns) and
                      all(v is None or type(v) is str or o.number(v) for v in row), 'invalid independent record')
            key = tuple(row[i] for i in ids)
            o.require(key not in out and all(v not in (None,'') for v in key), 'duplicate or missing independent key')
            out[key] = o.digest([row[i] for i in pos])
        return out
    actual = indexed(frame['rows'],columns)
    for holder,roots in sorted(rule['holders'].items()):
        expected = _origins(roots)
        if main & expected:
            continue
        record = records.get(holder)
        if not isinstance(record,dict):
            continue
        if (record.get('complete') is not True or record.get('holder')!=holder or
                record.get('project')!=grant['project'] or record.get('revision')!=grant['revision'] or
                record.get('month')!=month or record.get('checkpoint')!=checkpoint or
                not o.number(record.get('expires')) or record['expires']<=time.time() or
                type(record.get('ref')) is not str or not record['ref'].strip()):
            continue
        try:
            actual_roots = _origins(record.get('roots'))
        except ValueError:
            continue
        if actual_roots!=expected:
            continue
        deadline = record['expires']
        if 'origins' in grant:
            if __package__:
                from . import ontology_origins
            else:
                import ontology_origins
            deadline = ontology_origins.verify(grant,checkpoint,month,holder,record)
            if deadline is None:
                continue
        comparison = indexed(record.get('rows'),record.get('columns'))
        o.require(actual==comparison,'independent records disagree; reconcile original business keys')
        # Never publish a supplier's unredacted rows or a filesystem location.
        proof.append(dict(ref=o.digest({k:v for k,v in record.items() if k not in ('rows','columns')}),
                          expires=deadline))
    o.require(proof, 'no current independent record; check the authorized holder or reserve')
    return proof



def _canonical(c):
    return ''.join(unicodedata.normalize('NFKC',c).casefold().split())


def calibrate(form,assets):
    """Reject a mislabeled metric before handoff, even if both candidate plans agree."""
    spec = form['assurance']
    o.require(type(spec) is dict and set(spec)-{'calendar','intent'}=={'concepts','trials'} and spec.get('calendar','explicit')=='explicit','expected concepts and business trials')
    concepts = o.items(spec['concepts'])
    trials = spec['trials']
    o.require(2<=len(concepts)<=128 and type(trials) is list and 1<=len(trials)<=32,
              'need contrasting concepts and bounded independent examples')
    nodes = o.items(form['nodes'])
    phrases = set()
    for k,c in concepts.items():
        o.require(set(c)-{'filters','groups'}=={'id','terms','node','measure'} and c['node'] in nodes and
                  type(c['terms']) is list and 1<=len(c['terms'])<=64, 'invalid business concept '+k)
        filters = c.get('filters',[])
        o.require(type(filters) is list and all(type(f) is str and f in nodes[c['node']]['fields']
                  for f in filters) and len(set(filters))==len(filters), 'unknown allowed filter '+k)
        groups = c.get('groups',[])
        o.require(type(groups) is list and all(type(f) is str and (f=='period' or f in nodes[c['node']]['fields'])
                  for f in groups) and len(set(groups))==len(groups), 'unknown allowed grouping '+k)
        for term in c['terms']:
            o.require(type(term) is str and 2<=len(_canonical(term))<=128 and _canonical(term) not in phrases,
                      'missing or ambiguous business term '+k)
            phrases.add(_canonical(term))
    if 'intent' in spec:
        intent.validate(spec)
    demonstrated = set()
    for i,case in enumerate(trials):
        why = 'business example '+str(i+1)
        o.require(type(case) is dict and set(case)=={'month','rows','expected'},'invalid '+why)
        month = case['month']
        o.period(month)
        rows,expected = case['rows'],case['expected']
        o.require(type(rows) is dict and set(rows)==set(o.items(assets['objects'])) and
                  all(type(r) is list for r in rows.values()) and sum(map(len,rows.values()))<=500 and
                  type(expected) is dict and len(expected)>=2 and expected.keys()<=concepts.keys() and
                  all(o.number(x) for x in expected.values()) and len(set(expected.values()))>1,
                  why+' must distinguish business definitions on a small complete fixture')
        sample = dict(assets,objects=[dict(r,rows=rows[r['id']]) for r in assets['objects']])
        o.require(not o.inspect(sample)['gaps'],why+' has incomplete data or joins')
        frames = o.materialize(form,sample,month)
        for key,target in expected.items():
            c = concepts[key]
            k = c['node']
            o.require(k in frames,why+' unavailable concept '+key)
            measure = c['measure']
            if measure=='detail':
                measure = ['count','*']
            actual = project({month:frames[k]},dict(op='query',node=k,months=[month],
                             measures={'sampleValue':measure}),policy=nodes[k].get('measures',{}))['rows']
            o.require(actual==[[target]],why+' differs for '+key+'; review source, rule and expected example')
            demonstrated.add(key)
    o.require(demonstrated==concepts.keys(),'missing discriminating business example')
    return o.digest(spec)



def _calendar(text,months,available):
    # Explicit single periods or enumerations only. Never expand a range or infer a year across years.
    names = '一 二 三 四 五 六 七 八 九 十 十一 十二'.split()
    choices = '|'.join(reversed(names))
    dates = re.compile(r'(?<![0-9])(?:([12][0-9]{3})年)?(1[0-2]|0?[1-9]|'+choices+r')月|(?<![0-9])([12][0-9]{3})-(0[1-9]|1[0-2])(?![0-9-])')
    matches = list(dates.finditer(text))
    years = {m[:4] for m in available}
    reason = 'confirm explicit calendar months against the original question'
    o.require(matches and len(matches)<=120,reason)
    remaining = dates.sub('#',text)
    o.require(not re.search(r'[12][0-9]{3}年|[上本下每当跨去近]个?月|季度|半年|截至|从#|第#|去年|今年|明年|过去|最近',remaining),reason)
    for match in matches:
        o.require(not re.match(r'(?:份)?(?:至|到|起|以前|之后|之前|以来|前|后|内的前|[-~—]|[0-9]+[日号])',
                               text[match.end():]),reason)
    found = set()
    for m in matches:
        year,n,iso_year,iso_n = m.groups()
        if not year and not iso_year:
            o.require(len(years)==1,reason)
            year = next(iter(years))
        value = names.index(n)+1 if n in names else int(n or iso_n)
        found.add((year or iso_year)+'-%02d'%value)
    o.require(found==set(months),reason)


def _business_check(model,grant,request):
    spec = model['form'].get('assurance')
    o.require('reading' not in grant or spec and 'intent' in spec,'intent verification unavailable')
    if 'assurance' not in model['form'] and 'contract' not in grant:
        return None
    o.require(spec is not None and grant.get('contract')==model.get('calibration')==o.digest(spec),
              'missing or changed business calibration; verify the independent release')
    o.require('origins' in grant,'verified upstream origins required')
    # Only the host's original user utterance can select an approved concept.
    text = _canonical(grant['task']['question'])
    o.require(len(text)<=4096,'split long business requests into individual goals')
    if 'calendar' in spec:
        _calendar(text,request['months'],model['months'])
    hits = []
    for c in spec['concepts']:
        for term in c['terms']:
            key = _canonical(term)
            for match in re.finditer(re.escape(key),text):
                hits.append((match.start(),match.end(),c['id']))
                o.require(len(hits)<=128,'ambiguous business scope; split this goal')
    chosen = set()
    for start,end,key in hits:
        if any(a<=start and end<=b and (a,b)!=(start,end) for a,b,_ in hits):
            continue
        o.require(not text[:start].endswith(('不要','不含','不算','不是','排除','不看','剔除','非','别算','不要算','不按')),
                  'negated business concept; confirm this goal')
        chosen.add(key)
    if 'intent' in spec:
        chosen = intent.verify(spec,grant,request,chosen,_predicates)
    rules = [c for c in spec['concepts'] if c['id'] in chosen]
    o.require(rules and all(c['node']==request['node'] for c in rules),
              'business concept missing or disagrees with the approved subject; review this goal')
    o.require(all('groups' not in c or set(request.get('group',[]))<=set(c['groups']) for c in rules),
              'grouping outside the business definition; review grain')
    fields = {p[0] for p in _predicates(request.get('where',[]),request['months'])}
    o.require(all('filters' not in c or fields<=set(c['filters']) for c in rules),
              'filter outside the business definition; review scope')
    actual = list(request.get('measures',{}).values()) or ['detail']
    if 'intent' in spec:
        actual = [intent.measure(v) for v in actual]
    o.require('scope' not in request and sorted(map(o.digest,actual))==sorted(o.digest(c['measure']) for c in rules),
              'business measure differs from the independent examples')
    return sorted(chosen)


def _predicates(predicates,months):
    """A small set of identities valid for every permitted snapshot, not just today's rows."""
    o.require(type(predicates) is list and len(predicates)<=256,'expected bounded predicate list')
    unique = {}
    for p in predicates:
        o.require(type(p) is list and len(p)==3,'invalid approved predicate')
        col,op,v = p
        o.require(type(col) is str and op in ('=','!=','>','<','>=','<=') and
                  (type(v) is str or o.number(v)),'invalid approved predicate')
        if (col=='period' and type(v) is str and re.fullmatch(r'[0-9]{4}-[0-9]{2}',v) and
                type(months) is list and months and all(type(m) is str for m in months)):
            test = {'=':operator.eq,'!=':operator.ne,'>':operator.gt,'<':operator.lt,
                    '>=':operator.ge,'<=':operator.le}[op]
            if all(test(m,v) for m in months):
                continue
        unique[o.digest(p)] = p
    return [unique[k] for k in sorted(unique)]


def _intent(request, revision, scoped=False):
    o.require(type(request) is dict and request.get('op')=='query'
              and request.get('revision',revision)==revision, 'invalid approved intent')
    plan = {k:v for k,v in request.items() if k!='revision'}
    if scoped and type(plan.get('measures')) is dict:
        plan['measures'] = {k:intent.measure(v) for k,v in plan['measures'].items()}
    # Conjunctive predicates commute. Keep exact types, filters, grain and ordered ranking clauses.
    if 'where' in plan:
        plan['where'] = _predicates(plan['where'],plan.get('months'))
    for k in ('where','order','group'):
        if plan.get(k)==[]:
            plan.pop(k)
    return o.digest(plan)


def _bind_task(grant,request):
    task = grant.get('task')
    o.require(type(task) is dict and all(type(task.get(k)) is str and task[k].strip()
              for k in ('id','subject','question')), 'host must bind an independent task and subject')
    scoped = 'reading' in grant
    o.require(_intent(task.get('request'),grant['revision'],scoped)==_intent(request,grant['revision'],scoped),
              'request differs from the authorized business intent')
    return o.digest(task)


def _verify_paths(nodes, name, frames, model, month, grant, packets):
    """An upstream review is inherited. A separate dimension must cover its own path."""
    seen,proof = {},{}
    missing = {n for item in o.population_review(model['form']) for n in item['nodes']}
    def walk(key):
        if key not in nodes:
            return False
        if key in seen:
            return seen[key]
        n = nodes[key]
        o.require(key not in missing, 'explicit receipt population required for this path')
        parents = [walk(p) for p in n['depends']]
        covered = all(parents)
        if 'independent' in n:
            anchor = n['independent']
            o.require(o.digest(frames[key])==model['results'][month][key], 'independent input changed')
            proof[anchor] = _reconcile(anchor,n['grain'],frames[key],month,grant,packets)
            covered = True
        seen[key] = covered
        return covered
    o.require(walk(name) and proof, 'uncovered business data path; map an independent checkpoint')
    return proof


def review_lineage(form, nodes, docs, grant, month, trace):
    """A host may tighten a published rule. Neither a request nor an article can approve itself."""
    policy = grant.get('requires', {})
    checks = grant.get('attestations', {})
    o.require(type(policy) is dict and policy.keys() <= nodes.keys(), 'unknown grant evidence policy')
    o.require(type(checks) is dict, 'expected host attestations')
    inherited = {}
    for name,n in nodes.items():
        must = set()
        for parent in n['depends']:
            must.update(inherited.get(parent, ()))
        for rules in (n.get('requires',{}), o.requirements(form,n,policy.get(name,{}))):
            for ref,kind in rules.items():
                sid = trace[name]['parameters'][ref[1:]]['source'] if ref.startswith(':') else ref
                must.add((sid,kind))
        inherited[name] = must
    for name,fact in trace.items():
        proof = {}
        for sid in fact['sources']:
            doc = docs[sid]
            kind = o.source_kind(doc)
            needs = {level for source,level in inherited[name] if source==sid}
            if 'binding' in doc:
                first = month+'-01'
                last = month+'-%02d'%calendar.monthrange(*map(int,month.split('-')))[1]
                if any((low and low>first) or (high and high<last) for low,high in doc['binding']['dates']):
                    fact['review_gap'] = 'source does not cover the entire month '+sid
                    break
            record = checks.get(sid)
            if reviewed(form,grant) and (kind=='unclassified' or kind=='manual' and
                    (not needs or any(p['source']==sid for p in fact['parameters'].values()))):
                fact['review_gap'] = 'a formal result requires reviewed evidence for '+sid
                break
            if kind=='unclassified' and not needs and record is None:
                proof[sid] = dict(kind=kind,attested=False)
                continue
            # Only an individually approved statement can support a 'confirmed' task.
            # Documents, policies and original receipts have distinct roles.
            supported = {'confirmed'}
            if kind in ('original','policy','document'):
                supported.update((kind,'document'))
            valid = (kind not in ('unclassified','inference') and needs<=supported
                     and type(record) is dict and record.get('kind')==kind
                     and record.get('digest')==o.digest(doc)
                     and type(record.get('months')) is list and month in record['months']
                     and type(record.get('reference')) is str and record['reference'].strip()
                     and ('expires' not in record or o.number(record['expires']) and time.time()<record['expires']))
            if not valid:
                fact['review_gap'] = ('evidence review required for '+sid+' ('+kind+'), need '+
                                      ', '.join(sorted(needs or {'host verification'})))
                break
            proof[sid] = dict(kind=kind,attested=True,review=o.digest(record))
        fact['proof'] = proof


def provenance(model, month, key, articles, traces):
    """Only the host can decide what is currently published and readable."""
    if key in model['holds'][month]:
        return dict(available=False,reason='conflicting highest revision',sources=[],parameters={})
    fact = traces[month][key]
    if not set(fact['sources'])<=articles:
        return dict(available=False,reason='required knowledge unavailable',sources=[],parameters={})
    if 'review_gap' in fact:
        return dict(available=False,reason=fact['review_gap'],sources=[],parameters={})
    return dict(available=True,**fact)


def _answer(model,assets,grant,q,packets,*,release=False):
    o.verify(model,assets)
    form = model['form']
    nodes = o.plan(form,assets)
    rev = model['revision']
    o.require(grant['project']==form['project'] and grant['revision']==rev and grant['enabled'] is True
              and o.number(grant['expires']) and time.time()<grant['expires'],'inactive, expired or mismatched grant')
    o.require(type(q)==dict and q.get('revision',rev)==rev,'wrong model version')
    permitted = set(grant['nodes'])
    o.require(permitted<=nodes.keys() and set(grant['months'])<=set(model['months']),'unknown grant scope')
    tables = o.items(assets['objects'])
    docs = o.items(assets['documents'])
    raw = set(grant.get('tables',[]))
    withdrawn = set(grant.get('withdrawn',[]))
    articles = set(grant.get('documents',[]))-withdrawn
    o.require(raw<=tables.keys() and articles<=docs.keys() and withdrawn<=docs.keys(),'unavailable source')
    base = dict(ok=True,project=form['project'],revision=rev,snapshot=model['schema']['snapshot'])
    what = q['op']
    strict = reviewed(form,grant)
    if strict:
        o.require(not raw,'reviewed delivery cannot grant raw tables')
        o.require(what in ('catalog','document','query','finalize'), 'reviewed delivery requires finalize')
    if what=='finalize':
        o.require(strict and set(q)<={'op','revision','request','receipt'} and
                  type(q.get('request')) is dict and q['request'].get('op')=='query',
                  'only staged queries can be finalized')
        fresh = _answer(model,assets,grant,q['request'],packets,release=True)
        o.require(q.get('receipt')==fresh['receipt'],'stale or unrelated result; stage again')
        return dict(fresh,state='final',citations={m:e['sources'] for m,e in fresh['evidence'].items()})
    if what=='validate':
        o.require(set(q)<={'op','request','citations','receipt','revision','claims'} and
                  type(q.get('request')) is dict and q['request'].get('op')=='query','only query receipts can be verified')
        fresh = _answer(model,assets,grant,q['request'],packets)
        o.require(fresh['receipt']==q.get('receipt'), 'stale result, rerun query')
        expected = {m:sorted(x['sources']) for m,x in fresh['evidence'].items()}
        o.require(q.get('citations')==expected,'explanation sources differ from current monthly evidence')
        if 'claims' in q or any(r['attested'] for e in fresh['evidence'].values() for r in e['proof'].values()):
            o.require(q.get('claims')==fresh['claims'],'explanation evidence kinds differ from current review')
        return dict(base,receipt=fresh['receipt'],evidence=fresh['evidence'])
    if what in ('document','data'):
        o.require(set(q)<={'op','id','revision'},'unsupported source scope')
        key = q['id']
        o.require(key in (articles if what=='document' else raw),'source not granted')
        if what=='document':
            return dict(base,document=docs[key])
        o.require(set(grant['months'])==set(model['months']),'raw access needs whole approved snapshot')
        return dict(base,table=tables[key])
    traces = {m:o.lineage(form,m) for m in grant['months']}
    for m,trace in traces.items():
        review_lineage(form,nodes,docs,grant,m,trace)
    if what=='catalog':
        o.require(set(q)<={'op','revision'},'unsupported catalog scope')
        records = []
        populations = o.populations(form)
        for key,n in nodes.items():
            if key not in permitted:
                continue
            r = {k:n[k] for k in ('id','name','description','fields','grain','depends','measures') if k in n}
            r['availability'] = {m:provenance(model,m,key,articles,traces) for m in traces}
            r['sources'] = sorted({s for f in r['availability'].values() for s in f['sources']})
            r['depends'] = [k for k in r['depends'] if k in permitted|raw]
            if populations[key]:
                r['population'] = sorted(set(populations[key].values()))
            if strict:
                r['delivery'] = 'reviewed'
                r['independent_check'] = 'required at query and finalization'
            if 'assurance' in form:
                r['concepts'] = [dict(c) for c in form['assurance']['concepts'] if c['node']==key]
                if 'intent' in form['assurance']:
                    visible = {v for c in r['concepts'] for k in ('groups','filters') for v in c[k]}
                    r['dimensions'] = {k:d for k,d in form['assurance']['intent']['dimensions'].items() if k in visible}
            records.append(r)
        allowed_docs = [dict(a,kind=o.source_kind(docs[a['id']])) for a in model['schema']['articles'] if a['id'] in articles]
        return dict(base,title=assets['title'],nodes=records,months=grant['months'],documents=allowed_docs,
                    tables=[r for r in model['schema']['objects'] if r['id'] in raw],
                    relations=[r for r in assets['relations'] if {r['left'],r['right']}<=raw],
                    entities={k:v for k,v in form.get('entities',{}).items() if k in raw},
                    links=[{k:v for k,v in e.items() if k!='combine'} for e in form.get('links',[])
                           if {e['left'],e['right']}<=permitted],
                    gaps=form.get('gaps',[]),notes=form.get('notes',''))
    o.require(what=='query' and q['node'] in permitted,'unknown or ungranted capability')
    key = q['node']
    months = q['months']
    o.require(type(months) is list and months and len(months)==len(set(months)) and set(months)<=set(grant['months']),
              'invalid period or insufficient permission')
    if strict:
        if 'intent' in form.get('assurance',{}) and grant.get('contract')==model.get('calibration'):
            intent.check_binding(grant)
        task = _bind_task(grant,q)
        concepts = _business_check(model,grant,q)
    frames,parents,evidence = {},{},{}
    role = None
    if 'join' in q:
        edge = o.items(form.get('links',[]))[q['join']]
        o.require(edge['left']==key and edge['right'] in permitted,'join is not granted')
        if strict:
            o.check_link_population(o.populations(form),edge)
        right = nodes[edge['right']]
        role = (dict(edge,measures=right.get('measures',{})),parents)
    for m in months:
        sources,parameters,proof,checks = set(),{},{},{}
        def get(name):
            f = provenance(model,m,name,articles,traces)
            o.require(f['available'],name+' '+m+' '+f.get('reason','')+'; refresh or request an adjudicated release')
            sources.update(f['sources'])
            parameters.update(f['parameters'])
            proof.update(f['proof'])
            parts = o.materialize(form,assets,m,name)
            frame = parts[name]
            if strict:
                checks.update(_verify_paths(nodes,name,parts,model,m,grant,packets))
            o.require(o.digest(frame)==model['results'][m][name] and frame['sources']==f['sources'],'computed result differs from approved release')
            return frame
        frame = get(key)
        if role:
            parents[m] = get(edge['right'])
            frame = o.linked(frame,parents[m],edge)
        frames[m] = frame
        evidence[m] = dict(sources=sorted(sources),parameters=parameters,proof=proof,
                           versions={s:docs[s]['version'] for s in sorted(sources)})
        if strict:
            evidence[m]['independent'] = checks
    response = project(frames,q,role=role,policy=nodes[key].get('measures',{}))
    source_grain = nodes[key]['grain']
    if response.get('scope')=='matched_parent':
        source_grain = [edge['id']+'_'+k for k in right['grain']]
    grain = q.get('group',[]) if q.get('measures') else ['period']+source_grain
    result = dict(base,**response,node=key,months=months,grain=grain,source_grain=source_grain,evidence=evidence)
    result['claims'] = {m:{sid:r['kind'] for sid,r in e['proof'].items()} for m,e in evidence.items()}
    if strict:
        if concepts:
            result['concepts'] = concepts
        result['task'] = task
        result['population'] = {n:sorted(set(v.values())) for n,v in o.populations(form).items()
                                if n==key or role and n==edge['right']}
        result['authorization'] = o.digest(grant)
        result['receipt'] = o.digest([q,result])
        if not release:
            return dict(base,state='staged',task=task,receipt=result['receipt'])
    else:
        result['receipt'] = o.digest([q,result])
    return result


def answer(model,assets,grant,q,packets=None):
    """The fifth argument is an independently read host input. HTTP clients cannot supply it."""
    return _answer(model,assets,grant,q,{} if packets is None else packets)


def final_answer(send, request):
    """Two trips to an authenticated host. Return only the server's final values and explanation fields."""
    o.require(type(request) is dict and request.get('op')=='query','expected a query')
    staged = send(request)
    o.require(staged.get('ok') is True and staged.get('state')=='staged'
              and 'rows' not in staged and staged.get('receipt'), 'formal query was not staged')
    result = send(dict(op='finalize',request=request,receipt=staged['receipt'],revision=staged['revision']))
    o.require(result.get('ok') is True and result.get('state')=='final' and
              all(result[k]==staged[k] for k in ('project','revision','snapshot','task','receipt')) and
              result['node']==request['node'] and result['months']==request['months'],
              'result no longer matches the staged task')
    content = {k:v for k,v in result.items() if k not in ('receipt','state','citations')}
    o.require(o.digest([request,content])==staged['receipt'] and
              result['citations']=={m:e['sources'] for m,e in result['evidence'].items()},
              'answer or explanation differs from reviewed output')
    return {k:result[k] for k in ('project','revision','snapshot','task','receipt','node','months',
                                   'population','columns','rows','grain','citations','claims','evidence','concepts') if k in result}


def service(provider, token, audit=None):
    """One local trust scope per instance. The host, never the caller, supplies approvals."""
    o.require(isinstance(token,str) and token.isascii() and len(token)>=24,'long, unique host credential required')
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def send_json(self,code,r):
            payload = json.dumps(r,ensure_ascii=False,allow_nan=False).encode('utf8')
            self.send_response(code)
            self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Cache-Control','no-store')
            self.send_header('Content-Length',str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        def do_POST(self):
            if self.path!='/v1' or self.headers.get('Origin') or not hmac.compare_digest(
                    self.headers.get('Authorization','').encode(),('Bearer '+token).encode()):
                return self.send_json(403,dict(ok=False,error='access denied'))
            try:
                size = int(self.headers.get('Content-Length',''))
                o.require(self.headers.get_content_type()=='application/json' and 0<size<=65536,'invalid JSON body')
                q = json.loads(self.rfile.read(size))
                before = provider()
                stamp = o.digest(before)
                result = answer(*before[:3],q,*before[3:])
                if audit:
                    audit(json.loads(json.dumps(q)),json.loads(json.dumps(result)))
                current = provider()
                o.require(o.digest(current)==stamp and time.time()<current[2]['expires'],'approval changed')
                for event in result.get('evidence',{}).values():
                    for records in event.get('independent',{}).values():
                        o.require(all(time.time()<r['expires'] for r in records),'independent evidence expired')
                    for sid,r in event['proof'].items():
                        if r['attested']:
                            review = current[2]['attestations'][sid]
                            o.require('expires' not in review or time.time()<review['expires'],
                                      'evidence review expired; refresh')
            except intent.Clarification as err:
                return self.send_json(422,dict(ok=False,error=str(err),clarify=err.field))
            except (ValueError, KeyError, TypeError, OSError, sqlite3.Error, IndexError, OverflowError, AttributeError, RecursionError) as err:
                why = str(err)[:240] if isinstance(err,ValueError) else 'invalid request or unavailable approved assets'
                return self.send_json(422,dict(ok=False,error=why))
            self.send_json(200,result)
    return HTTPServer(('127.0.0.1',0),Handler)


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for key in ('model','assets','grant'):
        p.add_argument(key)
    p.add_argument('--witnesses',help='host-only file of separately acquired, scoped independent records')
    a = p.parse_args()
    def load():
        context = tuple(o.read(f) for f in (a.model,a.assets,a.grant))
        return context+(o.read(a.witnesses),) if a.witnesses else context
    with service(load,os.environ.get('ONTOLOGY_TOKEN')) as server:
        print('http://127.0.0.1:'+str(server.server_port)+'/v1',flush=True)
        server.serve_forever()
