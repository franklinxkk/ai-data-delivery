#!/usr/bin/env python3
"""Export verified semantic snapshots as Neo4j CSV + fixed Cypher; no network access."""
import argparse
import json
import os
import sqlite3
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from workbench.semantic_package import read_package
from workbench.neo4j_export import export_neo4j, export_project_neo4j


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    source=parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--package',help='Offline semantic package. Cannot establish currency or authorization.')
    source.add_argument('--project',help='Existing workbench project directory. Checks the latest published scope.')
    parser.add_argument('--snapshot',help='Snapshot ID in --project')
    parser.add_argument('--review',action='store_true',help='Review only, including drafts and older snapshots')
    parser.add_argument('--out',required=True)
    args=parser.parse_args()
    if bool(args.project) != bool(args.snapshot):
        parser.error('--project and --snapshot must be used together / 请同时指定项目目录和快照 ID')
    output=Path(args.out)
    created=False
    try:
        if args.project:
            content,manifest=export_project_neo4j(args.project,args.snapshot,review=args.review)
        else:
            content,manifest=export_neo4j(read_package(args.package),review=args.review)
        with output.open('xb') as f:
            created=True;f.write(content);f.flush();os.fsync(f.fileno())
        print(json.dumps({'status':'exported','output':str(output.resolve()),**manifest},ensure_ascii=False))
        return 0
    except (ValueError,OSError,sqlite3.Error) as exc:
        if created:output.unlink(missing_ok=True)
        print(json.dumps({'status':'error','error':str(exc)},ensure_ascii=False))
        return 2


if __name__=='__main__':raise SystemExit(main())
