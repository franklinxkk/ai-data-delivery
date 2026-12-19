"""Business summary, escaped HTML and the actual offline export handler."""
from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import review_card as card
sys.path.pop(0)


def sample(mapping=False):
    state = dict(active="v2", periods={"2026-01": {"version": "v1"}},
                 views={"结算": ["net"], "财务": ["gross"]},
                 versions={"v1": {"spec": {"nodes": {"due": {"definition": "旧口径"}}}},
                           "v2": {"spec": {"scope": "租赁", "nodes": {"due": {"definition": "新口径"}}},
                                  "business": {"dictionary": {"r.hours": {"label": "计费时长", "unit": "时"},
                                                              "r.notes": {"label": "无关"}}}}})
    routes = {"net": ["@r.hours", "due", "/net"]}
    diag = dict(unmatched_keys={"r": {"new": 1}}, schema=[], changed_cells=0, without_key=[], truncated=False)
    if mapping:
        plan = {"rename": {"r": {"elapsed": "hours"}}, "drop": {"r": ["offset"]}}
        diag["schema"] = [dict(table="r", missing=["hours"], added=["elapsed", "offset"],
                               compare=[dict(field="hours", equal={"elapsed": 5, "offset": 4},
                                             shared=5, absent=0, routes=routes)])]
    else:
        plan = {"updates": [["r", "id", "007", "hours", 9, 0]]}
        example = dict(path=["net", "A"], before=10, after=90)
        effect = dict(month="2026-01", restored=1, other_differences=0, routes=routes, examples=[example])
        diag.update(changed_cells=2, history={"2026-01": dict(consumers=["结算"], differences=1, examples=[example])},
                    probes=[dict(table="r", key={"id": "007"}, field="hours", observed=9, prior=0, effects=[effect]),
                            dict(table="r", key={"id": "008"}, field="hours", observed=6, prior=3, effects=[])])
    t = dict(format="repair/v1", status="pending_review", source="src", baseline="base", receipt="receipt",
             verified_history=["2026-01"], plan=plan, diagnosis=diag, review=card.build(state, diag, plan),
             requires_mapping_confirmation=mapping)
    return dict(t, revision=card.fingerprint(t))


class ReviewTest(unittest.TestCase):
    def test_evidence_is_not_reversed_or_silently_included(self):
        t = sample()
        text = card.plain(t)
        for s in ('r.id="007"', "计费时长 r.hours（时）", "9 → 0", "已发布 10 · 来件 90", "受影响下游 结算",
                  "保留来件值", "008", "新增主键", "临时副本", "未提交", "@r.hours → due → /net"):
            self.assertIn(s, text)
        self.assertNotIn("无关", card.render(t))
        self.assertEqual(t["review"]["scope"],"历史数据修复 · 2026-01")
        self.assertIn("旧口径", card.render(t))
        self.assertNotIn("新口径", card.render(t))
        self.assertNotIn("财务", text)
        t["plan"]["updates"][0][-1] = 13
        self.assertIn("9 → 13", card.plain(t))
        self.assertNotIn('id="download"', card.render(t))

    def test_joint_aggregate_and_filtered_consumer(self):
        diag=sample()["diagnosis"]
        diag["history"]["2026-01"].update(consumers=["settle"],feed_fields={"settle":["groups"]})
        state=dict(views={"settle":["groups"],"filtered":{"fields":["net"]}})
        # A single probe restores one detail, a joint correction changes the aggregate.
        result=card.build(state,diag,{})
        self.assertEqual(result["feeds_kind"],"observed")
        self.assertEqual(result["feeds"],{"settle":["groups"]})
        self.assertEqual(sample(True)["review"]["feeds_kind"],"potential")

    def test_schema_is_a_hypothesis(self):
        t = sample(True)
        text = card.plain(t)
        for s in ("移除整列 r.offset", "r.elapsed → 计费时长 r.hours", "5/5", "4/5", "可能涉及 结算",
                  "不能证明业务等价"):
            self.assertIn(s, text)
        self.assertNotIn("受影响下游", text)
        self.assertIn('id="mapping" type="checkbox" disabled>', card.render(t))

    def test_missing_and_injected_text(self):
        self.assertNotIn("<form", card.render({}))
        self.assertNotIn("<form", card.render({"diagnosis": None}))
        broken = sample()
        broken["diagnosis"]["truncated"] = True
        del broken["revision"]
        broken["revision"] = card.fingerprint(broken)
        self.assertNotIn("<form", card.render(broken))
        t = sample()
        del t["review"]
        self.assertIn("r.hours", card.plain(t))
        t["plan"]["updates"][0][4] = '</pre><script>alert("x")</script>' + "甲" * 3000
        del t["revision"]
        t["revision"] = card.fingerprint(t)
        html = card.render(t)
        self.assertIn("&lt;/pre&gt;&lt;script&gt;", html)
        self.assertEqual(html.count("<script>"), 1)
        self.assertIn("default-src 'none'", html)
        script = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
        self.assertIn(b64encode(sha256(script.encode()).digest()).decode(), html)

    @unittest.skipUnless(shutil.which("node"), "Optional DOM simulation requires Node")
    def test_download_handler_approve_and_return(self):
        for mapping in (False, True):
            t = sample(mapping)
            page = card.render(t)
            program = r"""
const assert=require('node:assert/strict');
const events={}, fields={}, blobs=[];
const document={getElementById:k=>fields[k],createElement:()=>({click(){}})};
const window={addEventListener(){}}, URL={createObjectURL:b=>blobs.push(b)};
const setTimeout=()=>{};
for(const id of ['form','download','reviewer','basis','yes','no','revision','mapping','feedback']){
  fields[id]={checked:false,value:'',addEventListener:(event,fn)=>events[event]=fn};
}
fields.mapping.hidden=HIDDEN;
fields.revision.textContent=REVISION;
HANDLER
const send=()=>events.submit({preventDefault(){}});
send();
fields.reviewer.value=' 业务甲 ';
fields.yes.checked=true;
fields.basis.value=' ';
send();
assert.equal(blobs.length,0);
fields.basis.value=' 凭据 #42 ';
if(!fields.mapping.hidden){
  send();
  assert.equal(blobs.length,0);
  fields.mapping.checked=true;
}
send();
fields.yes.checked=false;
fields.no.checked=true;
send();
Promise.all(blobs.map(b=>b.text())).then(v=>console.log(JSON.stringify(v.map(s=>JSON.parse(s)))));
"""
            program = program.replace("HIDDEN", json.dumps(not mapping)).replace("REVISION", json.dumps(t["revision"]))
            handler = re.search(r"<script>(.*?)</script>", page, re.S).group(1)
            result = subprocess.run(["node", "-"], input=program.replace("HANDLER", handler), encoding="utf8",
                                    check=True, capture_output=True, timeout=15)
            self.assertEqual(json.loads(result.stdout), [
                dict(ticket=t["revision"], reviewer="业务甲", basis="凭据 #42", approve=approve,
                     confirm_mapping_and_exclusions=approve and mapping) for approve in (True, False)])


if __name__ == "__main__":
    unittest.main()
