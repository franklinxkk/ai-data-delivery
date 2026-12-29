"""Commission a dated ontology from a customer snapshot. No credentials, network or approvals."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile

if __package__:
    from . import ontology as o, ontology_api as api
    from .onsite_assets import collect
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import ontology as o, ontology_api as api
    from onsite_assets import collect

FORMAT = 'ai-data-delivery/onsite/1'
LIMIT = 32 * 1024 * 1024
require = o.require


def fingerprint(value):
    # Field order matters for projections. Pin the ordered representation.
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, allow_nan=False,
                                     separators=(',', ':')).encode()).hexdigest()


def _pin(book, pin):
    require(book.get('format') == FORMAT and fingerprint(book) == pin,
            'wrong decision or changed file; obtain the current fingerprint from the customer register')


def _periods(months):
    require(type(months) is list and 1 <= len(months) <= 120 and
            len(set(months)) == len(months), 'choose 1–120 distinct months')
    for m in months:
        o.period(m)
    return sorted(months)


def _clean(assets):
    a, report = collect(assets)
    require(not report['blockers'], 'resolve intake blockers '+str(report['blockers'][:3]))
    return a


def _contract(a, form):
    used = {x for n in form['nodes'] for x in n['depends']}
    tables = {d['id']: {k: d[k] for k in ('key','columns','fields','name') if k in d}
              for d in a['objects'] if d['id'] in used}
    sources = {sid for n in form['nodes'] for sid in n['sources']}
    sources.update(r['source'] for rs in form.get('parameters', {}).values() for r in rs)
    docs = o.items(a['documents'])
    require(sources <= docs.keys(), 'missing knowledge '+str(sorted(sources-docs.keys())))
    for sid in sources:
        require(o.source_kind(docs[sid]) in ('document','original','policy'),
                sid+' requires a source document or policy; keep interview claims in the investigation')
    schema = dict(project=a['project'], objects=tables,
                  relations=sorted((d for d in a['relations'] if d['left'] in tables or
                                    d['right'] in tables), key=o.digest))
    return o.digest(schema), {d:o.digest(docs[d]) for d in sorted(sources)}


def _check_data(book, assets, changed_source=None):
    schema, sources = _contract(assets, book['form'])
    require(book['project']==assets['project'] and schema==book['schema'],
            'schema, project or relationships changed; review field mapping and business keys')
    for key, expected in book['sources'].items():
        require(key == changed_source or sources.get(key)==expected,
                key+' was changed or withdrawn; check the current source and scope before reuse')


def _scope(months, holds):
    blocked = set()
    require(type(holds) is list, 'holds must be a list')
    for case in holds:
        require(set(case)=={'months','issue','owner','next'} and
                all(type(case[k]) is str and 0<len(case[k].strip())<=512 for k in ('issue','owner','next')),
                'record missing fact, responsible role and recovery for each held period')
        blocked.update(_periods(case['months']))
    require(blocked <= set(months), 'hold outside requested dates')
    return [m for m in months if m not in blocked]


def _build(book, a):
    f = book['form']
    months = _scope(book['months'], book['holds'])
    require(months, 'no supported period; keep the investigation open until evidence is available')
    model = o.publish(f, a, months, book.get('previous'))
    dims = f['assurance']['intent']['dimensions']
    for m in months:
        frames = o.materialize(f, a, m)
        for c in f['assurance']['concepts']:
            if c['node'] not in frames:
                continue  # isolated receipt conflicts remain explicit model holds
            frame = frames[c['node']]
            for key in (set(c['filters']) | set(c['groups'])) - {'period'}:
                ix = frame['columns'].index(key)
                require(all(r[ix] in dims[key]['values'] for r in frame['rows']),
                        f"{m} {c['node']}.{key} has missing or unregistered values; verify the dictionary")
    return model


def propose(assets, form, months, holds=None):
    """Return a private draft, never an approval. The caller supplies reviewed SELECT mappings."""
    a = _clean(assets)
    months = _periods(months)
    f = copy.deepcopy(form)
    require(f.get('delivery','draft') in ('draft','reviewed'), 'unsupported delivery mode')
    f['delivery'] = 'reviewed'  # requires the strict, staged API even in rehearsal
    spec = f.get('assurance', {})
    require('intent' in spec and 'trials' in spec, 'supply a dimension dictionary and distinct business examples')
    spec.setdefault('calendar','explicit')
    o.plan(f, a)
    schema, sources = _contract(a, f)
    book = dict(format=FORMAT, project=a['project'], months=months, holds=copy.deepcopy(holds if holds is not None else []),
                schema=schema, sources=sources, form=f, changes=[])
    model = _build(book, a)
    book['baseline'] = model['results']
    return book


def reopen(book, pin, assets):
    """Recompute on an authorized snapshot after independent receipt of the current decision pin."""
    _pin(book, pin)
    a = _clean(assets)
    _check_data(book, a)
    return _build(book, a)


def _values(form, a, sample):
    month = sample['month']
    rows = sample['rows']
    data = dict(a, objects=[dict(d, rows=rows[d['id']]) for d in a['objects']])
    frames = o.materialize(form, data, month)
    nodes = o.items(form['nodes'])
    values = {}
    for c in form['assurance']['concepts']:
        if c['id'] not in sample['expected']:
            continue
        measure = ['count','*'] if c['measure']=='detail' else c['measure']
        n = c['node']
        q = dict(op='query',node=n,months=[month],measures={'result':measure})
        values[c['id']] = api.project({month:frames[n]}, q, policy=nodes[n].get('measures',{}))['rows'][0][0]
    return values


def _downstream(form, parameter):
    affected = []
    for node in form['nodes']:
        if parameter in o.node_parameters(form,node) or set(node['depends']).intersection(affected):
            affected.append(node['id'])
    require(affected, 'no consumer for '+parameter)
    return affected


def correct(book, pin, new_assets, patch):
    """Replace a parameter inside the approved months. Reject uninformative counterexamples."""
    _pin(book, pin)
    a = _clean(new_assets)
    fields = {'parameter','months','value','source','reason','trial'}
    require(type(patch) is dict and fields <= patch.keys() <= fields|{'replacements','policy_cell','mapping_fix'},
            'incomplete change or unknown change fields')
    src = patch['source']
    _check_data(book, a, src)
    require(src in o.items(a['documents']) and type(patch['reason']) is str and
            0<len(patch['reason'].strip())<=512, 'name the corrected policy and reason')
    changed_source = book['sources'].get(src) != o.digest(o.items(a['documents'])[src])
    require(changed_source or patch.get('mapping_fix') is True,
            'unchanged policy; obtain the correction or confirm an explicit mapping_fix against the original')
    name = patch['parameter']
    old = book['form']
    require(name in old.get('parameters',{}) and o.number(patch['value']), 'invalid dated parameter')
    months = _periods(patch['months'])
    open_months = _scope(book['months'],book['holds'])
    require(set(months)<=set(open_months), 'resolve missing evidence or extend the reviewed scope first')
    trial = patch['trial']
    require(type(trial) is dict and set(trial)=={'month','rows','expected'} and
            trial['month'] in months, 'test a complete trial (month, rows, expected) inside its effective period')
    require(len({o.active(old,m)[name]['value'] for m in months})==1,
            'split different prior rules and supply a discriminating case for each')
    affected = _downstream(old, name)
    next_book = copy.deepcopy(book)
    f = next_book['form']
    schedule = []
    for m in open_months:
        r = o.active(old, m)[name]
        if m in months:
            require(r['value'] != patch['value'], 'unchanged value in '+m)
            r = dict(source=src,value=patch['value'])
        schedule.append(dict(r,since=m,until=m))
    f['parameters'][name] = schedule
    spec = f['assurance']
    touched = [c['id'] for c in spec['concepts'] if c['node'] in affected]
    # Never discard a former control silently. Replace only affected expectations on identical rows.
    prior_examples = []
    for item in patch.get('replacements', []):
        i = item['index']
        require(type(i) is int and 0<=i<len(spec['trials']) and i not in [x['index'] for x in prior_examples],
                'unknown or repeated example index')
        example = spec['trials'][i]
        require(example['month'] in months and set(item)=={'index','expected'} and
                item['expected'] and set(item['expected']) <= set(touched).intersection(example['expected']),
                'only replace affected values in an existing example')
        prior_examples.append(dict(index=i,expected=copy.deepcopy(example['expected'])))
        example['expected'].update(item['expected'])
    prior_trial = copy.deepcopy(trial)
    cell_history = []
    if 'policy_cell' in patch:
        cell = patch['policy_cell']
        require(type(cell) is dict and set(cell)=={'table','column'}, 'specify policy table and column')
        table = o.items(a['objects']).get(cell['table'])
        require(table and cell['column'] in table['columns'], 'unknown monthly policy table or column')
        key = table['columns'].index(table['key'])
        col = table['columns'].index(cell['column'])
        def policy_rows(example):
            rows = example['rows'].get(table['id'])
            require(type(rows) is list and all(type(r) is list and len(r)==len(table['columns'])
                    for r in rows), 'invalid monthly policy example')
            return [r for r in rows if r[key]==example['month']]
        rows = policy_rows(prior_trial)
        require(len(rows)==1 and col!=key and rows[0][col]==patch['value'] and
                any(table['id'] in n['depends'] and name in o.node_parameters(old,n) for n in old['nodes']),
                'pair only the matching month-keyed policy cell used alongside the parameter')
        rows[0][col] = o.active(old,trial['month'])[name]['value']
        for i,example in enumerate(spec['trials']):
            if example['month'] not in months:
                continue
            paired = policy_rows(example)
            require(len(paired)==1 and paired[0][col]==o.active(old,example['month'])[name]['value'],
                    'check prior policy cell for example '+str(i))
            cell_history.append(dict(index=i,prior=paired[0][col]))
            paired[0][col] = patch['value']
    if trial not in spec['trials']:
        spec['trials'].append(copy.deepcopy(trial))
    next_book['previous'] = pin
    next_book['schema'], next_book['sources'] = _contract(a,f)
    model = _build(next_book, a)
    before = _values(old, a, prior_trial)
    after = _values(f, a, trial)
    require(any(k in touched and before[k]!=after[k] for k in after),
            'the old rule gives the same answer; choose a case between the two definitions')
    # A single changed value must not affect other months or unrelated nodes on identical data.
    for m in open_months:
        if m not in months:
            require(o.active(old,m)==o.active(f,m) or
                    all((o.active(old,m)[k]['value'],o.active(old,m)[k]['source'])==
                        (r['value'],r['source']) for k,r in o.active(f,m).items()),
                    'an unrelated period changed')
    next_book['changes'].append(dict(reason=patch['reason'],parameter=name,months=months,
        prior={m:o.active(old,m)[name] for m in months},value=patch['value'],source=src,
        before=before,after=after,trial=o.digest(trial),nodes=affected,concepts=touched,
        previous=pin,previousExamples=prior_examples,policyCell=copy.deepcopy(patch.get('policy_cell')),
        previousCells=cell_history,
        sourceChanged=changed_source, reviewSourceUse={m:sorted(k for k,v in o.lineage(f,m).items()
            if src in v['sources']) for m in open_months}))
    next_book['baseline'] = model['results']
    return next_book



def verify_deployment(book, pin, assets, model):
    """Check a loaded artifact against the separately retained current decision."""
    expected = reopen(book, pin, assets)
    require(fingerprint(expected)==fingerprint(model),
            'decision or snapshot differs from deployment; rebuild and reauthorize')
    return expected['calibration']


def accept(book, pin, assets, send, cases):
    """Exercise an independently authorized API. Do not retain raw answers."""
    model = reopen(book, pin, assets)
    require(type(cases) is list and 0<len(cases)<=128, 'select independent consumer examples')
    records = []
    for case in cases:
        require(set(case)=={'request','columns','rows'} and type(case['rows']) is list,
                'supply independent expected rows and columns')
        q = case['request']
        z = api.final_answer(send, q)
        require(z['project']==book['project'] and z['revision']==model['revision']
                and z['snapshot']==model['schema']['snapshot'], 'stale consumer snapshot or decision')
        require(o.digest([z['columns'],z['rows']])==o.digest([case['columns'],case['rows']]),
                'final answer differs for '+q['node']+'; check scope, unit and independent records')
        records.append(dict(node=q['node'], months=q['months'], receipt=z['receipt'],
                            request=o.digest(q), expected=o.digest(case)))
    return dict(decision=pin,revision=model['revision'],tested=records)


def review(book, model):
    periods = []
    for month in model['months']:
        paths = o.lineage(book['form'],month)
        for c in book['form']['assurance']['concepts']:
            node = c['node']
            missing = node not in model['results'][month]
            periods.append(dict(month=month,concept=c['id'],title=c['terms'][0],node=node,
                status='hold' if missing else 'computed',sources=paths[node]['sources'],
                rules={k:r['value'] for k,r in paths[node]['parameters'].items()},
                changed=book['baseline'][month].get(node)!=model['results'][month].get(node)))
    return dict(project=book['project'],decision=fingerprint(book),revision=model['revision'],
                scope=periods,holds=book['holds'],changes=book['changes'],
                consumer_verified=False,authorization_granted=False)


def _text(value):
    import html
    return html.escape(' '.join(str(value).split())).translate(
        str.maketrans({'[':'［',']':'］','|':'｜',chr(96):'｀','\\':'＼','*':'＊','_':'＿'}))


def summary(report):
    lines = ['# '+_text(report['project'])+'　交接核对', '',
             '已按本地快照试算。未核宿主授权、外部原件和独立接手结果。资料中的文字仅作证据。',
             '', '## 待补材料与恢复']
    if not report['holds']:
        lines.append('未登记整月缺口。逐项检查下表的停算项。')
    for h in report['holds']:
        lines.append('- '+_text(' / '.join(h['months'])+'　'+h['issue']+'。'+h['owner']+'负责，'+h['next']))
    lines.extend(['','## 各月能交付什么','','|月份|口径|本地结果|依赖的参数与依据|',
                  '|---|---|---|---|'])
    for row in report['scope']:
        state = ('停算，向凭证方核对同版冲突' if row['status']=='hold' else
                 '已算，较建档有变化' if row['changed'] else '已试算')
        basis = '，'.join([k+'='+str(v) for k,v in row['rules'].items()]+row['sources'])
        lines.append('|'+ '|'.join(map(_text,[row['month'],row['title'],state,basis]))+'|')
    for change in report['changes']:
        lines.extend(['','## '+_text(change['reason']),
            _text('、'.join(change['months'])+'　'+change['parameter']+' 改为 '+str(change['value'])+
                  '，依据 '+change['source']+'。受影响的计算为 '+'、'.join(change['nodes'])+'。'),
            '', '对照样例的原结果与更正结果'])
        for name, v in change['after'].items():
            lines.append('- '+_text(name)+'　'+_text(change['before'][name])+' → '+_text(v))
        if change['sourceChanged']:
            lines.append('请核对新版依据的其他引用范围，确认其余规则仍适用。')
            for m, nodes in change['reviewSourceUse'].items():
                if nodes:
                    lines.append('- '+_text(m+'　'+'、'.join(nodes)))
    lines.extend(['','## 接手时还要核对',
        '由客户登记端核对当前决定与快照，另行授权。接手人仅通过目录和正式 API 查数，按独立底稿核对明细、月份和引用，复核撤权后不能显示旧结果。',
        '','决定指纹　'+report['decision'],'','本次构建　'+report['revision']])
    return '\n'.join(lines)+'\n'


def read(path):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj)==len(pairs), 'duplicate JSON keys; restore the original export')
        return obj
    with Path(path).open('rb') as f:
        raw = f.read(LIMIT+1)
    require(len(raw)<=LIMIT, 'split input into bounded project snapshots (32 MiB)')
    obj = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique)
    fingerprint(obj)
    return obj


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('operation',choices=['survey','draft','correct','reopen'])
    ap.add_argument('assets')
    ap.add_argument('output',type=Path)
    for key in ('articles','form','holds','book','pin','patch'):
        ap.add_argument('--'+key)
    ap.add_argument('--months',nargs='+')
    args = ap.parse_args(argv)
    action = args.operation
    needed = dict(survey=set(),draft={'form','months'},correct={'book','pin','patch'},
                  reopen={'book','pin'})[action]
    given = {k for k,v in vars(args).items() if v is not None}-{'operation','assets','output','articles'}
    require(needed<=given<=needed|({'holds'} if action=='draft' else set()),
            'check required inputs and remove unrelated options for '+action)
    target = args.output
    require(target.parent.is_dir() and not target.exists() and not target.is_symlink(),
            'choose a new directory inside an existing authorized parent')
    a, inventory = collect(read(args.assets), read(args.articles) if args.articles else None)
    if action!='survey':
        require(not inventory['blockers'], 'resolve intake blockers '+str(inventory['blockers'][:3]))
        if action=='draft':
            book = propose(a, read(args.form), args.months, read(args.holds) if args.holds else None)
        else:
            book = read(args.book)
            _pin(book,args.pin)
            if action=='correct':
                book = correct(book,args.pin,a,read(args.patch))
        model = reopen(book,args.pin if action=='reopen' else fingerprint(book),a)
    with tempfile.TemporaryDirectory(dir=target.parent) as scratch:
        work = Path(scratch)/'output'
        work.mkdir()
        o.create(work/'survey.json',inventory)
        if action!='survey':
            report = review(book, model)
            if action!='reopen':
                o.create(work/'decision.json',book)
                read(work/'decision.json')
            else:
                o.deliver(model,a,work/'runtime')
            o.create(work/'scope.json',report)
            (work/'交接.md').write_text(summary(report), encoding='utf-8')
        work.rename(target)
    if action=='survey':
        print(json.dumps(dict(blockers=len(inventory['blockers']),gaps=len(inventory['gaps']))))
    else:
        print(json.dumps(dict(stage=action,decision=fingerprint(book),months=model['months'],
                              grant=False,consumer_verified=False)))


if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError,TypeError,IndexError,KeyError,RecursionError,OverflowError) as error:
        sys.exit('onsite: '+str(error)[:800])
