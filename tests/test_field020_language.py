"""Period references, exact units and sibling isolation, away from the replay projects."""
import unittest
import test_field_delivery as fixture
from test_field_delivery import JAN, question, read, write
from scripts.field_intent import route


class MonthWords(unittest.TestCase):
    def test_chosen_month_is_one_span(self):
        cards = {"orders": {"unit": "件", "grammar": {"required": {
            "动作": ["签收"], "对象": ["包裹"]}}}}

        def accepted(text):
            return route(text, "2027-08", cards, ["orders"] * 2)["status"] == "BOUND"

        for text in ["想看八月整月签收了几件包裹", "包裹本月签收了几件", "当月签收包裹给我一个件数",
                     "再报一下这个月包裹签收了多少件", "这月包裹签收多少件"]:
            self.assertTrue(accepted(text), text)
        for text in ["八月签收包裹上半月几件", "这月头几天签收包裹几件", "八月签收包裹本月几件",
                     "八月整月只看南区签收包裹几件", "下个月签收包裹几件", "签这月收包裹几件",
                     "当月签收包裹给我个箱数", "当月签收包裹给我个万件数", "上月签收了几件包裹",
                     "包裹本月签收给我个件数按箱算", "这个月签收几件包裹给我个件数",
                     "这月能签收几件包裹", "本月没有签收的包裹有几件", "去年同期签收包裹几件"]:
            self.assertFalse(accepted(text), text)
        self.assertIsNone(route("本月签收包裹", "2027-08", cards, [None, None])["id"])
        literal = {"x": {"patterns": ["{month}入账金额"]}}
        self.assertIsNone(route("这个月入账金额", "2027-08", literal)["id"])
        self.assertIsNone(route("八月整月入账金额", "2027-08", literal)["id"])
        self.assertEqual(route("八月入账金额", "2027-08", literal)["id"], "x")


class MonthDispatch(unittest.TestCase):
    for name in ("field", "publish", "freeze", "ask"):
        locals()[name] = getattr(fixture.FieldDelivery, name)

    def test_previous_explicit_month_requires_full_coverage(self):
        fixture.FieldDelivery.setUp(self)
        model = read(self.root / "首版.json")
        metrics = []
        for card, name in zip(model["cards"], ["销售额", "退款额"]):
            del card["patterns"]
            card["terms"] = [[name]]
            metrics.append(dict(id=card["id"], name=name, unit="元", since=JAN, revision="v1"))
        self.app = self.root / "复述"
        pkg = self.field("pack", "--file", write(self.root / "复述.json", model), "--dest", self.app)
        self.receipt["approved"] = {k: pkg["bindings"][k + "@v1"] for k in self.receipt["approved"]}
        self.freeze()
        rel, grant = self.publish("CHECKED")
        catalog = dict(project="stores", relations=[], metrics=metrics, objects=[
            dict(id=x["id"], key="id", columns=["id", "posted", "amount"]) for x in metrics])
        pub = self.field("portal", "--app", self.app, "--file", write(self.root / "目录.json", catalog), "--month", JAN)
        grant["published"] = {x["id"]: x for x in pub["metrics"]}

        def send(a, b):
            req = question(a + "，" + b, segments=[dict(text=a + "，", votes=["sales"] * 2),
                                               dict(text=b, votes=["refunds"] * 2)])
            rows = self.field("dispatch", "--app", self.app, "--release", rel, "--grant",
                              write(self.root / "授权.json", grant), "--request", write(self.root / "双问.json", req),
                              portable=True)
            return [v.get("value") for v in rows]

        for word in ("同期", "同月"):
            q = word + "退款额是多少"
            self.assertEqual(send("一月销售额是多少", q), [1500, 90])
            self.assertEqual(send("十二月销售额是多少", q), [None, None])
            self.assertEqual(send("一月上旬销售额是多少", q), [None, None])
            self.assertEqual(send("一月上旬销售额是多少", "当月退款额是多少"), [None, 90])
            self.assertEqual(send("一月销售额是多少", q + "万元"), [1500, None])
            self.assertEqual(send("一月销售额是多少", "去年" + q), [1500, None])
            self.assertNotIn("value", self.ask(rel, grant, question(q)))
