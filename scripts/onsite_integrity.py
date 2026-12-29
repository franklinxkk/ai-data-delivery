"""Reconcile registered child rows with existing controls on a normalized host snapshot."""
from fractions import Fraction
from math import isfinite


def candidates(assets):
    """Declared edges only. No guesses about control fields, scope, or provenance."""
    return [dict(parent=e['right'], child=e['left'], foreign_key=e['leftKey'],
                 parent_key=e['rightKey'], confirmed=False)
            for e in assets['relations'] if e['left'] != e['right']]


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _number(x):
    return type(x) in (int, float) and isfinite(x)


def _key(x):
    return _number(x) or (isinstance(x, str) and bool(x.strip()))


def _domain(values):
    _need(type(values) is list and values and all(map(_key, values)) and
          len(set(values)) == len(values), '状态列表应非空，逐项登记有效且不重复的文本或数值')
    return set(values)


def _column(table, name, label):
    _need(name in table['columns'], label + ' 未绑定到 ' + table['id'] + ' 的现有列')
    return table['columns'].index(name)


def _audit(tables, edges, spec, result):
    base = {'parent', 'child', 'foreign_key', 'count'}
    _need(type(spec) is dict and base <= spec.keys() <= base | {'sum', 'where'},
          '请指定 parent、child、foreign_key、count，可选 sum、where')
    for side in ('parent', 'child'):
        _need(type(spec[side]) is str and spec[side] in tables, '核对已登记表 ' + side)
        result[side] = spec[side]
    parent, child = tables[spec['parent']], tables[spec['child']]
    fk = _column(child, spec['foreign_key'], 'foreign_key')
    _need((child['id'], spec['foreign_key'], parent['id'], parent['key']) in edges,
          '请核对两张不同表之间已登记的子表外键与父表主键关系')
    pk = parent['columns'].index(parent['key'])
    ck = child['columns'].index(child['key'])
    count = _column(parent, spec['count'], 'count')
    _need(count != pk, 'count 应绑定父表封单行数，不能使用主键')
    total = value = state = None
    if 'sum' in spec:
        pair = spec['sum']
        _need(type(pair) is dict and set(pair) == {'parent', 'child'}, 'sum 需指定 parent 和 child 列')
        total = _column(parent, pair['parent'], 'sum.parent')
        value = _column(child, pair['child'], 'sum.child')
        _need(total not in (pk, count) and value not in (ck, fk), '合计字段不能复用主外键或行数')
    if 'where' in spec:
        rule = spec['where']
        _need(type(rule) is dict and set(rule) == {'column', 'include', 'known'},
              'where 需指定 column、include、known')
        state = _column(child, rule['column'], 'where.column')
        known, include = _domain(rule['known']), _domain(rule['include'])
        _need(include <= known, 'include 中的状态须在 known 登记')

    # Report locations on the host, never identifiers or amounts from customer rows.
    issues = {}

    def flag(code, table, col, row, action):
        name = table['columns'][col]
        key = (code, table['id'], name)
        if key not in issues:
            issues[key] = dict(code=code, table=table['id'], field=name,
                               first_row=row, count=0, next=action)
        issues[key]['count'] += 1

    result.update(parent_rows=len(parent['rows']), child_rows=len(child['rows']), included=0)
    if not parent['rows']:
        flag('no_controls', parent, pk, None, '缺少父表控制记录，请核对导出范围并补齐封单')
    groups, ambiguous = {}, set()
    for i, row in enumerate(parent['rows'], 1):
        key = row[pk]
        if not _key(key) or key in groups:
            flag('invalid_key', parent, pk, i, '补齐父表唯一主键，核对重复封单')
            ambiguous.add(key)
            continue
        groups[key] = [0, 0]
        if type(row[count]) is not int or row[count] < 0:
            flag('invalid_count', parent, count, i, '核对源系统封单行数，应为非负整数')
        if total is not None and not _number(row[total]):
            flag('invalid_total', parent, total, i, '补齐封单合计，零也须明确填写')

    seen = {}
    for i, row in enumerate(child['rows'], 1):
        if not _key(row[ck]) or row[ck] in seen:
            flag('invalid_key', child, ck, i, '核对子表唯一主键与重复导出')
            ambiguous.update((row[fk], seen.get(row[ck])))
            continue
        seen[row[ck]] = row[fk]
        group = groups.get(row[fk]) if _key(row[fk]) else None
        if group is None:
            flag('orphan', child, fk, i, '核对关联列、类型和对应父表封单，含未计入状态')
        if state is not None:
            if not _key(row[state]) or row[state] not in known:
                flag('unknown_state', child, state, i, '核对缺失或未登记的状态及计入范围')
                ambiguous.add(row[fk])
                continue
            if row[state] not in include:
                continue
        if group is None:
            continue
        result['included'] += 1
        group[0] += 1
        if value is not None:
            if not _number(row[value]):
                flag('invalid_value', child, value, i, '补齐计入行的数值，不能用零替代空值')
                group[1] = None
            elif group[1] is not None:
                # Compare normalized decimal values exactly, including mixed signs.
                group[1] += Fraction(str(row[value]))

    for i, row in enumerate(parent['rows'], 1):
        if row[pk] in ambiguous:
            continue
        n, amount = groups[row[pk]]
        if type(row[count]) is int and row[count] >= 0 and n != row[count]:
            flag('count_mismatch', parent, count, i, '逐单核对封单行数、计入状态与明细缺漏')
        if (total is not None and amount is not None and _number(row[total])
                and amount != Fraction(str(row[total]))):
            flag('sum_mismatch', parent, total, i, '逐单核对合计、明细数值和单位')
    result['issues'] = list(issues.values())


def validate(assets, checks):
    """Call after onsite_assets.collect and resolution of intake blockers."""
    results = []
    if type(checks) is not list or not checks:
        results.append(dict(index=None, ok=False, issues=[
            dict(code='invalid_checks', next='请提供非空的控制项列表')]))
    else:
        tables = {table['id']: table for table in assets['objects']}
        edges = {(e['left'], e['leftKey'], e['right'], e['rightKey'])
                 for e in assets['relations'] if e['left'] != e['right']}
        for i, spec in enumerate(checks):
            item = dict(index=i)
            try:
                _audit(tables, edges, spec, item)
            except ValueError as exc:
                item['issues'] = [dict(code='invalid_control', next=str(exc))]
            item['ok'] = not item['issues']
            results.append(item)
    return dict(ok=all(r['ok'] for r in results), checks=results, independent_verified=False)


def require_valid(assets, checks):
    report = validate(assets, checks)
    if not report['ok']:
        failed = next(r for r in report['checks'] if not r['ok'])
        raise ValueError('integrity check ' + str(failed['index']) + ' failed: ' + str(failed['issues'][0]))
    return report
