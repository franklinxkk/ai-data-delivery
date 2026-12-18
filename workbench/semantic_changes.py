"""Compare supplied deliveries. No current-project lookup, writes or semantic inference."""
from collections import Counter, defaultdict, deque

from workbench.semantic_package import (
    PackageError, _blocking, _json, _page, _physical_columns, _strings, dependency_refs, project_dependencies,
)


def impact_links(index, redirects, changed, *, include_execution=True, from_snapshot=False):
    """One shortest path back to a changed prerequisite per dependent, even in cycles."""
    if not from_snapshot:
        index, _ = project_dependencies(index, redirects)
    fields = _physical_columns(index, redirects)
    parents = defaultdict(set)
    for aid, asset in index.items():
        for ref in dependency_refs(asset, redirects, fields, include_execution):
            parents[redirects.get(ref, ref)].add(aid)
    via = dict.fromkeys(sorted(changed))
    queue = deque(via)
    while queue:
        node = queue.popleft()
        for parent in sorted(parents[node]):
            if parent not in via:
                via[parent] = node
                queue.append(parent)
    return via


def impact_path(via, aid):
    """Follow dependent_via to its endpoint (the affected object is a key, the cause isn't)."""
    path = [aid]
    while aid in via:
        aid = via[aid]
        path.append(aid)
    return path


def _changed_keys(left, right):
    # Missing, JSON null, zero and false are distinct. Lists keep their order.
    return sorted(k for k in left.keys() | right.keys()
                  if k not in left or k not in right or _json(left[k]) != _json(right[k]))


def _identity(package):
    m = package.manifest
    return {"snapshot_id": m["snapshot_id"], "source_revision": m.get("source_revision"),
            "model_sha256": m["model_sha256"], "sources_sha256": m["files"]["sources.json"],
            "task_sha256": m["files"].get("task.json"),
            "draft": m["draft"], "package_complete": not _blocking(package.actual_issues),
            "asset_count": len(package.index), "task_id": (package.task_record or {}).get("request", {}).get("id"),
            "control_decision": (package.control_record or {}).get("decision")}


def _scope(package, ids):
    if not ids:
        return set(package.index)
    roots = [package.redirects.get(aid, aid) for aid in ids]
    return package._required([aid for aid in roots if aid in package.index])[0]


def _evidence(package, aid):
    # A source head, extraction, warning or surrounding passage may change even
    # when the asset JSON is identical. Never compare a truncated CLI preview.
    rows = package._evidence_rows(aid, full_warnings=True)
    for row in rows:
        # Older subgraph exports copied the reader's selection marker into source_coverage.
        parse = row.get("parse", {})
        if parse.get("source_coverage") == parse.get("coverage") == "selected_evidence_fragments":
            del parse["source_coverage"]
    return _json(rows)


def _differences(before, after, aid):
    old, new = before.index[aid], after.index[aid]
    keys = _changed_keys(old, new)
    if "properties" in keys and "properties" in old and "properties" in new:
        keys.remove("properties")
        keys.extend("properties." + k for k in _changed_keys(old["properties"], new["properties"]))
    if "evidence" not in keys and _evidence(before, aid) != _evidence(after, aid):
        keys.append("source_context")
    return keys


def _diagnostics(package, selected):
    """Compare only diagnostics in scope. Do not echo quotes in the report."""
    issues = defaultdict(list)
    for item in package._issues_for(selected):
        affected = set(item.get("asset_ids", []))
        if item.get("asset_id"):
            affected.add(item["asset_id"])
        for aid in affected & selected or {None}:
            issues[aid].append(_json(item))
    return {aid: sorted(items) for aid, items in issues.items()}


def _redirect_delta(before, after, selected, ids):
    old, new = before.redirects, after.redirects
    return {key: {"baseline": old.get(key), "target": new.get(key)}
            for key in _changed_keys(old, new)
            if not ids or key in ids or old.get(key) in selected or new.get(key) in selected}


def compare_packages(before, after, *, asset_ids=None, limit=50, offset=0):
    """Compare exact IDs within one project. A missing delivery is not a deletion."""
    _page(limit, offset)
    ids = _strings([] if asset_ids is None else asset_ids, "asset_ids")
    project = before.manifest.get("project_id")
    if not isinstance(project, str) or not project.strip() or project != after.manifest.get("project_id"):
        raise PackageError("PROJECT_MISMATCH", "请提供同一项目的两份包。跨项目的同名、同 ID 不能自动认作同一对象。",
                           baseline_project=project, target_project=after.manifest.get("project_id"))
    for aid in ids:
        if not any(aid in p.index or aid in p.redirects for p in (before, after)):
            raise PackageError("UNKNOWN_ID", "两包都没有该 ID，请分别搜索后重选。", asset_id=aid)
    left, right = _scope(before, ids), _scope(after, ids)
    selected = left | right
    redirects = _redirect_delta(before, after, selected, ids)
    old_issues, new_issues = _diagnostics(before, left), _diagnostics(after, right)
    changes = {}
    for aid in sorted(selected):
        old, new = before.index.get(aid), after.index.get(aid)
        row = {"asset_id": aid, "name": (new or old)["name"]}
        if not old or not new:
            row["kind"] = "target_only" if new else "baseline_only"
        else:
            keys = _differences(before, after, aid)
            if aid in left and aid in right and old_issues.get(aid) != new_issues.get(aid):
                keys.append("diagnostics")
            if keys:
                row.update(kind="changed", fields=keys)
            elif aid in left and aid in right:
                continue
            else:
                row["kind"] = "dependency_scope_changed"
        if (aid in left) != (aid in right):
            row["in_focus"] = {"baseline": aid in left, "target": aid in right}
        if aid in redirects:
            row["redirect"] = redirects[aid]
        changes[aid] = row

    # Walk both graphs. A removed link cannot be recovered from the target alone.
    # A changed redirect can affect a referring asset whose raw ID has not changed.
    changed = set(changes)
    for side, p, scope in (("baseline", before, left), ("target", after, right)):
        direct = changed & scope
        direct.update(redirects)
        bindings = {key: val for key, val in p.redirects.items() if key not in redirects}
        via = impact_links({aid: p.index[aid] for aid in scope}, bindings, direct,
                           include_execution=p.manifest["scope"].get("include_execution", False), from_snapshot=True)
        for aid in via.keys() - direct:
            row = changes.setdefault(aid, {"asset_id": aid, "name": p.index[aid]["name"], "kind": "dependent"})
            row[side + "_via"] = via[aid]
    for key, redirect in redirects.items():
        if key not in changes:
            changes[key] = {"asset_id": key, "kind": "redirect_changed", "redirect": redirect}

    old_task = (before.task_record or {}).get("request", {})
    new_task = (after.task_record or {}).get("request", {})
    task_fields = _changed_keys(old_task, new_task)
    scope_fields = _changed_keys(before.manifest["scope"], after.manifest["scope"])
    flags = [k for k in ("draft", "format_version") if before.manifest[k] != after.manifest[k]]
    if old_issues.get(None) != new_issues.get(None):
        flags.append("diagnostics")
    ordered = sorted(changes)
    page = [changes[aid] for aid in ordered[offset:offset + limit]]
    total = len(ordered)
    truncated = offset > 0 or offset + len(page) < total
    scope_changed = bool(scope_fields) if not ids else "include_execution" in scope_fields
    review = bool(changes or task_fields or flags or scope_changed)
    return {"status": "compared", "project_id": project, "baseline": _identity(before), "target": _identity(after),
            "decision": "needs_review" if review else "no_difference_detected",
            "focus_ids": ids, "task_fields": task_fields, "package_fields": flags, "scope_fields": scope_fields,
            "counts": dict(Counter(row["kind"] for row in changes.values())),
            "changes": page, "total": total, "limit": limit, "offset": offset, "truncated": truncated,
            "next_offset": offset + limit if offset + limit < total else None,
            "comparison_complete": not truncated, "is_latest": "unknown_offline",
            "answer_verified": False, "authorization_granted": False,
            "boundary": "Delivered scope only. Follow *_via and read context and sources in each package. "
                        "仅比较交付范围。单侧出现不能推断新增或删除。沿 *_via 核对两边定义、原文和适用条件。"}
