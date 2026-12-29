"""Commission a one-fact distinction. The host never derives an observation from a plan."""
from copy import deepcopy
import time
import re

if __package__:
    from . import ontology as o, ontology_intent as intent, onsite_integrity as integrity
else:
    import ontology as o, ontology_intent as intent, onsite_integrity as integrity

require = o.require


def _signature(book):
    spec = book['form']['assurance']
    vectors = {c['id']: [] for c in spec['concepts']}
    for probe in book['work']['probes']:
        base = spec['trials'][probe['trial']]['expected']
        for cid in vectors:
            a, b = base[cid], probe['expected'][cid]
            vectors[cid].append('up' if b > a else 'down' if b < a else 'same')
    return vectors


def validate(book, assets):
    """Each probe reuses an already checked input; change one non-key field, then actually recalculate."""
    if __package__:
        from . import onsite
    else:
        import onsite
    cases = book['work']['probes']
    require(type(cases) is list and 1 <= len(cases) <= 12, 'use 1 to 12 independent one-fact examples')
    spec = book['form']['assurance']
    concepts = set(o.items(spec['concepts']))
    tabs = o.items(assets['objects'])
    docs = o.items(assets['documents'])
    owners = {}
    for concept, labels in vocabulary(book).items():
        for word in labels:
            key=intent.norm(word)
            require(key and owners.setdefault(key,concept)==concept,
                    'one phrase identifies different business outcomes: '+word)
    seen = set()
    words = set()
    require(all(isinstance(term,str) and len(intent.norm(term))>=2
                for terms in book['work']['cues'].values() for term in terms),'empty business discriminator')
    for i, p in enumerate(cases):
        why = 'work probe '+str(i+1)
        require(type(p) is dict and set(p)=={'trial','table','column','row','to','question','source','quote','expected'}
                and type(p['trial']) is int and 0 <= p['trial'] < len(spec['trials'])
                and type(p['table']) is str and p['table'] in tabs, why+' needs a trial and table')
        tab = tabs[p['table']]
        base = spec['trials'][p['trial']]
        rows = base['rows'][tab['id']]
        require(p['column'] in tab['columns'] and p['column'] != tab.get('key')
                and type(p['row']) is int and 0 <= p['row'] < len(rows)
                and set(base['expected']) == concepts and type(p['expected']) is dict
                and set(p['expected']) == concepts and all(o.number(v) for v in p['expected'].values()),
                why+' needs the same subjects and both expected results for every meaning')
        doc = p['source']
        require(type(doc) is str and doc in book['sources'] and doc in docs
                and docs[doc]['month'] <= base['month']
                and type(p['quote']) is str and 4 <= len(p['quote'].strip()) <= 512
                and p['quote'] in docs[doc]['text'], why+' needs a current supporting passage')
        require(type(p['question']) is str and 6 <= len(p['question'].strip()) <= 400
                and intent.norm(p['question']) not in words, why+' needs a distinct, neutral event description')
        words.add(intent.norm(p['question']))
        ix = tab['columns'].index(p['column'])
        val = p['to']
        require((o.number(val) or type(val) is str and 0 < len(val) <= 256)
                and rows[p['row']][ix] != val, why+' must change one observed fact')
        require(type(rows[p['row']][ix]) is type(val) or
                o.number(rows[p['row']][ix]) and o.number(val), why+' must retain the source type')
        sample = deepcopy(base)
        sample['rows'][tab['id']][p['row']][ix] = val
        tag = o.digest([base['month'],base['rows'],sample['rows']])
        require(tag not in seen, why+' repeats the same change')
        seen.add(tag)
        after = dict(assets, objects=[dict(v, rows=sample['rows'][v['id']]) for v in assets['objects']])
        require(not o.inspect(after)['gaps'], why+' breaks a relationship')
        if 'integrity' in book:
            integrity.require_valid(after,book['integrity'])
        require(onsite._values(book['form'], assets, sample) == p['expected'],
                why+' differs from the independently expected change; check the mapping and effective period')
    codes = list(zip(*_signature(book).values()))
    require(all(len(set(code))>1 for code in codes) and
            len(set(zip(*codes)))==len(concepts),
            'change a distinguishing fact; two business purposes have the same response')


def vocabulary(book):
    return {c['id']: sorted(set(c['terms']+book['work']['cues'][c['id']]))
            for c in book['form']['assurance']['concepts']}


def challenge(book, question):
    """Safe, operator-reviewed probe text only. No selected metric, plan, approval, SQL or ledger."""
    require(type(question) is str and 0 < len(question.strip()) <= 4096, 'one bounded user goal required')
    raw = intent.norm(question)
    terms = {intent.norm(word) for words in vocabulary(book).values() for word in words}
    matched = [term for term in terms if term in raw]
    if matched:
        residue = raw
        for term in sorted(matched,key=lambda s:(-len(s),s)):
            residue = residue.replace(term, '＊')
        if not re.search('扣掉|扣除|拿掉|撇开|剔|排除|去掉|减掉|改算|只算|除去|之外|以外|除外|不用|不计|不算|不含|不要算|别算|不包括|不看|不带|别计|改成|只要其中|改为',residue):
            return None
    return dict(question=question, scenarios=[p['question'] for p in book['work']['probes']])


def binding(book, pin, model, task):
    # The host computes this before a plan exists. Neither proposal nor approval is an input.
    return o.digest([book['project'],pin,model['revision'],model['schema']['snapshot'],
                     task['id'],task['subject'],task['question'],challenge(book,task['question'])])


def check(book, pin, model, rule, concept, direct):
    """Inspect independent observations supplied through the trusted host only.
    An ambiguous response cannot approve one candidate just because numbers agree.
    """
    task = rule['task']
    raw = task['question']
    token = binding(book,pin,model,task)
    packet = rule.get('observation')
    if not direct or challenge(book,task['question']) is not None:
        require(packet is not None, 'no business distinction; obtain an independent reading of the event')
    if packet is None:
        return dict(method='literal',binding=token)
    require(type(packet) is dict and set(packet)=={'binding','expires','effects'} and
            packet['binding']==token and o.number(packet['expires']) and time.time()<packet['expires'],
            'stale purpose observation; refresh against the current question and release')
    effects = packet['effects']
    probes = book['work']['probes']
    require(type(effects) is list and len(effects)==len(probes),'missing business observation')
    options = _signature(book)
    for i, effect in enumerate(effects):
        require(type(effect) is dict and set(effect)=={'span','effect'} and
                effect['effect'] in ('up','same','down','unknown') and type(effect['span']) is str,
                'provide a signed direction or unknown')
        if effect['effect']=='unknown':
            continue
        span = effect['span']
        require(2<=len(span.strip())<=128 and span in raw and
                any(ch.isalpha() for ch in span), 'quote the original words supporting the event distinction')
        options = {k:v for k,v in options.items() if v[i]==effect['effect']}
    require(list(options)==[concept], 'event response does not identify this business purpose; compare the alternatives')
    return dict(method='change',binding=token,observation=o.digest(packet))


def amend(book, patch, touched, months):
    """Allow only changed expectations in scope. Preserve its original question and event."""
    replacements = patch.get('probe_expected', [])
    require(type(replacements) is list and len(replacements)<=12,'invalid probe replacements')
    history = {}
    for item in replacements:
        probes = book.get('work',{}).get('probes',[])
        require(type(item) is dict and set(item)=={'index','expected'} and type(item['index']) is int
                and 0<=item['index']<len(probes) and str(item['index']) not in history,'invalid repeated probe')
        p = probes[item['index']]
        trial = book['form']['assurance']['trials'][p['trial']]
        require(trial['month'] in months and type(item['expected']) is dict and item['expected']
                and set(item['expected']) <= set(touched), 'probe outside the affected scope')
        history[str(item['index'])] = deepcopy(p['expected'])
        p['expected'].update(item['expected'])
    return history


def refresh(book,patch,changed):
    probes=book.get('work',{}).get('probes',[])
    required={i for i,p in enumerate(probes) if changed and p['source']==patch['source']}
    reviews=patch.get('probe_review', [])
    require(type(reviews) is list and len(reviews)==len(required),
            'review the current passage for each affected business probe: '+str(sorted(required)))
    audit=[]
    for item in reviews:
        require(type(item) is dict and set(item)=={'index','quote','reason'} and
                type(item['index']) is int and item['index'] in required and
                type(item['quote']) is str and type(item['reason']) is str and
                0<len(item['reason'].strip())<=512,'identify the updated original and the reason it applies')
        i=item['index']
        required.remove(i)
        audit.append(dict(item,prior=probes[i]['quote']))
        probes[i]['quote']=item['quote']
    return audit
