"""Host-only independent reading and deterministic checks against a governed ontology."""
import copy
import re
import unicodedata

if __package__:
    from . import ontology as o
else:
    import ontology as o


class Clarification(ValueError):
    """A deliberately narrow route. All other failures stay internal holds."""
    messages = {
        'grain': '您要一个合计，还是按类别分别列出？',
        'concept': '这里需要采用哪一种业务口径？',
        'filter': '需要限定在哪个范围内？',
        'time': '需要统计哪个期间？'
    }

    def __init__(self, field):
        self.field = field
        super().__init__(self.messages[field])


def norm(value):
    o.require(type(value) is str and 0<len(value)<=4096,'invalid phrase')
    return ''.join(unicodedata.normalize('NFKC',value).casefold().split())


def _terms(values,required=True):
    o.require(type(values) is list and len(values)<=48 and (values or not required),'invalid dimension vocabulary')
    out = [norm(t) for t in values]
    o.require(all(1<=len(t)<=96 for t in out),'invalid dimension term')
    return out


def validate(spec):
    cfg = spec['intent']
    o.require(type(cfg) is dict and set(cfg)=={'dimensions'} and type(cfg['dimensions']) is dict,
              'intent needs a dimension vocabulary')
    dimensions = cfg['dimensions']
    o.require(len(dimensions)<=64,'limit the governed dimension vocabulary')
    accepted = set()
    for c in spec['concepts']:
        for k in ('filters','groups'):
            o.require(k in c,'declare governed filters and groups, including empty sets')
            accepted.update(c[k])
    o.require(set(dimensions)==accepted-{'period'},'declare exactly the selectable dimensions')
    count = 0
    for name,d in dimensions.items():
        o.require(type(d) is dict and set(d)=={'terms','values'},'declare dimension terms and values')
        _terms(d['terms'])
        o.require(type(d['values']) is dict,'expected named filter values')
        count += len(d['values'])
        o.require(count<=2048,'use a bounded authorized dimension dictionary')
        seen = {}
        for key,aliases in d['values'].items():
            for word in _terms([key])+_terms(aliases,False):
                o.require(word not in seen or seen[word]==key,'ambiguous dimension alias '+name)
                seen[word] = key
        if any(name in c['filters'] for c in spec['concepts']):
            o.require(seen,'missing filter values for '+name)


def binding(grant):
    task = grant['task']
    o.require(all(type(task.get(k)) is str and task[k].strip() for k in ('subject','id','question')),
              'missing original user context')
    # Never derive intent from the approved or proposed query. An authenticated host must
    # obtain the original utterance and the second interpretation from separate paths.
    return o.digest([grant['project'],grant['revision'],grant['contract'],
                     task['subject'],task['id'],task['question']])


def bind_reading(grant,reading):
    return {'binding':binding(grant),'scope':copy.deepcopy(reading)}


def check_binding(grant):
    record = grant.get('reading')
    o.require(type(record) is dict and set(record)=={'binding','scope'} and
              record['binding']==binding(grant) and type(record['scope']) is dict,
              'missing or stale independent reading; re-read the original goal')
    scope = record['scope']
    if set(scope)=={'clarify'} and scope['clarify'] in Clarification.messages:
        raise Clarification(scope['clarify'])
    return scope


def _mentions(text,vocab):
    # Prefer a full value to a substring in the very same occurrence. Never rely on row values.
    spans = []
    for key,aliases in vocab.items():
        for word in set(_terms([key])+_terms(aliases,False)):
            for match in re.finditer(re.escape(word),text):
                spans.append((match.start(),match.end(),key))
                o.require(len(spans)<=128,'split excessive dimension references')
    for start,end,key in spans:
        if not any(a<=start and end<=b and (a,b)!=(start,end) for a,b,_ in spans):
            yield start,end,key


def _explicit_group(text,terms):
    return any(marker+term in text or term+'分别' in text or term+'各自' in text
               for term in _terms(terms) for marker in ('按','分','每个','各个','逐个','每一','各','依照','按照','以','逐','每'))


def _polarity(text,start,end):
    before,after = text[:start],text[end:]
    if before.endswith(('剔掉','撇开','别把','不含在内','跳过','排除','不含','剔除','不要','除去','不包括','不算','不是','不看','非','不计','去掉','除了','除开')) or after.startswith(('不要算','别算','不计入','不算','除外','剔除')) or (
            before.endswith('除') and after.startswith(('外','以外','之外'))):
        return '!='
    return '='


def verify(spec,grant,request,matched,normalize):
    scope = check_binding(grant)
    fields = {'concepts','months','where','group','shape'}
    o.require(fields<=set(scope)<=fields|{'columns','order','limit'},'incomplete independent reading')
    concepts = scope['concepts']
    known = o.items(spec['concepts'])
    o.require(type(concepts) is list and concepts and len(set(concepts))==len(concepts)
              and set(concepts)<=known.keys(),'unknown or repeated business concept')
    chosen = set(concepts)
    o.require(not matched or matched<=chosen,'question contradicts the independent concept')
    o.require(scope['months']==request['months'],'independent period differs from request')
    o.require(not set(request).intersection({'join','scope'}),'use a calibrated node for this role')
    group = request.get('group',[])
    detail = not request.get('measures')
    shape = 'detail' if detail else 'grouped' if group else 'total'
    o.require(scope['shape']==shape and scope['group']==group,'output grain differs from original goal')
    if detail:
        o.require(scope.get('columns') and scope['columns']==request.get('columns'),'detail fields differ')
    else:
        o.require('columns' not in scope,'unexpected detail fields')
    # A neutral ordering by the complete group key is the only implicit presentation order.
    order = request.get('order',[])
    default = [[k,'asc'] for k in group]
    o.require(request.get('limit')==scope.get('limit') and
              ('order' in scope and scope['order']==order or 'order' not in scope and
               'limit' not in request and (not order or order==default)), 'ranking differs from original goal')
    actual = normalize(request.get('where',[]),request['months'])
    expected = normalize(scope['where'],scope['months'])
    o.require(o.digest(actual)==o.digest(expected),'filter differs from original goal')
    allowed = set.intersection(*(set(known[i]['filters']) for i in concepts))
    groups = set.intersection(*(set(known[i]['groups']) for i in concepts))
    o.require(set(group)<=groups and all(p[0] in allowed for p in actual),'unapproved dimension')
    text = norm(grant['task']['question'])
    dimensions = spec['intent']['dimensions']
    # Literal scope is independent even when both readers and the business approver agree.
    observed = set()
    for name in dimensions:
        for start,end,key in _mentions(text,dimensions[name]['values']):
            observed.add((name,_polarity(text,start,end),key))
    o.require(all(op in ('=','!=') and type(value) is str for _,op,value in actual) and
              set(map(tuple,actual))==observed,'literal dimension values or exclusions disagree; review the original goal')
    if detail:
        o.require(not any(s in text for s in ('只要合计','只要总','只给总','一个总数')),
                  'detail conflicts with total')
    else:
        o.require(not any(s in text for s in ('逐笔明细','逐条明细','列出明细','每笔一行','逐条列出')),
                  'aggregate conflicts with detail')
        total = any(s in text for s in ('加起来','合起来','合在一起','只要总','只给总','不分组','不要分','不分开','一个总数','汇成一笔','不要拆','只报总','就给总','不按'))
        for name in dimensions:
            terms = dimensions[name]['terms']
            explicit = _explicit_group(text,terms)
            if explicit and not total:
                o.require(name in group,'requested grouping is missing')
            if name in group:
                o.require(any(k in text for k in _terms(terms)) and not total,
                          'unexpected grouping in a total')
        if 'period' in group:
            o.require(any(x in text for x in ('按月','每月','各月','逐月','分月')),'unexpected period grouping')
        if any(x in text for x in ('按月','每月','各月','逐月','分月')) and not total and len(scope['months'])>1:
            o.require('period' in group,'monthly grain is missing')
    return chosen


def measure(expr):
    """The same finite numeric reduction plus its own null-preserving zero."""
    if (type(expr) is list and len(expr)==3 and expr[0]=='add' and type(expr[1]) is list and
            len(expr[1])==2 and expr[1][0] in ('sum','avg','count','distinct') and
            expr[2]==['subtract',expr[1],expr[1]]):
        return expr[1]
    return expr
