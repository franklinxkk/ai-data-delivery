"""No-code study sheets. Use the same semantic graph, never execute operator text."""
import re
from workbench.chain import bind, compile_rows, content, record, review
from workbench.knowledge import containers
from workbench.store import digest, Conflict
from scripts.ontology import ident

MODE = 'list-sheet/1'
SCOPE = ('本批授权对象 · 快照时点','本批授权对象 · 业务所属期','本批授权对象 · 事件发生期','本批授权对象 · 历史有效期')
OPS = ('说明','属于','不属于','有值','同列值','不同列值')
REUSE = "add.sheet-reuse/1"
_TABLE_MARK = re.compile(r" ADD_BIND_([0-9a-f]{64})$")


def split(value):
    return [s for s in re.split(r'[,，、\s]+',value.strip()) if s]


def validated(sheet):
    record(sheet, "清单", "name question scope table key fields actor", "parent via target extra relation cards context")
    if not isinstance(sheet.get("cards"),list) or not 1 <= len(sheet["cards"]) <= 40:
        raise ValueError("请登记 1 至 40 个判断，能独立纠正的分行填写")
    if any(not isinstance(v,str) or len(v)>2500 for k,v in sheet.items() if k!='cards'):
        raise ValueError("清单栏位应是简短文字")
    if "context" in sheet and (sheet["context"]!="bounded" or sheet["scope"] not in SCOPE):
        raise ValueError("请选择业务时间边界，条件请登记在判断项")
    roles, joins, cols, rules = {}, {}, {}, {}
    table, key = sheet["table"], sheet["key"]
    ident(table)
    ident(key)
    roles["row"] = dict(table=table, name=table, key=[key])
    selected = [key]+split(sheet["fields"])
    parent = sheet.get("parent")
    if parent:
        for k in ("parent","via","target"):
            ident(sheet.get(k))
        if table==parent or not sheet.get("relation","").strip():
            raise ValueError("请填写不同的核对表和关系含义")
        roles["ref"] = dict(table=parent,name=parent,key=[sheet["target"]])
        selected.append(sheet['via'])
        joins["lookup"] = dict(name=sheet["relation"],on=["row."+sheet["via"]+"=ref."+sheet["target"]],
            cardinality="N:1",guard="以核对表唯一编号核实，保留主表原行",unmatched="未对上单列，不填零")
        for name in [sheet["target"]]+split(sheet.get("extra","")):
            ident(name)
            ident("ref_"+name)
            cols["ref_"+name]="ref."+name
    elif any(sheet.get(k) for k in ("via","target","extra","relation")):
        raise ValueError("请选核对表或清除多余关联设置")
    for name in dict.fromkeys(selected):
        ident(name)
        if name.lower().startswith(("ref_","test_")) or name.lower()=="period":
            raise ValueError("字段与输出保留名冲突 "+name)
        cols[name]="row."+name
    if len(cols)>80:
        raise ValueError("请按用途分开清单，最多选择 80 列")
    for i,c in enumerate(sheet["cards"],1):
        record(c, "判断 "+str(i),"title field op case yes no quote","value")
        if set(c)!=set("title field op value case yes no quote".split()) or any(type(v)!=str or len(v)>900 for v in c.values()):
            raise ValueError("请检查第 %d 项的长度及栏位"%i)
        op,val,field=c["op"],c["value"],c["field"]
        if op not in OPS or field not in cols:
            raise ValueError("第 %d 项请选已勾的字段及有效判断。核对表字段用 ref_ 前缀"%i)
        uses=[field]
        if op in OPS[1:3]:
            values=split(val)
            if not values or len(values)>40 or any(not re.fullmatch(r'-?[0-9]{1,16}',x) for x in values):
                raise ValueError("第 %d 项仅支持整数枚举，多个用逗号分隔。文字条件请用说明"%i)
        elif op in OPS[4:]:
            if val not in cols or val==field:
                raise ValueError("第 %d 项请选择另一已勾的字段"%i)
            uses.append(val)
        elif val:
            raise ValueError("第 %d 项无须比较值"%i)
        rules["r"+str(i)]=dict(when=c["title"],apply=" · ".join(x for x in (c["title"],field,op,val,c["quote"]) if x),
                                case=c["case"],expect=c["yes"],alternative=c["no"],uses=uses)
    pid="sheet"+digest(sheet["name"])[:12]
    grain="每个 "+table+"."+key+" 一行"
    metric=dict(name=sheet["name"],unit="条",grain=grain,expression="按 {"+key+"} 对照逐项判断",
                inclusions="保留授权明细与判定结果",exclusions="不自动删除未匹配项",unknown="缺值、未匹配单列待核",uses=list(cols))
    return dict(id=pid,question=sheet["question"],domain=sheet["name"],scope=sheet["scope"],grain=grain,
                time="当前授权快照，业务时点按规则",objects=roles,joins=joins,columns=cols,rules=rules,metrics={"detail":metric})


def inventory(service):
    state=service.store.read()
    sem,_=containers(state["document"])
    fields, names, sheets = {}, {}, []
    for a in sem["assets"]:
        if a["status"] not in ("draft","confirmed"):
            continue
        if a["kind"]=="dataset":
            names[a["name"]]=a["definition"]
        if a["kind"]=="field" and "." in a["name"]:
            t,f=a["name"].rsplit(".",1)
            fields.setdefault(t,{})[f]=a["definition"]
        if a["properties"].get("worksheet_format")==MODE and a["kind"]=="metric":
            sheets.append(dict(id=a["id"],form=a["properties"]["worksheet"]))
    return dict(revision=state["revision"],tables=names,fields=fields,sheets=sheets)


def _binding(plan, bound, sources):
    """Portable roles + typed fields. Source stamps are not approvals."""
    source_index = {(s['id'],r['revision']):(s,r) for s in sources for r in s['revisions']
                    if r['revision']==s['current_revision']}

    def citations(item):
        return {(e.get('source_id'),e.get('revision')) for e in item['evidence']}

    result = {}
    for role, obj in plan['objects'].items():
        dataset = bound['physical'][bound['table'][role]]
        refs = citations(dataset)
        source, rev = source_index.get(next(iter(refs)), ({},{})) if len(refs)==1 else ({},{})
        namespace = source.get('ddl_namespace','')
        # Files get a fresh whole-file namespace when an unrelated table changes.
        # Keep explicit identities distinct even if their bytes happen to match.
        context = dict(namespace='' if namespace.startswith('ddl-sha256:') else namespace,
                       domain=source.get('domain'), scope=source.get('scope'),
                       effective_from=rev.get('effective_from'), effective_to=rev.get('effective_to'))
        fingerprint = rev.get('sha256','')
        tables = rev.get('parsed',{}).get('structure',{}).get('tables',[])
        notes = [c.get('comment','') for t in tables if t['name']==obj['table']
                 for c in t['columns'] if c['name']=='id']
        mark = _TABLE_MARK.search(notes[0] or '') if len(notes)==1 else None
        columns = {}
        for output, field in bound['projected'].items():
            r, name = plan['columns'][output].split('.', 1)
            if r != role:
                continue
            item = bound['physical'][field]
            if citations(item)!=refs:
                fingerprint = ''
            props = item['properties']
            label = item['definition']
            if name == "id" and mark and label==notes[0]:
                label = _TABLE_MARK.sub('',label)
            columns[output] = dict(column=name, label=label, primary=props.get('primary_key'),
                                   type=props.get('raw_type') or props.get('value_type') or '')
        # Use the entire source for older directories without per-table mappings.
        result[role] = dict(table=obj['table'], key=obj['key'], primary=dataset['properties'].get('primary_key'),
                            origin='table:'+mark[1] if mark and fingerprint else 'file:'+fingerprint,
                            source=context,columns=columns)
    return result


def _check_reuse(entry, sheet, bindings):
    if not isinstance(entry,dict) or set(entry)!={'form','bindings','checksum'} or entry.get('form')!=sheet:
        raise ValueError("交接记录与本次输入不同。请保留原文件，另按新口径复核")
    prior = entry['bindings']
    if not isinstance(prior,dict) or entry['checksum']!=digest([REUSE,sheet,prior]):
        raise ValueError("交接记录缺项或被改动。请重新导出，旧记录不能沿用")
    changes=[]
    for role, current in bindings.items():
        old = prior.get(role)
        table = current['table']
        if not isinstance(old,dict) or not isinstance(old.get('columns'),dict):
            raise ValueError(table+" 缺少原字段依据，请重新核实")
        if not current['origin'].split(':',1)[1] or old.get('origin')!=current['origin']:
            changes.append(table+" 来源或映射改变（原 "+str(old.get('origin',''))[:14]+
                           " → 现 "+current['origin'][:14]+"）")
        if old.get('source')!=current['source']:
            changes.append(table+" 来源身份、适用范围或有效期改变")
        if any(current[k]!=old.get(k) for k in ('table','key','primary')):
            changes.append(table+" 来源表或唯一编号改变")
        for col, field in current['columns'].items():
            prev = old['columns'].get(col)
            if field!=prev:
                before = str(prev.get('type',''))+' '+str(prev.get('label','')) if isinstance(prev,dict) else '未登记'
                changes.append(f"{table}.{field['column']}　原 {before[:240]} → 现 {field['type']} {field['label']}")
    if prior!=bindings or changes:
        raise ValueError("请重新核对，旧答复未写入。"+'；'.join(changes or ["依赖字段有变化"]))


def _review_record(sheet, bindings):
    if any(not b['origin'].split(':',1)[1] for b in bindings.values()):
        raise ValueError("缺少原始结构依据，不能导出交接记录")
    return dict(form=sheet,bindings=bindings,checksum=digest([REUSE,sheet,bindings]))


def _outside_references(sheet, plan, assets):
    """Only flag explicit names from the catalog. No business meaning is inferred."""
    available = {a['name'].rsplit('.',1)[-1] for a in assets if a['kind']=='field'}
    mentioned = {name for row in sheet['cards']
                 for name in re.findall(r'[A-Za-z_][A-Za-z_0-9]*',row['quote'])}
    return sorted((available & mentioned)-set(plan['columns']))


def transact(service, req, save=False):
    state=service.store.read()
    rev=state["revision"]
    if req.get('revision')!=rev:
        raise Conflict("项目已有变更，请重新载入并核对，尚未写入")
    sem,know=containers(state["document"])
    assets=sem["assets"]
    sheet=req.get("form")
    plan=validated(sheet)
    b=bind(plan,assets)
    bindings=_binding(plan,b,know['sources'])
    reuse=req.get("reuse")
    if reuse is not None:
        _check_reuse(reuse,sheet,bindings)
    manual=req.get('input_mode')=='table_text'
    if manual and reuse is not None:
        raise ValueError("请选择重新核对或导入核对记录，不能同时提交")
    outside=_outside_references(sheet,plan,assets) if manual else []
    binding_check=digest([bindings,sheet,outside]) if manual else None
    old={a["id"]:a for a in assets if a["properties"].get("chain_id")==plan["id"]}
    root=plan["id"]+".metric.detail"
    if old and (root not in old or any(a["status"]!="draft" or a["properties"].get("chain_mode")!="exercise" for a in old.values())
                or old[root]["properties"].get("worksheet_format")!=MODE):
        raise ValueError("已有同名模型或正式确认，不能用演练覆盖，请检查名称")
    if req.get("editing") and req["editing"]!=root:
        raise ValueError("编辑时请保留原清单名称。要另建请先选新建")
    if old and not req.get("editing"):
        raise ValueError("已有同名清单，请先打开原清单")
    if old and (manual or reuse is not None) and old[root]['properties']['worksheet']!=sheet:
        raise ValueError("已有同名清单且内容不同，批量导入不能覆盖。请打开原清单逐项核对")
    choices={"r"+str(i):dict(actor=sheet['actor'],quote=c["quote"],choice=c["yes"]) for i,c in enumerate(sheet["cards"],1)}
    changed=[k for k,v in choices.items() if k not in b["previous_choices"] or not any(
              e.get("actor")==v["actor"] and e.get("quote")==v["quote"] for e in b["previous_choices"][k]["statement"])]
    # A descriptive answer may depend on all projected columns, not only the row key.
    if old:
        prior_sheet=old[root]['properties']['worksheet']
        prior_pins={k:v for x in old.values() if x['kind']=='mapping'
                    for k,v in x['properties'].get('source_pins',{}).items()}
        if (validated(prior_sheet)['columns']!=plan['columns'] or
                any(prior_pins.get(fid)!=content(b['physical'][fid]) for fid in b['projected'].values())):
            changed=[k for k in choices if k in changed or sheet['cards'][int(k[1:])-1]['op']==OPS[0]]
    focus=req.get("focus")
    if focus:
        prior=old.get(root,{}).get("properties",{}).get("worksheet",{})
        if (sheet.get("context")!="bounded" or changed!=[focus] or focus not in choices
                or dict(prior,cards=None)!=dict(sheet,cards=None)
                or len(prior["cards"])!=len(sheet["cards"])):
            raise ValueError("单项纠正只能改所选判断。共同范围、其他决定或依据有变化，请改用整体编辑重核")
    token=digest([b["token"],sheet,rev,changed,focus,reuse,bindings,binding_check])
    if save and manual and req.get('checked_binding')!=binding_check:
        raise ValueError("八栏答复没有原始绑定，请先核对当前字段含义和表外参照，再决定是否采纳")
    if save and (req.get("token")!=token or req.get("accepted")!={k:choices[k]["choice"] for k in changed}):
        raise ValueError("请逐项核对当前差异。选另一结果请先改规则和核对实例")
    rows,delta=compile_rows(plan,b,dict(review=b["token"],decisions={k:choices[k] for k in changed}),assets,know["sources"],"exercise")
    for a in rows:
        if a["id"]==root:
            props=a["properties"]
            props.update(worksheet_format=MODE,worksheet=sheet)
            props["chain_stamp"]=content(a)
    rows=[r for r in rows if r["id"] not in old or content(old[r["id"]])!=content(r) or
          old[r["id"]]["properties"].get("chain_stamp")!=content(r)]
    if old and (manual or reuse is not None) and (changed or rows):
        raise ValueError("已存清单的来源或判断有变化，请打开原清单重新核对")
    info=dict(revision=rev,token=token,root=root,cards=review(plan,b)["cards"],changed=changed,bindings=bindings,
              inherited=[k for k in choices if k not in changed],writes=[a["id"] for a in rows],dependents=delta["downstream"])
    if manual:
        info.update(binding_check=binding_check,outside=outside)
    if req.get('export_record'):
        if save or not old or rows or changed or old[root]['properties']['worksheet']!=sheet:
            raise ValueError("只能从当前已保存、无需重核的清单导出交接记录")
        info['record']=_review_record(sheet,bindings)
    if save and rows:
        result=service.edit(dict(asset=rows,operation_id=req["operation_id"],revision=rev,confirm=False))
        info.update(revision=result["revision"],saved=True)
    return info
