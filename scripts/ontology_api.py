"""Portable read service. Deploy with ontology.py, a separately approved model, assets and host grants."""
import argparse
import hmac
import json
import os
from http.server import BaseHTTPRequestHandler,HTTPServer
import sqlite3
import time
from contextlib import closing
if __package__:
    from . import ontology as o
else:
    import ontology as o


def fields(seq, available):
    o.require(type(seq) is list and len(seq)==len(set(seq)) and all(k in available for k in seq),'unknown or repeated column')
    return ','.join(o.ident(k) for k in seq)


def project(frames, request):
    """Only structured combinations over one already-grained semantic relation."""
    allowed = {'op','node','months','columns','where','group','measures','order','limit','revision','join'}
    o.require(not set(request)-allowed,'unsupported scope: '+str(sorted(set(request)-allowed)))
    cols = ['period']+next(iter(frames.values()))['columns']
    data = [[m]+row for m,r in frames.items() for row in r['rows']]
    o.require(all(v['columns']==cols[1:] for v in frames.values()),'incompatible revisions')
    group = request.get('group',[])
    measures = request.get('measures',{})
    extra = []
    group_sql = fields(group,cols)
    def col(k):
        o.require(k in cols,'unknown column '+str(k))
        return o.ident(k)
    def expr(arg, level=0):
        o.require(type(arg) is list and len(arg) in (2,3) and level<6,'invalid aggregation')
        op,key = arg[:2]
        if len(arg)==2:
            o.require(op in ('sum','min','max','avg','count','distinct'), 'unknown reduction')
            if op in ('avg','sum'):
                col(key)
                pos = cols.index(key)
                o.require(all(r[pos] is None or o.number(r[pos]) for r in data),'non-numeric measure '+key)
            if op=='distinct':
                return 'count(DISTINCT '+col(key)+')'
            if op=='count' and key=='*':
                return 'count(*)'
            return op+'('+col(key)+')'
        a,b = expr(key,level+1),expr(arg[2],level+1)
        if op=='ratio':
            return '(1.0*'+a+'/nullif('+b+',0))'
        o.require(op in ('add','subtract'), 'unknown combination')
        return '('+a+('+' if op=='add' else '-')+b+')'
    if measures:
        o.require('columns' not in request and isinstance(measures,dict) and not set(group)&set(measures),'column/group mismatch')
        output = group+list(measures)
        sql = 'SELECT '+','.join([col(c) for c in group]+[expr(v)+' AS '+o.ident(k) for k,v in measures.items()])
        fields(output,output)
    else:
        output = request.get('columns',cols)
        o.require(not group and output,'declare measures for grouping')
        sql = 'SELECT '+fields(output,cols)
    o.require(len(set(c.lower() for c in output))==len(output),'ambiguous output')
    sql += ' FROM "input"'
    predicates = []
    for field,op,v in request.get('where',[]):
        o.require(op in ('=','!=','>','>=','<','<='),'unsupported filter')
        o.require(type(v) is str or o.number(v),'expected non-null comparison value')
        col(field)
        samples = [r[cols.index(field)] for r in data if r[cols.index(field)] is not None]
        o.require(all(o.number(x)==o.number(v) for x in samples),'filter value type mismatches field')
        predicates.append(col(field)+' '+op+' ?')
        extra.append(v)
    if predicates:
        sql += ' WHERE '+' AND '.join(predicates)
    if group:
        sql += ' GROUP BY '+group_sql
    order = []
    for key,direction in request.get('order',[]):
        o.require(key in output and direction in ('asc','desc'),'invalid ordering')
        order.append(o.ident(key)+' '+direction)
    if order:
        sql += ' ORDER BY '+','.join(order)
    limit = request.get('limit')
    if limit is not None:
        o.require(order and type(limit) is int and 1<=limit<=10000,'rank needs order and 1..10000 limit')
        sql += ' LIMIT '+str(limit)
    with closing(sqlite3.connect(':memory:')) as db:
        o.put(db,'input',cols,data)
        rows = [list(r) for r in db.execute(sql,extra).fetchmany(10001)]
    o.require(len(rows)<=10000,'too many rows, narrow scope')
    o.require(all(x is None or type(x) is str or o.number(x) for row in rows for x in row),'non-finite projection')
    return dict(columns=output,rows=rows,sources=sorted(set().union(*(r['sources'] for r in frames.values()))))


def answer(model,assets,grant,q):
    o.verify(model,assets)
    form = model['form']
    nodes = o.plan(form,assets)
    rev = model['revision']
    o.require(grant['project']==form['project'] and grant['revision']==rev and grant['enabled'] is True
              and o.number(grant['expires']) and time.time()<grant['expires'],'inactive, expired or mismatched grant')
    o.require(type(q)==dict and q.get('revision',rev)==rev,'wrong model version')
    permitted = set(grant['nodes'])
    o.require(permitted<=nodes.keys() and set(grant['months'])<=set(model['months']),'unknown grant scope')
    tables = o.items(assets['objects'])
    docs = o.items(assets['documents'])
    raw = set(grant.get('tables',[]))
    articles = set(grant.get('documents',[]))
    o.require(raw<=tables.keys() and articles<=docs.keys(),'unavailable source')
    base = dict(ok=True,project=form['project'],revision=rev,snapshot=model['schema']['snapshot'])
    what = q['op']
    if what=='catalog':
        o.require(set(q)<={'op','revision'},'unsupported catalog scope')
        records = [{k:n[k] for k in ('id','name','description','fields','grain','sources','depends')} for key,n in nodes.items() if key in permitted]
        for r in records:
            r['sources'] = [d for d in r['sources'] if d in articles]
            r['depends'] = [k for k in r['depends'] if k in permitted|raw]
        allowed_docs = [a for a in model['schema']['articles'] if a['id'] in articles]
        return dict(base,title=assets['title'],nodes=records,months=grant['months'],documents=allowed_docs,
                    tables=[r for r in model['schema']['objects'] if r['id'] in raw],
                    relations=[r for r in assets['relations'] if {r['left'],r['right']}<=raw],
                    entities={k:v for k,v in form.get('entities',{}).items() if k in raw},
                    links=[e for e in form.get('links',[]) if {e['left'],e['right']}<=permitted],
                    gaps=form.get('gaps',[]),notes=form.get('notes',''))
    if what in ('document','data'):
        o.require(set(q)<={'op','id','revision'},'unsupported source scope')
        key = q['id']
        o.require(key in (articles if what=='document' else raw),'source not granted')
        if what=='document':
            return dict(base,document=docs[key])
        # Only separately authorized, already row-scoped snapshots may be exposed.
        o.require(set(grant['months'])==set(model['months']),'raw access needs whole approved snapshot')
        return dict(base,table=tables[key])
    o.require(what=='query' and q['node'] in permitted,'unknown or ungranted capability')
    key = q['node']
    months = q['months']
    o.require(type(months) is list and months and len(months)==len(set(months)) and set(months)<=set(grant['months']),
              'invalid period or insufficient permission')
    frames = {}
    for m in months:
        frame = o.materialize(form,assets,m,key)[key]
        o.require(o.digest(frame)==model['results'][m][key],'computed result differs from approved release')
        if 'join' in q:
            edge = o.items(form.get('links',[]))[q['join']]
            o.require(edge['left']==key and edge['right'] in permitted,'join is not granted')
            other = o.materialize(form,assets,m,edge['right'])[edge['right']]
            o.require(o.digest(other)==model['results'][m][edge['right']],'changed join target')
            frame = o.linked(frame,other,edge)
        frames[m] = frame
    response = project(frames,q)
    response['sources'] = [s for s in response['sources'] if s in articles]
    return dict(base,**response,node=key,months=months,grain=nodes[key]['grain'])


def service(provider, token, audit=None):
    """One local trust scope per instance. The host, never the caller, supplies approvals."""
    o.require(isinstance(token,str) and token.isascii() and len(token)>=24,'long, unique host credential required')
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def send_json(self,code,r):
            payload = json.dumps(r,ensure_ascii=False,allow_nan=False).encode('utf8')
            self.send_response(code)
            self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Cache-Control','no-store')
            self.send_header('Content-Length',str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        def do_POST(self):
            if self.path!='/v1' or self.headers.get('Origin') or not hmac.compare_digest(
                    self.headers.get('Authorization','').encode(),('Bearer '+token).encode()):
                return self.send_json(403,dict(ok=False,error='access denied'))
            try:
                size = int(self.headers.get('Content-Length',''))
                o.require(self.headers.get_content_type()=='application/json' and 0<size<=65536,'invalid JSON body')
                q = json.loads(self.rfile.read(size))
                before = provider()
                stamp = o.digest(before)
                result = answer(*before,q)
                current = provider()
                o.require(o.digest(current)==stamp and time.time()<current[2]['expires'],'approval changed')
                if audit:
                    audit(q,result)
            except (ValueError, KeyError, TypeError, OSError, sqlite3.Error, IndexError, OverflowError, AttributeError, RecursionError) as err:
                why = str(err)[:240] if isinstance(err,ValueError) else 'invalid request or unavailable approved assets'
                return self.send_json(422,dict(ok=False,error=why))
            self.send_json(200,result)
    return HTTPServer(('127.0.0.1',0),Handler)


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for key in ('model','assets','grant'):
        p.add_argument(key)
    a = p.parse_args()
    with service(lambda:tuple(o.read(f) for f in (a.model,a.assets,a.grant)),os.environ.get('ONTOLOGY_TOKEN')) as server:
        print('http://127.0.0.1:'+str(server.server_port)+'/v1',flush=True)
        server.serve_forever()
