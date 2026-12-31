"""Question-led authoring. Emit ordinary linked assets, never execute expressions."""
from collections import defaultdict
import re

from workbench.citation import check_object, locate, text
from workbench.store import digest


def words(value, path, empty=False):
    if not isinstance(value, list) or not (value or empty):
        raise ValueError(f"{path}: 请提供文字列表")
    return [text(t, path) for t in value]


def names(values, path):
    if not check_object(values, path):
        raise ValueError(f"{path}: 请至少填写一项")
    for key in values:
        if not re.fullmatch(r"[\w-]{1,48}", key):
            raise ValueError(f"{path}.{key}: 请使用短标识，不含点号")
    return values


def record(obj, path, required, optional=""):
    check_object(obj, path, set((required+" "+optional).split()))
    for key in required.split():
        text(obj.get(key), path+"."+key)
    return obj


def content(asset):
    keys = "id kind name definition domain scope from to predicate relation_type refs aliases effective_from effective_to"
    body = {k: asset[k] for k in keys.split() if asset.get(k)}
    body["properties"] = {k: v for k, v in asset["properties"].items() if k != "chain_stamp"}
    body["evidence"] = [{k: e[k] for k in ("actor", "type", "quote", "source_id", "revision", "fragment_id")
                         if k in e} for e in asset.get("evidence", []) if isinstance(e, dict)]
    return digest(body)


def chain_issues(index):
    errors = []
    for aid, a in index.items():
        p = a.get("properties", {})
        if not p.get("chain_id") or a.get("status") != "confirmed":
            continue
        if p.get("chain_mode") != "verified" or p.get("chain_stamp") != content(a) or p.get("knowledge_gaps"):
            errors.append(dict(code="CHAIN_REVIEW", asset_id=aid, message="演练、待核或被改写的业务链不能直接确认，请重核差异及原件"))
        if a["kind"] == "rule":
            expected = p.get("contrast", {}).get("expect") if isinstance(p.get("contrast"), dict) else None
            if not expected or p.get("choice") != expected or p.get("observed") != expected or not any(
                    isinstance(e, dict) and e.get("source_id") == p.get("original_id") and e.get("source_id")
                    for e in a.get("evidence", [])):
                errors.append(dict(code="CHAIN_PROOF", asset_id=aid, message="请重核该笔原始记录、选择和复算"))
    return errors


def stale_chain_maps(assets):
    """Check at publication so the physical correction itself remains possible."""
    index = {a["id"]:a for a in assets}
    issues = []
    for aid, row in index.items():
        p = row.get("properties", {})
        if not p.get("chain_id") or row["kind"] != "mapping":
            continue
        pins = p.get("source_pins")
        if (not isinstance(pins, dict) or set(pins) != set(row.get("refs", []) + [row.get("to")])
                or any(k not in index or content(index[k]) != v for k,v in pins.items())):
            issues.append(dict(code="CHAIN_SOURCE_CHANGED",asset_id=aid,asset_name=row["name"],
                               message="源表或字段发生变化，请重新核对这条业务链"))
    return issues


def bind(plan, assets):
    record(plan, "plan", "id question domain scope grain time", "objects joins columns rules metrics limits gaps")
    prefix = next(iter(names({plan["id"]: True}, "id")))
    roles = names(plan.get("objects"), "objects")
    columns = names(plan.get("columns"), "columns")
    rules = names(plan.get("rules"), "rules")
    metrics = names(plan.get("metrics"), "metrics")
    joins = check_object(plan.get("joins", {}), "joins")
    if joins:
        names(joins, "joins")
    limits = words(plan.get("limits", []), "limits", True)
    gaps = words(plan.get("gaps", []), "gaps", True)
    available = defaultdict(list)
    for a in assets:
        if a["kind"] in ("dataset", "field") and a["status"] in ("draft", "confirmed"):
            available[a["name"]].append(a)
    physical, table, refs, adjacency = {}, {}, defaultdict(list), defaultdict(set)

    def resolve(name, kind):
        if len(available[name]) != 1 or available[name][0]["kind"] != kind:
            raise ValueError(f"{name}: 找到 {len(available[name])} 个可用绑定，请核对来源、变更或表名")
        item = available[name][0]
        if not item.get("evidence"):
            raise ValueError(f"{name}: 缺原始结构依据")
        physical[item["id"]] = item
        return item["id"]

    def field(label):
        role, _, column = text(label, "role.column").partition(".")
        if role not in roles or not column:
            raise ValueError(f"{label}: 请指定对象角色.字段")
        fid = resolve(roles[role]["table"] + "." + column, "field")
        if physical[fid]["refs"] != [table[role]]:
            raise ValueError(f"{label}: 字段不属于所选来源表")
        refs[role].append(fid)
        return role, fid

    for role, spec in roles.items():
        record(spec, role, "name table", "key")
        table[role] = resolve(spec["table"], "dataset")
        for column in words(spec.get("key"), role+".key"):
            field(role+"."+column)
    links = {}
    for key, spec in joins.items():
        record(spec, key, "name cardinality guard unmatched", "on")
        if spec["cardinality"] not in {"1:1", "N:1", "1:N", "N:M"}:
            raise ValueError(key+": cardinality 1:1, N:1, 1:N or N:M")
        pairs = []
        for v in words(spec.get("on"), key+".on"):
            left, sep, right = v.partition("=")
            if not sep:
                raise ValueError(key+": role.key=role.key")
            l, f = field(left.strip())
            r, g = field(right.strip())
            if l == r or (pairs and links[key][:2] != (l, r)):
                raise ValueError(key+": 自关联需区分两个角色，复合键方向须一致")
            adjacency[l].add(r)
            adjacency[r].add(l)
            pairs.append([f, g])
            links[key] = (l, r, pairs)
    connected, queue = set(), [next(iter(roles))]
    while queue:
        role = queue.pop()
        connected.add(role)
        queue.extend(adjacency[role] - connected)
    if connected != set(roles):
        raise ValueError("缺少业务路径，请补证或拆分问题：" + str(sorted(set(roles)-connected)))
    projected = {name: field(value)[1] for name, value in columns.items()}

    def fields(spec, key):
        used = words(spec.get("uses"), key+".uses")
        missing = set(used)-set(columns)
        if missing:
            raise ValueError(f"{key}: 未映射输出列 {sorted(missing)}")

    for key, spec in rules.items():
        record(spec, key, "when apply case expect alternative", "uses")
        if spec["expect"].strip().casefold() == spec["alternative"].strip().casefold():
            raise ValueError(key+": 两种口径结果相同，请换能区分的例子")
        fields(spec, key)
    for key, spec in metrics.items():
        record(spec, key, "name unit grain expression inclusions exclusions unknown", "uses")
        fields(spec, key)
        tags = set(re.findall(r"\{([\w-]+)\}", spec["expression"]))
        if not tags or not tags <= set(spec["uses"]):
            raise ValueError(key+": 在表达式用 {列名} 标注输入，并在 uses 绑定对应的逻辑列")
    source = {k: content(v) for k, v in physical.items()}
    token = digest({"plan": plan, "bindings": source})
    # A request token is intentionally global. A business decision binds only its
    # own distinction, row universe, key paths and the inputs it actually uses.
    base = {k:v for k,v in plan.items() if k not in ("rules", "columns", "metrics")}
    structural = set(table.values()) | {x for _,_,pairs in links.values() for pair in pairs for x in pair}
    structural.update(resolve(obj['table']+'.'+c,'field') for obj in roles.values() for c in obj["key"])
    shared = {}
    for k,rule in rules.items():
        inputs = {v:projected[v] for v in rule["uses"]}
        # Row decisions do not approve metric wording. Any metric edit changes
        # the global preview and metric stamp. A changed output grain reopens all.
        legacy = {name: m["grain"] for name,m in plan["metrics"].items()}
        shared[k] = digest([base, inputs, legacy,
                            {f:source[f] for f in structural | set(inputs.values())}])
    prior = {a["id"]: a for a in assets if a.get("properties", {}).get("chain_id") == prefix}
    same, changed = {}, []
    for key, spec in rules.items():
        row = prior.get(prefix+".rule."+key, {})
        prop = row.get("properties", {})
        if (prop.get("comparison_scope") == shared[key] and prop.get("contrast") == spec and prop.get("choice")
                and row["status"] in ("confirmed", "draft") and prop.get("chain_stamp") == content(row)):
            same[key] = {"choice": prop["choice"], "mode": prop["chain_mode"],
                         "statement": [e for e in row["evidence"] if e.get("type") == "manual"]}
        else:
            changed.append(key)
    return dict(prefix=prefix, token=token, physical=physical, table=table, refs=refs,
                links=links, projected=projected, limits=limits, gaps=gaps, shared=shared,
                changed_cards=changed, previous_choices=same)


def review(plan, bound):
    return dict(question=plan["question"], scope=plan["scope"], review=bound["token"],
                cards=[dict(id=k, situation=v["case"], proposal=v["expect"], other=v["alternative"],
                            condition=v["when"], effect=v["apply"]) for k,v in plan["rules"].items()],
                changed_cards=bound["changed_cards"], previous_choices=bound["previous_choices"],
                limits=bound["limits"], gaps=bound["gaps"], source_assets=len(bound["physical"]),
                roots=[plan["id"]+".metric."+x for x in plan["metrics"]])

def decisions(plan, bound, response, sources, mode):
    """A quoted utterance alone cannot pick a branch, prove execution or confirm a chain."""
    verified = mode == "verified"
    if response is None:
        if mode != "draft":
            raise ValueError("请提供当前差异的逐项答复")
        return {}, {}
    record(response, "answers", "review", "decisions")
    if response["review"] != bound["token"]:
        raise ValueError("范围、口径或字段已变，请重新核对当前差异")
    answers = dict(check_object(response.get("decisions"), "decisions", set(plan["rules"])))
    # No cross-mode promotion. Formal approval still requires the live original.
    if mode == "exercise":
        for k, old in bound["previous_choices"].items():
            if k not in answers and old["mode"] == mode and len(old["statement"]) == 1:
                ev = old["statement"][0]
                answers[k] = dict(actor=ev["actor"], quote=ev["quote"], choice=old["choice"])
    evidence = {}
    if verified and bound["gaps"]:
        raise ValueError(f"待补依据：{bound['gaps']}")
    definitions = {e["source_id"] for item in bound["physical"].values()
                   for e in item["evidence"] if e.get("source_id")}
    def original_hash(source_id):
        source = next(s for s in sources if s["id"] == source_id)
        return next(r["sha256"] for r in source["revisions"] if r["revision"] == source["current_revision"])
    for k, rule in plan["rules"].items():
        if k not in answers:
            if verified:
                raise ValueError(k+": 未收到裁决")
            continue
        v = record(answers[k], k, "actor quote choice", "original observed")
        if v["choice"] == rule["alternative"]:
            raise ValueError(k+": 业务选择另一结果，先改规则和样例再复核，不写入旧解释")
        if v["choice"] != rule["expect"]:
            raise ValueError(k+": 选择与本项预期不符。未决请留空，补充缺口并重新预览")
        evidence[k] = [dict(type="manual", actor=v["actor"], quote=v["quote"])]
        if verified or "original" in v:
            proof = locate(k, v.get("original"), sources)
            if (not proof.get("source_id") or proof["source_id"] in definitions or
                    any(original_hash(proof["source_id"]) == original_hash(d) for d in definitions)):
                raise ValueError(k+": 需要本笔业务原始记录，不能引用结构或人工陈述")
            if v.get("observed") != rule["expect"]:
                raise ValueError(k+": 实际复算缺失或与选择不一致，请核对该笔输入和结果")
            evidence[k].append(proof)
        elif "observed" in v:
            raise ValueError(k+": 声明实测需定位原始记录")
    return answers, evidence


def compile_rows(plan, b, response, assets, sources, mode):
    answers, decisions_by_id = decisions(plan, b, response, sources, mode)
    prefix, rows = b["prefix"], {}
    physical, projected = b["physical"], b["projected"]
    old = {a["id"]: a for a in assets if a.get("properties", {}).get("chain_id") == prefix}
    existing = {a["id"] for a in assets}
    gaps = b["gaps"] + [v["case"] for k,v in plan["rules"].items() if k not in answers]
    props = dict(chain_id=prefix, chain_mode=mode)

    def add(kind, tag, name, definition, refs, properties, evidence, **extra):
        aid = prefix+"."+tag
        if aid in existing and aid not in old:
            raise ValueError(f"{aid}: 身份已被占用，请比对存量对象")
        values = {**props, **properties}
        row = dict(id=aid, kind=kind, name=name, definition=definition, scope=plan["scope"],
                   domain=plan["domain"], refs=list(dict.fromkeys(refs)), properties=values,
                   evidence=list({digest(e): e for e in evidence}.values()), **extra)
        values["chain_stamp"] = content(row)
        rows[aid] = row
        return aid

    def evidence(ids):
        return [ev for fid in ids for ev in physical[fid]["evidence"]]

    all_decisions = [e for ev in decisions_by_id.values() for e in ev]
    entities, endpoints = {}, []
    for key, obj in plan["objects"].items():
        fields = b["refs"][key]
        entity = add("entity", "object."+key, obj["name"], obj["name"]+" · "+plan["scope"],
                     fields, dict(source_table=obj["table"], identity=obj["key"]), evidence(fields))
        entities[key] = entity
        pins = {k:content(physical[k]) for k in set(fields+[b["table"][key]])}
        endpoints.append(add("mapping", "map."+key, obj["name"]+" → "+obj["table"],
                             "按业务角色绑定来源字段", fields, dict(role=key,source_pins=pins), evidence(fields),
                             **{"from":entity, "to":b["table"][key]}, relation_type="maps_to", predicate="映射"))
    for key, (left,right,pairs) in b["links"].items():
        spec = plan["joins"][key]
        fields = [fid for pair in pairs for fid in pair]
        endpoints.append(add("relation", "link."+key, spec["name"], spec["guard"]+" / "+spec["unmatched"],
                             fields, dict(spec, key_pairs=pairs), evidence(fields),
                             **{"from":entities[left], "to":entities[right]}, relation_type="business", predicate=spec["name"]))
    projection = add("term", "projection", "逻辑明细 · "+prefix, plan["grain"],
                     endpoints+list(projected.values()),
                     dict(time_scope=plan["time"], columns=plan["columns"], field_ids=projected,
                          storage="logical_only", objects=plan["objects"]), evidence(projected.values()))
    policies = []
    for key, spec in plan["rules"].items():
        fields = [projected[x] for x in spec["uses"]]
        policies.append(add("rule", "rule."+key, spec["when"], spec["apply"], [projection]+fields,
                            dict(condition=spec["when"], requirement=spec["apply"], contrast=spec,
                                 comparison_scope=b["shared"][key],
                                 original_id=next((e.get("source_id") for e in decisions_by_id.get(key, [])
                                                   if e.get("source_id")), None),
                                 choice=answers.get(key, {}).get("choice"), observed=answers.get(key, {}).get("observed")),
                            evidence(fields)+decisions_by_id.get(key, [])))
    for key, spec in plan["metrics"].items():
        fields = [projected[x] for x in spec["uses"]]
        add("metric", "metric."+key, spec["name"], plan["question"]+" / "+spec["expression"],
            [projection]+policies+fields, dict(spec, chain_review=b["token"], time_scope=plan["time"], scope_limits=b["limits"],
                                               knowledge_gaps=gaps, question=plan["question"]),
            evidence(fields)+all_decisions)
    if old.keys()-rows.keys():
        raise ValueError("本次遗漏已有对象，需明确处置旧依赖：" + str(sorted(old.keys()-rows.keys())))
    updated = [k for k in rows if k not in old or old[k]["properties"].get("chain_stamp") != rows[k]["properties"]["chain_stamp"]
               or content(old[k]) != content(rows[k]) or old[k]["status"] != ("confirmed" if mode == "verified" else "draft")]
    refs = set(updated)
    while True:
        downstream = {a["id"] for a in assets if a["id"] not in refs and
                      refs.intersection(a.get("refs", []) + [a.get("from"), a.get("to")])}
        if not downstream:
            break
        refs.update(downstream)
    report = dict(changed=updated, downstream=sorted(refs-set(updated)), unresolved=gaps,
                  logical_columns=len(projected), decisions=list(answers), mode=mode)
    promoted = [a for a in physical.values() if a["status"] != "confirmed"] if mode == "verified" else []
    return promoted+[rows[k] for k in updated], report
