"""Operator entry for SQL-to-graph delivery. No LLM, network client or implicit approval."""
import argparse
import sys
from pathlib import Path
import sqlite3
import json

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
sys.path.insert(0,str(ROOT))
from workbench.delivery_intake import read_json,write_new,sha,intake
from workbench.delivery_review import inspect,deliver

def main():
    p=argparse.ArgumentParser(description=__doc__)
    commands=p.add_subparsers(dest='action', required=True)
    for name in ('intake','review','publish'):
        c=commands.add_parser(name)
        c.add_argument('--workspace',type=Path,required=True)
        c.add_argument('--out',type=Path,required=True)
        if name=='review':
            c.add_argument('--proposal',type=Path,required=True)
        if name=='publish':
            c.add_argument('--report',type=Path,required=True)
            for field in ('approve','actor','scope','reason'):
                c.add_argument('--'+field,required=True)
    for name in ('install','verify','serve'):
        cmd=commands.add_parser(name)
        for key in ('workspace','release','store'):
            cmd.add_argument('--'+key,required=True,type=Path)
        cmd.add_argument('--pin',required=True)
        if name=='serve':
            cmd.add_argument('--port',type=int,default=0)
            cmd.add_argument('--session',type=Path,required=True)
            cmd.add_argument('--minutes',type=int,default=15)
        else:
            cmd.add_argument('--out',type=Path,required=True)
    args=p.parse_args()
    if args.action=='intake':
        write_new(args.out,intake(args.workspace))
        print(sha(args.out))
    elif args.action=='review':
        r=inspect(args.workspace,read_json(args.proposal))
        write_new(args.out,r)
        print(json.dumps(dict(domains=len(r['results']),checks=sum(len(x['checks']) for x in r['results'].values()),
                holds=[y for v in r['results'].values() for y in v['holds']],errors=r['errors'],approval=r['approval']),ensure_ascii=False))
        return int(bool(r['errors']))
    elif args.action=='publish':
        r=deliver(args.workspace,read_json(args.report),args.out,args.approve,args.actor,args.scope,args.reason)
        print(len(r['domains']),sha(args.out/'release.json'))
    elif args.action in ('install','verify','serve'):
        from workbench.delivery_host import LocalGraph,mount,open_release,run_local
        if args.action=='serve':
            run_local(args.release,args.workspace,args.pin,args.store,args.port,args.session,args.minutes)
        else:
            release=open_release(args.release,args.pin)
            with LocalGraph(args.store) as db:
                _,receipts=mount(db,args.release,release,args.workspace,args.action=='install')
            write_new(args.out,dict(release=args.pin,operation=args.action,receipts=receipts))
            print(len(receipts), 'domains',sum(r['controls'] for r in receipts.values()), 'metric controls')
    return 0

if __name__=='__main__':
    try:sys.exit(main())
    except (ValueError,KeyError,TypeError,IndexError,OSError,sqlite3.Error) as exc:
        sys.exit('delivery stopped: '+str(exc)[:500])
