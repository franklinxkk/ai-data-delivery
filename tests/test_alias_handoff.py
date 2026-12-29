"""A signed monthly job, then a separate operator using only its retained receipt."""
from pathlib import Path
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest

SCRIPTS=Path(__file__).resolve().parents[1]/"scripts"
sys.path.insert(0,str(SCRIPTS))
import handoff


class AliasHandoff(unittest.TestCase):
    def cli(self,*args,fail=None):
        result=subprocess.run([sys.executable,"-B","-X","utf8",*map(str,args)],
                              cwd=self.root,capture_output=True,encoding="utf8",timeout=30)
        if fail:
            self.assertNotEqual(result.returncode,0)
            self.assertIn(fail,result.stderr)
        else:
            self.assertEqual(result.returncode,0,result.stderr)
            return json.loads(result.stdout)

    def save(self,path,data):
        (self.root/path).write_text(json.dumps(data,ensure_ascii=False),"utf8")
        return path

    def read(self,path):
        return json.loads((self.root/path).read_text("utf8"))

    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix="别名 交接 ")
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        db=sqlite3.connect(self.root/"ledger.db")
        with db:
            db.executescript("""create table bills(id text primary key, day text, price integer);
                    insert into bills values ('a','2026-01-01',100),('b','2026-02-01',100),
                    ('c','2026-03-01',100);""")
        db.close()
        (self.root/"original.md").write_text("实收款扣五元。","utf8")
        model=dict(scope="test",evidence={"rule":["original.md",1]},
                   objects={"pay":{"from":"bills","where":"start <= day < end","key":"id",
                                   "keep":"id price","fields":{"net":"price-5","gross":"price",
                                                               "fee":"5","bonus":"1"}}},
                   aliases={"pay.net":["实收款","ＮＥＴ额","款项"],"pay.gross":["款项"],"pay.fee":["服务费"]},
                   outputs={"total":{"from":"pay","value":"sum price"},
                            "rows":{"from":"pay","by":"id","value":["net","gross","bonus"]}},
                   views={"desk":["total","rows"]},reconcile={"face":["one","total"]})
        self.cli(SCRIPTS/"close.py","pack","--start","2026-01","--file",
                 self.save("model.json",model),"--dest","v1")
        self.issue(1)

    def issue(self,n,release=None,fail=None):
        m=f"2026-0{n}"
        keys=["rows","abc"[n-1]]
        checks=[[["total"],100],[keys+["net"],95],[keys+["gross"],100],[keys+["bonus"],n]]
        control=dict(month=m,face=100,expect={m:checks})
        args=[f"v{n}/close.py","--month",m,"--db","ledger.db","--dest",n,
              "--control",self.save("control.json",control)]
        if n>1:
            policy={"effective_from":m+"-01"}
            if release:
                policy["alias_release"]=release
            args+=["--prior",n-1,"--policy",self.save("policy.json",policy)]
        result=self.cli(*args,fail=fail)
        if fail:
            self.assertFalse((self.root/str(n)).exists())
        return result

    def pack(self,n,aliases,*,moves=None,drop=False,fail=None):
        name=f"更正{n}.md"
        (self.root/name).write_text(f"{n}月补贴改为{n}。\n实收款改按票面金额。","utf8")
        patch=dict(on=self.read(f"{n-1}/state.json")["revision"],since=f"2026-0{n}",
                   allow=["rows"],put={"pay.bonus":str(n)},aliases=aliases,
                   evidence={"bonus"+str(n):[name,1],"decision"+str(n):[name,2]})
        if drop:
            patch["put"]["pay.fee"]=None
        if moves is not None:
            patch["alias_moves"]=moves
        result=self.cli(f"v{n-1}/close.py","pack","--prior",n-1,"--file",
                        self.save("p.json",patch),"--dest",f"v{n}",fail=fail)
        if fail:
            self.assertFalse((self.root/f"v{n}").exists())
        return result

    def lookup(self,n,question,*opts):
        return self.cli(f"v{n}/close.py","resume","--prior",n,"--question",question,*opts)["lookup"]

    def test_removed_and_deleted_names_survive_reopening(self):
        self.assertEqual(self.lookup(1,"款项")["status"],"ambiguous")
        self.assertEqual(self.lookup(1,"实收款")["candidates"][0]["field"],"pay.net")
        for name in ("实收款"," net额 ","服务费"):
            self.pack(2,{"pay.net":[],"pay.gross":[name]},drop=True,fail="alias reserved")
        self.pack(2,{"pay.net":["到账净额"]},drop=True)
        self.issue(2)
        retired=self.lookup(2,"实收款")
        self.assertEqual((retired["status"],retired["via"]),("not_found","retired_alias"))
        brief=self.cli("v2/close.py","brief","--prior",2,"--question","实收款",
                       "--period","2026-02","--path","rows","b","gross")
        self.assertNotIn("formula",brief["questions"][0]["lookup"])
        self.assertEqual(self.lookup(2,"到账净额")["status"],"matched")
        for name in ("实收款","net额","服务费"):
            self.pack(3,{"pay.gross":[name]},fail="alias reserved")
        self.pack(3,{"pay.net":["实收款"]})
        self.issue(3)
        self.assertEqual(self.lookup(3,"实收款")["candidates"][0]["field"],"pay.net")

    def test_approved_change_requires_release_and_auditable_evidence(self):
        aliases={"pay.net":[],"pay.gross":["实收款"]}
        move={"label":"实收款","from":["pay.net"],"to":["pay.gross"],"reviewer":"主管","cite":"decision2"}
        for wrong in ({"cite":"bonus2"},{"cite":"rule"},{"reviewer":""},{"to":["pay.fee"]},{"from":[]}):
            self.pack(2,aliases,moves=[dict(move,**wrong)],fail="alias")
        packed=self.pack(2,aliases,moves=[move])
        self.assertEqual(packed["alias_moves"],[move])
        self.issue(2,fail="policy.alias_release")
        self.issue(2,"old",fail="policy.alias_release")
        receipt=self.issue(2,packed["release"])
        audit=receipt["alias_decision"]
        self.assertEqual(audit["since"],"2026-02")
        self.assertEqual(audit["alias_moves"],[move])
        self.assertEqual(self.read("2/verification.json")["alias_decision"],audit)
        self.assertEqual(self.read("2/handoff.json")["decisions"][-1]["alias_moves"],[move])
        current=self.lookup(2,"实收款","--proof")
        self.assertEqual(current["candidates"][0]["field"],"pay.gross")
        self.assertEqual(current["alias_moves"][0],dict(move,since="2026-02",file="更正2.md",line=2))
        original=self.lookup(2,"实收款","--period","2026-01")
        self.assertEqual(original["candidates"][0]["field"],"pay.net")
        self.assertNotIn("alias_moves",original)
        brief=self.cli("v2/close.py","brief","--prior",2,"--question","实收款")
        self.assertEqual(brief["questions"][0]["lookup"]["alias_moves"],current["alias_moves"])
        self.pack(3,{"pay.gross":[],"pay.net":["实收款"]},fail="alias reserved")

    def test_legacy_ancestry_without_alias_log_or_visible_old_period(self):
        old={"compilation":{"aliases":{"pay.net":["实收款"]}}}
        active={"parent":"a","compilation":{}}
        state={"versions":{"b":active,"a":old},"active":"b","periods":{"2026-01":{"version":"b"}}}
        with self.assertRaisesRegex(ValueError,"alias reserved"):
            handoff._aliases({"pay":{"fields":{"gross":"price"}}},{},{"pay.gross":["实收款"]},state=state)
