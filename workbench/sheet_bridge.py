"""Translate a pinned, read-back graph to a local rehearsal for the unchanged relations API.

Only typed columns, numeric sets and predefined comparisons become mappings.
No Cypher or SQL from graph text, no database connection, no user-grant creation.
"""
from scripts import ontology as o
from workbench.worksheet import validated, MODE, split, OPS
from workbench.chain import bind, compile_rows, content

ID = o.ident


def checked(index, root):
    a=index[root]
    p=a['properties']
    o.require(a["kind"]=="metric" and p.get('worksheet_format')==MODE,
              "no typed mapping in this snapshot")
    sheet=p['worksheet']
    plan=validated(sheet)
    o.require(root==plan['id']+'.metric.detail', 'wrong sheet identity')
    assets=list(index.values())
    b=bind(plan,assets)
    choices={"r"+str(i):dict(actor=sheet["actor"],quote=c["quote"],choice=c["yes"])
             for i,c in enumerate(sheet["cards"],1)}
    rows,_=compile_rows(plan,b,dict(review=b["token"],decisions=choices),[],[],"exercise")
    for row in rows:
        saved=index[row["id"]]
        if row["id"]==root:
            row["properties"].update(worksheet_format=MODE,worksheet=sheet)
        o.require(saved["status"]=="draft" and content(row)==content(saved)==saved["properties"].get("chain_stamp"),
                  "stale or inconsistent sheet: "+row["id"])
    return sheet,plan,b


def mapping(index, root, sheet, plan, b, sid):
    alias={'row':'a','ref':'b'}
    select, fields={},{}
    for name,path in plan['columns'].items():
        role,k=path.split('.')
        select[name]=alias[role]+'.'+ID(k)
        fields[name]=index[b["projected"][name]]["definition"] or name
    notes=[sheet["question"],sheet["scope"]]
    src=sheet["table"]
    sql=' FROM '+ID(src)+' AS a'
    deps=[src]
    if sheet.get('parent'):
        deps.append(sheet["parent"])
        sql+=' LEFT JOIN '+ID(deps[1])+' AS b ON a.'+ID(sheet["via"])+'=b.'+ID(sheet["target"])
        notes.append(sheet['relation']+" · ref_ 为核对字段，未对上保留空值")
    for i,c in enumerate(sheet["cards"],1):
        op=c['op']
        label=c['title']+'（'+c['field']+' '+op+' '+c['value']+'）'
        # Do not reactivate a superseded part of a multi-claim interview.
        if sheet.get("context")=="bounded" and op!=OPS[0]:
            notes.append(label+"，例 "+c["case"]+" → "+c["yes"])
        else:
            notes.append(label+' '+c['quote'])
        if op==OPS[0]:
            continue
        x=select[c['field']]
        if op in OPS[1:3]:
            nums=','.join(str(int(n)) for n in split(c['value']))
            pred='CASE WHEN typeof('+x+")='integer' THEN "+x+(' IN (' if op==OPS[1] else ' NOT IN (')+nums+') END'
        elif op==OPS[3]:
            pred="("+x+" IS NOT NULL AND trim("+x+")!='')"
        else:
            pred=x+(' = ' if op==OPS[4] else ' <> ')+select[c['value']]
        k='test_'+str(i)
        select[k]=pred
        fields[k]=label+'，1 为是，0 为否，空待核'
    cols=', '.join('('+exp+') AS '+ID(name) for name,exp in select.items())
    return dict(id=plan['id'],name=sheet['name'],description=' / '.join(notes),fields=fields,
                grain=[sheet['key']],depends=deps,sources=[sid],sql='SELECT '+cols+sql)


def rehearsal(manifest, graph_rows, authorized, month, *, expected_snapshot, allowed_roots):
    """Host supplies a pinned graph, separately authorized row/column projection and scope."""
    o.period(month)
    o.require(manifest["draft"] is True and manifest["snapshot_id"]==expected_snapshot, 'wrong study snapshot')
    index={a["id"]:a for a in graph_rows}
    o.require(len(index)==len(graph_rows) and sorted(index)==manifest['scope']['included_ids'], 'incomplete graph')
    o.require(allowed_roots and set(allowed_roots)<=set(manifest['scope']['root_ids']), 'scope not granted')
    nodes,docs,tables,gaps=[],[],{},[]
    for root in sorted(set(allowed_roots)):
        sheet,plan,b=checked(index,root)
        needs={}
        for role,obj in plan['objects'].items():
            key=obj['key'][0]
            t=obj['table']
            names=[p.split('.')[1] for p in plan['columns'].values() if p.startswith(role+'.')]
            needs[t]=(key,names)
        missing=[t for t,(_,names) in needs.items() if not authorized.get(t)
                 or any(not set(names)<=r.keys() for r in authorized[t])]
        if missing:
            gaps.append(sheet['name']+" 缺授权输入或列，不能按零报告")
            continue
        for t,(key,names) in needs.items():
            if t in tables:
                o.require(tables[t][0]==key,'incompatible keys for '+t)
                tables[t][1].update(names)
            else:
                tables[t]=(key,set(names))
        sid="rule_"+plan["id"]
        nodes.append(mapping(index,root,sheet,plan,b,sid))
        docs.append(dict(id=sid,kind='unclassified',version=expected_snapshot,month=month,
                         title="模拟访谈 · "+sheet["name"],text=nodes[-1]["description"]+" / "+
                         "；".join(c["case"]+" → "+c["yes"]+"，排除 "+c["no"] for c in sheet["cards"])))
    o.require(nodes, 'no available study view; check authorized data, keys and scope')
    objects=[dict(id=t,name=t,key=key,columns=sorted(cols),rows=[[r[k] for k in sorted(cols)] for r in authorized[t]])
             for t,(key,cols) in tables.items()]
    assets=dict(project='study'+o.digest(expected_snapshot)[:20],title='模拟演练 · 禁用于生产',objects=objects,
                relations=[],documents=docs)
    form=dict(project=assets["project"],nodes=nodes,gaps=gaps,notes="只限演练。period 是快照月，业务月按各清单定义。标记不自动删行。")
    return o.publish(form,assets,[month]),assets
