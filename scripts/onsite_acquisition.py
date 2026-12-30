"""Read only host-installed customer registers. No paths, URLs or model inputs."""
from copy import deepcopy
import re
from threading import Lock
import time

if __package__:
    from . import ontology as o, ontology_intent as intent, onsite_custody as custody, onsite_decision as decision
else:
    import ontology as o, ontology_intent as intent, onsite_custody as custody, onsite_decision as decision


_FIXED = ('operation', 'batch', 'order', 'execution')
_HELP = {
    'registry': ('来源登记管理员', '核对客户批准时间、有效范围和完整上游登记后重查'),
    'operation': ('业务负责人', '取回生效的用途说明和排除例，核对收件部门后重查'),
    'batch': ('原始数据保管人', '按登记版本重取同批明细和依据，核对批次摘要后重查'),
    'order': ('收件部门', '取回对应业务月的签收原单，与执行单逐项复核'),
    'execution': ('执行部门', '按签收单号取回实际执行记录，核对部门和办理量'),
    'actions': ('办理凭单保管人', '重取独立原单，逐笔核对单号、部门、时间、冲销和合计'),
}


def _gap(feed, reason, *, registry=False):
    owner, step = _HELP.get('registry' if registry else feed, _HELP['actions'])
    return dict(feed=feed, reason=reason, owner=owner, next=step)


def _fetch(callback, scope, fields):
    try:
        row = deepcopy(callback(*scope))
    except Exception:
        raise ValueError('保管服务读取失败') from None
    o.require(type(row) is dict, '缺少原件或登记')
    o.require(row.get('enabled') is True, '未生效或已撤回')
    o.require(set(row) == set(('project entry month enabled '+fields).split()), '返回字段与登记协议不符')
    o.require((row['project'], row['entry'], row['month']) == scope, '项目、业务或月份不符')
    return row


def _trace(reg, feed):
    """Only registry edges count. Follow all parents, allowing diamonds but no cycles."""
    ref = reg['records'].get(feed)
    o.require(type(ref) is dict and set(ref) == {'source','version','digest'}
              and decision._name(ref['version']) and type(ref['digest']) is str
              and re.fullmatch('[0-9a-f]{64}', ref['digest']), '缺少来源、版本或原件摘要登记')
    edges, active = {}, set()

    def visit(key):
        o.require(decision._name(key), '无效的来源编号')
        o.require(key not in active, '上游登记形成循环')
        if key in edges:
            return
        o.require(len(active)+len(edges) < (128 if feed in _FIXED else 127), '来源链超过核验上限')
        node = reg['nodes'].get(key)
        o.require(type(node) is dict and set(node) == {'enabled','parents'}, '上游来源未登记')
        o.require(node['enabled'] is True, '上游来源未生效或已撤回')
        parents = node['parents']
        o.require(type(parents) is list and len(parents) <= 128, '上游登记不完整或超限')
        active.add(key)
        for parent in parents:
            visit(parent)
        active.remove(key)
        edges[key] = sorted(set(parents))

    visit(ref['source'])
    return ref, edges


def _plan(registry, feeds, scope, gaps, pinned):
    reg = _fetch(registry, scope, 'approved_at records nodes')
    at = reg['approved_at']
    o.require(type(at) is int and 0 < at <= time.time(), '缺少有效的原批准时间')
    o.require(type(reg['records']) is dict and type(reg['nodes']) is dict, '缺少原件或上游登记')
    plan, used = {}, {}
    # Select by registered provenance alone, before opening a single voucher.
    candidates = (pinned,) if pinned else tuple(k for k in feeds if k not in _FIXED)
    for feed in _FIXED + candidates:
        try:
            ref, edges = _trace(reg, feed)
            if feed != 'operation':
                chain = {intent.norm(key) for key in edges}
                for other, ancestors in used.items():
                    o.require(chain.isdisjoint(ancestors), '与 '+other+' 共用上游来源')
                used[feed] = chain
            plan[feed] = (ref, edges)
            if feed not in _FIXED:
                break
        except ValueError as exc:
            gaps.append(_gap(feed, str(exc), registry=True))
    return at, plan


def _original(callback, scope, feed, ref):
    row = _fetch(callback, scope, 'version data')
    o.require(row['version'] == ref['version'], '原件版本与登记不符')
    data = row['data']
    if feed not in _FIXED:
        o.require(type(data) is list and 0 < len(data) <= 100000, '缺少办理明细或超过十万笔')
    else:
        o.require(type(data) is dict, '原件格式不符')
    try:
        digest = o.digest(data)
    except (TypeError, ValueError, OverflowError, RecursionError):
        raise ValueError('原件包含无效数据') from None
    o.require(ref['digest'] == digest, '原件内容与登记摘要不符')
    if feed == 'operation':
        o.require(set(data) == {'owner','source','action','excluded'} and
                  all(type(x) is str and x.strip() for x in data.values()) and
                  data['action'].strip() != data['excluded'].strip(), '操作说明或排除例缺失或重复')
    if feed == 'batch':
        o.require(data.get('project') == scope[0], '原始批次所属项目不符')
        try:
            o.inspect(data)
        except (KeyError, TypeError, ValueError, OverflowError, IndexError):
            raise ValueError('原始批次的明细、关系或依据无效') from None
    if feed in ('order','execution'):
        fields = 'id entry month owner source amount terms '+('caption' if feed == 'order' else 'quote order')
        o.require(set(data) == set(fields.split()) and decision._name(data['id']), '原单字段或编号无效')
        try:
            o.require(o.number(data['amount']), '原单数量无效')
        except OverflowError:
            raise ValueError('原单数量超出范围') from None
        o.require((data.get('entry'), data.get('month')) == scope[1:], '原单业务或月份不符')
    return data


def _challenge(registry, feeds, scope, selected, plan, doc, report):
    """Only a fully verified conflicting total can contradict a valid primary.

    Do not switch sources or merge vouchers. A missing reserve is not evidence.
    Each additional register must be independent of the primary and the three
    transaction sources, for the same period and approval cutoff.
    """
    primary = {intent.norm(k) for k in plan[selected][1]}
    for name, read in feeds.items():
        if name in _FIXED or name == selected:
            continue
        gaps = report['gaps']
        try:
            at, other = _plan(registry, feeds, scope, [], name)
            if len(other) != 5 or at != doc['approved_at'] or any(other[k] != plan[k] for k in _FIXED):
                continue
            ref, edges = other[name]
            if not primary.isdisjoint(intent.norm(k) for k in edges):
                continue
            actions = _original(read, scope, name, ref)
            if (at, other) != _plan(registry, feeds, scope, [], name):
                raise ValueError('反证登记在查验期间变更')
        except ValueError as exc:
            gaps.append(_gap(name, str(exc)))
            continue
        candidate = dict(doc, actions=actions, origins=dict(doc['origins'], actions=sorted(edges)))
        try:
            custody._original(custody.Reader(lambda *_: candidate), *scope)
        except (ValueError, TypeError, OverflowError) as exc:
            if str(exc).startswith('actual action total differs from order or execution for '):
                gaps.append(_gap(name, '独立办理原单与所选来源合计冲突，请两方保管人按同一批次逐笔核对'))
                return False
            gaps.append(_gap(name, '备用明细的单号、范围、数量或时点不可靠'))
            continue
        report['checked'].append(name)
    return True


class Acquirer:
    """One host installation. Only successful reads bind a scope, never diagnostics."""
    def __init__(self, registry, feeds):
        o.require(callable(registry) and type(feeds) is dict and 5 <= len(feeds) <= 20
                  and set(_FIXED) < set(feeds) and 'registry' not in feeds
                  and all(decision._name(k) and callable(v) for k,v in feeds.items()),
                  '请由宿主固定登记、四路原件和办理凭单的只读回调')
        self._registry, self._feeds = registry, feeds.copy()
        self._pins, self._lock = {}, Lock()

    def _load(self, scope, report, bind):
        o.require(all(decision._name(v) for v in scope), '请提供项目、业务和月份')
        o.period(scope[2])
        with self._lock:
            prior = self._pins.get(scope)
        gaps = report['gaps']
        pinned = prior[0] if prior else None
        at, plan = _plan(self._registry, self._feeds, scope, gaps, pinned)
        if len(plan) != 5:
            return
        selected = report['selected'] = next(k for k in plan if k not in _FIXED)
        # Bind the exact graph, versions and feed identity, including after a host restart.
        identity = selected, at, {k:o.digest(v) for k,v in plan.items()}
        if prior and prior != identity:
            if prior[1] != at:
                raise ValueError('批准时间已变更，请复核后重新签发')
            for feed, fingerprint in identity[2].items():
                if prior[2].get(feed) != fingerprint:
                    gaps.append(_gap(feed, '已核原件登记发生变更，请复核后重新签发', registry=True))
            return
        data = {}
        for feed, (ref, _) in plan.items():
            try:
                data[feed] = _original(self._feeds[feed], scope, feed, ref)
            except ValueError as exc:
                gaps.append(_gap(feed, str(exc)))
        if len(data) != 5:
            return
        origins = {k:sorted(plan[k][1]) for k in ('batch','order','execution')}
        origins['actions'] = sorted(plan[selected][1]) + ['acquisition-'+o.digest([scope,identity])]
        actions = data.pop(selected)
        doc = dict(project=scope[0], entry=scope[1], month=scope[2], enabled=True,
                   approved_at=at, origins=origins, actions=actions, **data)
        # Reuse the verified contract for scope, unique IDs, chronology and exact sums.
        try:
            custody._original(custody.Reader(lambda *_: doc), *scope)
        except (ValueError, TypeError, OverflowError) as exc:
            if 'operation, order and execution' in str(exc):
                gaps.append(_gap('execution', '操作、收件和执行原单的编号、部门、来源或数量不匹配'))
            elif 'action total' in str(exc):
                gaps.append(_gap(selected, '实际办理合计与收件或执行量不符'))
            else:
                gaps.append(_gap(selected, '办理凭单的范围、单号、时间或数量无效'))
            return
        if not _challenge(self._registry, self._feeds, scope, selected, plan, doc, report):
            return
        if _plan(self._registry, self._feeds, scope, [], selected) != (at, plan):
            raise ValueError('查验期间来源登记变化，请重取原件')
        if bind:
            with self._lock:
                o.require(self._pins.setdefault(scope, identity) == identity,
                          '并发查验的来源登记不一致，请重新核对')
        report['ready'] = True
        return doc

    def _run(self, scope, bind):
        report = dict(ready=False, selected=None, gaps=[], checked=[])
        try:
            doc = self._load(scope, report, bind)
        except ValueError as exc:
            report['gaps'].append(_gap('registry', str(exc)))
            doc = None
        return report, doc

    def inspect(self, project, entry, month):
        """Local diagnostics only. No originals, totals or callback exceptions."""
        return self._run((project,entry,month), False)[0]

    def read(self, project, entry, month):
        report, doc = self._run((project,entry,month), True)
        if doc is None:
            raise ValueError(' / '.join(g['feed']+' '+g['reason'] for g in report['gaps']))
        return doc
