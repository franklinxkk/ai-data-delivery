"""Host-owned, versioned meaning records for commissioned work. No persistence or authority here."""
from copy import deepcopy
import re

if __package__:
    from . import ontology as o, ontology_intent as intent, onsite_purpose as purpose
else:
    import ontology as o, ontology_intent as intent, onsite_purpose as purpose

require = o.require
MODE = 'continuity'
FOCUS = 'focus'
WORKBENCH = 'workbench'
DECISIONS = 'decisions'
FIELD = 'field'
ASSIGNMENT = 'assignment'
VERIFIED = 'verified'
CONNECTED = 'connected'


def enabled(book):
    return book.get('work', {}).get('mode') in (MODE,FOCUS,WORKBENCH,DECISIONS,FIELD,ASSIGNMENT,VERIFIED,CONNECTED)


def _label(s, limit=96):
    require(type(s) is str and 0 < len(s.strip()) <= limit, 'missing or oversized meaning evidence')
    return intent.norm(s)


def _use(row, concepts):
    require(type(row) is dict and set(row)=={'concept','when','unless','example','contrast'} and
            type(row['concept']) is str and row['concept'] in concepts,
            'name the approved concept and give a use with a near miss')
    for k in ('when','unless'):
        require(type(row[k]) is list and (k=='unless' or row[k]) and len(row[k])<=6 and
                all(len(_label(w))>=2 for w in row[k]), 'use bounded distinguishing fragments')
    positive,negative=(_label(row[k],256) for k in ('example','contrast'))
    require(_matches(positive,row) and not _matches(negative,row),
            'use must match its example and exclude the counterexample')
    return o.digest([sorted(map(intent.norm,row['when'])),sorted(map(intent.norm,row['unless']))])


def _matches(text,row):
    return (all(intent.norm(w) in text for w in row['when']) and
            not any(intent.norm(w) in text for w in row['unless']))


def validate(book):
    uses=book['work'].get('uses')
    require(type(uses) is list and 1<=len(uses)<=64,'commission distinguishing business uses')
    ids=set(purpose.vocabulary(book))
    keys=[_use(row,ids) for row in uses]
    require(len(set(keys))==len(keys) and ids=={u['concept'] for u in uses},
            'cover both purposes without duplicate use rules')


def _check(book, pin):
    if __package__:
        from . import onsite
    else:
        import onsite
    onsite._pin(book,pin)
    require(enabled(book),'commission continuity before registering meanings')
    validate(book)


def _prior(book, previous, current):
    require((previous is None and current is None) or
            (type(previous) is dict and previous.get('project')==book['project'] and
             previous.get('format')==MODE and o.digest(previous)==current),
            'obtain the current customer register for this project')
    return deepcopy(previous) if previous else dict(words={},uses={},retired={},edits=[])


def prepare(book,pin,previous,current,changes=()):
    """Return a private draft and neutral reader material. Never send the draft to the reader."""
    _check(book,pin)
    prior=_prior(book,previous,current)
    vocab=purpose.vocabulary(book)
    months=book['months']
    words,uses,retired=prior['words'],prior['uses'],prior['retired']
    for row in book['work']['uses']:
        k=_use(row,vocab)
        require(k not in uses or uses[k]==row,'review a changed purpose before assigning it again')
        uses[k]=deepcopy(row)
    require(len(uses)<=128 and all(r['concept'] in vocab for r in uses.values()),
            'review inherited uses against the active concepts')
    for cid,terms in vocab.items():
        for word in terms:
            name=_label(word)
            w=words.setdefault(name,dict(word=word,targets={}))
            for month in months:
                require(w['targets'].setdefault(month,cid)==cid,
                        'remove conflicting or retired wording from the public catalog: '+word)
    # Edits are obtained only from a customer change record. No automatic cross-period rebinding.
    require(type(changes) in (list,tuple) and len(changes)<=64,'split the customer decisions')
    changed=set()
    reserved={intent.norm(w) for terms in vocab.values() for w in terms}
    for event in changes:
        if type(event) is dict and set(event)=={'retire','months','reason','source'}:
            k=event['retire']
            _label(event['source'],256)
            _label(event['reason'],512)
            require(type(k) is str and previous and k in previous['uses'] and
                    type(event['months']) is list and 0<len(event['months'])<=len(months),
                    'identify the registered use to retire')
            for month in event['months']:
                require(month in months and month not in retired.setdefault(k,[]),
                        'confirm the active period before retiring a use')
                retired[k].append(month)
            continue
        require(type(event) is dict and set(event)=={'word','months','before','after','reason','source'},
                'supply one scoped customer decision')
        word=event['word']
        key=_label(word)
        _label(event['reason'],512)
        _label(event['source'],256)
        before,after=event['before'],event['after']
        require(key not in reserved and len(key)>=2 and type(before) in (str,type(None)) and
                (after is None or type(after) is str and after in vocab) and before!=after and
                type(event['months']) is list and 0<len(event['months'])<=len(months),
                'remove the global label before changing its scope and confirm its new meaning')
        item=words.setdefault(key,dict(word=word,targets={}))
        for month in event['months']:
            require(month in months and (key,month) not in changed and
                    item['targets'].get(month)==before,'check the original owner and effective month')
            changed.add((key,month))
            item['targets'][month]=after
    require(len(words)<=512 and len(prior['edits'])+len(changes)<=512,'split the scope of the language register')
    draft=dict(format=MODE,project=book['project'],decision=pin,parent=current,words=words,uses=uses,retired=retired,
               edits=prior['edits']+deepcopy(list(changes)))
    # A distinct row per applicable meaning period. Keep retired periods explicitly closed.
    cards={}
    for row in words.values():
        for month,cid in row['targets'].items():
            if month not in months or cid is None:continue
            require(cid in vocab,'an inherited meaning lost its concept: '+row['word'])
            cards.setdefault(row['word'],[]).append(month)
    for key,use in uses.items():
        active=[m for m in months if m not in retired.get(key,[])]
        if not active:continue
        for k in ('example','contrast'):
            require(use[k] not in cards,'give each case an unambiguous standalone description')
            cards[use[k]]=active
    sheet=dict(items=cards,scenarios=[p['question'] for p in book['work']['probes']])
    return dict(draft=draft,sheet=sheet,basis=o.digest([draft,sheet]))


def seal(book,pin,assets,record,previous,current,changes=()):
    """Re-derive the draft, then check the independently predicted changes. This is not a write."""
    if __package__:
        from . import onsite
    else:
        import onsite
    prepared=prepare(book,pin,previous,current,changes)
    draft=prepared['draft']
    require(type(record) is dict and set(record)=={'basis','holder','effects'} and
            record['basis']==prepared['basis'] and type(record['effects']) is dict and
            set(record['effects'])==set(prepared['sheet']['items']),'obtain independent evidence on this draft')
    _label(record['holder'],128)
    onsite.reopen(book,pin,assets)
    purpose.validate(book,assets)
    vectors=purpose._signature(book)
    effects=record['effects']
    for text,periods in prepared['sheet']['items'].items():
        require(type(effects[text]) is dict and set(effects[text])==set(periods),'confirm the applicable months')
    for row in draft['words'].values():
        for m,cid in row['targets'].items():
            if cid and m in book['months']:
                require(effects[row['word']][m]==vectors[cid],'check the inherited meaning in '+m+' for '+row['word'])
    for key,use in draft['uses'].items():
        for m in book['months']:
            if m in draft['retired'].get(key,[]):continue
            actual=effects[use['example']][m]
            rival=effects[use['contrast']][m]
            require(actual==vectors[use['concept']] and rival in vectors.values() and rival!=actual,
                    'verify both sides of the customer purpose: '+use['example'])
    return dict(draft,evidence=o.digest(record),holder=record['holder'])


def _registered(book,pin,register,current):
    _check(book,pin)
    require(enabled(book) and type(register) is dict and register.get('project')==book['project']
            and register.get('decision')==pin and register.get('format')==MODE
            and type(register.get('evidence')) is str and re.fullmatch('[a-f0-9]{64}',register['evidence'])
            and o.digest(register)==current,'reopen the independently registered current meanings')


def admit(book,pin,assets,register,current):
    """Same decision, new snapshot. Caller reads the head from separate current customer storage."""
    if __package__:
        from . import onsite
    else:
        import onsite
    _registered(book,pin,register,current)
    model=onsite.reopen(book,pin,assets)
    return dict(project=book['project'],decision=pin,revision=model['revision'],
                snapshot=model['schema']['snapshot'],evidence=current)


def guide(book,pin,register,current,role,month):
    """Project for an already authorized role and month. The host still filters actual tasks."""
    _registered(book,pin,register,current)
    allowed={t['concept'] for t in book['tasks'] if t['role']==role and 'hold' not in t}
    require(allowed and month in book['months'],'select an authorized role and supported month')
    return {row['word']:row['targets'][month] for row in register['words'].values()
            if row['targets'].get(month) in allowed}


def inspect(register,raw,month):
    """No proposed metric, computed result, approval, plan or reader vote is an input."""
    text=intent.norm(raw)
    scopes=[]
    for word,row in register['words'].items():
        if month not in row['targets']:continue
        for match in re.finditer(re.escape(word),text):
            scopes.append((*match.span(),row['targets'][month]))
            require(len(scopes)<=128,'split the business question')
    claims=set()
    for i,j,cid in scopes:
        if any(a<=i and b>=j and (a,b)!=(i,j) for a,b,_ in scopes):continue
        require(cid is not None,'retired business meaning in '+month+'; obtain current wording')
        require(intent._polarity(text,i,j)=='=','review the excluded business meaning')
        claims.add(cid)
    uses=[]
    for key,row in register['uses'].items():
        if not _matches(text,row):continue
        require(month not in register['retired'].get(key,[]),'the stated use has been retired for this period')
        for w in row['when']:
            word=intent.norm(w)
            i=text.index(word)
            require(intent._polarity(text,i,i+len(word))=='=' and
                    not text[:i].endswith(('不是给','不要给','非用于','不用于','不为','不按','别按')),
                    'verify the excluded purpose against the original request')
        uses.append(key)
        claims.add(row['concept'])
    require(len(claims)<=1,'separate conflicting business purposes')
    return dict(owner=next(iter(claims),None),uses=uses,word=bool(scopes))


def verify(book,pin,rule,month,concept):
    register=rule.get('meanings')
    current=rule.get('meaning_head')
    _registered(book,pin,register,current)
    require(rule['admission']['evidence']==current,'refresh the admission after a meaning change')
    if book['work']['mode'] in (FOCUS,WORKBENCH,DECISIONS,FIELD,ASSIGNMENT,VERIFIED,CONNECTED):
        if __package__:
            from . import onsite_focus
        else:
            import onsite_focus
        observation=onsite_focus.verify(book,rule,month,concept)
    else:
        observation=inspect(register,rule['task']['question'],month)
    # A consumer-selected workflow field, if present, arrives from the host.
    # It must be bound before planning, never inferred from proposed SQL or a task choice.
    if book['work']['mode'] in (WORKBENCH,DECISIONS,FIELD,ASSIGNMENT,VERIFIED,CONNECTED):
        if __package__:
            from . import onsite_workspace
        else:
            import onsite_workspace
        observation['workbench']=onsite_workspace.verify(book,rule,month,concept,observation)
    if 'origin_use' in rule:
        import time
        use=rule['origin_use']
        require(type(use) is dict and set(use)=={'use','binding','expires'} and
                type(use['use']) is str and use['use'] in register['uses'] and
                o.number(use['expires']) and time.time()<use['expires'] and
                month not in register['retired'].get(use['use'],[]) and
                use['binding']==origin_binding(current,rule['admission']['snapshot'],rule['task'],rule['role'],month,use['use']),
                'refresh the originating work item before serving it')
        require(register['uses'][use['use']]['concept']==concept,
                'the customer workflow requires a different business purpose')
        observation['origin']=use['use']
    require(observation['owner'] in (None,concept),
            'the original purpose conflicts with the approved metric; check its business use')
    return dict(head=current,**observation)


def origin_binding(current,snapshot,task,role,month,use):
    return o.digest([current,snapshot,task['subject'],task['id'],task['question'],role,month,use])
