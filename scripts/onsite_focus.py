"""Verify a host reader's literal annotations. No metric, plan or rewrite from the reader."""
import unicodedata
import re
import time
if __package__:
    from . import ontology as o, ontology_intent as intent, onsite_meaning as meaning
else:
    import ontology as o, ontology_intent as intent, onsite_meaning as meaning

require = o.require
MODE = 'focus'


def binding(head, snapshot, task, role, month):
    return o.digest([MODE,head,snapshot,task['id'],task['subject'],task['question'],role,month])


def _segments(raw, marks):
    require(type(raw) is str and 0 < len(raw) <= 4096 and type(marks) is dict
            and set(marks)=={'aside','rejected','lists'},'obtain one complete, bounded reading')
    spans=[]
    for kind,parts in marks.items():
        require(type(parts) is list and len(parts)<=12,'split independent goals')
        for quote in parts:
            require(type(quote) is str and 1<len(quote.strip())<=768,'quote a complete original phrase')
            i=raw.find(quote)
            require(i>=0 and raw.find(quote,i+1)<0,'quote each passage exactly and unambiguously')
            spans.append((i,i+len(quote),kind))
    pos=0
    for i,j,kind in sorted(spans):
        require(pos<=i,'resolve overlapping passages')
        if i>pos:yield 'active',raw[pos:i]
        yield kind,raw[i:j]
        pos=j
    if pos<len(raw):yield 'active',raw[pos:]


def _hide_labels(text, register, dims):
    # Suppress only a registered business label in an annotated non-target passage.
    # Preserve all other original text, especially numbers, dimensions and operators.
    def mask(match):
        s=match[0]
        require(not re.search(r'\d|年月|合计|分组|分别|排除|以外|明细|总数|不含|剔除',s),
                'separate a business term from a scope restriction')
        protected=set()
        for d in dims.values():
            for w in d['terms']:
                for m in re.finditer(re.escape(intent.norm(w)),s):
                    protected.update(range(*m.span()))
        require(len(protected)<len(s),'separate the metric from an identically named dimension')
        return ''.join(v if k in protected else '＊' for k,v in enumerate(s))
    words=sorted((w for w in register['words'] if w and w in text),key=lambda v:(-len(v),v))
    if not words:return text
    result=re.sub('|'.join(map(re.escape,words)),mask,text)
    for d in dims.values():
        require(list(intent._mentions(text,d['values']))==list(intent._mentions(result,d['values'])) and
                all(text.count(intent.norm(w))==result.count(intent.norm(w)) for w in d['terms']),
                'preserve original scope while separating the business goal')
    return result


def verify(book,rule,month,concept):
    register,head=rule['meanings'],rule['meaning_head']
    task=rule['task']
    note=rule.get('focus')
    token=binding(head,rule['admission']['snapshot'],task,rule['role'],month)
    require(type(note) is dict and set(note)=={'binding','expires','marks'} and
            note['binding']==token and o.number(note['expires']) and time.time()<note['expires'],
            'refresh the independent reading for this original task')
    dims=book['form']['assurance']['intent']['dimensions']
    raw=task['question']
    current=[];excluded=[];shown=[];lists=[];edges=set();pos=0
    original=intent.norm(raw)
    for kind,part in _segments(raw,note['marks']):
        text=intent.norm(part) if part.strip() else ''
        if kind=='rejected':
            # A reader's negative label alone cannot establish an exclusion.
            left=original[max(0,pos-18):pos]
            right=original[pos+len(text):pos+len(text)+12]
            if not (re.search(r'(?:不|别|无须|无需|勿|并非|排除|去掉)[^，,。？！?!；;]{0,10}$',left)
                    or re.match(r'[,，]?(?:不|别|无需|无须|作废|排除)',right)):
                kind='active'
        if kind in ('active','lists'):
            if kind=='lists':lists.append(text)
            current.append(text)
            shown.append(text)
        else:
            edges.update((pos,pos+len(text)))
            if kind=='rejected':excluded.append(text)
            shown.append(_hide_labels(text,register,dims))
            current.append('＊')
        pos+=len(text)
    # Keep dates, dimensions and the rest of the question in the query check.
    # The separator prevents a new literal match across an omission.
    require(any(re.search(r'[^\W\d_]',s) for s in current),'identify the current goal')
    visible=''.join(shown)
    require(len(original)==len(visible),'split ambiguous normalized text')
    for dim in dims.values():
        require(list(intent._mentions(original,dim['values']))==list(intent._mentions(visible,dim['values'])) and
                all(original.count(intent.norm(w))==visible.count(intent.norm(w)) for w in dim['terms']),
                'keep every original dimension and value')
    for word in register['words']:
        if not word:continue
        for i in re.finditer(re.escape(word),original):
            require(not any(i.start()<k<i.end() for k in edges),'do not split a registered business term')
    evidence=meaning.inspect(register,''.join(current),month)
    denied=set()
    for s in excluded:
        # Only an explicit rejection of a customer-confirmed expression can rule it out.
        # The reader supplies the rejected expression itself, without the negating verb.
        v=meaning.inspect(register,s,month)
        if v['owner']:denied.add(v['owner'])
    require(concept not in denied,'the original request explicitly excludes this business use')
    # Preserve case-sensitive identifiers even though term lookup is case-insensitive.
    display=''.join(unicodedata.normalize('NFKC',raw).split())
    if visible!=original:
        require(len(display)==len(original),'review ambiguous Unicode spans')
        display=''.join(v if v!=a else d for v,a,d in zip(visible,original,display))
    return dict(evidence,rejected=sorted(denied),reading=o.digest(note),presentation=display,lists=lists)
