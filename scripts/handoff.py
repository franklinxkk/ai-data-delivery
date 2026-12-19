"""Portable, versioned decisions and structural edits for the monthly compiler."""
import ast
import copy
import re
import business
from flow import fingerprint, require, text

def expand(task,old,root,state):
    """Normalize user deltas before validation; never update the source object in place."""
    if "on" in task:
        require(old and "base" not in task and task.pop("on")==state["revision"],
                "stale handoff, resume against the last published receipt")
        task["base"]=old["revision"]
    if "notice" in task:
        name=task.pop("notice")
        quote=(root/name).read_bytes().decode("utf-8-sig").strip()
        require(quote and len(quote)<=12000,"notice must be a short, reviewed text; cite specific lines instead")
        key="notice_"+fingerprint([name,quote])[:16]
        evidence=task.setdefault("evidence",{})
        require(key not in evidence,"duplicate notice")
        evidence[key]=[name,quote]
    if not ("links" in task or "put" in task):
        return []
    require(old and old.get("objects"),"structural correction requires a released object model")
    changes=task.setdefault("set",{})
    touched=[]
    for name,edits in task.pop("links",{}).items():
        prop=name+".join"
        require(name in old["objects"] and prop not in changes and edits,
                f"{name}: choose links or a full join replacement")
        joins=copy.deepcopy(old["objects"][name].get("join",{}))
        for key,expr in edits.items():
            require(text(key) and (text(expr) or expr is None),f"{prop}: invalid link")
            if expr is None:
                require(key in joins,f"{prop}: missing {key}")
                del joins[key]
            else:
                require(joins.get(key)!=expr,f"{prop}: {key} unchanged")
                joins[key]=expr
            touched.append([name,key])
        changes[prop]=joins
    for ref,value in task.pop("put",{}).items():
        parts=ref.split(".")
        require(len(parts)==2 and parts[0] in old["objects"],f"{ref}: use object.field")
        name,key=parts
        prop=f"{name}.fields.{key}"
        require(prop not in changes and name+".fields" not in changes,f"{ref}: overlapping edits")
        if isinstance(value,str) and 'PREVIOUS' in value:
            source=old["objects"][name].get("fields",{}).get(key)
            require(source is not None,f"{ref}: PREVIOUS needs an existing expression")
            require(name+".from" not in changes,f"{ref}: restate formula after changing the source")
            class Prior(ast.NodeTransformer):
                def visit_Name(self,node):
                    if node.id=='PREVIOUS':
                        return ast.parse(str(source).strip(),mode="eval").body
                    return node
            try:
                value=ast.unparse(Prior().visit(ast.parse(value.strip(),mode="eval")))
            except (SyntaxError,RecursionError) as exc:
                raise ValueError(f"{ref}: invalid replacement") from exc
        changes[prop]=value
    return touched


def describe(task,links):
    return dict(links=links,edits=sorted(task.get("set",{})),added=sorted(task.get("objects",{})),
                params=sorted(task.get("params",{})),sources=list(task.get("evidence",{})))


def build_record(compiler,old,objects,task,spec,change):
    """Pins are integrity checks, not a trust boundary. Compiler changes force revalidation."""
    prior=(old or {}).get("compilation",{})
    same=compiler==prior.get("compiler")
    rebuilt=sorted(task["nodes"])
    retained=[]
    checked=[]
    pins={}
    def pin(obj,node):
        return fingerprint([obj,node])
    import concepts
    for name,obj in objects.items():
        node=spec["nodes"][name]
        obj["cite"]=node["cite"]
        if name in task["nodes"]:
            require(task["nodes"][name]["sql"]==node["sql"],f"{name}: compilation mismatch")
        elif same:
            previous=old["spec"]["nodes"][name]
            require(prior["pins"].get(name)==pin(old["objects"][name],previous)
                    and previous["sql"]==node["sql"],f"{name}: invalid compiled object, reopen reviewed copy")
            retained.append(name)
        else:
            # A previous-generation or differently compiled model is never blindly trusted.
            require(concepts.render(business.resolve(obj,old.get("business")))["sql"]==node["sql"],
                    f"{name}: legacy expression differs from compiled logic")
            checked.append(name)
        pins[name]=pin(obj,node)
    return dict(compiler=compiler,pins=pins,compiled=rebuilt,reused=sorted(retained),
                revalidated=sorted(checked),decision=change)


def inherited(state):
    if "decisions" in state:
        return state["decisions"]
    # Pre-0.12 deliveries did not keep decisions. Index only observable versions
    # and months, never infer a lost approval, superseded month, or restatement.
    periods=state["periods"]
    entries=[]
    for digest in dict.fromkeys(periods[m]["version"] for m in sorted(periods)):
        model=state["versions"][digest]
        visible=sorted(m for m,v in periods.items() if v["version"]==digest)
        entries.append(dict(model=digest,since=visible[0],edits=[],added=list(model.get("objects",{})),
                            params=list(model["spec"].get("params",{})),restated=None,
                            citations=list(model["sources"]),legacy=True,visible=visible))
    return entries


def record(model,prior,job,month,impact,changed):
    """One entry per adopted decision. Do not copy formula trees or row data into the index."""
    entries=list(inherited(prior)) if prior else []
    decision=job["compilation"]["decision"]
    changed_paths=sorted({row["path"][0] for diff in changed.values() for row in diff})
    entries.append(dict(adopted=month,since=job["since"] or job["start"],model=model["revision"],
                        edits=decision["edits"],links=decision["links"],added=decision["added"],
                        params=decision["params"],citations=decision["sources"],
                        candidates=impact.get("affected_outputs",[]),restated=changed_paths))
    return entries


def index(state):
    return dict(format="monthly-memory/v1",on=state["revision"],active=state["active"],
                periods={k:v["version"] for k,v in state["periods"].items()},
                decisions=state.get("decisions",[]),checks=sum(len(x) for c in state["controls"]
                                                     for x in c["expect"].values()))


def recall(state,ids,notice=None,period=None,proof=False):
    require(not period or period in state["periods"],"period not retained")
    revision=state["periods"][period]["version"] if period else state["active"]
    model=state["versions"][revision]
    objs=model.get("objects",{})
    require(objs,"resume requires an object job")
    meta=model.get("business",{})
    tables=meta.get("tables",{})
    summary={"as_of":period or max(state["periods"])}
    if period:
        summary["historical_model"]=revision
    else:
        summary["on"]=state["revision"]
    selected=set(ids)
    if notice:
        body=notice.read_text("utf-8-sig")
        candidates=set(re.findall(r"[A-Za-z_][A-Za-z_0-9]*",body))
        selected.update(candidates & (set(tables)|{f for obj in objs.values() for f in obj.get("fields",{})}))
    summary["outputs"]={k:r['from'] for k,r in model["spec"]["outputs"].items() if isinstance(r,dict)}
    summary["decisions"]=[]
    for entry in inherited(state):
        if period and entry["since"]>period:continue
        row=dict(since=entry["since"],changed=entry["edits"]+entry["added"],
                 params=entry["params"],restated=entry["restated"])
        if entry.get("legacy"):
            row["legacy_visible_only"]=entry["visible"]
        if proof:
            version=state["versions"][entry["model"]]
            row["sources"]={k:version["sources"][k] for k in entry["citations"]}
        summary["decisions"].append(row)
        if entry["model"]==revision:break
    if not selected:
        summary["index"]={n:list(o.get("fields",{})) for n,o in objs.items()}
        summary["tables"]=list(tables)
        return summary
    definitions={}
    matched=set()
    for n,o in objs.items():
        chosen={k:v for k,v in o.get('fields',{}).items() if k in selected or n+'.'+k in selected}
        if n not in selected and not chosen:continue
        if n in selected:
            definitions[n]=o
            matched.add(n)
        else:
            definitions[n]=dict(source=o["from"],links=list(o.get("join",{})),fields=chosen)
        matched.update(k for k in chosen if k in selected)
        matched.update(n+'.'+k for k in chosen if n+'.'+k in selected)
    fields={k:list(tables[k]["columns"]) for k in sorted(selected & tables.keys())}
    params={k:v for k,v in model['spec'].get('params',{}).items() if k in selected}
    summary.update(objects=definitions,tables=fields,params=params)
    missing=sorted(selected-matched-fields.keys()-params.keys())
    if missing:
        summary["unknown"]=missing
        summary["index"]={n:list(o.get("fields",{})) for n,o in objs.items()}
    return summary
