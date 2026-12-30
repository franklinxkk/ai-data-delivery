"""Host side field contracts. The approved work, original reading and source registers
come from trusted services, never the requester. No network, storage or credentials.
"""
import re
import time
import unicodedata
from copy import deepcopy

if __package__:
    from . import ontology as o, ontology_api as api, ontology_intent as intent, onsite_roles as roles, onsite_purpose as purpose, onsite_acceptance as acceptance, onsite_meaning as meaning
else:
    import ontology as o, ontology_api as api, ontology_intent as intent, onsite_roles as roles, onsite_purpose as purpose, onsite_acceptance as acceptance, onsite_meaning as meaning

require = o.require


def _labels(seq):
    require(type(seq) is list and 0 < len(seq) <= 64 and
            all(type(s) is str and s.strip() and len(s)<=96 for s in seq) and
            len(seq)==len(set(seq)), 'use distinct nonempty business labels')
    return set(seq)


def validate(book, assets):
    """Optional decision extension. State partitions describe actual lifecycle events."""
    w = book['work']
    spec = book['form']['assurance']
    concepts = o.items(spec['concepts'])
    tasks = book.get('tasks')
    require(tasks and type(w) is dict and (set(w) in ({'cues','facts'}, {'cues','facts','probes'}) or
            set(w)=={'cues','facts','probes','mode'} and w['mode']==acceptance.MODE or
            set(w)=={'cues','facts','probes','mode','uses'} and w['mode'] in (meaning.MODE,meaning.FOCUS) or
            set(w)=={'cues','facts','probes','mode','uses','routes'} and w['mode'] in (meaning.WORKBENCH,meaning.DECISIONS,meaning.FIELD,meaning.ASSIGNMENT,meaning.VERIFIED,meaning.CONNECTED)) and
            type(w['cues']) is dict and set(w['cues'])==set(concepts),
            'record role tasks and distinguishing language for each concept')
    if meaning.enabled(book):
        meaning.validate(book)
        if w['mode'] in (meaning.WORKBENCH,meaning.DECISIONS,meaning.FIELD,meaning.ASSIGNMENT,meaning.VERIFIED,meaning.CONNECTED):
            if __package__:
                from . import onsite_workspace
            else:
                import onsite_workspace
            onsite_workspace.validate(book)
    words = {}
    for name, terms in w['cues'].items():
        for term in _labels(terms):
            key = intent.norm(term)
            require(len(key)>=2 and key not in words,'distinguish the concepts with unique phrases')
            words[key]=name
        require(any(name in x.get('expected',{}) for x in spec['trials']),
                'need a discriminating example for '+name)
    facts = w['facts']
    tables = o.items(assets['objects'])
    require(type(facts) is list and 1<=len(facts)<=32, 'name the event registers')
    covered=set()
    for f in o.items(facts).values():
        require(set(f)=={'id','table','state','include','outside','time','concepts','owner'} and
                f['table'] in tables and type(f['owner']) is str and 0<len(f['owner'].strip())<=128,
                'name the source, scope and evidence owner')
        tab = tables[f['table']]
        keys = {tab.get('key'),f['state'],f['time']}
        require(len(keys)==3 and keys<=set(tab['columns']) and
                not _labels(f['include']).intersection(_labels(f['outside'])),
                'separate identity, state and actual event time; classify each state once')
        selected = _labels(f['concepts'])
        require(selected <= concepts.keys(), 'unknown affected concept')
        covered.update(selected)
    require(covered==set(concepts),'cover all concepts with applicable registers')


def _index(rows):
    require(type(rows) is list and len(rows)<=50000,'invalid source register size')
    records={}
    for row in rows:
        require(type(row) is list and len(row)==3,'expected key, status, event time')
        key,status,at=row
        require(type(key) in (int,str) and str(key).strip() and key not in records and
                type(status) is str,'invalid or duplicate register key')
        records[key]=(status,at)
    return records


def reconcile(fact, assets, rows, months):
    """Private diagnosis. Reconcile membership across the complete register. Never
    assign a cancellation to a month on the basis of a scheduled timestamp.
    """
    tab=o.items(assets['objects'])[fact['table']]
    idx=[tab['columns'].index(k) for k in (tab['key'],fact['state'],fact['time'])]
    primary=_index([[r[i] for i in idx] for r in tab['rows']])
    external=_index(rows)
    include=set(fact['include'])
    issues=[]
    for key in primary.keys() | external.keys():
        pair=[d.get(key) for d in (primary,external)]
        field=None
        if None in pair:
            field=tab['key']
        elif pair[0][0]!=pair[1][0] or pair[0][0] not in include.union(fact['outside']):
            field=fact['state']
        elif pair[0][0] in include:
            times=[p[1] for p in pair]
            if any(type(v) is not str or not re.fullmatch(r'\d{4}-(?:0[1-9]|1[0-2])-\d\d(?:[ T].*)?',v)
                   for v in times):
                field=fact['time']
            elif times[0]!=times[1] and any(v[:7] in months for v in times):
                field=fact['time']
        if field:
            issues.append(dict(key=key,field=field))
    return dict(ok=not issues,owner=fact['owner'],table=tab['id'],count=len(issues),
                issues=sorted(issues,key=lambda item:str(item['key']))[:20])


def _contrast(spec, cues, raw, concept):
    text=intent.norm(raw)
    hits=[]
    for name,terms in cues.items():
        for word in terms:
            key=intent.norm(word)
            for m in re.finditer(re.escape(key),text):
                hits.append((m.start(),m.end(),name))
                require(len(hits)<=128,'split the goals')
    for i,j,name in hits:
        if any(a<=i and b>=j and (a,b)!=(i,j) for a,b,_ in hits):
            continue
        require(name==concept and intent._polarity(text,i,j)=='=' and
                not text[:i].endswith(('不是','不要','不看','排除','不算','剔除','非','别算','不','未','去掉','没有','不按','无需','不包括')) and
                (not text[:i].endswith('别') or text[:i].endswith('分别')) and
                not text[j:].startswith(('不算','除外','不计','不要','排除')),
                'the commissioned business contrast conflicts with the proposed work')
    return bool(hits)


def _enumeration(text, dims, group, where, *, labels=(), reviewed=False, lists=()):
    """Only a full, contiguous, positive enumeration of the closed output domain.
    Partial lists, restrictions, additional values and exclusions remain literal.
    """
    for key in group:
        if key not in dims or any(pred[0]==key for pred in where):
            continue
        dim=dims[key]
        values=dim['values']
        if len(values)<2:
            continue
        spans=sorted(intent._mentions(text,values))
        if len(spans)!=len(values) or set(values)!={v for _,_,v in spans}:
            continue
        if re.search(r'不要|不算|排除|不含|剔除|除外|以外|不包括|除了|不看|不计|去掉|别算|非|只要总|合并|不分|任选|二选一',text):
            continue
        if not all(text[left[1]:right[0]] in ('和','、','与','及',',','跟')
                   for left,right in zip(spans,spans[1:])):
            continue
        i,j=spans[0][0],spans[-1][1]
        if (re.search(r'另(?:外|有|加)|再加|也要|外加|同时列|顺带|还有|补上|以及|加上',text)
                or re.match(r'和|、|与|或|跟|及|等|以外|之外',text[j:])
                or re.search(r'和$|、$|与$|或$|跟$|及$',text[:i])):
            continue
        marker = re.match('(?:各自|各|分别|分开|拆开|分列)',text[j:])
        relocate=None
        if not marker and labels:
            # Only an entire measured phrase may separate a list from its marker.
            # An additional item or restriction cannot be elided as part of the metric.
            for label in sorted({intent.norm(v) for v in labels}, key=lambda v:(-len(v),v)):
                if re.search('另|之外|排除|额外|加上|加算|剩余|其余|除外|、|和|以及|另算|以外',label) or label.startswith(('外','加','除','或','还','与','及')):
                    continue
                candidate = re.match(r'(的?'+re.escape(label)+r')(分别|各自|各有|各是|各为|各占|分列)',text[j:])
                if candidate:
                    marker = candidate
                    if candidate[2] in ('分别','各自'):
                        relocate = j+len(candidate[1])
                    break
        if (not marker and text[i:j] in lists
                and re.match(r'(?:,?(?:各|分别|分开|分列)|,?(?:在|这|的|按|从)[^。;!?]{0,40}(?:各|分别|逐|每|分列|分开))',text[j:])
                and not re.search('另|之外|追加|排除|不含|不计|以外|合在一起|加起来|只给总',text)):
            # A second reader identified the full literal list as the output grain.
            # The complete-domain, no-filter and no-exclusion guards still apply.
            marker=True
        if not marker and reviewed and text[i:j] in lists:
            # The host has separately read the list as an output grain.
            # Permit a dated description before the distribution marker, but
            # never delete it. Do not consume a third item or a new predicate.
            tail=acceptance._MONTH.sub('#',text[j:])
            marker=re.match(r'(?:,#|(?=[^,]))[^,。;!?、和及与或另加剔除不等+还有含补外再并只限也\d]{0,32}(?:各自|分别|各是|各有|分列)',tail)
        if not marker and reviewed:
            # An independently confirmed, complete enumeration remains scoped to
            # its field. Do not swallow another item or any intervening phrase.
            rest=text[j:]
            marker=re.match(r'[^,，、和及与或另加剔除不等+还有含补外再并]{1,12}(?:,按[^,，、和及与或另加剔除不]{1,16},[^,，、和及与或另加剔除不]{0,8})?(?:各自|分别|各占|各有)',rest)
            if marker and re.search(r'再|追加|同时列|只|限|除|均不|[0-9]',marker[0]):
                marker=None
        if not marker:
            continue
        if any(intent._polarity(text,a,b)!='=' for a,b,_ in spans):
            continue
        # Do not hide a term from a second dimension.
        if any(i<b and a<j for k,d in dims.items() if k!=key
               for a,b,_ in intent._mentions(text,d['values'])):
            continue
        if relocate is not None:
            text=text[:relocate]+text[relocate+2:]
        text=text[:i]+'按'+intent.norm(dim['terms'][0])+'分别'+text[j:]
    return text


def _single(text, target, terms):
    """A private grouping is never a request to give the caller a list of subjects."""
    target=str(target)
    require(re.fullmatch('[A-Za-z0-9_-]{1,80}',target),'invalid identifier')
    body=re.sub(r'(?:[12]\d{3}年)?(?:1[0-2]|0?[1-9]|[一二三四五六七八九十]{1,3})月|[12]\d{3}-(?:0[1-9]|1[0-2])', lambda match:'＊'*len(match[0]),text)
    body=re.sub('不要分组|不要拆分|不要拆开',lambda m:'＊'*len(m[0]),body)
    require(re.findall(r'[A-Za-z0-9_-]+',body)==[target] and
            not re.search('分别|清单|各自|另(?:一|外)|其他|其余|余下|剩下|排除|不含|除外|除去|除了|不要|不看|不是|剔|明细|不算|以外|逐个|逐单|不计|不包括|去掉|跳过|撇开|别算|非|之外|忽略|不取',body),
            'verify one unambiguous authorized object')
    prefix='|'.join(re.escape(t) for t in sorted(terms,key=len,reverse=True))
    if not re.search('(?:'+prefix+r')[:：#]?'+re.escape(target),body):
        # Suffix form is bounded by the authenticated key, not a search for any number.
        require(re.search(re.escape(target)+'(?:号)?(?:'+prefix+'|单|号)',body),
                'confirm the object reference')
        start=body.index(target)
        text=text[:start]+terms[0]+text[start:]
    return re.sub('不要分组|不要拆分|不要拆开|合在一起|合起来|加起来|只要总|只给总|一个总数|汇成一笔|只报总','合计',text)


def request(book, task_id, month, where, group):
    """Compile a permitted public goal. Client never submits a private grouping."""
    task=o.items(book['tasks'])[task_id]
    require('hold' not in task and type(month) is str and month in book['months'] and
            group==([] if 'lookup' in task else task['group']),'unsupported visible task grain or month')
    c=o.items(book['form']['assurance']['concepts'])[task['concept']]
    q=dict(op='query',node=c['node'],months=[month],measures={'v':c['measure']})
    if task['group']:
        q.update(group=task['group'],order=[[k,'asc'] for k in task['group']])
    require(type(where) is list, 'explicit filters required')
    if where:
        q['where']=where
    roles._resolve(book,{'task_id':task_id,'role':task['role']},q)
    return deepcopy(q)


def serve(book,pin,assets,provider,inputs,proposal):
    """provider() returns a current host rule. inputs() returns fresh grant,
    independent packets and externally registered lifecycle ledgers. Host only.
    """
    if __package__:
        from . import onsite
    else:
        import onsite
    require('work' in book,'commission a work contract first')
    model=onsite.reopen(book,pin,assets)
    rule=deepcopy(provider())
    require(type(proposal) is dict and set(proposal)=={'task','month','where','group'} |
            ({'key'} if 'key' in rule else set()) and proposal['task']==rule['task_id'],
            'unapproved work or fields')
    q=request(book,proposal['task'],proposal['month'],proposal['where'],proposal['group'])
    task=roles._resolve(book,rule,q)
    require(o.digest(rule['task']['request'])==o.digest(q),'approval differs from proposed work')
    concept=task['concept']
    spec=book['form']['assurance']
    dims=spec['intent']['dimensions']
    raw=rule['task']['question']
    commissioned=acceptance.enabled(book)
    enhanced='probes' in book['work']
    cues=book['work']['cues']
    if enhanced:
        cues=purpose.vocabulary(book)
    focused=book['work'].get('mode') in (meaning.FOCUS,meaning.WORKBENCH,meaning.DECISIONS,meaning.FIELD,meaning.ASSIGNMENT,meaning.VERIFIED,meaning.CONNECTED)
    direct=False if focused else _contrast(spec,cues,raw,concept)
    if commissioned:
        validated=acceptance.verify(book,pin,model,rule,proposal,concept)
    elif enhanced:
        validated=purpose.check(book,pin,model,rule,concept,direct)
    text=''.join(unicodedata.normalize('NFKC',raw).split())
    lists=()
    source=raw
    if focused:
        source=text=validated['purpose']['presentation']
        lists=validated['purpose']['lists']
    if commissioned:
        require(0<len(raw)<=4096,'split long business requests')
        text=acceptance.presentation(text,rule.get('key'),dims[task['lookup']]['terms'] if 'lookup' in task else [])
    api._calendar(api._canonical(text if commissioned else raw),q['months'],model['months'])
    if 'lookup' in task:
        require('key' in rule and type(proposal['key']) is type(rule['key']) and
                proposal['key']==rule['key'],'different authorized object')
        text=_single(text,rule['key'],dims[task['lookup']]['terms'])
    else:
        labels=list(cues[concept]) if enhanced else []
        if enhanced and validated['method']=='change':
            labels.extend(e['span'] for e in rule['observation']['effects'] if e['effect']!='unknown')
        text=_enumeration(intent.norm(text),dims,task['group'],proposal['where'],labels=labels,reviewed=commissioned,lists=lists)
    # A presentation transform may not erase a competing metric, filter, or explicit restriction.
    for c in spec['concepts']:
        for term in c['terms']:
            word=intent.norm(term)
            require(intent.norm(source).count(word)==intent.norm(text).count(word),
                    'overlapping metric and presentation terms')
    approved=dict(rule['task'],original=raw,question=text,decision=pin)
    def live():
        require(o.digest(rule)==o.digest(provider()),'current caller, approval or decision changed')
        if commissioned:
            require(acceptance.verify(book,pin,model,rule,proposal,concept)==validated,
                    'recheck the current interpretation and acceptance')
        elif enhanced:
            require(purpose.check(book,pin,model,rule,concept,direct)==validated,
                    'purpose observation changed before delivery')
        return dict(rule,task=approved)
    def send(body):
        grant,packets,ledgers=deepcopy(inputs())
        require(o.digest(grant['task'])==o.digest(rule['task']) and
                grant['revision']==model['revision'] and grant['project']==book['project'],
                'changed original or deployment')
        scope=intent.check_binding(grant)
        visible=proposal['group']
        expected=dict(concepts=[concept],months=q['months'],group=visible,where=proposal['where'],
                      shape='grouped' if visible else 'total')
        if 'lookup' in task:
            expected['key']=rule['key']
        require(o.digest(scope)==o.digest(expected),'visible scope differs from independent reading')
        for f in book['work']['facts']:
            if concept not in f['concepts']:
                continue
            ledger=ledgers.get(f['id'])
            require(ledger and rule.get('registers',{}).get(f['id'])==o.digest(ledger) and
                    ledger['snapshot']==model['schema']['snapshot'] and ledger['project']==book['project']
                    and ledger['fact']==f['id'] and ledger['complete'] is True and
                    ledger['decision']==pin and o.number(ledger['expires']) and time.time()<ledger['expires'],
                    'verify current independent lifecycle register')
            diagnosis=reconcile(f,assets,ledger['rows'],q['months'])
            require(diagnosis['ok'],'event membership differs; refer to the authorized evidence owner')
        grant['task']=approved
        physical=deepcopy(scope)
        if 'lookup' in task:
            # Check the original total as a total, before adapting the private execution grain.
            visible_q={k:v for k,v in q.items() if k not in ('group','order')}
            visible_grant=dict(grant,task=approved if commissioned else rule['task'])
            physical.pop('key')
            visible_grant['reading']=api.bind_reading(visible_grant,physical)
            api._business_check(model,visible_grant,visible_q)
            physical.update(group=task['group'],shape='grouped')
        grant['reading']=api.bind_reading(grant,physical)
        return api.answer(model,assets,grant,body,packets)
    result=roles._execute(book,pin,assets,live,send,q)
    result['original_task']=o.digest(rule['task'])
    if enhanced:
        if focused:
            validated=deepcopy(validated)
            validated['purpose'].pop('presentation')
            validated['purpose'].pop('lists')
        result['purpose']=dict(validated,concept=concept)
    return result


def accept(book,pin,assets,case_id,fetch,open_case):
    """Verify one commissioned task against a host-held disambiguating pair.
    The reference holder identifies the user question, the exact expected
    projection and its nearest incorrect alternative, independently of planning.
    """
    record=deepcopy(fetch(case_id))
    require(set(record)=={'id','subject','question','basis','decision','snapshot','task',
                          'proposal','columns','rows','alternative'} and record['id']==case_id and
            type(record['basis']) is str and record['basis'].strip() and record['decision']==pin and
            record['task']==record['proposal']['task'] and type(record['alternative']) is list
            and record['rows'] and o.digest(record['rows'])!=o.digest(record['alternative']),
            'use a current independent example that separates the two interpretations')
    provider,inputs=open_case(case_id)
    def checked():
        rule=provider()
        require(all(rule['task'][k]==record[k] for k in ('id','subject','question')) and
                o.digest(record)==o.digest(fetch(case_id)), 'acceptance record changed')
        return rule
    out=serve(book,pin,assets,checked,inputs,record['proposal'])
    require(out['snapshot']==record['snapshot'] and
            o.digest([out['columns'],out['rows']])==o.digest([record['columns'],record['rows']]),
            'final result differs from independently verified customer work')
    checked()
    return dict(id=case_id,task=record['task'],decision=pin,observation=o.digest(record),answer=o.digest(out))
