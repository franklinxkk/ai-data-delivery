"""Project a data platform 07 review JSON onto editable drafts, never live bindings."""
from collections import Counter
import hashlib
import json
import re

from workbench.knowledge_parsers import _fragment


def _text(value, label, *, optional=False, limit=2000):
    if optional and value in (None, ""):
        return ""
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"07 · {label} 需为 1–{limit} 字符的非空文本")
    return value.strip()


def _key(value):
    value = _text(value, "编号", limit=500)
    if re.fullmatch(r"[\w.:-]{1,66}", value):
        return value
    return "key." + hashlib.sha256(value.encode()).hexdigest()[:24]


def _items(record, label):
    items = record.get(label, [])
    if not isinstance(items, list) or len(items) > 2000 or any(not isinstance(v, dict) for v in items):
        raise ValueError(f"07 · {label} 需为对象列表，每批至多 2000 条")
    return items


def _fields(record, names):
    return {k: _text(record.get(k), k, optional=True) for k in names.split()}


def project_definition(parsed, size):
    """Keep only allowlisted, per-record excerpts. The original stays in the local attachment."""
    doc = parsed.get("structure", {}).get("document")
    if not isinstance(doc, dict) or doc.get("format") != "semantic-definition-review":
        return None
    if parsed["format"] != "json" or parsed["status"] != "complete" or doc.get("schemaVersion") != "1.0":
        raise ValueError("07 · 请选择 schemaVersion 1.0 的 JSON，并消除重复字段")
    if size > 10 * 1024 * 1024:
        raise ValueError("07 · 定义文件超过 10 MB，请按业务域拆分")
    actor = doc.get("exportedBy", {})
    if not isinstance(actor, dict):
        raise ValueError("07 · exportedBy 必须为对象")
    tenant = _text(actor.get("tenantId"), "tenantId", optional=True, limit=500)
    meta = {"schema_version": "1.0", "tenant_marker": hashlib.sha256(tenant.encode()).hexdigest() if tenant else ""}
    parsed.update(structure={"definition_review": meta}, fragments=[])
    assets, excerpts, fields, entities, predicates = {}, {}, {}, {}, {}

    def put(key, kind, name, definition, domain, record, properties, **extra):
        if key in assets:
            raise ValueError(f"07 · 资产编号重复，请修正来源后再导入 {key}")
        if len(assets) >= 2000:
            raise ValueError("07 · 单批生成的资产超过 2000 项，请按业务域拆分")
        properties["source_ref"] = record["id"]
        assets[key] = dict(id=key, kind=kind, name=name, definition=definition, domain=domain,
                           scope="底座 07 导入草稿，适用范围待核", properties=properties, **extra)
        excerpts[key] = record

    for obj in _items(doc, "objects"):
        r = _fields(obj, "id n dom key tbl note")
        i, name = _key(r["id"]), _text(r["n"], "对象名称")
        domain = r["dom"] or "待核业务域"
        entities[i] = name
        gaps = [] if r["tbl"] else ["尚未绑定数据集"]
        put(i, "entity", name, r["note"] or "待补充业务对象定义", domain, r,
            dict(business_key=r["key"], table_hint=r["tbl"], knowledge_gaps=gaps))
        for prop in _items(obj, "props"):
            p = _fields(prop, "p cn t note")
            p["idf"] = prop.get("idf", False)
            if type(p["idf"]) is not bool:
                raise ValueError(f"07 · {i} 的 idf 须为布尔值")
            field = p["p"]
            pid = "attr." + i + "." + _key(field)
            fields[i, field] = pid
            label = p["cn"] or field
            excerpt = {"id": r["id"] + "." + field, "object": r["id"], "prop": p}
            put(pid, "attribute", name + " · " + label, p["note"] or label, domain, excerpt,
                dict(value_type=p["t"], field_hint=field, identifier_hint=p["idf"]))
            put("has." + pid, "relation", name + "拥有" + label, "对象定义内声明的属性", domain, excerpt, {},
                **{"from": i, "to": pid, "predicate": "拥有属性", "relation_type": "has_attribute"})
        if (i, r["key"]) not in fields:
            gaps.append("唯一业务键待核对")
    if not entities:
        raise ValueError("07 · 请提供包含业务对象的审阅导出文件")
    for pred in _items(doc, "predicates"):
        p = _fields(pred, "id v domain range card cls")
        key = _key(p["id"])
        if key in predicates:
            raise ValueError(f"07 · 重复谓词编号 {key}")
        predicates[key] = p
    meta["predicates"] = list(predicates.values())
    for rel in _items(doc, "relations"):
        r = _fields(rel, "id a b v leftKey rightKey card kind order match note why predicateId")
        i, a, b = (_key(r[k]) for k in ("id", "a", "b"))
        verb = _text(r["v"], "关系名称")
        if a not in entities or b not in entities:
            raise ValueError(f"07 · 关系 {i} 缺少端点，请一并导出 {a} 和 {b}")
        refs, gaps = [], []
        for end, key in ((a, "leftKey"), (b, "rightKey")):
            if (end, r[key]) in fields:
                refs.append(fields[end, r[key]])
            else:
                gaps.append(entities[end] + "的关联键待核对")
        if r["predicateId"]:
            p = predicates.get(_key(r["predicateId"]))
            if not p or (p["domain"], p["range"], p["v"]) != (r["a"], r["b"], verb):
                gaps.append("谓词与关系的端点及含义待核对")
            r["predicate"] = p
        definition = "。".join(s for s in (r["note"], r["why"]) if s)
        put(i, "relation", f"{entities[a]} {verb} {entities[b]}", definition or "待核对关系成立条件",
            "业务关系", r, dict(cardinality=r["card"], join_hint=[r["leftKey"], r["rightKey"]],
                                order_hint=r["order"], source_class=r["kind"], knowledge_gaps=gaps),
            refs=refs, **{"from": a, "to": b, "predicate": verb, "relation_type": "business"})
    for term in _items(doc, "terms"):
        r = _fields(term, "id std to")
        for label in ("syn", "alias"):
            values = term.get(label, [])
            if not isinstance(values, list) or len(values) > 100:
                raise ValueError(f"07 · {label} 须为至多 100 项的文本列表")
            r[label] = [_text(v, label, limit=500) for v in values]
        put(_key(r["id"]), "term", _text(r["std"], "标准词"), r["to"] or "待核对指向", "业务术语", r,
            dict(candidate_synonyms=r["syn"], candidate_aliases=r["alias"], knowledge_gaps=["待核对别名范围及指向"]))
    for metric in _items(doc, "metricRefs"):
        r = _fields(metric, "id name")
        put(_key(r["id"]), "metric", _text(r["name"], "指标名称"), "仅有名称及来源编号，计算口径待核", "业务指标",
            r, dict(knowledge_gaps=["缺统计主体、时间、筛选、单位及取数依据"]))
    meta["gaps"] = []
    for gap in _items(doc, "gaps"):
        target = gap.get("targetRef") or {}
        if not isinstance(target, dict):
            raise ValueError("07 · 缺口的 targetRef 须为对象")
        info = _fields(gap, "t d impact gapType")
        info["targetRef"] = _fields(target, "id kind")
        meta["gaps"].append(info)
        key = _key(info["targetRef"]["id"]) if info["targetRef"]["id"] else None
        kind = info["targetRef"]["kind"]
        if key in assets and assets[key]["kind"] == ("entity" if kind == "object" else kind):
            excerpts[key].setdefault("gaps", []).append(info)
            text = " · ".join(x for x in (info["t"] or info["gapType"], info["d"] or info["impact"]) if x)
            assets[key]["properties"].setdefault("knowledge_gaps", []).append(text or "来源缺口待核")
    total = 0
    for key, excerpt in excerpts.items():
        text = json.dumps(excerpt, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        total += len(text.encode())
        if len(text) > 32000 or total > 4 * 1024 * 1024:
            raise ValueError("07 · 定义选摘过长，请按业务域拆分或缩短单条说明")
        _fragment(parsed, {"type": "definition_review", "asset_id": key}, text)
    return assets


def stage_definition(sem, source, assets, enabled, language):
    """Only add new IDs. Earlier drafts and human revisions keep their original citations."""
    from workbench.knowledge import normalize_asset

    revision = source["revisions"][-1]
    parsed = revision["parsed"]
    fragments = {f["location"]["asset_id"]: f for f in parsed["fragments"]}
    prior = set(source.get("definition_drafts", []))
    existing = {a["id"]: a for a in sem["assets"]}
    removed = sorted(prior - assets.keys())
    changed, new = [], []
    for key, asset in assets.items():
        previous = existing.get(key)
        if key in prior:
            if not previous or previous["kind"] != asset["kind"] or key in sem.get("redirects", {}):
                raise ValueError(f"07 · {key} 已合并、删除或改变类型，请核对身份后再导入")
            if not any(e.get("source_id") == source["id"] for e in previous["evidence"]):
                raise ValueError(f"07 · {key} 已更换依据，请核对来源身份")
            cited = {e["fragment_id"] for e in previous["evidence"] if e.get("source_id") == source["id"]}
            if fragments[key]["id"] not in cited:
                changed.append(key)
        elif enabled:
            if previous or key in sem.get("redirects", {}):
                raise ValueError(f"07 · 编号 {key} 已被其他资产占用，请选原来源更新或使用独立项目")
            f = fragments[key]
            evidence = dict(type="source", source_id=source["id"], revision=revision["revision"],
                            extraction_id=revision["current_extraction"], fragment_id=f["id"], quote=f["text"])
            new.append(normalize_asset(dict(asset, evidence=[evidence], status="draft")))
    if new:
        sem["assets"].extend(new)
        source["definition_drafts"] = sorted(set(prior) | {a["id"] for a in new})
    gap_count = len(parsed["structure"]["definition_review"]["gaps"])
    preserve = len(prior) - len(removed)
    if language == "zh":
        message = (f"07 · 新增草稿 {len(new)}，保留 {preserve}，来源变更 {len(changed)}，本次未见 {len(removed)}，"
                   f"原始缺口 {gap_count}。已有定义未覆盖。")
        if not enabled:
            message += "仅保存材料，勾选 07 后重导可生成草稿。"
        if changed or removed:
            message += "请核对 " + "、".join((changed + removed)[:6])
    else:
        message = (f"07 · {len(new)} drafts added, {preserve} retained, {len(changed)} changed in source, "
                   f"{len(removed)} missing, {gap_count} source gaps. Existing definitions preserved.")
        if not enabled:
            message += " Source only. Reimport with 07 enabled to create drafts."
        if changed or removed:
            message += " Review " + ", ".join((changed + removed)[:6])
    result = {"definition_review": dict(message=message, new=len(new), retained=preserve, source_gaps=gap_count,
                                        changed=changed, missing=removed)}
    if new:
        result["seeded"] = {"asset_ids": [a["id"] for a in new], "counts": dict(Counter(a["kind"] for a in new))}
    return result
