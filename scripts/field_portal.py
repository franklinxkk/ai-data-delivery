"""Bridge a host catalog to published capabilities. The host, never the browser, supplies two readings."""
import re
import unicodedata
import field_intent
import field_words
import flow
from flow import require,text


def projection(package,cards,month,catalog):
    """Project approved business semantics, not source rows, SQL, grants or decision samples."""
    require(package['project']==catalog['project'] and cards,'wrong tenant or inactive catalog')
    objects={o['id']:o for o in catalog['objects']}
    metrics={m['id']:m for m in catalog['metrics']}
    require(len(objects)==len(catalog['objects']) and len(metrics)==len(catalog['metrics'])
            and set(metrics)==set(cards),'duplicate or unbound semantic assets')
    relations={(x['left'],x['leftKey'],x['right'],x['rightKey']) for x in catalog['relations']}
    result=[]
    for k,c in cards.items():
        m=metrics[k]
        require(text(m['name']) and m['unit']==c.get('unit') and
                (m['revision'],m['since'])==(c['revision'],c['since']),k+': metric name, unit or revision mismatch')
        for table,r in c['assets'].items():
            o=objects.get(table)
            require(o and (o['key'] if isinstance(o['key'],list) else [o['key']])==r['key'],table+': wrong object key')
            cols=set(o['columns'])
            fields=set().union(*(r.get(i,[]) for i in ('key','required','compare','clocks')))
            require(fields<=cols and len(cols)==len(o['columns']),table+': invalid or missing source columns')
            for link in r.get('links',[]):
                for a,b in zip(link['fields'],link['target']):
                    require((table,a,link['to'],b) in relations and a in cols and b in objects[link['to']]['columns'],
                            table+'.'+a+': missing approved relation')
        require(field_words.route(package,m['name']+'是多少',month,cards).get('id')==k,k+': name not bound')
        result.append(dict(id=k,name=m['name'],unit=c['unit'],revision=c['revision'],since=c['since'],
                           binding=c['binding'],definition=c['basis']))
    return dict(project=package['project'],month=month,package=package['revision'],metrics=result,
                catalog=flow.ledger_hash({k:catalog[k] for k in ('project','objects','relations','metrics')}))


def eligible(raw,cards,k,month,views):
    q=unicodedata.normalize('NFKC',raw)
    if any(word in q for word in cards[k].get('exclude',[])):return False
    if re.search(r'上个?月|下个?月|本周|去年|上季|同比|环比|截至|每天|分开算|按天|按周|分组|排名|明细|只算|仅[限看要算]|只[要看计]|剔除|不含|不计|去掉|排除|换成|旧[版规口]|沿用|上次|去年|折合|换算|[0-9]+[日号]',q):
        return False
    for v in field_intent._DATE.finditer(q):
        y,n,iy,inumber=v.groups()
        number=field_intent._NUMERALS.index(n)+1 if n in field_intent._NUMERALS else int(n or inumber)
        if (y or iy or month[:4])!=month[:4] or number!=int(month[-2:]):return False
    if any(isinstance(v,dict) and text(v.get('name')) and v['name'] in q
           for target,v in views.items() if target!=k):return False
    direct=field_words.route({},q,month,cards)
    return direct.get('id') in (None,k)


def dispatch(package,release,grant,request,active,answer):
    """Preserve the full, ordered input. No arbitrary model-generated SQL or implicit filters."""
    flow.shape(request,'question month segments','question month segments','dispatch')
    q,month,pieces=request['question'],request['month'],request['segments']
    require(text(q) and len(q)<=4000 and isinstance(pieces,list) and 0<len(pieces)<=24 and
            all(isinstance(p,dict) and text(p.get('text')) for p in pieces) and
            ''.join(p['text'] for p in pieces)==q,'incomplete or altered source question')
    cards=active(package,month)
    out=[]
    for part in pieces:
        key=None
        try:
            flow.shape(part,'text votes','text votes','segment')
            votes=part['votes']
            require(isinstance(votes,list) and len(votes)==2 and isinstance(votes[0],str)
                    and votes[0]==votes[1] and votes[0] in cards,'conflicting readings')
            key=votes[0]
            require(isinstance(grant['published'],dict) and eligible(part['text'],cards,key,month,grant['published']),'check scope')
            view=grant['published'][key]
            c=cards[key]
            require(view['binding']==c['binding'] and view['revision']==c['revision'] and
                    view['unit']==c.get('unit'),'stale semantic mapping')
            reply=answer(package,release,grant,dict(question=view['name']+'是多少',month=month,readings=votes))
            out.append(dict(reply,id=key))
        except (ValueError,TypeError,KeyError,IndexError):
            out.append(dict(id=key or 'unknown',status='CLARIFY',reason='请核实本项对象、范围、月份及当前发布权限'))
    return out
