"""Bind a confirmed semantic package to one authorized local snapshot.

The contract contains only metric IDs, equality-safe parent paths and typed
dimensions. The frozen engine performs joins, filtering and reductions.
"""
from contextlib import closing
from scripts import ontology as o, ontology_api as frozen
from scripts.ontology import require, ident
from workbench.delivery_intake import original

def snapshot(folder, proposal, *, source_check=False):
    """The database must be a separate, minimal extract, not an operational database."""
    from workbench.delivery_intake import structure
    tables={}
    with closing(original(folder)) as db:
        if source_check:
            require(set(structure(db,folder))==set(proposal['objects']), 'object coverage differs from DDL')
        for name,(_,grain,keys,clock,blocked) in proposal['objects'].items():
            t=ident(name)
            info=db.execute('PRAGMA table_info('+t+')').fetchall()
            require(db.execute('SELECT type FROM sqlite_master WHERE name=?',(name,)).fetchone()==('table',),
                    'absent physical object '+name)
            require(keys and keys==[x[1] for x in sorted(info,key=lambda x:x[5]) if x[5]],'grain mismatch '+name)
            fields=proposal['fields'][name]
            cols=[x[1] for x in info if x[1] not in blocked]
            require(cols and set(cols)==set(fields) and set(keys)<=set(cols) and
                    (not clock or clock in cols) and not set(blocked)&set(cols),'field scope mismatch '+name)
            require(len(cols)<=100 and 'period' not in cols and len(cols)==len(set(cols)),'invalid columns')
            rows=[list(r) for r in db.execute('SELECT '+','.join(map(ident,cols))+' FROM '+t+' LIMIT 10001')]
            require(0<len(rows)<=10000, 'empty or oversized extract '+name)
            ids={tuple(r[cols.index(k)]for k in keys) for r in rows}
            require(len(ids)==len(rows) and all(all(c is not None and str(c).strip() for c in key)for key in ids),
                    'missing or duplicate keys '+name)
            require(all(v is None or (type(v)==str and len(v)<=4096) or o.number(v) for r in rows for v in r),
                    'invalid value in '+name)
            tables[name]=dict(columns=cols,rows=rows,sources=[name])
    seen=set()
    for edge in proposal['links']:
        left,k,right,ref,card,role,scope=edge
        require(left!=right and (left,right) not in seen and card=='多对一' and role and scope and
                proposal['objects'][right][2]==[ref] and k in tables[left]['columns'],
                'ambiguous or unsafe business path '+left+' -> '+right)
        seen.add((left,right))
        o.linked(tables[left],tables[right],dict(id='parent',on={k:ref}))
    return tables

def _filters(tests, available):
    require(type(tests)==list and len(tests)<=24, 'invalid predicates')
    for triple in tests:
        require(type(triple)==list and len(triple)==3, 'expected [column,op,value]')
        name,op,value=triple
        require(name in available and op in ('=','!=','<','>','<=','>=','in'),'missing field or invalid filter '+str(name))
        values=value if op=='in' else [value]
        require(type(values)==list and 1<=len(values)<=64 and
                all(o.number(v) or type(v)==str and len(v)<=500 for v in values)
                and len(set(values))==len(values), 'invalid comparison values')
    return tests

def _project(frame, **kw):
    return frozen.project({'snapshot':frame},kw)

def _reduction(frame, part, group, where):
    op,field,tests=part
    require(op in ('count','sum','avg'), 'unknown reduction')
    require((op=='count')==(field=='*'), 'count rows with *, use numeric fields for sums and averages')
    if type(field)==list:
        require(op=='sum' and len(field)==2 and len(set(field))==2,'sum expects two different columns')
        expr=['add',['sum',field[0]],['sum',field[1]]]
    else:
        expr=[op,field]
    # Expand IN on disjoint typed values before aggregation, including for AVG.
    conditions=[]
    for col,operator,val in _filters(tests,frame['columns'])+where:
        if operator!='in':
            conditions.append([col,operator,val])
            continue
        batches=[_project(frame,columns=frame['columns'],where=[[col,'=',v]])['rows'] for v in val]
        frame=dict(frame,rows=[row for batch in batches for row in batch])
    result=_project(frame,group=group,measures={'aggregateResult':expr},where=conditions)
    return {tuple(row[:-1]):row[-1] for row in result['rows']}

def execute(proposal,tables,request):
    require(type(request)==dict and set(request)<= {'metrics','where','group'},'unsupported operation')
    ids=request.get('metrics')
    require(type(ids)==list and 1<=len(ids)<=12 and len(set(ids))==len(ids)
            and all(m in proposal['metrics'] for m in ids),'unknown or missing metric')
    group,where=request.get('group',[]),request.get('where',[])
    require(type(group)==list and len(group)<=8 and type(where)==list and len(where)<=24 and
            all(type(r)==list and len(r)==3 for r in where),'invalid grouping or filter list')
    bases={proposal['metrics'][m][0] for m in ids}
    require(len(bases)==1,'split different event grains before combining')
    base,=bases
    frame=tables[base]
    raw=group+[r[0] for r in where]
    require(all(type(x)==str for x in raw),'unknown dimension')
    paths={x.split('.')[0] for x in raw if '.' in x and x.split('.')[0]!=base}
    path=None
    if paths:
        matches=[edge for edge in proposal['links'] if edge[0]==base and edge[2] in paths]
        require(len(paths)==len(matches)==1,'no unique approved parent relation')
        path=matches[0]
        frame=o.linked(frame,tables[path[2]],dict(id='parent',on={path[1]:path[3]}))
    def resolve(field):
        owner,key=field.split('.',1) if '.' in field else (base,field)
        require(owner in {base}|paths and key in tables[owner]['columns'], 'unknown dimension '+field)
        return key if owner==base else 'parent_'+key
    keys=list(map(resolve,group))
    predicates=_filters([[resolve(k),op,v] for k,op,v in where],frame['columns'])
    values=[]
    for mid in ids:
        _,num,den=proposal['metrics'][mid]
        x=_reduction(frame,num,keys,predicates)
        require(all(o.number(v) for v in x.values()), 'missing measure '+mid)
        if den is not None:
            y=_reduction(frame,den,keys,predicates)
            require(not (x.keys()-y.keys()) and all(o.number(v) and v!=0 for v in y.values()),
                    'denominator unknown or zero '+mid)
            require(num[0]=='count' or x.keys()==y.keys(),'missing numerator '+mid)
            x={k:x.get(k,0)/v for k,v in y.items()}
        require(all(o.number(v) for v in x.values()), 'undefined measure')
        require(not values or values[0].keys()==x.keys(),'group populations differ, split the request')
        values.append(x)
    rows=[list(k)+[r[k] for r in values] for k in values[0]]
    require(len(rows)<=1000,'narrow the grouping')
    return dict(columns=group+ids,rows=rows,relation=path,base=base,filters=where,
                definitions={m:proposal['metrics'][m] for m in ids})
