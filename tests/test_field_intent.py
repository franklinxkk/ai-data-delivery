"""Controlled-language coverage, with independent counterexamples to ticket agreement."""
import unittest

from scripts.field_intent import route


CARDS = {
    "settlement": {"terms": [["月结", "关账本"], ["金额", "多少钱"]], "exclude": ["参照"]},
    "refund": {"patterns": ["{month}退款金额", "退款金额是多少"]},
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
