"""Read-only, offline review of a repair/v1 proposal. No source data is modified here."""
from base64 import b64encode
from hashlib import sha256
from html import escape
import json

from flow import fingerprint


def _routes(report):
    for change in report.get("schema", []):
        for match in change.get("compare", []):
            yield None, match.get("routes", {})
    for probe in report.get("probes", []):
        for effect in probe.get("effects", []):
            yield effect.get("month"), effect.get("routes", {})


def build(state, report, plan, *, legacy=False):
    """Bind just the relevant labels, consumers and versioned route definitions."""
    active = state.get("active")
    versions = state.get("versions", {})
    model = versions.get(active, {})
    dictionary = model.get("business", {}).get("dictionary", {})
    used, paths, outputs = set(), {}, set()
    for table, key, _, field, _, _ in plan.get("updates", []):
        used.update((f"{table}.{key}", f"{table}.{field}"))
    for table, fields in plan.get("rename", {}).items():
        used.update(f"{table}.{field}" for field in [*fields, *fields.values()])
    for table, fields in plan.get("drop", {}).items():
        used.update(f"{table}.{field}" for field in fields)
    for month, routes in _routes(report):
        outputs.update(routes)
        version = state.get("periods", {}).get(month, {}).get("version", active)
        nodes = versions.get(version, {}).get("spec", {}).get("nodes", {})
        for path in routes.values():
            for name in path:
                if name in nodes:
                    paths.setdefault(month or "当前模型", {})[name] = nodes[name].get("definition", "")
    feeds = {}
    for name, view in state.get("views", {}).items():
        keys = view if isinstance(view, list) else view.get("fields", [])
        shared = [k for k in keys if k in outputs]
        if shared:
            feeds[name] = shared
    summary = {}
    if not legacy:
        if report.get("schema"):
            summary["feeds_kind"] = "potential"
        else:
            # Routes are evidence for a single intervention, not a complete impact list.
            summary["feeds_kind"] = "observed"
            actual = {}
            for record in report.get("history", {}).values():
                for name in record["consumers"]:
                    actual.setdefault(name, set()).update(record.get("feed_fields", {}).get(name, []))
            feeds = {name: sorted(keys) for name, keys in actual.items()}
    scope=model.get("spec", {}).get("scope", "")
    if not legacy and len(versions)>1:
        # A free-text introduction can outlive a change of attribution. The
        # periods and their versioned definitions are authoritative here.
        months=sorted(report.get("history",{}))
        scope=("历史数据修复 · " + "、".join(months)) if months else "核对来件字段映射"
    return dict(**summary, scope=scope, fields={
        k: {p: dictionary[k][p] for p in ("label", "unit") if dictionary[k].get(p)}
        for k in sorted(used) if k in dictionary}, feeds=feeds, paths=paths)


def _value(v):
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def _list(items):
    return "、".join(map(str, items)) or "无"


def _actions(ticket):
    plan = ticket.get("plan", {})
    fields = ticket.get("review", {}).get("fields", {})

    def field(table, key):
        raw = f"{table}.{key}"
        entry = fields.get(raw, {})
        unit = entry.get("unit")
        return ((str(entry["label"]) + " " if entry.get("label") else "") +
                raw + (f"（{unit}）" if unit else ""))

    for table, mapping in plan.get("rename", {}).items():
        for old, new in mapping.items():
            yield "改名", f"{field(table, old)} → {field(table, new)}"
    for table, excluded in plan.get("drop", {}).items():
        for col in excluded:
            yield "移除整列", field(table, col) + "（涉及副本全部行，包括新增记录）"
    for row in plan.get("updates", []):
        if not isinstance(row, list) or len(row) != 6:
            yield "资料不全", _value(row)
            continue
        table, key, pk, name, observed, prior = row
        yield "还原", (f"{field(table, key)}={_value(pk)} · {field(table, name)}  "
                     f"{_value(observed)} → {_value(prior)}")


def _mapping(ticket):
    plan = ticket.get("plan", {})
    return bool(ticket.get("requires_mapping_confirmation") or plan.get("rename") or plan.get("drop"))


def _facts(ticket):
    report = ticket.get("diagnosis", {})
    if _mapping(ticket):
        for issue in report.get("schema", []):
            for match in issue.get("compare", []):
                counts = _list(f"{k} 相同 {v}/{match.get('shared', '?')}"
                               for k, v in match.get("equal", {}).items())
                yield f"与原列 {issue.get('table')}.{match.get('field')} 比对 · {counts}"
                case = match.get("example")
                if case:
                    yield (f"样例 {_value(case.get('key'))} · 原值 {_value(case.get('prior'))}"
                           f" · 来件 {_value(case.get('now'))}")
        feeds = ticket.get("review", {}).get("feeds", {})
        yield "可能涉及 " + (_list(feeds) if feeds else "未提供下游清单") + "（改名前无法核实实际差异）"
        yield "请核对列的含义、单位、适用范围及移除授权。历史值相同不能证明业务等价。"
    for m, item in report.get("history", {}).items():
        yield f"{m} 来件与已发布结果相差 {item.get('differences', '?')} 处 · 受影响下游 {_list(item.get('consumers', []))}"
        for ex in item.get("examples", [])[:1]:
            yield (f"例 {'/'.join(map(str, ex.get('path', [])))} · 已发布 {_value(ex.get('before'))}"
                   f" · 来件 {_value(ex.get('after'))}")
    if not _mapping(ticket):
        yield "请核对原始业务凭据，确认来件改动并非已授权的历史更正。"
    left = [f"{p.get('table')} {_value(p.get('key'))}.{p.get('field')}"
            for p in report.get("probes", []) if not p.get("effects")]
    if left:
        yield "单项试还原未见影响，保留来件值 · " + _list(left)
    new = [f"{k} {v['new']} 条" for k, v in report.get("unmatched_keys", {}).items() if v.get("new")]
    if new:
        yield "新增主键未参与历史比对 · " + _list(new)
    paths = {}
    for _, routes in _routes(report):
        for route in routes.values():
            if route:
                paths.setdefault(tuple(route[:-1]), {})[route[-1]] = None
    for steps, targets in paths.items():
        yield "排查路径 " + " → ".join([*map(str, steps), _list(targets)])
    months = ticket.get("verified_history", [])
    if months:
        yield f"临时副本已回放 {_list(months)}，各月结果与下游输出均与已发布记录一致。"
    else:
        yield "缺少历史回放凭据。"


def plain(ticket):
    """Compact business reading for reviewers. Deliberately omits the full trace and hashes."""
    heading = ticket.get("review", {}).get("scope") or "业务数据修复"
    return "\n".join([str(heading), "仅拟修复新副本 · 来件值 → 建议值 · 未提交",
                      *(kind + " " + text for kind, text in _actions(ticket)), *_facts(ticket),
                      "审核后仍需生成副本并执行当期核对。"])


def _valid(ticket):
    payload = {k: v for k, v in ticket.items() if k != "revision"}
    plan = ticket.get("plan", {})
    months = ticket.get("verified_history")
    diag = ticket.get("diagnosis", {})
    if not (ticket.get("format") == "repair/v1" and ticket.get("status") == "pending_review"
            and all(ticket.get(k) for k in ("source", "baseline", "receipt", "verified_history", "diagnosis"))
            and isinstance(months, list) and all(isinstance(m, str) and m.strip() for m in months)
            and not diag.get("truncated", True) and not diag.get("without_key")
            and not any(x.get("missing") for x in diag.get("unmatched_keys", {}).values())
            and ((set(plan) == {"updates"} and plan["updates"] and diag.get("probes") and diag.get("history"))
                 or (set(plan) <= {"rename", "drop"} and plan.get("rename") and diag.get("schema")
                     and ticket.get("requires_mapping_confirmation") is True))
            and all(kind != "资料不全" for kind, _ in _actions(ticket))):
        return False
    return fingerprint(payload) == ticket.get("revision")


_SCRIPT = """
'use strict';
const el=id=>document.getElementById(id);
const form=el('form'), mapping=el('mapping'), out=el('download');
function validate(){
  const approve=el('yes').checked;
  mapping.disabled=!approve;
  if(!approve) mapping.checked=false;
  out.disabled=!(el('reviewer').value.trim() && el('basis').value.trim() &&
    (el('no').checked || (approve && (mapping.hidden || mapping.checked))));
}
window.addEventListener('pageshow',()=>{form.reset();validate();});
form.addEventListener('input',validate);
form.addEventListener('submit',event=>{
  event.preventDefault();
  validate();
  if(out.disabled) return;
  const result={ticket:el('revision').textContent,approve:el('yes').checked,
    reviewer:el('reviewer').value.trim(),basis:el('basis').value.trim(),
    confirm_mapping_and_exclusions:!mapping.hidden && mapping.checked && el('yes').checked};
  const link=document.createElement('a');
  link.href=URL.createObjectURL(new Blob([JSON.stringify(result,null,2)],{type:'application/json'}));
  link.download=(result.approve?'approval-':'return-')+result.ticket.slice(0,12)+'.json';
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),30000);
  el('feedback').textContent='已请求下载'+(result.approve?'通过':'退回')+'决定。请核对下载文件，尚未执行数据修复。';
});
"""

_STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#f0f4f5;color:#172c3d;font:16px/1.65 system-ui,'Microsoft YaHei',sans-serif}
main{max-width:1030px;margin:auto;padding:24px;overflow-wrap:anywhere}
header{border-top:5px solid #157768;padding:18px 0}
h1{font-size:1.55rem;line-height:1.35;margin:8px 0}h2{font-size:1.06rem;margin:0 0 12px}
small,code{color:#485e6a}strong{color:#086453}
section,details,form{padding:20px;background:white;border-radius:10px;border:1px solid #cedbdd;margin:0 0 14px}
article{display:grid;grid-template-columns:6em 1fr;gap:8px;padding:8px 0;border-top:1px solid #e3eaec}
article span{white-space:pre-wrap;unicode-bidi:plaintext}
b{color:#9d3909}.warn{padding:10px 14px;background:#fff1de;border-left:4px solid #c25b1e}
p{margin:6px 0}summary,label,button{cursor:pointer}summary{font-weight:bold}
pre{white-space:pre-wrap;font-size:.875rem;max-height:55vh;overflow:auto;background:#f2f6f6;padding:12px}
input,button,textarea{font:inherit;accent-color:#086453}
input[type=text],textarea{display:block;width:100%;padding:8px;border:1px solid #9eb1b6;border-radius:5px;margin:5px 0 12px}
input[type=radio],input[type=checkbox]{width:1.1em;height:1.1em;vertical-align:middle}
button{border:none;border-radius:6px;padding:10px 16px;background:#086453;color:white;margin:10px 0}
button:disabled{background:#dfe7ea;color:#475563;cursor:not-allowed}
@media(max-width:600px){main,section,details,form{padding:12px}article{grid-template-columns:1fr;gap:0}}
@media print{form{display:none}body{background:white}article{break-inside:avoid}}
"""


def _form(mapping):
    hidden = "" if mapping else " hidden"
    return f"""
<form id="form" autocomplete="off">
<h2>审核决定</h2>
<label><input id="yes" type="radio" name="choice" required> 通过本单全部动作</label>
　<label><input id="no" type="radio" name="choice"> 退回复核</label>
<p{hidden}><label><input id="mapping" type="checkbox" disabled{hidden}>
我已按业务凭据核准改名映射及所有排除列，允许在副本中执行。</label></p>
<label>审核人<input type="text" id="reviewer" placeholder="填写姓名或工号" required></label>
<label>审核依据或退回原因<textarea id="basis" rows="2" required
 placeholder="填写工单编号、原始凭据引用及判断理由。请勿填写密码或密钥。"></textarea></label>
<small>此页仅在本机生成决定文件，无身份认证或电子签名。请通过已授权的渠道交回文件。
退回时不得执行修复。通过后仍须核验原单、生成新副本并核对当期业务。</small><br>
<button type="submit" id="download" disabled>下载审核决定 JSON</button>
<p id="feedback" role="status"></p>
</form><script>{_SCRIPT}</script>"""


def _trace(ticket):
    for p in ticket.get("diagnosis", {}).get("probes", []):
        for e in p.get("effects", []):
            yield (f"{p.get('table')} {_value(p.get('key'))}.{p.get('field')} · {e.get('month')} "
                   f"单项试还原消除 {e.get('restored', '?')} 处差异，"
                   f"另改变 {e.get('other_differences', '?')} 处且未恢复原结果。")
            for path in e.get("routes", {}).values():
                yield " → ".join(map(str, path))
            for ex in e.get("examples", []):
                yield (f"{'/'.join(map(str, ex.get('path', [])))} · 已发布 {_value(ex.get('before'))}"
                       f" · 来件 {_value(ex.get('after'))}")
    for period, nodes in ticket.get("review", {}).get("paths", {}).items():
        for name, definition in nodes.items():
            yield f"{period} · {name} · {definition}"


def render(ticket):
    """Self-contained HTML. All dynamic data is text, never executable content."""
    try:
        return _render(ticket)
    except (KeyError, AttributeError, TypeError, ValueError, IndexError):
        return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
                '<title>工单格式错误</title><p>无法核对动作或证据，请重新生成完整工单。</p></html>')


def _render(ticket):
    seal = b64encode(sha256(_SCRIPT.encode("utf-8")).digest()).decode("ascii")
    html = [f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none';
form-action 'none'; style-src 'unsafe-inline'; script-src 'sha256-{seal}'">
<title>数据修复审核单</title><style>{_STYLE}</style></head><body><main>
<header><strong>数据修复审核单　/　仅新副本</strong>
<h1>{escape(str(ticket.get('review', {}).get('scope') or '业务数据修复'))}</h1>
原始来件与已发布记录保持不变。尚未提交修复。</header>"""]
    valid = _valid(ticket)
    if not valid:
        html.append('<p class="warn">仅供查阅。工单不完整、状态不符或内容已变更，请重新生成待审核原单。</p>')
    html.append("<section><h2>拟执行的动作　<small>来件值 → 建议值</small></h2>")
    if _mapping(ticket):
        html.append('<p class="warn">整列操作将影响副本内所有记录。需另行确认字段映射与排除项。</p>')
    for kind, action in _actions(ticket):
        html.append(f"<article><b>{escape(kind)}</b><span>{escape(action)}</span></article>")
    html.append("</section><section><h2>影响与核对依据</h2>")
    for fact in _facts(ticket):
        html.append(f"<p>{escape(fact)}</p>")
    html.append("</section>")
    trace = list(_trace(ticket))
    if trace:
        html.append("<details><summary>查看业务对象与计算证据</summary>")
        html.extend("<p>" + escape(line) + "</p>" for line in trace)
        html.append("</details>")
    raw = escape(json.dumps(ticket, ensure_ascii=False, indent=2))
    html.append(f"""<details><summary>原始工单、输入指纹与完整链路</summary>
<p>原始差异样例中 before 为已发布值，after 为来件值。</p><pre>{raw}</pre></details>
<p><small>绑定的工单版本　</small><code id="revision">{escape(str(ticket.get('revision','缺失')))}</code></p>""")
    if valid:
        html.append(_form(_mapping(ticket)))
    return "".join(html) + "</main></body></html>"
