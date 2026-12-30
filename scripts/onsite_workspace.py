"""Customer work purposes and server-side turn receipts. No network, storage or authority here.

Call these functions only from the host. A digest binds material held in separate
customer registers. It does not authenticate the person or the source.
"""
from copy import deepcopy
import time
if __package__:
    from . import ontology as o, onsite_meaning as memory, onsite_purpose as purpose, onsite_focus as focus
else:
    import ontology as o, onsite_meaning as memory, onsite_purpose as purpose, onsite_focus as focus

if __package__:
    from . import onsite_decision as decisions, onsite_field as field, onsite_assignment as dispatch, onsite_custody as independent, onsite_job as job
else:
    import onsite_decision as decisions, onsite_field as field, onsite_assignment as dispatch, onsite_custody as independent, onsite_job as job

require = o.require
MODE = 'workbench'


def _text(value, limit=256):
    return type(value) is str and 0 < len(value.strip()) <= limit


def _fields(value, keys, reason):
    require(type(value) is dict and set(value)==set(keys.split()),reason)


def _current(record):
    require(record.get('enabled') is True and o.number(record.get('expires')) and time.time()<record['expires'],
            'refresh the authorized session or source item')


def validate(book):
    """No reference to a question or to the model-proposed work item."""
    routes=book['work']['routes']
    require(type(routes) is list and len(routes)<=64,'supply approved workbench routes or an empty list')
    uses={row['example']:row for row in book['work']['uses']}
    seen=set()
    for row in routes:
        _fields(row,'entry example roles months','give the original entry code, approved example, roles and months')
        require(_text(row['entry'],96) and _text(row['example']) and row['example'] in uses,
                'map an existing operation to a single approved use example')
        target=uses[row['example']]['concept']
        for field,valid in (('months',book['months']),('roles',{t['role'] for t in book['tasks']
                                    if t['concept']==target and 'hold' not in t})):
            values=row[field]
            require(type(values) is list and 0<len(values)<=120 and all(_text(v) and v in valid for v in values)
                    and len(set(values))==len(values),'check authorized '+field+' for '+row['entry'])
        for role in row['roles']:
            for month in row['months']:
                key=(row['entry'],role,month)
                require(key not in seen,'resolve overlapping entry purposes for '+row['entry'])
                seen.add(key)


def prepare(book,pin,register,current,catalog):
    """Host reads actual action descriptions from the customer's business system.
    Give the independent reviewer only the sheet and original evidence.
    """
    memory._registered(book,pin,register,current)
    require(book['work']['mode'] in (MODE,decisions.MODE,field.MODE,dispatch.MODE,independent.MODE,job.MODE),'use a commissioned workbench deployment')
    validate(book)
    require(type(catalog) is dict and len(catalog)<=64 and set(catalog)=={r['entry'] for r in book['work']['routes']},
            'supply the approved subset of original workbench operations')
    for code,src in catalog.items():
        _fields(src,'owner action excluded source','describe the owner, use, near miss and original record')
        require(all(_text(v,512) for v in src.values()) and src['action'].strip()!=src['excluded'].strip(),
                'supply a distinguishing pair of original uses for '+code)
    sheet=dict(operations=deepcopy(catalog),scenarios=[p['question'] for p in book['work']['probes']])
    return dict(sheet=sheet,basis=o.digest([book['project'],pin,current,sheet]))


def commission(book,pin,register,current,catalog,review,*,archive=None,custody=None,destinations=None):
    """Verify both sides of each real handoff against the customer's independent predictions."""
    prep=prepare(book,pin,register,current,catalog)
    _fields(review,'basis holder effects','obtain a current, separate customer review')
    require(review['basis']==prep['basis'] and _text(review['holder']) and type(review['effects']) is dict
            and set(review['effects'])==set(catalog),'review the actual operation set for this release')
    signatures=purpose._signature(book)
    routes=[]
    for row in book['work']['routes']:
        choices=[k for k,v in register['uses'].items() if v['example']==row['example']]
        require(len(choices)==1,'identify one confirmed example for the source operation')
        key=choices[0]
        effects=review['effects'][row['entry']]
        _fields(effects,'action excluded','predict both the decision and its near miss')
        signature=signatures[register['uses'][key]['concept']]
        require(effects['action']==signature and effects['excluded'] in signatures.values()
                and effects['excluded']!=signature,'the customer operation conflicts with the modeled use: '+row['entry'])
        routes.append(dict(entry=row['entry'],operation=o.digest(catalog[row['entry']]),use=key,roles=row['roles'],months=row['months']))
    cert=deepcopy(dict(project=book['project'],decision=pin,meaning=current,source=o.digest(catalog),
                         evidence=o.digest(review),routes=routes))
    mode=book['work']['mode']
    if mode == job.MODE:
        job.check_reader(custody)
    else:
        require(destinations is None, 'use connected mode for receiving fields')
    require(custody is None or mode in (independent.MODE,job.MODE),'use verified mode for independent customer originals')
    if mode in (field.MODE,dispatch.MODE,independent.MODE,job.MODE):
        cert['proof']=field.prove(book,pin,register,catalog,cert,archive)
        if mode in (independent.MODE,job.MODE):
            cert['proof']['custody']=independent.prove(book,register,catalog,cert,archive,custody)
        if mode == job.MODE:
            cert['proof']['destinations'] = job.prove(cert, archive, destinations)
    elif mode==decisions.MODE:
        cert['proof']=decisions.prove(book,pin,register,catalog,cert,archive)
    else:
        require(archive is None,'use decisions mode to require recipient proof')
    return cert


def _origin(session,event,cert):
    extra = ' assignment' if 'dispatchers' in cert.get('proof', {}) else ''
    _fields(session,'project session epoch subject role month key turn question item enabled expires'+extra,
            'load the authenticated workbench turn')
    _current(session)
    require(all(_text(session[k]) for k in ('session','epoch','subject','role','month','turn'))
            and session['project']==cert['project'] and _text(session['question'],4096)
            and (session['key'] is None or _text(session['key'],80) or type(session['key']) is int),
            'check the active project, caller, session and question')
    if session['item'] is None:
        require(event is None,'free questions cannot inherit an unselected action')
        return None
    require(_text(session['item']) and type(event) is dict,'reload the selected source work item')
    _fields(event,'project session epoch subject role month key item entry operation version enabled expires',
            'read an original work item with scope and version')
    _current(event)
    require(all(o.digest(session[k])==o.digest(event[k]) for k in ('project','session','epoch','subject','role','month','key','item'))
            and _text(event['version']) and _text(event['entry'],96),'the work item belongs to another scope')
    routes=[r for r in cert['routes'] if r['entry']==event['entry'] and session['role'] in r['roles']
            and session['month'] in r['months'] and event['operation']==r['operation']]
    require(len(routes)==1,'the selected operation is not commissioned for this role and month')
    return routes[0]['use']


def capture(cert,head,admission,session,event,reading,*,assignment=None,channel=None):
    """Before planning, save this receipt independently under the authenticated turn.
    Use explicit item=None for a free question. Missing selected events never become free.
    """
    require(type(cert) is dict and o.digest(cert)==head and type(admission) is dict and
            (cert.get('decision'),cert.get('meaning'),cert.get('project'))==
            (admission.get('decision'),admission.get('evidence'),admission.get('project'))
            and _text(admission.get('snapshot')),'obtain current purpose and deployment receipts')
    use=_origin(session,event,cert)
    if 'proof' in cert:
        require(type(reading) is dict,'obtain the independent readings')
        decisions.destination(session,cert,reading.get('destination'))
    _fields(reading,'span effects destination' if 'proof' in cert else 'span effects','use one original passage and neutral predictions')
    require(type(reading['effects']) is list and 1<=len(reading['effects'])<=12 and
            all(k in ('up','down','same','unknown') for k in reading['effects']),
            'supply the effects of the customer examples or unknown')
    quote=reading['span']
    if set(reading['effects'])=={'unknown'}:
        require(quote=='','do not invent support for an unknown reading')
    else:
        require(_text(quote) and len(quote.strip())>=2 and any(ch.isalpha() for ch in quote)
                and session['question'].count(quote)==1,'quote one original passage supporting the purpose')
    extra = {}
    if 'dispatchers' in cert.get('proof', {}):
        extra.update(assigned=dispatch.assigned(cert,session,assignment,_current),assignment=o.digest(assignment))
    else:
        require(assignment is None, 'use assignment mode to verify an upstream dispatch')
    if 'destinations' in cert.get('proof', {}):
        require(type(channel) is job.Channel, 'load the current workbench channel')
        extra['job'] = channel.capture(cert, session, admission['snapshot'])
    else:
        require(channel is None, 'recommission the receiving field history')
    return dict(head=head,session=o.digest(session),event=o.digest(event),snapshot=admission['snapshot'],
                use=use,reading=deepcopy(reading),**extra)


def provider(read_rule, read_workspace, *, custody=None, channel=None):
    """Adapt two host callbacks. Re-read the original server receipt and live state on every check.
    No query, task choice or client event goes into either callback.
    """
    def current():
        rule=deepcopy(read_rule())
        require(type(rule) is dict and 'workspace' not in rule and '_custody' not in rule and '_channel' not in rule,'obtain a clean server authorization')
        rule['workspace']=deepcopy(read_workspace())
        if channel is not None:
            require(type(channel) is job.Channel, 'load authenticated turn and form services')
            rule['_channel'] = channel
        if custody is not None:
            rule['_custody']=independent.Reader(custody)
        return rule
    return current


def verify(book,rule,month,concept,observed=None):
    packet=rule.get('workspace')
    mode=book['work']['mode']
    linked = mode in (dispatch.MODE,independent.MODE,job.MODE)
    _fields(packet,'certificate head session event receipt'+(' assignment' if linked else ''),'reload the original workbench receipt and current sources')
    require('origin_use' not in rule,'do not substitute a planner-selected legacy use')
    saved=packet['receipt']
    require(type(saved) is dict,'retrieve the saved pre-plan receipt')
    session=packet['session']
    now=capture(packet['certificate'],packet['head'],rule['admission'],session,packet['event'],saved.get('reading'),assignment=packet.get('assignment'),channel=rule.get('_channel'))
    require(o.digest(saved)==o.digest(now),'the source, session or deployment changed after intake')
    task=rule['task']
    require((session['turn'],session['subject'],session['question'],session['role'],session['month'])==
            (task['id'],task['subject'],task['question'],rule['role'],month)
            and o.digest(session['key'])==o.digest(rule.get('key')),'reopen this question for the active subject and period')
    use=saved['use']
    register=rule['meanings']
    require((mode == job.MODE) == ('job' in now), 'recommission the live field binding')
    if mode == job.MODE:
        job.check_reader(getattr(rule.get('_custody'), 'read', None))
        job.check(now, register, month, concept, packet['event'], packet['assignment'])
    require(linked == ('assigned' in now), 'reload the matching assignment certificate')
    if linked and now['assigned'] is not None:
        original = now['assigned']
        require(original in register['uses'] and month not in register['retired'].get(original, []),
                'renew the assigned purpose for this period')
        require(use in (None, original), 'selected work differs from dispatch; reopen the assigned operation')
        require(register['uses'][original]['concept'] == concept,
                'compare the proposed purpose with the original dispatch')
    if use is not None:
        require(use in register['uses'] and month not in register['retired'].get(use,[]),
                'the approved operation has been withdrawn for this month')
        require(register['uses'][use]['concept']==concept,'the selected workbench operation serves another purpose')
    read=saved['reading']
    effects=read['effects']
    require(len(effects)==len(book['work']['probes']),'refresh the current purpose scenarios')
    strong=mode in (decisions.MODE,field.MODE,dispatch.MODE,independent.MODE,job.MODE)
    if mode in (field.MODE,dispatch.MODE,independent.MODE,job.MODE):
        witness=packet['certificate'].get('proof',{}).get('execution')
        require(type(witness) is str and len(witness)==64,'recommission actual downstream execution')
    require(('proof' in packet['certificate'])==strong,'recommission the required original decisions')
    if mode in (independent.MODE,job.MODE):
        independent.verify(book,rule,month,concept)
    else:
        require('_custody' not in rule and 'custody' not in packet['certificate'].get('proof',{}),
                'use verified mode for independent customer originals')
    options=[]
    overlap=False
    signal='unknown'
    if any(v!='unknown' for v in effects):
        raw=session['question']
        quote=read['span']
        start=raw.index(quote)
        end=start+len(quote)
        marks=rule['focus']['marks']
        for kind in ('aside','rejected'):
            for text in marks[kind]:
                i=raw.index(text)
                if not (end<=i or start>=i+len(text)):
                    require(strong,'independent readers disagree about the active purpose')
                    overlap=True
        options=[k for k,v in purpose._signature(book).items() if all(
            a=='unknown' or a==b for a,b in zip(effects,v))]
        require(strong or (options and concept in options),'the customer example contradicts this business purpose')
        signal='distinct' if len(options)==1 else 'partial'
    result=dict(channel='entry' if use else 'free',operation=use,observation=signal,receipt=o.digest(saved))

    if mode == job.MODE:
        result['channel'] = now['job']['kind']
        result['operation'] = now['job']['use'] or now['assigned']
    if linked:
        result['assigned'] = now['assigned']
    if strong:
        result['decision']=decisions.evaluate(book,rule,month,concept,options,overlap,observed)
    return result
