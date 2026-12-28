"""Bind one controlled question to one active capability. No history or scoring.

Callers supply only cards valid for this project and month. Prefer literal
templates. The terms-only grammar covers named terms and short query phrases,
not arbitrary natural language. Ticket independence must be established upstream.
"""
import re
import unicodedata


_PERIOD = re.compile(r"[0-9]{4}-(?:0[1-9]|1[0-2])")
_NUMERALS = "一 二 三 四 五 六 七 八 九 十 十一 十二".split()
_DATE = re.compile(
    r"(?<!\d)(?:(\d{4})年)?(\d{1,2}|十[一二]?|[一二三四五六七八九])月份?"
    r"|(?<!\d)(\d{4})[-/](\d{1,2})(?!\d)"
)
# Only these words may remain after the named terms and date have been consumed.
# A new business qualifier requires an explicit card, even if both readers agree.
_FILLER = re.compile(
    r"(?:请问|请|麻烦|帮我|帮忙|我想知道|我想看|查询|查一下|查下|查|看一下|看一看|看看|看下|看|"
    r"给我|告诉我|显示|一共|总共|合计|到底|为|有|是|多少|的|呢|吗|呀|啊|[, ])*"
)


def _clean(value):
    if not isinstance(value, str):
        raise ValueError
    text = unicodedata.normalize("NFKC", value).strip().rstrip("?!。").strip()
    if not text:
        raise ValueError
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+|\s+(?=[\u4e00-\u9fff])", "", text)
    return re.sub(r"\s+", " ", text)


def _words(values):
    if not isinstance(values, list) or not values:
        raise ValueError
    return [_clean(word) for word in values]


def _templates(patterns, month):
    year, mm = month.split("-")
    forms = {"", month, month.replace("-", "/")}
    for number in {mm, str(int(mm)), _NUMERALS[int(mm) - 1]}:
        for suffix in ("月", "月份"):
            forms.update((number + suffix, year + "年" + number + suffix))
    allowed = set()
    for pattern in _words(patterns):
        literal = pattern.replace("{month}", "", 1)
        if not literal.strip() or "{" in literal or "}" in literal:
            raise ValueError
        # No user-supplied regexes or formatting expressions.
        allowed.update(_clean(pattern.replace("{month}", form)) for form in forms)
    return allowed


def _result(status, reason, key=None):
    return {"status": status, "reason": reason, "id": key}


def route(question, month, cards, tickets=None):
    """Return BOUND only for one unambiguous, covered question and consistent votes."""
    if not isinstance(month, str) or not _PERIOD.fullmatch(month):
        return _result("CLARIFY", "请提供 YYYY-MM 格式的查询月份")
    try:
        query = _clean(question)
    except ValueError:
        return _result("UNSUPPORTED", "请提供非空的业务问题")

    dates = list(_DATE.finditer(query))
    for match in dates:
        year, number, iso_year, iso_number = match.groups()
        number = _NUMERALS.index(number) + 1 if number in _NUMERALS else int(number or iso_number)
        if (year or iso_year or month[:4]) != month[:4] or number != int(month[-2:]):
            return _result("CLARIFY", "问题中的月份与查询月份不符，请确认年月")
    if len(dates) > 1:
        return _result("CLARIFY", "请按单个月份提问")

    matches = []
    candidates = 0
    try:
        if not isinstance(cards, dict):
            raise ValueError
        for key, card in cards.items():
            if not isinstance(key, str) or not key.strip() or not isinstance(card, dict):
                raise ValueError
            templates = _templates(card["patterns"], month) if "patterns" in card else None
            groups = card.get("terms", [])
            if not isinstance(groups, list) or (not groups and (templates is None or "terms" in card)):
                raise ValueError
            groups = [_words(group) for group in groups]
            exclude = card.get("exclude", [])
            if exclude != [] and any(term in query for term in _words(exclude)):
                continue
            if all(any(term in query for term in group) for group in groups):
                if templates is None or query in templates:
                    candidates += 1
                    if templates is None:
                        remaining = _DATE.sub(" ", query)
                        for term in sorted({word for group in groups for word in group}, key=lambda word: (-len(word), word)):
                            remaining = remaining.replace(term, " ")
                        # Measurement words cannot be discarded as general politeness.
                        if "unit" in card:
                            unit = _clean(card["unit"])
                            remaining = re.sub(r"(?:多少|几)" + re.escape(unit) + r"(?=呢?$|呀?$|啊?$|吗?$)", "多少", remaining)
                        if not _FILLER.fullmatch(remaining):
                            continue
                    matches.append(key)
    except ValueError:
        return _result("UNSUPPORTED", "请检查能力名称、词组及整句模板，仅支持 {month} 参数")

    if not matches and candidates > 1:
        return _result("CLARIFY", "多个口径或条件，请拆分问题明确范围")
    if not matches and candidates:
        return _result("UNSUPPORTED", "问题含有未覆盖的单位、对象、条件或说法，请按登记问法单独查询")
    if not matches:
        return _result("UNSUPPORTED", "本项目本月没有覆盖该问法的能力")
    if len(matches) != 1:
        return _result("CLARIFY", "问题对应多个口径，请明确要查哪一个")
    key = matches[0]
    if tickets is not None and (not isinstance(tickets, list) or tickets != [key, key]):
        return _result("CLARIFY", "两份解读均须与原问题唯一匹配的口径一致，请复核")
    return _result("BOUND", "问题唯一匹配本月已登记的口径", key)
