"""Author a confirmed semantic snapshot from an explicitly approved business model.

The host authenticates the decision. Neither the DDL nor a graph grants data access.
"""
from base64 import b64encode
from copy import deepcopy
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.ontology import digest, require
from workbench.chain import content
from workbench.knowledge import containers
from workbench.neo4j_export import export_project_neo4j, _stored_package
from workbench.serve import ModelWorkspace


KEYS = ('domain', 'objects', 'links', 'metrics', 'labels')
DICTIONARY = ('fields', 'terms')
FORMAT = 'add.delivery/1'


def _text(value):
    require(isinstance(value, str) and value.strip(), '请补齐确认人、依据、适用范围和业务定义')
    return value


def _id(kind, *parts):
    return kind + '.' + digest(parts)[:24]


def _aggregate(spec, field):
    """Normalize the operand and every predicate into references to real fields."""
    op, operand, filters = spec
    require(op in ('count', 'sum', 'avg') and isinstance(filters, list), '不支持的聚合或筛选')
    if operand == '*':
        require(op == 'count', '仅计数可以使用全部行')
        mode, ids = 'rows', []
    elif isinstance(operand, list):
        require(op == 'sum' and len(operand) == 2 and operand[0]!=operand[1], '相加的操作数应为两个不同字段')
        mode, ids = 'add', [field(k) for k in operand]
    else:
        require(op != 'count', '计数请明确按行统计')
        mode, ids = 'field', [field(operand)]
    conditions = []
    for k, operator, value in filters:
        require(operator in ('=', '!=', '>', '>=', '<', '<=', 'in'), '请核对筛选运算符')
        values = value if operator=='in' else [value]
        require(isinstance(values, list) and values and all(type(v) in (str,int,float) for v in values),
                '请核对筛选条件值')
        conditions.append(dict(field_id=field(k), op=operator, value=value))
    return dict(function=op, operand=mode, field_ids=ids, filters=conditions)


def _restore_aggregate(spec, column):
    fields = [column(k) for k in spec['field_ids']]
    mode = spec['operand']
    require(len(fields) == {'rows': 0, 'field': 1, 'add': 2}[mode], '指标操作数缺失')
    operand = '*' if mode == 'rows' else fields[0] if mode == 'field' else fields
    return [spec['function'], operand,
            [[column(c['field_id']), c['op'], c['value']] for c in spec['filters']]]


def _author(physical, proposal, decision, ddl_hash):
    domain = _text(proposal['domain'])
    scope = decision['scope']
    approval = dict(type='manual', actor=decision['actor'], quote=decision['reason'])
    tables = {a['name']: a for a in physical if a['kind'] == 'dataset'}
    columns = {(a['refs'][0], a['properties']['column']): a for a in physical if a['kind'] == 'field'}
    objects, fields, assets = {}, {}, []

    def add(aid, kind, name, definition, refs, props, evidence, **extra):
        assets.append(dict(id=aid, kind=kind, name=_text(name), definition=_text(definition),
                           domain=domain, scope=scope, refs=list(dict.fromkeys(refs)),
                           properties=props, evidence=[*evidence, approval], **extra))
        return aid

    def field(table, name):
        require((table, name) in fields, f'{table}.{name} 缺失或不在可交付字段内')
        return fields[table, name]['id']

    def mapping(table, col=None):
        return _id('map', table, col)

    for table, (name, grain, key, clock, excluded) in proposal['objects'].items():
        require(table in tables, f'原始资料缺少表 {table}')
        source = tables[table]
        tid = source['id']
        available = {col: a for (owner, col), a in columns.items() if owner == tid}
        require(isinstance(excluded, list) and set(excluded) <= available.keys(), table+' 禁出列未在原表找到')
        require(key and key == source['properties']['primary_key'], table+' 主键与原表不符')
        dictionary = proposal.get('fields', {}).get(table, {})
        if 'fields' in proposal:
            require(set(dictionary) == available.keys()-set(excluded), table+' 字典不完整，或包含缺失、禁出列')
        for col, raw in available.items():
            if col not in excluded:
                if col in dictionary:
                    label, values, marker = dictionary[col]
                    require(isinstance(values, list) and not marker, table+'.'+col+' 请核对枚举及禁出标记')
                    raw['properties'].update(display_name=_text(label), enum=values, restriction=marker)
                    raw['definition'] = label
                fields[table, col] = raw
        key_ids = [field(table, col) for col in key]
        time_id = field(table, clock) if clock else None
        # Keep the whole CREATE TABLE in the private project. A complete DDL
        # citation could disclose excluded columns to every downstream reader.
        citations = [ev for col in key for ev in available[col]['evidence']]
        assets.append(dict(source, evidence=citations+[approval],
                           properties=dict(source['properties'], columns_complete=not excluded)))
        entity = add(_id('object', table), 'entity', name, grain, key_ids+([time_id] if time_id else []),
                     dict(grain=grain, grain_ids=key_ids, time_field_id=time_id, excluded_columns=excluded),
                     citations)
        objects[table] = entity
        add(mapping(table), 'mapping', name+' · 来源', grain, key_ids, {}, citations,
            **{'from': entity, 'to': tid, 'relation_type': 'maps_to', 'predicate': '取自'})
        for col, raw in available.items():
            if col in excluded:
                continue
            assets.append(dict(raw, evidence=raw['evidence']+[approval]))
            add(mapping(table, col), 'mapping', name+' · '+col, raw['definition'], [mapping(table)],
                {}, raw['evidence'], **{'from': entity, 'to': raw['id'],
                                        'relation_type': 'maps_to', 'predicate': '使用字段'})

    for position, term in enumerate(proposal.get('terms', [])):
        expansion = term['expand']
        table, col, values = expansion['dataset'], expansion['field'], expansion['values']
        fid = field(table, col)
        require(isinstance(values, list) and values, '术语展开缺少已核实的取值')
        label = fields[table, col]['definition']
        add(_id('term', position), 'term', term['term'], label+' · '+'、'.join(map(str, values)),
            [objects[table], mapping(table, col), fid],
            dict(position=position, field_id=fid, values=values, has_synonyms='synonyms' in term),
            fields[table, col]['evidence'], aliases=term.get('synonyms', []))

    for order, (child, left, parent, right, cardinality, predicate, time) in enumerate(proposal['links']):
        require(child!=parent and cardinality == '多对一' and proposal['objects'][parent][2]==[right],
                '请核对业务关系的方向和父表唯一键')
        left_id, right_id = field(child, left), field(parent, right)
        evidence = fields[child, left]['evidence'] + fields[parent, right]['evidence']
        add(_id('link', order), 'relation', predicate, predicate+' · '+cardinality+' · '+time,
            [left_id, right_id, mapping(child, left), mapping(parent, right)],
            dict(position=order, from_field_id=left_id, to_field_id=right_id,
                 cardinality=cardinality, time_scope=time), evidence,
            **{'from': objects[child], 'to': objects[parent], 'predicate': predicate, 'relation_type': 'business'})

    require(proposal['metrics'] and proposal['metrics'].keys() == proposal['labels'].keys(), '请逐项确认指标名称及口径')
    for code, (table, numerator, denominator) in proposal['metrics'].items():
        title, definition = proposal['labels'][code]
        _, grain, key, clock, _ = proposal['objects'][table]
        used = {}

        def bind(col):
            used[col] = field(table, col)
            return used[col]

        plan = dict(dataset_id=tables[table]['id'], grain_ids=[bind(c) for c in key],
                    time_field_id=bind(clock) if clock else None,
                    numerator=_aggregate(numerator, bind),
                    denominator=None if denominator is None else _aggregate(denominator, bind))
        refs = [objects[table], mapping(table), plan['dataset_id'], *used.values(),
                *(mapping(table, c) for c in used)]
        evidence = [ev for c in used for ev in fields[table, c]['evidence']]
        unit = '比值' if denominator is not None else '条' if numerator[0]=='count' else '沿用来源字段单位'
        props = dict(metric_id=code, aggregation_plan=plan, unit=unit, grain=grain,
                     time_scope=clock or scope, inclusions=definition,
                     exclusions='各聚合项分别排除未满足其筛选条件的行')
        add(_id('metric', code), 'metric', title, definition, refs, props, evidence)

    # A root pins the complete approved scope, including non-metric objects and edges.
    # It contains no second copy of the business model.
    approved = dict(format=FORMAT, ddl_sha256=ddl_hash, decision_digest=decision['digest'],
                    model_digest=digest(proposal), actor=decision['actor'],
                    dictionary_tables=list(proposal['fields']) if 'fields' in proposal else None,
                    asset_digest=digest({a['id']:content(a) for a in assets}))
    add('delivery.approval', 'term', '业务范围确认', decision['reason'],
        [a['id'] for a in assets], approved, [])
    return assets


def _recover(items):
    index = {a['id']: a for a in items}
    require(len(index) == len(items) and all(a['status']=='confirmed' for a in items), '模型含重复或未确认资产')
    root = index['delivery.approval']
    approval = root['properties']
    require(approval['format']==FORMAT and set(root['refs']) == set(index)-{root['id']}, '交付模型范围不完整')
    for a in items:
        require(a['domain']==root['domain'] and a['scope']==root['scope'] and set(a['refs']) <= index.keys(),
                '模型引用或适用范围不一致')
        require(any(e.get('type')=='manual' and e.get('actor')==approval['actor'] and
                    e.get('quote')==root['definition'] for e in a['evidence']), '缺少业务确认依据')
        if a is not root:
            require(any(e.get('source_id') and e.get('fragment_id') for e in a['evidence']), '缺少原始字段依据')

    entities, maps = {}, {}
    for a in items:
        if a['kind'] != 'mapping':
            continue
        origin, target = a['from'], index[a['to']]
        require(index[origin]['kind']=='entity' and a['relation_type']=='maps_to', '映射起点不是业务对象')
        if target['kind']=='dataset':
            require(origin not in entities, '同一业务对象出现多个来源表')
            entities[origin] = target['id']
        else:
            require(target['kind']=='field' and target['id'] not in maps, '字段映射重复')
            maps[target['id']] = origin

    def column(entity, fid):
        require(maps[fid]==entity and index[fid]['refs']==[entities[entity]], '字段与所属对象不一致')
        return index[fid]['properties']['column']

    def table(entity):
        return index[entities[entity]]['name']

    objects, links, metrics, labels = {}, [], {}, {}
    for entity, tid in entities.items():
        owner = index[entity]
        props = owner['properties']
        key = [column(entity, fid) for fid in props['grain_ids']]
        require(key == index[tid]['properties']['primary_key'], '业务主键与原表主键不符')
        clock = column(entity, props['time_field_id']) if props['time_field_id'] else ''
        objects[table(entity)] = [owner['name'], props['grain'], key, clock, props['excluded_columns']]
    for a in items:
        p = a['properties']
        if a['kind']=='relation':
            child, parent = a['from'], a['to']
            l, r = p['from_field_id'], p['to_field_id']
            require(a['relation_type']=='business' and {l,r} <= set(a['refs']), '缺少业务关系端点或关联字段')
            links.append((p['position'], [table(child), column(child, l), table(parent), column(parent, r),
                                         p['cardinality'], a['predicate'], p['time_scope']]))
        elif a['kind']=='metric':
            plan = p['aggregation_plan']
            code = p['metric_id']
            owner, = [k for k in a['refs'] if k in entities]
            op = index[owner]['properties']
            require(code not in metrics and entities[owner]==plan['dataset_id'] and
                    plan['grain_ids']==op['grain_ids'] and plan['time_field_id']==op['time_field_id'],
                    '指标来源、粒度或时间绑定不一致')

            def selected(fid):
                require(fid in a['refs'], '指标缺少字段引用')
                return column(owner, fid)

            denominator = plan['denominator']
            metrics[code] = [table(owner), _restore_aggregate(plan['numerator'], selected),
                             None if denominator is None else _restore_aggregate(denominator, selected)]
            labels[code] = [a['name'], a['definition']]
    links.sort(key=lambda row: row[0])
    require([i for i, _ in links]==list(range(len(links))), '业务关系顺序不完整')
    proposal = dict(domain=root['domain'], objects=objects, links=[row for _, row in links],
                    metrics=metrics, labels=labels)
    if approval['dictionary_tables'] is not None:
        dictionary = {t:{} for t in approval['dictionary_tables']}
        terms = []
        for fid, owner in maps.items():
            p = index[fid]['properties']
            if 'display_name' in p:
                dictionary[table(owner)][column(owner, fid)] = [p['display_name'], p['enum'], p['restriction']]
        for a in items:
            if a['kind']=='term' and a is not root:
                p = a['properties']
                fid = p['field_id']
                owner = maps[fid]
                require(fid in a['refs'] and owner in a['refs'], '术语尚未绑定来源字段')
                term = dict(term=a['name'], expand=dict(dataset=table(owner), field=column(owner, fid),
                                                        values=p['values']))
                if p['has_synonyms']:
                    term['synonyms'] = a['aliases']
                terms.append((p['position'], term))
        terms.sort(key=lambda row: row[0])
        require([i for i, _ in terms]==list(range(len(terms))), '术语顺序不完整')
        proposal.update(fields=dictionary, terms=[row for _, row in terms])
    require(digest(proposal)==approval['model_digest'], '恢复的业务模型与确认内容不符')
    require(digest({a['id']:content(a) for a in items if a is not root})==approval['asset_digest'],
            '交付的字段、依据、映射或业务定义已变动')
    return proposal


def recover(items: list) -> dict:
    """Read a full verified snapshot. Trust and authorization remain with the host."""
    try:
        return _recover(items)
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError('缺少正式业务对象、字段映射、指标定义或关系端点') from exc


def publish(project: Path, ddl: bytes, proposal: dict, decision: dict) -> dict:
    """Create a new project. Never replace another project's database or snapshots."""
    project = Path(project)
    require(not project.is_symlink() and (not project.exists() or project.is_dir() and not any(project.iterdir())),
            '目标项目不是空目录，请另选新项目')
    require(isinstance(ddl, bytes) and ddl and isinstance(proposal, dict) and isinstance(decision, dict),
            '请提供建表原文、建模提案和明确答复')
    proposal, decision = deepcopy(proposal), deepcopy(decision)
    ddl_hash = sha256(ddl).hexdigest()
    require(decision.get('approved') is True and decision.get('digest')==digest([ddl_hash, proposal]),
            '请重新核准当前建表原文及提案')
    for key in ('actor', 'reason', 'scope'):
        _text(decision.get(key))
    require(set(KEYS) <= proposal.keys(), '建模提案不完整')
    optional = set(DICTIONARY) & proposal.keys()
    require(not optional or len(optional)==2, '中文字段字典与术语需一起核准')
    approved = {k: proposal[k] for k in (*KEYS, *optional)}
    if optional:
        require(isinstance(approved['fields'],dict) and isinstance(approved['terms'],list) and
                approved['fields'].keys() == approved['objects'].keys(), '字典或术语不在确认范围')
    project.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=project.parent) as temp:
        stage = Path(temp)
        service = ModelWorkspace(stage).knowledge
        imported = service.import_material(dict(operation_id='ddl', revision=0, filename='schema.sql',
                                                domain=approved['domain'], scope=decision['scope'], language='zh',
                                                content_base64=b64encode(ddl).decode(), seed_draft=True))
        sem, _ = containers(service.store.read()['document'])
        try:
            assets = _author(sem['assets'], approved, decision, ddl_hash)
        except (KeyError, TypeError, IndexError) as exc:
            raise ValueError('提案中的对象或指标与原始表结构不符') from exc
        saved = service.edit(dict(operation_id='confirm', revision=imported['revision'], confirm=True, asset=assets))
        result = service.publish(dict(operation_id='publish', revision=saved['revision'], draft=False,
                                      asset_ids=['delivery.approval'], include_execution=True))
        snapshot = result['result']['snapshot_id']
        model = service.download(snapshot)
        package = _stored_package(model)
        require(package.verify()['complete'] and recover(list(package.index.values()))==approved, '模型回读不符')
        graph, manifest = export_project_neo4j(stage, snapshot)
        require(manifest['purpose']=='delivery', '请核实图谱交付范围')
        project.mkdir(exist_ok=True)
        require(not project.is_symlink() and not any(project.iterdir()), '目标目录已发生变化')
        # A hard link publishes the finished database atomically and never overwrites a racing writer.
        os.link(stage/'project.sqlite', project/'project.sqlite')
    return dict(snapshot=snapshot, model=model, graph=graph)
