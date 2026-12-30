"""Host-only verification of actual recipient decisions against a sealed rehearsal batch."""
if __package__:
    from . import ontology as o, ontology_intent as intent, onsite, onsite_focus as focus
else:
    import ontology as o, ontology_intent as intent, onsite, onsite_focus as focus

require = o.require
MODE = 'decisions'


def _fields(obj, names):
    require(type(obj) is dict and set(obj)==set(names.split()),'check the original decision fields')


def _name(value):
    return type(value) is str and 0<len(value)<=256 and value==value.strip()


def _custody(receipt, project, original):
    _fields(receipt,'project holder roots digest')
    roots=receipt['roots']
    require(receipt['project']==project and _name(receipt['holder']) and type(roots) is list and
            0<len(roots)<=32 and all(_name(s) for s in roots) and receipt['digest']==o.digest(original),
            'reconcile the independent register with its original')
    return {intent.norm(s) for s in roots}


def prove(book,pin,register,catalog,certificate,archive):
    """The host supplies originals and independently retrieved custody records.
    An archived batch is reusable across live refreshes under the same confirmed policy.
    No statement computed from the tested model counts as a recipient record.
    """
    _fields(archive,'assets batch orders record')
    a=archive['assets']
    orders=archive['orders']
    project=book['project']
    require(type(orders) is list and len(orders)<=768 and type(a) is dict and a.get('project')==project,
            'retrieve the original batch and signed recipient decisions')
    left=_custody(archive['batch'],project,a)
    right=_custody(archive['record'],project,orders)
    require(left.isdisjoint(right) and intent.norm(archive['batch']['holder'])!=intent.norm(archive['record']['holder']),
            'look for a recipient action independent of the calculation source')
    model=onsite.reopen(book,pin,a)
    form=model['form']
    claimed={}
    for route in certificate['routes']:
        use=route['use']
        for month in route['months']:
            k=route['entry'],month
            target=register['uses'][use]['concept']
            require(month not in register['retired'].get(use,[]) and claimed.setdefault(k,target)==target,
                    'separate conflicting recipient decisions or retired uses')
    ids=set()
    checked=set()
    refs={}
    values={}
    titles=[]
    for row in orders:
        _fields(row,'id entry owner source month amount caption terms')
        require(all(_name(row[k]) for k in ('id','entry','owner','source','month','caption')) and
                o.number(row['amount']) and row['id'] not in ids,'obtain a unique original order and numeric amount')
        ids.add(row['id'])
        code,month=row['entry'],row['month']
        name=code,month
        require(name in claimed and name not in checked and catalog[code]['owner']==row['owner']
                and catalog[code]['source']==row['source'],'check the operation, recipient, period and source version')
        checked.add(name)
        if month not in values:
            # Use the frozen engine; never substitute an acceptance prediction.
            trial=dict(month=month,rows={x['id']:x['rows'] for x in a['objects']},
                       expected={c['id']:None for c in form['assurance']['concepts']})
            values[month]=onsite._values(form,a,trial)
        matches=[cid for cid,n in values[month].items() if o.number(n) and n==row['amount']]
        require(matches==[claimed[name]],'recipient order '+row['id']+' does not uniquely support '+code+
                ' in '+month+'; obtain a distinguishing original batch')
        terms=row['terms']
        require(type(terms) is list and len(terms)<=8,'limit proof to distinctive wording on the original')
        for term in terms:
            require(_name(term) and 2<=len(term.strip())<=48 and row['caption'].count(term)==1
                    and any(ch.isalpha() for ch in term),'quote distinctive recipient wording verbatim')
            word=intent.norm(term)
            require((word in intent.norm(catalog[code]['action']) or word in intent.norm(catalog[code]['owner'])) and
                    all(word not in intent.norm(rec['action']) and word not in intent.norm(rec['owner'])
                        for other,rec in catalog.items() if other!=code),
                    'use only distinctive wording on the original operation and recipient decision')
            key=month,word
            cid=claimed[name]
            prior=register['words'].get(word,{}).get('targets',{})
            require(prior.get(month,cid)==cid and refs.setdefault(key,cid)==cid,
                    'resolve a retired or ambiguous recipient term')
            titles.append(dict(month=month,term=word,target=cid))
    require(checked==set(claimed),'supply a distinguishing recipient decision for each operation and month')
    return dict(batch=o.digest(archive['batch']),record=o.digest(archive['record']),terms=titles)


def destination(session,cert,value):
    """Separate blind reading of the intended recipient. Never derive it from the open page."""
    _fields(value,'entry span')
    entry,span=value['entry'],value['span']
    if entry is None:
        require(span=='','leave unknown recipient unquoted')
        return None
    require(_name(span) and len(span.strip())>=2 and any(c.isalpha() for c in span)
            and session['question'].count(span)==1 and _name(entry),'quote the requested recipient from the original')
    found=[r['use'] for r in cert['routes'] if r['entry']==entry and session['role'] in r['roles']
           and session['month'] in r['months']]
    require(len(found)==1,'verify the authorized recipient operation')
    return found[0]


def evaluate(book,rule,month,concept,options,overlap,observed):
    packet=rule['workspace']
    cert=packet['certificate']
    saved=packet['receipt']
    raw=packet['session']['question']
    marks=rule['focus']['marks']
    active='＊'.join(intent.norm(s) for k,s in focus._segments(raw,marks) if k in ('active','lists') and s.strip())
    literals=set()
    for record in cert['proof']['terms']:
        if record['month']!=month:continue
        w=record['term']
        # A phrase inside another expression or under negation is insufficient.
        if active.count(w)!=1:continue
        i=active.index(w)
        if intent._polarity(active,i,i+len(w))!='=':continue
        if any(x['month']==month and w!=x['term'] and w in x['term'] and x['term'] in active for x in cert['proof']['terms']):continue
        literals.add(record['target'])
    require(not literals or literals=={concept},'the requested decision conflicts with the signed recipient wording')
    require(observed['owner'] in (None,concept),'check the confirmed purpose in this question')
    anchored=bool(literals or observed['owner']==concept)
    target=saved['reading']['destination']
    route=destination(packet['session'],cert,target)
    if route and intent.norm(target['span']) not in active:route=None
    recipient=rule['meanings']['uses'][route]['concept'] if route else None
    scenario=options[0] if not overlap and len(options)==1 else None
    corroborated=recipient is not None and recipient==scenario
    if not anchored:
        require(not corroborated or recipient==concept,
                'recipient and independent business example both contradict this proposed use')
    # Only strong independent support can resolve a purpose-only third-review conflict.
    supported=anchored or (corroborated and recipient==concept)
    dissent=overlap or any(x is not None and x!=concept for x in (scenario,recipient))
    return dict(supported=supported,anchored=anchored,disputed=dissent,
                proof=o.digest(cert['proof']),reading=o.digest(saved['reading']))


def resolve_review(book,rule,goal,expected,validated):
    require(type(goal) is dict and set(goal)==set(expected) and
            all(o.digest(goal[k])==o.digest(v) for k,v in expected.items() if k not in ('task','concept')),
            'review the changed scope with an independent reader')
    tasks=o.items(book['tasks'])
    require(type(goal['task']) is str and goal['task'] in tasks,'unknown independent task')
    other=tasks[goal['task']]
    chosen=tasks[expected['task']]
    require(other['concept']==goal['concept'] and other['concept']!=expected['concept'] and
            'hold' not in other and all(other.get(k)==chosen.get(k) for k in ('role','lookup','group','filters')) and
            validated['workbench']['decision']['supported'],
            'independent purpose disagreement without supporting evidence')

