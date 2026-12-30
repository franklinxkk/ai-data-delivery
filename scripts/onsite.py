"""Commission a dated ontology from a customer snapshot. No credentials, network or approvals."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile

if __package__:
    from . import ontology as o, ontology_api as api, onsite_integrity as integrity, onsite_roles as roles
    from .onsite_assets import collect
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import ontology as o, ontology_api as api, onsite_integrity as integrity, onsite_roles as roles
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


def _contract(a, form, checks=()):
    used = {x for n in form['nodes'] for x in n['depends']}
    used.update(c[k] for c in checks for k in ('parent','child'))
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
    schema, sources = _contract(assets, book['form'], book.get('integrity',()))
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


def _build(book, a, *, commissioning=False):
    f = book['form']
    if 'integrity' in book:
        integrity.require_valid(a,book['integrity'])
    if 'tasks' in book:
        roles.validate(f,book['tasks'])
    if "work" in book:
        if __package__:
            from . import onsite_work
        else:
            import onsite_work
        onsite_work.validate(book,a)
    months = _scope(book['months'], book['holds'])
    require(months, 'no supported period; keep the investigation open until evidence is available')
    model = o.publish(f, a, months, book.get('previous'))
    if 'probes' in book.get('work', {}) and (commissioning or not onsite_work.acceptance.enabled(book)):
        onsite_work.purpose.validate(book,a)
    dims = f['assurance']['intent']['dimensions']
    for m in months:
        frames = o.materialize(f, a, m)
        for c in f['assurance']['concepts']:
            if c['node'] not in frames:
                continue  # isolated receipt conflicts remain explicit model holds
            frame = frames[c['node']]
            for key in (set(c['filters']) | set(c['groups'])) - {'period'}:
                ix = frame['columns'].index(key)
                # An explicitly open, group-only grain key is not a closed category.
                if (key in c['groups'] and key not in c['filters'] and
                        key in o.items(f['nodes'])[c['node']]['grain'] and not dims[key]['values']):
                    require(all(type(r[ix]) is int or type(r[ix]) is str and r[ix].strip()
                                for r in frame['rows']), 'invalid grouping key '+key)
                    continue
                require(all(r[ix] in dims[key]['values'] for r in frame['rows']),
                        f"{m} {c['node']}.{key} has missing or unregistered values; verify the dictionary")
    return model


def propose(assets, form, months, holds=None, *, tasks=None, checks=None, work=None):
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
    if checks is not None:
        integrity.require_valid(a,checks)
    schema, sources = _contract(a, f, checks or ())
    book = dict(format=FORMAT, project=a['project'], months=months, holds=copy.deepcopy(holds if holds is not None else []),
                schema=schema, sources=sources, form=f, changes=[])
    if work is not None:
        book['work']=copy.deepcopy(work)
    if tasks is not None:
        book['tasks']=copy.deepcopy(tasks)
    if checks is not None:
        book['integrity']=copy.deepcopy(checks)
    model = _build(book, a, commissioning=True)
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
    require(type(patch) is dict and fields <= patch.keys() <= fields|{'replacements','policy_cell','mapping_fix','probe_expected','probe_review'},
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
    prior_probes = {}
    refreshed = []
    if 'probes' in next_book.get('work',{}) or 'probe_expected' in patch or 'probe_review' in patch:
        if __package__:
            from . import onsite_purpose
        else:
            import onsite_purpose
        refreshed = onsite_purpose.refresh(next_book,patch,changed_source)
        prior_probes = onsite_purpose.amend(next_book,patch,touched,months)
    next_book['previous'] = pin
    next_book['schema'], next_book['sources'] = _contract(a,f,book.get('integrity',()))
    model = _build(next_book, a, commissioning=True)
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
    if 'tasks' in book:
        changed=next_book['changes'][-1]
        if refreshed:
            changed['reviewedProbes']=refreshed
        if prior_probes:
            changed['previousProbes']=prior_probes
        changed['retest']=[r['id'] for r in book['tasks'] if r.get('concept') in touched]
        changed['reattest']=[r['id'] for r in book['tasks'] if 'concept' in r and
            any(o.items(spec['concepts'])[r['concept']]['node'] in names
                for names in changed['reviewSourceUse'].values())]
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
    extra={k:book[k] for k in ('tasks','integrity','work') if k in book}
    return dict(project=book['project'],decision=fingerprint(book),revision=model['revision'],**extra,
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
        lines.append('- '+_text(' / '.join(h['months'])+'　'+h['issue'].rstrip('。')+'。'+h['owner']+'负责，'+h['next']))
    if report.get('tasks'):
        lines.extend(['','## 按角色交接',''])
        for t in report['tasks']:
            state=('暂停，'+t['hold']+'。由'+t['owner']+'负责，'+t['next']) if 'hold' in t else (
                '待授权验收，'+t['concept']+'　'+('仅限已授权的单个主体' if 'lookup' in t else
                '按'+ '、'.join(t['group'])+'分组' if t['group'] else '合计')+
                ('，按'+'、'.join(t['filters'])+'筛选' if t['filters'] else ''))
            lines.append('- '+_text(t['id']+'　'+t['role']+'　'+t['need']+'　'+state))
    if 'work' in report:
        lines.extend(['','## 业务事实与核对范围'])
        if report['work'].get('mode') in ('verified','connected'):
            lines.append('由原件保管方按项目、业务用途和月份核对独立办理明细及共同上游。交付前回读，撤回或同源时停止受影响的工作。')
        if report['work'].get('mode') in ('verified','connected','assignment'):
            lines.append('按客户原话核对每个筛选值。宿主独立核实原始派单，入口与派单不符时保留原问，重新选定并验权。')
        if report['work'].get('mode') in ('field','assignment','verified','connected'):
            lines.append('用现场说法核对分组，按月对照原始批次、收件决定和执行记录。选错工作项时保留原问，重新选定并验权。')
        if report['work'].get('mode') in ('workbench','decisions','field','assignment','verified','connected'):
            lines.append('先按原始工作项核用途。自由提问不继承入口。独立判断业务事实改变时用户所问的量会怎样变化。')
            for row in report['work']['routes']:
                lines.append('- '+_text(row['entry']+'　'+row['example']+'　'+'、'.join(row['roles'])+'　'+'、'.join(row['months'])))
        if report['work'].get('mode') in ('focus','workbench','decisions','field','assignment','verified','connected'):
            lines.append('接手时由独立读者从原话标出背景、排除目标和分列范围。核实当前目标，保留授权、时间和原始证据。')
        if report['work'].get('mode') in ('continuity','focus','workbench','decisions','field','assignment','verified','connected'):
            lines.append('由客户独立保管用语记录和当前登记指纹。按月份核对继承、撤销和改绑，换批重取凭证。')
            for use in report['work']['uses']:
                lines.append('- '+_text(use['concept']+'　适用例　'+use['example']+'　反例　'+use['contrast']))
        if report['work'].get('mode')=='acceptance':
            lines.append('交接前核对独立词义验收与当前数据登记。在线复核只读原问和授权目录。')
        for fact in report['work']['facts']:
            lines.append('- '+_text(fact['id']+'　'+fact['owner']+'核全册身份与状态。仅按'+
                '、'.join(fact['include'])+'的'+fact['time']+'归期。另核'+
                '、'.join(fact['outside'])+'，不推断发生时间。'))
        for probe in report['work'].get('probes',[]):
            lines.append('- '+_text('对照事实　'+probe['question']+'　核对原文　'+probe['quote']))
        for concept,terms in report['work']['cues'].items():
            lines.append('- '+_text(concept+'　与相近口径核对　'+'、'.join(terms)))
    if report.get('integrity'):
        lines.extend(['','## 本快照内的完整性核对',''])
        for c in report['integrity']:
            lines.append('- '+_text(c['parent']+'.'+c['count']+' 逐键核对 '+c['child']+'.'+c['foreign_key']+
                ('，另核金额或数量合计' if 'sum' in c else '')+'。同源核对不能证明原件独立。'))
    else:
        lines.extend(['','尚未登记逐键完整性对账。请检查是否漏导及能否取得独立原件。'])
    lines.extend(['','## 各月能交付什么','','|月份|口径|本地结果|依赖的参数与依据|',
                  '|---|---|---|---|'])
    for row in report['scope']:
        state = ('停算，向凭证方核对同版冲突' if row['status']=='hold' else
                 '已算，较建档有变化' if row['changed'] else '已试算')
        basis = '，'.join([k+'='+str(v) for k,v in row['rules'].items()]+row['sources'])
        lines.append('|'+ '|'.join(map(_text,[row['month'],row['title'],state,basis]))+'|')
    for change in report['changes']:
        if 'retest' in change:
            lines.append('需重测任务　'+_text('、'.join(change['retest']) or '未映射')+
                         '　需重核依据　'+_text('、'.join(change['reattest']) or '未映射'))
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
    for key in ('articles','form','holds','book','pin','patch','tasks','checks','work'):
        ap.add_argument('--'+key)
    ap.add_argument('--months',nargs='+')
    args = ap.parse_args(argv)
    action = args.operation
    needed = dict(survey=set(),draft={'form','months'},correct={'book','pin','patch'},
                  reopen={'book','pin'})[action]
    given = {k for k,v in vars(args).items() if v is not None}-{'operation','assets','output','articles'}
    require(needed<=given<=needed|({'holds','tasks','checks','work'} if action=='draft' else
                                   {'checks'} if action=='survey' else set()),
            'check required inputs and remove unrelated options for '+action)
    target = args.output
    require(target.parent.is_dir() and not target.exists() and not target.is_symlink(),
            'choose a new directory inside an existing authorized parent')
    for key in ('tasks','checks','holds','work'):
        require(getattr(args,key) is None or getattr(args,key).strip(), 'provide a file for --'+key)
    a, inventory = collect(read(args.assets), read(args.articles) if args.articles else None)
    checks=read(args.checks) if args.checks else None
    if not inventory['blockers']:
        inventory['candidate_relations']=integrity.candidates(a)
        if args.checks:
            inventory['integrity']=integrity.validate(a,checks)
    if action!='survey':
        require(not inventory['blockers'], 'resolve intake blockers '+str(inventory['blockers'][:3]))
        if action=='draft':
            tasks=read(args.tasks) if args.tasks else None
            holds=read(args.holds) if args.holds else None
            for key,value in [('tasks',tasks),('checks',checks),('holds',holds)]:
                require(not getattr(args,key) or type(value) is list,'--'+key+' expects a JSON array')
            book = propose(a, read(args.form), args.months, holds,tasks=tasks,checks=checks,work=read(args.work) if args.work else None)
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
        state=dict(blockers=len(inventory['blockers']),gaps=len(inventory['gaps']))
        if args.checks:
            state['integrity_ok']=inventory.get('integrity',{}).get('ok',False)
        print(json.dumps(state))
    else:
        print(json.dumps(dict(stage=action,decision=fingerprint(book),months=model['months'],
                              grant=False,consumer_verified=False)))


if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError,TypeError,IndexError,KeyError,RecursionError,OverflowError) as error:
        sys.exit('onsite: '+str(error)[:800])
