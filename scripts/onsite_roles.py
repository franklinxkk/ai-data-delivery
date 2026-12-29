"""Private handoff controls. Never expose a privileged upstream response to a consumer."""
import copy
import time
import re
import unicodedata

if __package__:
    from . import ontology as o, ontology_api as api
else:
    import ontology as o, ontology_api as api

require = o.require


def _labels(values):
    require(type(values) is list and all(type(k) is str for k in values) and
            len(set(values)) == len(values), 'list distinct field names')
    return set(values)


def validate(form, tasks):
    """A recipe is a promise, not a grant. Preserve unsupported tasks as named holds."""
    require(type(tasks) is list and 0 < len(tasks) <= 256, 'name the work to be delivered')
    concepts = o.items(form['assurance']['concepts'])
    nodes = o.items(form['nodes'])
    for key, t in o.items(tasks).items():
        base = {'id','role','need'}
        require(all(type(t.get(k)) is str and 0 < len(t[k].strip()) <= 1000 for k in base),
                key+' needs a role and actual business request')
        if 'hold' in t:
            require(set(t)==base|{'hold','owner','next'} and
                    all(type(t[k]) is str and t[k].strip() for k in ('hold','owner','next')),
                    key+' needs the reason, owner and recovery')
            continue
        require(set(t) in (base|{'concept','group','filters'},base|{'concept','group','filters','lookup'})
                and t['concept'] in concepts, key+' needs an existing concept and explicit dimensions')
        c = concepts[t['concept']]
        n = nodes[c['node']]
        require(c['measure']!='detail' and _labels(t['group']) <= set(c['groups']) and
                _labels(t['filters']) <= set(c['filters']), key+' cannot deliver the requested grouping or filter')
        if 'lookup' in t:
            k=t['lookup']
            require(t['group']==[k] and n['grain']==[k] and not t['filters'] and
                    k not in c['filters'] and not form['assurance']['intent']['dimensions'][k]['values'],
                    key+' needs a single stable, group-only subject key')
    return tasks


def _resolve(book, rule, request):
    task = o.items(book.get('tasks',[])).get(rule['task_id'])
    require(task and 'hold' not in task and task['role']==rule['role'], 'task unavailable to this role')
    c = o.items(book['form']['assurance']['concepts'])[task['concept']]
    require(request.get('op')=='query' and request['node']==c['node'] and
            set(request)<={'op','node','measures','months','where','group','order'} and
            list(request.get('measures',{}).values())==[c['measure']] and
            request.get('group',[])==task['group'] and
            all(type(v) is list and len(v)==3 for v in request.get('where',[])) and
            sorted(p[0] for p in request.get('where',[]))==sorted(task['filters']),
            'request exceeds the delivered role task')
    return task


def serve(book, pin, assets, provider, send, request):
    """Host only. provider() reads the live, independently approved task. send is private."""
    require('work' not in book,'use onsite_work.serve for commissioned work')
    return _execute(book,pin,assets,provider,send,request)


def _execute(book, pin, assets, provider, send, request):
    if __package__:
        from . import onsite
    else:
        import onsite
    model=onsite.reopen(book,pin,assets)
    q=copy.deepcopy(request)
    rule=copy.deepcopy(provider())
    def current():
        require(type(rule) is dict and rule.get('enabled') is True and
                o.number(rule.get('expires')) and time.time()<rule['expires'] and
                rule.get('decision')==pin and rule.get('revision')==model['revision'] and
                o.digest(rule)==o.digest(provider()), 'authorization or current decision changed')
    current()
    task=_resolve(book,rule,q)
    approved=rule['task']
    require(all(type(approved.get(k)) is str and approved[k].strip() for k in ('id','subject','question'))
            and approved['request']==q and approved['subject']==rule['subject'],
            'missing original approved task or changed caller')
    if 'lookup' in task:
        k=task['lookup']
        target=rule['key']
        require(type(target) in (str,int) and re.fullmatch(r'[A-Za-z0-9_-]{1,80}',str(target))
                and len(q['months'])==1 and rule.get('private_group_authorized') is True,
                'need an authenticated key and private aggregation service')
        text=unicodedata.normalize('NFKC',approved['question'])
        terms=book['form']['assurance']['intent']['dimensions'][k]['terms']
        prefix='|'.join(re.escape(t) for t in sorted(terms,key=len,reverse=True))
        ids=re.findall('(?:'+prefix+r')\s*[:：#]?\s*([A-Za-z0-9_-]+)',text)
        require(ids==[str(target)], 'confirm the authorized subject against the original request')
    else:
        require('key' not in rule, 'scoped access cannot use an unrestricted task')

    def checked(body):
        current()
        return send(body)
    result=api.final_answer(checked,q)
    current()
    require(result['revision']==model['revision'] and result['project']==book['project'] and
            result['snapshot']==model['schema']['snapshot'] and result['task']==o.digest(approved)
            and result['concepts']==[task['concept']], 'mismatched deployment, task or business concept')
    # Do not forward raw evidence, counts, unfiltered rows or the upstream receipt.
    rows=result['rows']
    if 'lookup' in task:
        require(result['columns'][0]==k,'wrong key in grouped response')
        rows=[r for r in rows if type(r[0]) is type(target) and r[0]==target]
        require(len(rows)==1,'no unique authorized subject in this period')
    out={k:result[k] for k in ('project','revision','snapshot','columns','months','citations','claims','concepts')}
    out.update(rows=rows,task_id=task['id'],decision=pin)
    current()
    return out


def accept_tasks(book, pin, assets, cases, open_task):
    """One separately authorized context per observation. Missing tasks remain unverified."""
    require(type(cases) is list and len(cases)<=512,'split acceptance batches')
    tasks=o.items(book['tasks'])
    tested=[]
    for case in cases:
        require(set(case)=={'request','task_id','columns','rows','basis'} and
                case['task_id'] in tasks and type(case['basis']) is str and case['basis'].strip(),
                'supply role task, independent check source and expected output')
        provider,send=open_task(case['task_id'],copy.deepcopy(case['request']))
        out=serve(book,pin,assets,provider,send,case['request'])
        require(out['task_id']==case['task_id'] and
                o.digest([out['columns'],out['rows']])==o.digest([case['columns'],case['rows']]),
                'role acceptance mismatch for '+case['task_id'])
        tested.append(dict(task_id=case['task_id'],observation=o.digest(case),output=o.digest(out)))
    return dict(decision=pin,tested=tested,unverified=sorted(set(tasks)-{x['task_id'] for x in tested}))

