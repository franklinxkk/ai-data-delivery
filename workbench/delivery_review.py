"""Local acceptance by a named custodian before publication. Never infer approval."""
import sys
from pathlib import Path
from contextlib import closing
import yaml
import math
from scripts.ontology import digest, ident, require
from workbench.delivery_intake import brief, original, domains, sha, write_new
from workbench.delivery_runtime import execute, snapshot, _reduction


def _contribution_difference(db, metric, dataset, frame, keys, top, bottom, compile_single):
    """Check the contribution of each real key, keeping ratio operands separate.

    A per-key ratio is often undefined even when the total is valid. Compare
    the quantities on each side before any division. Conditional counts
    contribute zero on excluded rows. A missing amount remains missing.
    """
    fields = ','.join(map(ident,keys))
    if metric.get('expr'):
        if bottom is not None:
            return dict(part='formula',reason='source has no separate denominator')
        # A sum and an average of cancelling values can agree both in the
        # total and on every single row. Preserve the declared reduction.
        if {metric['type'],top[0]}=={'sum','avg'}:
            return dict(part='measure',reason='sum and average use different reductions')
        parts = [('measure',metric,top)]
    else:
        if bottom is None:
            # AVG(x) is SUM(x)/COUNT(*) over the same non-null population.
            if top[0]!='avg':
                return dict(part='formula',reason='missing denominator')
            pos = frame['columns'].index(top[1])
            frame = dict(frame,rows=[r for r in frame['rows'] if r[pos] is not None])
            bottom = ['count','*',top[2]]
            top = ['sum',top[1],top[2]]
        parts = [(side,dict(metric,expr=metric[side]['expr']),part)
                 for side,part in [('numerator',top),('denominator',bottom)]]
    for side,control,part in parts:
        statement,reason = compile_single(control,dataset)
        require(statement and statement.startswith('SELECT '),
                'cannot trace source contribution for '+metric['id']+': '+str(reason))
        # The bounded source compiler owns the entire expression and its
        # filters. Only verified physical primary-key identifiers are added.
        grouped = 'SELECT '+fields+', '+statement[len('SELECT '):]+' GROUP BY '+fields
        expected = {tuple(row[:-1]):row[-1] for row in db.execute(grouped)}
        actual = _reduction(frame,part,keys,[])
        absent = 0 if part[0]=='count' else object()
        wrong = 0
        for key in expected.keys() | actual.keys():
            x,y = expected.get(key,absent),actual.get(key,absent)
            if x==y:
                continue
            if (type(x) in (float,int) and type(y) in (float,int)
                    and (type(x) is float or type(y) is float)
                    and math.isclose(x,y,rel_tol=1e-12,abs_tol=1e-12)):
                continue
            wrong+=1
        if wrong:
            return dict(part=side,grain=keys,different_rows=wrong)
    return None

def assess(folder,raw):
    # The existing standalone contract compiler expects its sibling imports.
    # Keep the public Python entry usable outside the scripts CLI.
    siblings = str(Path(__file__).resolve().parents[1]/'scripts')
    sys.path.insert(0, siblings)
    try:
        from _sql import compile_single, metric_dependencies
    finally:
        sys.path.remove(siblings)
    info=brief(folder)
    require(set(raw)=={'objects','metrics','links'}, 'unexpected proposal shape')
    proposal=dict(raw,domain=folder.name,labels=info['labels'],terms=info['terms'])
    require(raw['metrics'].keys()==info['labels'].keys(),'metric set incomplete')
    require(raw['objects'].keys()==info['fields'].keys(),'object set incomplete')
    proposal['fields']={}
    for t,fields in info['fields'].items():
        blocked=raw['objects'][t][4]
        require(type(blocked)==list and set(blocked)<=fields.keys() and
                {k for k,v in fields.items() if v[2]}<=set(blocked),'missing sensitive field exclusion '+t)
        proposal['fields'][t]={k:v for k,v in fields.items() if k not in blocked}
    catalog=yaml.safe_load((folder/'semantic.yaml').read_bytes())
    ds={x['name']:x for x in catalog['datasets']}
    checks=[];holds=[];differences=[]
    for edge in catalog.get('relationships',[]) or []:
        if not edge.get('traversable'):continue
        left,right,k=edge['from'],edge['to'],edge['join_key']
        if edge['cardinality']=='1:N':left,right=right,left
        match=[ds[left]['source'],k,ds[right]['source'],k]
        if raw['objects'][match[2]][2]!=[k]:
            holds.append(dict(path=match,reason='登记关联的目标列不是唯一主键，禁止用其归属业务对象'))
        elif not any(r[:4]==match for r in raw['links']):
            differences.append(dict(missing_relation=match))
    tables=snapshot(folder,proposal,source_check=True)
    with closing(original(folder)) as db:
        for mt in catalog['metrics']:
            key=mt['id']
            dataset=ds[mt['dataset']]
            sql,reason=compile_single(mt,dataset)
            require(sql, 'source control unavailable for '+key+': '+str(reason))
            target=db.execute(sql).fetchall()
            require(len(target)==1 and len(target[0])==1 and target[0][0] is not None,'missing baseline '+key)
            ref=target[0][0]
            actual=execute(proposal,tables,dict(metrics=[key]))['rows'][0][0]
            path,top,bottom=proposal['metrics'][key]
            fields=set()
            for part in (top,bottom):
                if part:
                    if part[1]!='*':
                        fields.update(part[1] if isinstance(part[1],list) else [part[1]])
                    fields.update(row[0] for row in part[2])
            deps=metric_dependencies(mt,dataset)['fields']
            check=dict(metric=key,observed=actual,control=ref,fields=sorted(fields),source=path,
                       control_fields=sorted(deps),control_source=dataset['source'])
            checks.append(check)
            if not math.isclose(actual,ref,abs_tol=0.00005,rel_tol=1e-10) or path!=dataset['source'] or set(deps)!=fields:
                differences.append(check)
            else:
                witness=_contribution_difference(db,mt,dataset,tables[path],raw['objects'][path][2],
                                                 top,bottom,compile_single)
                if witness:
                    differences.append(dict(check,contributions=witness))
    return dict(proposal=proposal, ddl=sha(folder/'schema.sql'),source=sha(folder/'domain.db'),
                dictionary=sha(folder/'semantic.yaml'),sizes={k:len(t['rows']) for k,t in tables.items()},
                checks=checks,holds=holds,differences=differences)

def inspect(root,proposals):
    folders=domains(root)
    require(set(proposals)=={p.name for p in folders},'workspace and proposed domains differ')
    results={}
    errors={}
    for folder in folders:
        try:
            item=assess(folder,proposals[folder.name])
            results[folder.name]=item
            if item['differences']:errors[folder.name]=item['differences']
        except (ValueError,TypeError,KeyError,IndexError,AttributeError) as exc:
            errors[folder.name]=str(exc)
    return dict(results=results,errors=errors,approval=digest(results) if not errors else None)

def deliver(root,report,out,approval,actor,scope,reason):
    from workbench.delivery_author import publish
    from tempfile import TemporaryDirectory
    require(all(isinstance(s,str) and s.strip() for s in (actor,scope,reason,approval)),'explicit operator decision required')
    require(not out.exists() and report.get('approval')==approval==digest(report['results']) and
            not report['errors'],'review changed or unresolved, or destination already exists')
    proposals={n:{k:v['proposal'][k] for k in ('objects','links','metrics')}for n,v in report['results'].items()}
    require(inspect(root,proposals)==report,'different inputs, refresh your review')
    out.parent.mkdir(exist_ok=True,parents=True)
    with TemporaryDirectory(dir=out.parent) as tmp:
        dest=Path(tmp)/'delivery'
        index={}
        for domain,v in report['results'].items():
            project=dest/domain
            proposal=v['proposal']
            decision=dict(actor=actor,scope=scope,reason=reason,approved=True,digest=digest([v['ddl'],proposal]))
            data=(root/domain/'schema.sql').read_bytes()
            package=publish(project/'workbench',data,proposal,decision)
            for name in ('model','graph'):
                write_new(project/(name+'.zip'),package[name])
            index[domain]=dict(snapshot=package['snapshot'],source=v['source'],graph=sha(project/'graph.zip'),
               model=sha(project/'model.zip'),proposal=digest(proposal),controls=v['checks'],holds=v['holds'])
        manifest=dict(approved=approval,actor=actor,scope=scope,reason=reason,domains=index)
        write_new(dest/'release.json',manifest)
        dest.rename(out)
    return manifest
