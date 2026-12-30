"""Optional field handoff. Separate offline meaning tests from live interpretation.

All records come from the host's private registers. A digest binds a record;
it never confers authority or proves independence.
"""
import re
import time

if __package__:
    from . import ontology as o, ontology_intent as intent, onsite_purpose as purpose, onsite_meaning as meaning
else:
    import ontology as o, ontology_intent as intent, onsite_purpose as purpose, onsite_meaning as meaning

require = o.require
MODE = 'acceptance'


def enabled(book):
    return book.get('work', {}).get('mode') in (MODE,meaning.MODE,meaning.FOCUS,meaning.WORKBENCH,meaning.DECISIONS,meaning.FIELD,meaning.ASSIGNMENT,meaning.VERIFIED,meaning.CONNECTED)


def worksheet(book):
    """Independent reader gets no candidate mappings, directions, queries or answer values."""
    require(enabled(book), 'choose acceptance mode before commissioning')
    words = sorted({w for seq in purpose.vocabulary(book).values() for w in seq})
    require(0 < len(words) <= 512, 'split the vocabulary for independent acceptance')
    items = book['work']['probes']
    return dict(words=words, scenarios=[p['question'] for p in items])


def reference(book, pin):
    """Changes of wording, declaration, sources or examples require fresh approval."""
    if __package__:
        from . import onsite
    else:
        import onsite
    onsite._pin(book, pin)
    return o.digest([pin, worksheet(book)])


def admit(book, pin, assets, record):
    """At deployment, compare customer-held, independently predicted responses.

    Authority for this operation and the issued receipt remains outside the client.
    """
    if __package__:
        from . import onsite
    else:
        import onsite
    require(not meaning.enabled(book),'use the current host meaning register')
    basis = reference(book, pin)
    require(type(record) is dict and set(record) == {'basis', 'holder', 'effects'} and
            record['basis'] == basis and type(record['holder']) is str and
            0 < len(record['holder'].strip()) <= 128 and type(record['effects']) is dict,
            'obtain independent acceptance against the current original and worksheet')
    model = onsite.reopen(book, pin, assets)
    purpose.validate(book, assets)
    vectors = purpose._signature(book)
    effects = record['effects']
    require(set(effects) == set(worksheet(book)['words']), 'resolve missing or unregistered phrases')
    for concept, words in purpose.vocabulary(book).items():
        for word in words:
            require(effects[word] == vectors[concept],
                    'meaning not independently established for '+word+'; check the term and original example')
    return dict(decision=pin, revision=model['revision'], project=book['project'],
                snapshot=model['schema']['snapshot'], evidence=o.digest(record))


def binding(book, pin, model, task, role):
    """Bind a fresh independent reading without using the proposed plan."""
    return o.digest([book['project'], pin, model['revision'], model['schema']['snapshot'],
                     task['subject'], task['id'], task['question'], role])


def verify(book, pin, model, rule, proposal, concept):
    accepted = rule.get('admission')
    require(type(accepted) is dict and set(accepted)=={'decision','project','revision','snapshot','evidence'}
            and accepted['decision']==pin and accepted['project']==book['project']
            and accepted['revision']==model['revision'] and accepted['snapshot']==model['schema']['snapshot']
            and type(accepted['evidence']) is str and re.fullmatch('[a-f0-9]{64}',accepted['evidence']),
            'no current host acceptance for this deployment')
    token = binding(book, pin, model, rule['task'], rule['role'])
    reading = rule.get('review')
    fields = {'binding','expires','goal'}
    if book['work']['mode'] in (meaning.VERIFIED,meaning.CONNECTED) and type(reading) is dict and 'exclusions' in reading:
        fields.add('exclusions')
    require(type(reading) is dict and set(reading)==fields
            and reading['binding']==token and o.number(reading['expires']) and time.time()<reading['expires'],
            'obtain the current independent interpretation from the host')
    expected=dict(proposal, concept=concept)
    dissent=o.digest(reading['goal'])!=o.digest(expected)
    require(not dissent or book['work']['mode'] in (meaning.DECISIONS,meaning.FIELD,meaning.ASSIGNMENT,meaning.VERIFIED,meaning.CONNECTED),
            'the independent interpretation disagrees with the requested work')
    result=dict(method='review',binding=token,acceptance=accepted['evidence'],review=o.digest(reading))
    if meaning.enabled(book):
        result['purpose']=meaning.verify(book,pin,rule,proposal['month'],concept)
        if dissent:
            if __package__:
                from . import onsite_decision
            else:
                import onsite_decision
            onsite_decision.resolve_review(book,rule,reading['goal'],expected,result['purpose'])
            result['resolved_purpose_difference']=True
    return result


# Presentation evidence only. No term-to-metric inference and no free-text rewrites by a planner.
_MONTH = re.compile(r'(?<![0-9])(?:[12]\d{3}年(?:1[0-2]|0?[1-9]|[一二三四五六七八九十]{1,3})月|[12]\d{3}-(?:0[1-9]|1[0-2])(?![0-9-]))')
_TOKEN = re.compile('[A-Za-z0-9_-]+')
_BINARY = re.compile(
    r'(?:请|给我|只|直接)?(?:能就|能|该留|算|是|符合)?'
    r'(?:返回|答|写|记|用|填|回|报|给|输出)([01])(?:表示(?:可以|是|能|符合|不行|否|不能))?'
    r'[,，、或和/](?:否则|不能|不算|否|不符合)?(?:答|写|记|用|填|回|报|给|输出)?'
    r'([01])(?:表示(?:可以|是|能|符合|不行|否|不能))?(?:即可)?[。.!！?？]?$'
)


def presentation(text, target, terms):
    """Return text for the existing verifier. Preserve raw input in the receipt.

    Recognize a redundant reference to the one explicit time period. For a
    private lookup require one exact, authenticated token. A yes/no response
    convention is never another identifier.
    """
    dates = list(_MONTH.finditer(text))
    if len(dates)==1:
        date = dates[0]
        after = text[date.end():]
        if not re.search(r'(?:上|下|本|当|每|去|跨|近)个月|(?:上|下|每|去|跨|近)月|今天|今年|现在|对比|相比|比较|截至|分别和|与当月|和当月|与本月|和本月|另外|另查|再查', after):
            # Only anaphora in an already scoped clause. Never collapse an
            # additional range, comparison, or a second period.
            after = re.sub(r'(?<![到从至跟比及和与另或、])(?:当月|本月)(?=[\u4e00-\u9fff])', '该期', after)
            text = text[:date.end()]+after
    if target is None:
        return text
    value = str(target)
    tail = _BINARY.search(text)
    if (tail and len(value)>1 and tail.start()>text.find(value)>=0 and
            set(tail.groups())=={'0','1'} and
            text[tail.start()-1] in '。！？?!，,；;：:'):
        text = text[:tail.start()]+'（二值作答）'
    if text.count('算不算')==1:
        text=text.replace('算不算','是否算')
    masked = _MONTH.sub(lambda m:'＊'*len(m[0]),text)
    ids = list(_TOKEN.finditer(masked))
    require(len(ids)==1 and ids[0][0]==value, 'confirm the single authorized identifier or output format')
    i,j = ids[0].span()
    left,right = masked[:i],masked[j:]
    short=tuple(p+t[:-1] for t in terms if len(t)>1 and t.endswith('号') for p in ('这','那'))
    if len(value)>=4 and value.isdecimal() and (
            left.endswith(('那张','这张','那笔','这笔','那单','这单','编号')+short) or
            right.startswith(('这单','那单','这张','这笔','那笔'))):
        require(not re.match(r'(?:元|人|件|次|份|张|月|年|天|千|万|个|%|号以外)',right),
                'identifier conflicts with another quantity')
        if not any(left.endswith(t) for t in terms):
            text=text[:i]+terms[0]+text[i:]
    return text
