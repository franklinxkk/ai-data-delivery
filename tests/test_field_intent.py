"""Controlled-language coverage, with independent counterexamples to ticket agreement."""
import unittest

from scripts.field_intent import route, validate_card


CARDS = {
    "settlement": {"terms": [["月结", "关账本"], ["金额", "多少钱"]], "exclude": ["参照"]},
    "refund": {"patterns": ["{month}退款金额", "退款金额是多少"]},
}

REPAIRS = {
    "unit": "台",
    "grammar": {
        "required": {"对象": ["机床", "加工设备"], "结果": ["已修复", "修好", "修好了"]},
        "optional": {"范围": ["全厂", "本厂"], "统计项": ["数量", "总数"]},
        "units": ["部"],
    },
}


class FieldIntentTests(unittest.TestCase):
    def check(self, question, status, key=None, *, cards=CARDS, tickets=None, month="2026-07"):
        result = route(question, month, cards, tickets)
        self.assertEqual((result["status"], result["id"]), (status, key), result)
        self.assertTrue(result["reason"])

    def test_synonyms_require_each_group(self):
        self.check("请问2026年7月关账本的金额是多少？", "BOUND", "settlement")
        self.check("7月月结多少钱", "BOUND", "settlement")
        for question in ["月结", "金额", "旧版月结金额", "月结金额参照"]:
            self.check(question, "UNSUPPORTED")

    def test_two_wrong_readings_never_authorize(self):
        for votes in [["refund", "refund"], ["settlement", "refund"], ["settlement"], "settlement", []]:
            self.check("月结金额", "CLARIFY", tickets=votes)
        self.check("月结金额", "BOUND", "settlement", tickets=["settlement"] * 2)
        self.check("历史账簿金额", "UNSUPPORTED", tickets=["settlement"] * 2)

    def test_same_name_and_competing_targets(self):
        cards = dict(CARDS, gross={"terms": [["月结"], ["金额"]]})
        self.check("月结金额", "CLARIFY", cards=cards, tickets=["gross"] * 2)
        cards = dict(CARDS, income={"terms": [["收入"]]})
        self.check("月结金额和收入", "CLARIFY", cards=cards)

    def test_period_variants_and_conflicts(self):
        for period in ["", "2026-07", "2026年07月", "7月份", "７月", "七月", "2026 年 7 月 "]:
            self.check(period + "退款金额？", "BOUND", "refund")
        for period in ["6月", "8月", "2026-08", "2025年7月", "6月和7月", "7月及7月"]:
            self.check(period + "退款金额", "CLARIFY")
        self.check("11月月结金额", "CLARIFY", month="2026-01")
        self.check("十一月退款金额", "CLARIFY", month="2026-01")
        self.check("十一月退款金额", "BOUND", "refund", month="2026-11")
        self.check("月结金额", "CLARIFY", month="2026-13")

    def test_qualifiers_cannot_be_ignored(self):
        for question in ["月结金额只作参考", "不要月结金额", "月结金额低于一万元的",
                         "月结金额>0", "月结金额和税率", "上海月结金额", "7月1日月结金额"]:
            self.check(question, "UNSUPPORTED", tickets=["settlement"] * 2)

    def test_full_sentence_does_not_fall_back_to_terms(self):
        card = dict(CARDS["settlement"], patterns=["请查{month}月结金额"])
        self.check("请查7月月结金额", "BOUND", "x", cards={"x": card})
        for question in ["月结金额", "请查7月月结金额超过100元", "请查上月月结金额"]:
            self.check(question, "UNSUPPORTED", cards={"x": card})

    def test_invalid_cards_never_become_wildcards(self):
        for card in [{}, {"terms": []}, {"terms": [[""]]}, {"terms": ["月结"]},
                     {"patterns": []}, {"patterns": ["{year}月结金额"]},
                     {"patterns": ["{month}{month}月结金额"]}, {"patterns": [".*金额"]}]:
            self.check("月结金额", "UNSUPPORTED", cards={"x": card})

    def test_unit_mismatch_and_substring_candidate(self):
        cards={'fees':dict(terms=[['入账额','入账金额']],unit='万元'),
               'sales':dict(terms=[['金额','销售额']])}
        self.check("七月入账额是多少元", "UNSUPPORTED", cards=cards, tickets=['fees','fees'])
        self.check("七月入账额是多少万元", "BOUND","fees",cards=cards)
        self.check("入账金额是多少", "BOUND","fees",cards=cards)
        self.check("销售额是多少元", "UNSUPPORTED", cards=cards)
        self.check("销售额", "BOUND", "sales", cards=cards)

    def test_short_spoken_request_preserves_scope(self):
        for verb in ["帮我看下","帮忙看一看","麻烦看看"]:
            self.check(verb+"月结金额多少","BOUND","settlement")
            self.check(verb+"仅华东的月结金额多少","UNSUPPORTED")

    def test_spoken_word_order_and_measure_position(self):
        cards = {"repair": REPAIRS}
        validate_card(REPAIRS)
        for question in [
            "请问全厂七月份一共修好了几台机床？", "2026/07，加工设备修好多少部了呀",
            "能不能帮我查查，本厂有几台已修复的机床", "帮忙统计一下已修复的机床数量",
            "机床，七月修好了多少来着", "按台算，已修复机床有多少",
            "机床已修复总数（台）", "修好了几台机床",
        ]:
            with self.subTest(question=question):
                self.check(question, "BOUND", "repair", cards=cards)

    def test_units_and_scope_come_from_each_card(self):
        cards = {"circulation": {"unit": "册", "grammar": {
            "required": {"对象": ["图书", "书"], "行为": ["外借", "借出"], "范围": ["总馆"]},
            "units": ["本"],
        }}}
        for text in ["七月总馆借出了几本书", "总馆图书外借多少册", "多少册图书是总馆借出的"]:
            self.check(text, "BOUND", "circulation", cards=cards)
        for text in ["借出了几本书", "总馆借出了几部书", "分馆外借图书", "总馆图书外借了多少次"]:
            self.check(text, "UNSUPPORTED", cards=cards, tickets=["circulation"] * 2)
        self.check("多少万元入账额", "BOUND", "amount", cards={"amount": {"terms": [["入账额"]], "unit": "万元"}})

    def test_matching_readings_cannot_waive_modifier_month_or_second_request(self):
        cards = {"repair": REPAIRS}
        for question in [
            "全厂能修好的机床", "机床已修复的费用", "一车间修好了几台机床", "只看本厂修好的机床",
            "机床修好多少台次", "按万元算，已修复机床", "修好机床和设备", "修好机床同比多了几台",
            "七月上旬修好的机床", "上月修好的机床", "七月修好机床，与去年相比", "机床修好量>0",
            "不要修好的机床", "全厂本厂已修复机床", "机床修好几台，加工设备修好几部",
            "修好多少台机床，多少", "机床修好几台（部）", "修好机床，按台算，按部算",
        ]:
            with self.subTest(question=question):
                self.check(question, "UNSUPPORTED", cards=cards, tickets=["repair"] * 2)
        for question in ["6月修好机床", "7月和7月修好机床", "2025年7月修好机床"]:
            self.check(question, "CLARIFY", cards=cards, tickets=["repair"] * 2)
        self.check("修好机床", "CLARIFY", cards=cards, tickets=["other"] * 2)
        cards["replace"] = {"grammar": {"required": {"动作": ["换新"], "对象": ["机床"]}}}
        self.check("修好和换新的机床分别多少", "CLARIFY", cards=cards, tickets=["repair"] * 2)

    def test_each_span_and_slot_can_only_be_used_once(self):
        # The longer local match can consume the first character of the next slot.
        card = {"grammar": {"required": {"动作": ["登记", "登记表"], "对象": ["表格"]}}}
        self.check("登记表格", "BOUND", "x", cards={"x": card})
        for text in ["登七月记表格", "登记表格表格", "登记登记表格"]:
            self.check(text, "UNSUPPORTED", cards={"x": card})
        self.check("退款金额", "UNSUPPORTED", cards={"x": {"terms": [["退款"], ["退款金额"]]}})
        self.check("月结金额，关账本多少钱", "UNSUPPORTED")
        self.check("修好机床", "CLARIFY", cards={"x": REPAIRS, "y": REPAIRS}, tickets=["x"] * 2)
        self.check("全厂修好机床", "UNSUPPORTED", cards={"x": dict(REPAIRS, exclude=["全厂"])})

    def test_invalid_grammar_never_degrades_to_open_matching(self):
        required = {"对象": ["机床"]}
        for card in [
            {"grammar": []}, {"grammar": {}}, {"grammar": {"required": {}}},
            {"grammar": {"required": {"对象": "机床"}}}, {"grammar": {"required": {"对象": [""]}}},
            {"grammar": {"required": {"": ["机床"]}}}, {"grammar": {"required": {"对象": ["{any}"]}}},
            {"grammar": {"required": {"对象": ["多少"]}}}, {"grammar": {"required": required, "wildcard": True}},
            {"grammar": {"required": required, "optional": ["机床"]}},
            {"grammar": {"required": required, "optional": {"对象": ["车床"]}}},
            {"grammar": {"required": required, "optional": {"范围": ["机床"]}}},
            {"grammar": {"required": required, "units": ["台"]}},
            {"unit": "台", "grammar": {"required": required, "units": "部"}},
            {"grammar": {"required": required}, "terms": [["机床"]]},
            {"grammar": {"required": required}, "patterns": ["机床"]},
        ]:
            with self.subTest(card=card):
                with self.assertRaises(ValueError):
                    validate_card(card)
                self.check("机床", "UNSUPPORTED", cards={"x": card})
