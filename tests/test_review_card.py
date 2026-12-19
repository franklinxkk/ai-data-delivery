"""Business summary, escaped HTML and the actual offline export handler."""
from base64 import b64encode
from hashlib import sha256
from html import unescape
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
        diag.update(changed_cells=2, history={"2026-01": dict(consumers=["结算"], feed_fields={"结算": ["net"]},
                                                              differences=1, examples=[example])},
                    probes=[dict(table="r", key={"id": "007"}, field="hours", observed=9, prior=0, effects=[effect]),
                            dict(table="r", key={"id": "008"}, field="hours", observed=6, prior=3, effects=[])])
    t = dict(format="repair/v1", status="pending_review", source="src", baseline="base", receipt="receipt",
             verified_history=["2026-01"], plan=plan, diagnosis=diag, review=card.build(state, diag, plan),
             requires_mapping_confirmation=mapping)
    return dict(t, revision=card.fingerprint(t))


class ReviewTest(unittest.TestCase):
    def check_surface(self, t):
        """Compare the rendered decision section, without reading the embedded raw ticket."""
        page = card.render(t)
        changes = page.split('<section id="changes">')[1].split("</section>")[0]
        lines = [unescape(re.sub("<[^>]+>", "", line)) for line in changes.splitlines()]
        self.assertEqual(card.plain(t), "\n".join(filter(None, lines)))
        self.assertNotIn("<details open", page)
        self.assertEqual(json.loads(unescape(page.split("<pre>")[1].split("</pre>")[0])), t)
        return page

    def test_evidence_is_not_reversed_or_silently_included(self):
        t = sample()
        text = card.plain(t)
        page = self.check_surface(t)
        for s in ('r.id', "计费时长 r.hours（时）", "来件值 → 拟改值", '"007" 9 → 0',
                  "2026-01 · 受影响下游 结算（net）", "其余来件值保留", "未提交", "已授权的更正", "先退回"):
            self.assertIn(s, text)
        for s in ("已发布 10 · 来件 90", "保留来件值", "008", "新增主键", "临时副本",
                  "@r.hours → due → /net", "旧口径"):
            self.assertNotIn(s, text)
            self.assertIn(s, page.split("<details>", 1)[1].split("<pre>", 1)[0])
        self.assertNotIn(t["revision"], text)
        self.assertIn('id="revision">' + t["revision"], page)
        self.assertNotIn("无关", page)
        self.assertEqual(t["review"]["scope"],"历史数据修复 · 2026-01")
        self.assertNotIn("新口径", page)
        self.assertNotIn("财务", text)
        t["plan"]["updates"][0][-1] = 13
        self.assertEqual(card.plain(t), text.replace("9 → 0", "9 → 13"))
        self.assertNotIn('id="download"', self.check_surface(t))

    def test_group_by_table_key_and_field_without_omitting_any_object(self):
        t = sample()
        t["plan"]["updates"].extend([
            ["s", "id", "007", "hours", 2, 3],
            ["r", "id", 7, "hours", 0, None],
            ["r", "serial", "007", "hours", 2, 1],
            ["r", "id", "007", "name", "", "0"],
            ["r", "id", "007&<x>", "hours", 4, 4],
        ])
        text = card.plain(t)
        self.assertEqual(text.count("来件值 → 拟改值"), 4)
        self.assertIn('r.id 计费时长 r.hours（时） · 来件值 → 拟改值\n"007" 9 → 0\n7 0 → null\n"007&<x>" 4 → 4', text)
        self.assertIn('s.id s.hours（单位未注明） · 来件值 → 拟改值\n"007" 2 → 3', text)
        self.assertIn('r.serial 计费时长 r.hours（时） · 来件值 → 拟改值\n"007" 2 → 1', text)
        self.assertIn('r.id r.name · 来件值 → 拟改值\n"007" "" → "0"', text)
        page = self.check_surface(t)
        self.assertEqual(page.count("<table>"), 4)
        self.assertEqual(page.count('<th scope="row">'), 6)
        self.assertNotIn('id="download"', page)

    def test_joint_aggregate_and_filtered_consumer(self):
        t = sample()
        diag = t["diagnosis"]
        diag["history"]["2026-01"].update(consumers=["settle"], feed_fields={"settle": ["groups"]})
        state = dict(views={"settle": ["groups"], "filtered": {"fields": ["net"]}})
        # A single probe restores one detail, a joint correction changes the aggregate.
        t["review"] = card.build(state, diag, t["plan"])
        self.assertEqual(t["review"]["feeds_kind"], "observed")
        self.assertEqual(t["review"]["feeds"], {"settle": ["groups"]})
        self.assertEqual(sample(True)["review"]["feeds_kind"], "potential")
        diag["history"]["2026-02"] = dict(consumers=["cash"], feed_fields={"cash": ["total"]})
        diag["history"]["2026-03"] = dict(consumers=[], feed_fields={})
        t["verified_history"] += ["2026-02", "2026-03", "2026-04"]
        t["review"] = card.build(state, diag, t["plan"])
        text = card.plain(t)
        self.assertEqual([line for line in text.splitlines() if "受影响下游" in line], [
            "2026-01 · 受影响下游 settle（groups）", "2026-02 · 受影响下游 cash（total）",
            "2026-03 · 受影响下游 无"])
        for s in ("filtered", "net", "2026-04"):
            self.assertNotIn(s, text)
        self.check_surface(t)

    def test_legacy_ticket_does_not_promote_a_route_to_a_recipient(self):
        t = sample()
        del t["diagnosis"]["history"]["2026-01"]["feed_fields"]
        state = dict(views={"filtered": ["net"]})
        t["review"] = card.build(state, t["diagnosis"], t["plan"], legacy=True)
        self.assertEqual(t["review"], dict(fields={}, paths={}, scope="", feeds={"filtered": ["net"]}))
        for has_review in (True, False):
            if not has_review:
                del t["review"]
            del t["revision"]
            t["revision"] = card.fingerprint(t)
            self.assertIn('id="download"', self.check_surface(t))
            self.assertIn("2026-01 · 受影响下游 结算\n", card.plain(t))
            self.assertNotIn("filtered", card.plain(t))
            self.assertNotIn("net", card.plain(t))

    def test_schema_is_a_hypothesis(self):
        t = sample(True)
        text = card.plain(t)
        page = self.check_surface(t)
        for s in ("移除整列 r.offset", "r.elapsed → 计费时长 r.hours（时）", "可能涉及 结算（net）",
                  "不能证明业务等价", "全部行（含新增记录）", "改名及整列移除授权", "未核实先退回"):
            self.assertIn(s, text)
        for s in ("5/5", "4/5", "临时副本"):
            self.assertNotIn(s, text)
            self.assertIn(s, page.split("<details>", 1)[1].split("</details>", 1)[0])
        self.assertNotIn("受影响下游", text)
        self.assertIn('id="mapping" type="checkbox" disabled>', page)
        t["plan"] = dict(rename={"r": {"offset": "hours"}}, drop={"r": ["elapsed"]})
        self.assertIn("改名 r.offset → 计费时长 r.hours（时）\n移除整列 r.elapsed", card.plain(t))
        self.assertNotIn('id="download"', self.check_surface(t))

    def test_only_relevant_confirmation(self):
        t = sample(True)
        del t["plan"]["drop"]
        issue = t["diagnosis"]["schema"][0]
        issue["added"].remove("offset")
        del issue["compare"][0]["equal"]["offset"]
        del t["revision"]
        t["revision"] = card.fingerprint(t)
        page = self.check_surface(t)
        self.assertIn("改名授权", card.plain(t))
        self.assertIn('id="mapping" type="checkbox" disabled>', page)
        self.assertNotIn("移除", page)
        self.assertNotIn("排除", page)
        self.assertIn('id="mapping" type="checkbox" disabled hidden>', self.check_surface(sample()))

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
