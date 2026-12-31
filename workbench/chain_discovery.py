"""Question-scoped physical leads. No graph edits, authority or business inference."""
from collections import defaultdict
import re

from workbench.relation_hints import _column_type, _locator, _table_names, _tokens


def _original(asset):
    return next((e for e in asset.get("evidence", []) if e.get("type") != "manual"
                 and e.get("source_id") and e.get("revision") and e.get("fragment_id")), None)


def _heading(table, evidence):
    # A quoted CREATE statement includes every column. Only rank its table caption here.
    caption = re.search(r"\bCOMMENT\s*=\s*'([^'\n]{1,180})'", evidence.get("quote", "")[-512:], re.I)
    return caption[1] if caption else (table["properties"].get("catalog", {}).get("comment")
                                       or table.get("definition", ""))[:180]


def _role(column):
    for role, tokens in (
        ("role", ("owner", "source", "type", "role", "kind", "tenant", "org", "operator")),
        ("state", ("status", "state", "valid", "deleted", "active", "flag")),
        ("time", ("date", "time", "at", "start", "end", "history", "effective")),
        ("key", ("id", "code", "no", "key", "uuid")),
    ):
        if set(column.split("_")).intersection(tokens):
            return role
    return "value"


def discover(assets, question, terms, tables, limit=12):
    """Rank tables, inspect short keys and retain alternate targets for human review."""
    if not isinstance(question, str) or not question.strip() or len(question) > 4096:
        raise ValueError("请提供本次业务问题，最多 4096 字符")
    if type(limit) is not int or not 1 <= limit <= 40:
        raise ValueError("limit 需为 1–40")
    for values in (terms, tables):
        if not isinstance(values, list) or len(values) > 64 or any(
                not isinstance(x, str) or not x.strip() or len(x) > 256 for x in values):
            raise ValueError("terms / tables 需为最多 64 个非空短词或名称")
    # A host can decompose a question into terms. Otherwise use only literal fragments.
    probes = terms or (re.findall(r"[a-zA-Z_][a-zA-Z_0-9]*", question)
                       + re.findall(r"(?=([一-鿿]{2}))", question))
    words = list(dict.fromkeys(w.strip().casefold() for w in probes[:64]))
    def hits(text):
        text = text.casefold()
        return {word for word in words if word in text}

    linked = [(a, _original(a)) for a in assets if a["kind"] in {"dataset", "field"}
              and a["status"] in {"draft", "confirmed"}]
    tabs, origins, columns, aliases = {}, {}, defaultdict(list), defaultdict(list)
    def origin(e):
        return e["source_id"], e["revision"], e.get("extraction_id")
    for tab, ev in linked:
        if not ev or tab["kind"] != "dataset":
            continue
        tid, name = tab["id"], tab["name"]
        tabs[tid], origins[tid] = tab, ev
        namespace, _, base = name.rpartition(".")
        parts = _tokens(base).split("_")
        for start in range(max(0, len(parts) - 5), len(parts)):
            for alias in _table_names("_".join(parts[start:])):
                aliases[(origin(ev), namespace, alias)].append(tid)
    for field, ev in linked:
        if not ev or field["kind"] != "field" or not field["properties"].get("column"):
            continue
        for tid in field["refs"]:
            if tid in tabs and origin(origins[tid]) == origin(ev):
                columns[tid].append((field, ev))

    scores, found, cards, edges = {}, set(), {}, defaultdict(set)
    for tid, tab in tabs.items():
        name, ev = tab["name"], origins[tid]
        title = _heading(tab, ev)
        label = hits(name + " " + title)
        covered, items = set(label), []
        for f, citation in columns[tid]:
            col, note = f["properties"]["column"], f.get("definition", "")
            token, match = _tokens(col), hits(col + " " + note)
            covered.update(match)
            role = _role(token)
            # Source/revision/extraction shared with the parent table. Scope each fragment to it.
            item = dict(column=col, role=role, meaning=note[:160], fragment_id=citation["fragment_id"])
            if token.endswith("_id") and not f["properties"].get("primary_key"):
                candidates = []
                for target in aliases[(origin(ev), name.rpartition(".")[0], token[:-3])]:
                    if tid == target:
                        continue
                    props = tabs[target]["properties"]
                    pk = props.get("primary_key", [])
                    if props.get("primary_key_invalid") or len(pk) != 1:
                        continue
                    key = [k for k, _ in columns[target] if k["properties"]["column"] == pk[0]]
                    if len(key) != 1 or not _column_type(f) or _column_type(f) != _column_type(key[0]):
                        continue
                    edges[tid].add(target)
                    target_name = tabs[target]["name"]
                    rank = (target_name in tables, _tokens(name).startswith(_tokens(target_name) + "_"),
                            _tokens(target_name) == token[:-3])
                    candidates.append((rank, key[0]["name"]))
                if candidates:
                    item["possible_keys"] = [k for _, k in sorted(candidates, reverse=True)[:3]]
                    item["target_count"] = len(candidates)
            rank = (bool(match), role == "state" or role == "role" or "possible_keys" in item, role != "value")
            items.append((rank, item))
        found.update(covered)
        scores[tid] = 4 * len(label) + len(covered)
        cap = 16 if name in tables else 6
        cards[tid] = dict(table=name, caption=title, evidence=_locator(ev),
                          primary_key=tab["properties"].get("primary_key"), matched=sorted(covered),
                          fields=[v for _, v in sorted(items, key=lambda p: p[0], reverse=True)[:cap]],
                          fields_omitted=max(0, len(items) - cap))
    anchors = {k for k, t in tabs.items() if t["name"] in tables}
    for start, targets in edges.items():
        if targets & anchors:
            scores[start] += 3 * len(targets & anchors)
        if start in anchors:
            for target in targets:
                scores[target] += 2
    ranked = sorted((k for k in tabs if scores[k] or k in anchors),
                    key=lambda k: (k not in anchors, -scores[k], tabs[k]["name"], k))
    return dict(question=question, status="review_only", business_rows_read=0,
                missing_terms=[t for t in terms if t.strip().casefold() not in found],
                missing_tables=sorted(set(tables) - {t["name"] for t in tabs.values()}),
                tables=[cards[k] for k in ranked[:limit]], tables_omitted=max(0, len(ranked) - limit),
                review=["未命中仅表示有效结构中未找到原词。请换称呼或指定表名，核对当前原文。",
                        "短键同名同型仅供排查。先分来源、租户、角色和历史时点，再核主键覆盖、重复与失联。",
                        "核对桥接表的一对多、状态、删除与空值。用一笔会改变结果的实例确认口径。"])
