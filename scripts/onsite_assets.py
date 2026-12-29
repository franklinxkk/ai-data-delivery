"""Read-only intake for ontology assets and semantic_read articles exports.

Only declared columns determine the order of dictionary rows. Object.fields
is an optional column -> meaning dictionary, never an executable mapping.
Keep the returned assets at the host. Only the report omits rows and quotes.
"""
import calendar
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date
import re

if __package__:
    from . import ontology as o
else:
    import ontology as o


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _ident(value):
    if isinstance(value, str):
        try:
            o.ident(value)
            return value
        except ValueError:
            pass
    return ''


def _issue(items, code, reason, action, **where):
    items.append(dict(code=code, reason=reason, next=action, **where))


def _table(table, index, report):
    stop, gaps = report['blockers'], report['gaps']
    name = _ident(table.get('id'))
    cols, key, rows = table.get('columns'), _ident(table.get('key')), table.get('rows')
    if not name or not _text(table.get('name')):
        _issue(stop, 'invalid_table', '表标识或名称缺失或无效', '核对表 id 与 name', table=name, index=index)
        return
    if (not isinstance(cols, list) or not cols or not all(map(_ident, cols))
            or len(set(c.lower() for c in cols)) != len(cols)):
        _issue(stop, 'invalid_columns', '列清单缺失、重复或标识无效',
               '按导出顺序声明 columns，用字母开头的英文标识，中文说明放 fields', table=name)
        return
    if key not in cols:
        _issue(stop, 'invalid_key', '未声明单列主键或主键不在列清单',
               '提供能唯一识别一行的现有列，复合键请在来源提供稳定标识', table=name, field=key)
    if not isinstance(rows, list):
        _issue(stop, 'missing_rows', '缺少行列表', '提供按列排列的行数组或以列名为键的记录列表', table=name)
        return
    fields = table.get('fields', {})
    info = dict(id=name, name=table['name'], key=key, columns=cols[:], rows=len(rows), missing={}, fields={})
    report['objects'].append(info)
    declared = set(cols)
    if not isinstance(fields, dict):
        _issue(stop, 'invalid_fields', '字段说明格式错误', '提供列名到说明文字的映射', table=name)
    else:
        for field, meaning in fields.items():
            if field not in declared or not _text(meaning):
                _issue(stop, 'invalid_field', '字段说明没有对应列或内容为空',
                       '按当前 columns 修正对应关系和说明', table=name, field=_ident(field))
            else:
                info['fields'][field] = meaning
    if not rows:
        _issue(gaps, 'no_rows', '表中没有记录', '使用该表前核对导出期间和数据是否到齐', table=name)
        return
    if isinstance(rows[0], dict) and all(isinstance(row, dict) for row in rows):
        # Count supplied keys once. Sparse inputs can have many rows and many omitted columns.
        supplied = Counter(field for row in rows for field in row)
        before = len(stop)
        for field in cols:
            if supplied[field] < len(rows):
                _issue(stop, 'missing_column', '记录缺少声明的字段', '核对导出列，确为空值时显式提供 null',
                       table=name, field=field, count=len(rows)-supplied[field])
        for field, count in supplied.items():
            if field not in declared:
                _issue(stop, 'extra_column', '记录包含未声明字段', '核对列名和 columns 后重新导出',
                       table=name, field=_ident(field), count=count)
        if len(stop) != before:
            return  # A second import must still see the omission, not a newly manufactured NULL.
        rows = table['rows'] = [[row[c] for c in cols] for row in rows]
    if any(not isinstance(row, list) or len(row) != len(cols) for row in rows):
        _issue(stop, 'row_shape', '行类型混用或列数不符', '统一行格式并按 columns 核对每一列', table=name)
        return
    for i, field in enumerate(cols):
        values = [row[i] for row in rows]
        bad = sum(not (x is None or isinstance(x, str) or
                       (type(x) is int and -(2**63) <= x < 2**63) or
                       (type(x) is float and o.number(x))) for x in values)
        if bad:
            _issue(stop, 'invalid_value', '字段值超出本体可读取范围',
                   '使用文本、64 位整数、有限小数或 null，长编号请按文本导出',
                   table=name, field=field, count=bad)
            continue
        missing = values.count(None)
        if missing:
            info['missing'][field] = missing
            if field != key:
                _issue(gaps, 'null_value', '字段有空值', '核对空值含义和使用范围，不按零处理',
                       table=name, field=field, count=missing)
        if field == key and (missing or '' in values or len(set(values)) != len(values)):
            _issue(stop, 'invalid_key', '主键为空或重复', '核对一行代表什么并更正主键或导出范围',
                   table=name, field=field)


def _relations(assets, report, usable):
    tables = {t['id']: t for t in report['objects']}
    seen = set()
    for index, edge in enumerate(assets['relations']):
        keys = ('left', 'leftKey', 'right', 'rightKey')
        clean = {k: _ident(edge.get(k)) if isinstance(edge, dict) else '' for k in keys}
        pair = tuple(clean.values())
        left, src, right, dst = pair
        if (left not in tables or src not in tables[left]['columns'] or
                right not in tables or dst != tables[right]['key'] or not dst or pair in seen):
            _issue(report['blockers'], 'invalid_edge', '关联重复、表或字段缺失，或目标不是声明的主键',
                   '核对左表关联列与右表唯一主键，去除重复声明', edge=clean, index=index)
            continue
        seen.add(pair)
        report['relations'].append(clean)
        # A missing knowledge file must not hide a broken link between readable tables.
        if left in usable and right in usable:
            source, target = usable[left], usable[right]
            i, j = source['columns'].index(src), target['columns'].index(dst)
            ids = {row[j] for row in target['rows']}
            count = sum(row[i] not in ids for row in source['rows'])
            if count:
                _issue(report['gaps'], 'unmatched', '左表存在无法关联到右表的记录',
                       '同时使用两表前核对主外键、类型及导出范围', edge=clean, count=count)


def _article(doc):
    """Verify individual identities. Return metadata only, never the assertion."""
    o.ident(doc['id'])
    o.period(doc['month'])
    o.require(all(_text(doc[k]) for k in ('title', 'version', 'text')), 'empty document')
    result = dict(id=doc['id'], title=doc['title'], version=doc['version'], month=doc['month'],
                  kind=o.source_kind(doc), digest=o.digest(doc))
    if 'binding' in doc:
        pin = doc['binding']
        o.require(all(_text(pin[k]) for k in ('project', 'snapshot', 'root', 'asset'))
                  and re.fullmatch('[a-f0-9]{64}', pin['group'])
                  and pin['basis'] in ('operator_statement', 'source_fragment')
                  and pin['requirement'] in ('declared', 'document', 'original')
                  and pin['assertion']['quote'] == doc['text'], 'invalid evidence metadata')
        dates = pin['dates']
        o.require(isinstance(dates, list) and len(dates) == 2, 'missing evidence dates')
        for pair in dates:
            o.require(isinstance(pair, list) and len(pair) == 2, 'invalid evidence dates')
            for day in pair:
                if day not in (None, ''):
                    o.require(date.fromisoformat(day).isoformat() == day, 'invalid date')
        result['binding'] = {k: pin[k] for k in
                             ('project', 'snapshot', 'root', 'asset', 'group', 'basis', 'requirement')}
        result['binding']['dates'] = deepcopy(dates)
    return result


def _merge(assets, bundle):
    """Only merge a whole export. Re-reading identical evidence is idempotent."""
    o.require(isinstance(bundle, dict) and bundle.get('status') == 'pending_host_review'
              and bundle.get('authorization_granted') is False and bundle.get('original_verified') is False,
              'expected pending export')
    documents = o.items(bundle['documents'])
    ids = sorted(documents)
    o.require(ids and ids == bundle['sources'], 'incomplete sources')
    group = o.digest(ids)
    current = o.items(assets.get('documents', []))
    origins = set()
    for sid, doc in documents.items():
        pin = _article(doc)['binding']
        origins.add((pin['project'], pin['snapshot'], pin['root'], doc['month'], doc['version']))
        o.require(pin['group'] == group and (sid not in current or o.digest(current[sid]) == o.digest(doc)),
                  'conflicting evidence')
    o.require(len(origins) == 1, 'different export origins')
    assets.setdefault('documents', []).extend(deepcopy(d) for k, d in documents.items() if k not in current)
    return ids


_INVALID = (ValueError, KeyError, TypeError, IndexError, OverflowError, RecursionError)


def _documents(assets, articles, report):
    stop = report['blockers']
    exports = [] if articles is None else articles if isinstance(articles, list) else [articles]
    imported = set()
    for index, bundle in enumerate(exports):
        try:
            imported.update(_merge(assets, bundle))
        except _INVALID:
            _issue(stop, 'invalid_articles', '引文包不完整、来源冲突或状态不符',
                   '从已确认的语义包按同一对象和月份重新导出 articles，保留整组引文及原始标记', index=index)
    report['sources'] = sorted(imported)
    if not assets.get('documents'):
        _issue(stop, 'no_documents', '缺少知识依据', '提供有适用月和版本的 documents 或完整 articles 导出')
        return
    groups = defaultdict(list)
    seen = set()
    for index, doc in enumerate(assets['documents']):
        try:
            entry = _article(doc)
            sid = entry['id']
            o.require(sid.lower() not in seen, 'duplicate document')
            seen.add(sid.lower())
        except _INVALID:
            _issue(stop, 'invalid_document', '文档身份重复、内容不完整或引文绑定失效',
                   '核对文档编号、标题、内容、版本和适用月，绑定引文请重新导出', index=index)
            continue
        report['articles'].append(entry)
        if entry['kind'] in ('manual', 'inference', 'unclassified'):
            _issue(report['gaps'], 'evidence_kind', '依据为口述、推断或未分级，现场正式判定需要文档依据',
                   '向资料负责人核对制度、文档或原件，成组引文应在来源补齐后整组重导',
                   document=sid, kind=entry['kind'])
        if 'binding' in entry:
            pin = entry['binding']
            groups[pin['group']].append(sid)
            month = entry['month']
            first = month+'-01'
            last = month+'-%02d' % calendar.monthrange(*map(int, month.split('-')))[1]
            if any((low and low > first) or (high and high < last) for low, high in pin['dates']):
                _issue(report['gaps'], 'source_dates', '依据没有覆盖首个适用月的全部日期',
                       '核对业务定义和来源各自的有效期，选择有整月依据的期间', document=sid, month=month)
            if pin['project'] != report['project']:
                _issue(report['gaps'], 'source_project', '引文来源项目与当前项目标识不同',
                       '请宿主核对来源项目、适用范围及授权后再引用', document=sid)
    for group, ids in groups.items():
        if o.digest(sorted(ids)) != group:
            _issue(stop, 'incomplete_group', '已绑定的引文组不完整', '重新提供该组全套引文', document=ids[0])


def collect(raw, articles=None):
    """Return a detached asset copy and a structural inventory. Respect blockers before use."""
    report = dict(project='', snapshot=None, objects=[], relations=[], articles=[], sources=[],
                  blockers=[], gaps=[], original_verified=False, authorization_granted=False)
    stop = report['blockers']
    try:
        assets = deepcopy(raw) if isinstance(raw, dict) else {}
    except RecursionError:
        _issue(stop, 'invalid_input', '资料嵌套过深', '请按本体资产格式提供平面行和引文')
        return {}, report
    report['project'] = _ident(assets.get('project'))
    if not report['project'] or not _text(assets.get('title')):
        _issue(stop, 'invalid_project', '项目标识或标题缺失或无效', '核对 project 和 title')
    for field in ('objects', 'relations', 'documents'):
        if not isinstance(assets.get(field, [] if field == 'documents' else None), list):
            _issue(stop, 'invalid_list', '资产清单缺失或格式错误', '使用本体资产清单数组', field=field)
    if any(i['code'] == 'invalid_list' for i in stop):
        return assets, report
    if not assets['objects']:
        _issue(stop, 'no_tables', '没有来源表', '提供获准使用的表结构和行数据')
    seen, usable = set(), {}
    for index, table in enumerate(assets['objects']):
        table = table if isinstance(table, dict) else {}
        name = _ident(table.get('id'))
        if name and name.lower() in seen:
            _issue(stop, 'duplicate_table', '表标识重复', '核对不区分大小写的表标识', table=name, index=index)
            usable.pop(name, None)
            continue
        seen.add(name.lower())
        before = len(stop)
        _table(table, index, report)
        if len(stop) == before:
            usable[name] = table
    _relations(assets, report, usable)
    _documents(assets, articles, report)
    if not stop:
        try:
            report['snapshot'] = o.inspect(assets)['snapshot']
        except _INVALID:
            _issue(stop, 'invalid_assets', '本体无法读取资产', '检查原生资产结构、编码及数值范围')
    return assets, report
