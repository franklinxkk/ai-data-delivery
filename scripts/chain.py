#!/usr/bin/env python3
"""Inspect a question, review differences and save a bounded business chain."""
import argparse
import json
from pathlib import Path
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.capture import unique
from workbench.chain import bind, review, compile_rows
from workbench.chain_discovery import discover
from workbench.knowledge import KnowledgeService, containers
from workbench.store import Store


def read(path):
    with Path(path).open("rb") as stream:
        data = stream.read(1048577)
    if len(data) > 1048576:
        raise ValueError("请按业务问题分拆到 1 MiB 以内")
    return json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique,
                      parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))


def run(args):
    if not (Path(args.project) / "project.sqlite").is_file():
        raise ValueError("请先导入原始结构或核对项目目录")
    store = Store(args.project)
    state = store.read()
    rev = state["revision"]
    sem, know = containers(state["document"])
    assets = sem["assets"]
    if args.command == "discover":
        return dict(revision=rev, discovery=discover(assets, args.question, args.term, args.table, args.limit))
    plan = read(args.plan)
    b = bind(plan, assets)
    response = read(args.answers) if args.answers else None
    mode = "verified" if args.confirm else "exercise" if args.exercise else "draft"
    rows, delta = compile_rows(plan, b, response, assets, know["sources"], mode)
    receipt = dict(revision=rev, **review(plan, b), **delta)
    if args.command == "save":
        if mode != "verified" and any(a["status"] == "confirmed" and
                                          a.get("properties", {}).get("chain_id") == b["prefix"] for a in assets):
            raise ValueError("不能以草稿覆盖已确认的定义，请先 review，在原范围确认更正")
        if not rows:
            if args.revision != rev:
                raise ValueError("修订已变化，请先重新读取")
            return dict(receipt, saved=False, unchanged=True)
        operation = uuid.uuid4().hex
        result = KnowledgeService(store).edit(dict(revision=args.revision, operation_id=operation,
                                                   asset=rows, confirm=args.confirm))
        receipt.update(operation_id=operation, revision=result["revision"], saved=True,
                       affected_questions=result.get("change_impact", {}).get("impacted_questions", []))
    return receipt


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--project", required=True)
    sub = p.add_subparsers(dest="command", required=True)
    d = sub.add_parser("discover", allow_abbrev=False)
    d.add_argument("--question", required=True)
    for option in ("--term", "--table"):
        d.add_argument(option, action="append", default=[])
    d.add_argument("--limit", type=int, default=12)
    for command in ("review", "save"):
        parser = sub.add_parser(command, allow_abbrev=False)
        parser.add_argument("--plan", required=True)
        parser.add_argument("--answers")
        flags = parser.add_mutually_exclusive_group()
        flags.add_argument("--exercise", action="store_true", help="Simulation only. Saves a draft.")
        flags.add_argument("--confirm", action="store_true", help="Requires authority, reviewed cases and originals.")
        if command == "save":
            parser.add_argument("--revision", type=int, required=True)
    try:
        print(json.dumps(dict(ok=True, **run(p.parse_args())), ensure_ascii=False))
    except (ValueError, OSError, TypeError, RecursionError) as exc:
        print(json.dumps(dict(ok=False, error=str(exc)), ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
