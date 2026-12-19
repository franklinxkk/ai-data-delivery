"""Draft a bounded repair and verify it against every published month before review."""
import contextlib
import os
from pathlib import Path
import sqlite3
import tempfile
import review_card

from flow import require, NAME, identifier, file_hash, ledger_hash, read, write, text, encode


def propose(report):
    require(not report["truncated"] and not report["without_key"],
            "incomplete comparison: review tables or raise --limit before proposing repairs")
    require(not any(item["missing"] for item in report["unmatched_keys"].values()),
            "historical primary keys disappeared, review source records")
    if report["schema"]:
        require(len(report["schema"])==1 and not report["changed_cells"], "split mixed incidents for review")
        issue=report["schema"][0]
        require(len(issue["missing"])==1 and len(issue["compare"])==1 and 1<=len(issue["added"])<=2,
                "review multi-field schema change")
        rec=issue["compare"][0]
        matches=[name for name,n in rec["equal"].items() if n==rec["shared"]]
        require(len(matches)==1 and rec["shared"] and not rec["absent"],
                "ambiguous mapping: obtain a reviewed column contract")
        table=issue["table"]
        extra=[c for c in issue["added"] if c!=matches[0]]
        result={"rename":{table:{matches[0]:rec["field"]}}}
        if extra:
            result["drop"]={table:extra}
        return result
    updates=[]
    for item in report["probes"]:
        require(not item.get("unresolved"), "unresolved single-field test")
        if item["effects"]:
            require(len(item["key"])==1, "composite key needs manual review")
            key,pk=next(iter(item["key"].items()))
            row=[item["table"],key,pk,item["field"],item["observed"],item["prior"]]
            require(all(x is None or type(x) in (int,str,float) for x in row),
                    "truncated or binary value: review manually")
            updates.append(row)
    require(updates, "no isolated cause: review inserts, deletions or joint changes")
    return {"updates":updates}


def apply(db,plan):
    q=identifier
    require(not db.execute("SELECT 1 FROM sqlite_schema WHERE type='trigger'").fetchone(),
            "cannot simulate triggers")
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("BEGIN IMMEDIATE")
    for table,names in plan.get("rename",{}).items():
        for col,orig in names.items():
            require(NAME.fullmatch(orig), "mapping requires ordinary column names")
            db.execute(f"ALTER TABLE {q(table)} RENAME COLUMN {q(col)} TO {orig}")
    for table,cols in plan.get("drop",{}).items():
        for col in cols:
            db.execute(f"ALTER TABLE {q(table)} DROP COLUMN {q(col)}")
    for table,key,pk,col,bad,prior in plan.get("updates",[]):
        ident=f"{q(key)} COLLATE BINARY IS ?"
        def cell():
            vals=db.execute(f"SELECT {q(col)} FROM {q(table)} WHERE {ident}",(pk,)).fetchall()
            require(len(vals)==1, f"{table}: expected one record")
            return vals[0][0]
        require(encode(cell())==encode(bad), f"{table}.{col}: observed value changed")
        stmt=f"UPDATE {q(table)} SET {q(col)}=? WHERE {ident} AND {q(col)} COLLATE BINARY IS ?"
        require(db.execute(stmt,(prior,pk,bad)).rowcount==1 and encode(cell())==encode(prior),
                f"{table}.{col}: failed to restore")
    require(db.execute("PRAGMA quick_check").fetchall()==[("ok",)] and
            not db.execute("PRAGMA foreign_key_check").fetchone(),"integrity check failed")
    db.commit()


def run(args, runner):
    require(not os.path.lexists(args.dest), "choose a new destination")
    state=runner.previous(args.prior)
    digest=file_hash(args.db)
    report=runner.diagnose(args)
    plan=propose(report)
    restoring=hasattr(args,"ticket")
    args.dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.dest.parent) as temp:
        scratch=Path(temp)/"review.db"
        with contextlib.closing(runner.f.connection(args.db)) as source:
            with contextlib.closing(sqlite3.connect(scratch)) as work:
                source.backup(work)
                apply(work,plan)
        checked=[]
        with contextlib.closing(runner.f.connection(scratch)) as frozen:
            for m,entry in state["periods"].items():
                model=state["versions"][entry["version"]]
                result,_,_=runner.run_sql(frozen,model,m)
                require(ledger_hash(result)==entry["report"],f"{m}: unresolved history, review jointly")
                for name,payload in runner.feeds(state["views"],result).items():
                    require(ledger_hash(payload)==entry["feeds"][name],f"{m}: consumer {name} differs")
                checked.append(m)
        body=dict(format="repair/v1",status="pending_review",source=digest,
            baseline=state["snapshot"],receipt=state["revision"],plan=plan,diagnosis=report,
            verified_history=checked,requires_mapping_confirmation="rename" in plan)
        ticket=runner.sign(dict(body,review=review_card.build(state,report,plan)))
        require(file_hash(args.db)==digest and file_hash(args.against)==state["snapshot"]
                and runner.previous(args.prior)["revision"]==state["revision"], "inputs changed while preparing")
        if not restoring:
            staged=Path(temp)/"review.json"
            write(staged,ticket)
            page=getattr(args,"html",None)
            if page:
                page.parent.mkdir(exist_ok=True,parents=True)
                with page.open("x",encoding="utf-8") as output:
                    try:
                        output.write(review_card.render(ticket))
                        output.flush()
                        os.link(staged,args.dest)
                    except Exception:
                        output.close()
                        page.unlink()
                        raise
            else:
                os.link(staged,args.dest)
            return dict(ticket=ticket["revision"],status=ticket["status"],plan=plan,
                        verified_history=checked,requires_mapping_confirmation="rename" in plan)
        supplied=runner.pinned(args.ticket)
        if "feeds_kind" not in supplied.get("review",{}):
            # Check the original approved representation, including every old diagnostic.
            for history in report.get("history",{}).values():
                history.pop("feed_fields",None)
            if "review" in supplied:
                body["review"]=review_card.build(state,report,plan,legacy=True)
            ticket=runner.sign(body)
        require(supplied["revision"]==ticket["revision"],"ticket stale or changed, regenerate")
        approval=read(args.approval)
        require(approval.get("ticket")==ticket["revision"] and approval.get("approve") is True
                and text(approval.get("reviewer")) and text(approval.get("basis")),
                "need explicit review bound to this ticket, reviewer and basis")
        if "rename" in plan:
            require(approval.get("confirm_mapping_and_exclusions") is True,
                    "owner must confirm mapping and excluded fields")
        # Fresh path, same volume, never overwrite the incoming snapshot or previous deliveries.
        os.link(scratch,args.dest)
    return dict(status="restored_copy",reviewer=approval["reviewer"],ticket=ticket["revision"],
                next="run the original close on the new copy, including current controls")
