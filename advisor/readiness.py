"""Answers about divisions, templates, orders, production lines and stock from the current country.

Only a stable identity, a category, a paging position and a short reason are remembered. Each follow-up is resolved again.
"""

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from advisor.answer import compact, width
from advisor.materiel import CATEGORIES, FORMATIONS, RESOURCES, SUPPORT, divisions, lines, national, orders, variants

ACTIONS = {
    "check": "数据不全，先在界面核对",
    "reinforce": "库存足够，先核对增援和运输",
    "resource": "先补资源缺口，再考虑加厂",
    "line": "先看该线效率，再决定加厂",
}
PAGE = 3
ROWS = 4
CELLS = 44
MANUAL = re.compile(r"装备核对:(\S+)\s+需求(\d+)\s+已配(\d+)\s+库存(\d+)(?:\s+日产(\d+))?"
                    r"(?:\s+全国缺口(\d+))?(?:\s+日净增(-?\d+))?")
RANK = re.compile(r"哪个[^，。？]{0,3}师|哪支师|师[^，。？]{0,6}(?:最缺|最低|最差)|(?:最缺|最低|最差)[^，。？]{0,6}师")
ADJUST = re.compile(r"(?:然后呢?|继续|具体怎么(?:调(?:整)?|做|操作)|下一步呢?)[？?。！! ]*")
STEPS = {"resource": "打开贸易界面，先补该线所缺资源", "reinforce": "打开招募与部署，核对增援优先级",
         "line": "打开生产界面，核对该线军工和效率", "check": "打开后勤界面，核对同类装备库存"}
METRIC_LABEL = {"supply": "补给", "org": "组织度", "ratio": "装备率"}
CONTINUE = re.compile(r"继续[？?。！! ]*")
ORG_FOLLOW = re.compile(r"它的(?:编制|支援|作战)|支援连|编制呢|作战计划")
LINE_FOLLOW = re.compile(r"那条线")
WHY_FOLLOW = re.compile(r"为什么不先加(?:军工|厂)")
ORDINAL = re.compile(r"第(\d+)条生产线")
LINE_WORDS = re.compile(r"生产线|产线|哪条线")
LINE_LIST = re.compile(r"(?:哪条(?:生产)?线|生产线(?:效率|列表|情况|缺资源|缺什么)|查看生产线|列出生产线)")
LINE_ADVICE = re.compile(r"有必要|合理|该不该|要不要|怎么(?:配|分|产|造|安排|规划)|产什么|造什么|对比|推荐|建议|划算|值不值")
DIVISION_WORDS = re.compile(r"师.*(?:缺|编制|装备|补给|组织度|作战计划|支援连)|(?:缺|编制|装备|补给|组织度|作战计划|支援连).*师")
NATIONAL_WORDS = re.compile(r"库存|日产|全国缺口|多久补齐")
INTENT = re.compile(r"调|该|如何|怎么|建议|优先|要不要|加厂|加军工|增产")
UNKNOWN_DIV = re.compile(r"[0-9\u4e00-\u9fff]{1,4}师")
GENERIC_UNIT_GUIDE = re.compile(
    r"(?:(?<!第)(?<![\d一二三四五六七八九十百])(?:步兵|装甲|坦克|机械化|摩托化|骑兵|山地|伞兵|空降|陆战|守备|填线|主力|进攻|突破)师)"
    r".*(?:怎么|如何|配|编|用|造|推荐|模板|好不好|值不值|强不强|有用)"
)
GENERIC = re.compile(r"哪个|哪支|各|所有|全部|最缺|最低|最差")
LABEL_TO_CATEGORY = {label: arch for arch, label in CATEGORIES.items()}
SRC_EQ = ("army", "依据：本国逐师装备读数")
SRC_SUPPLY = ("supply", "依据：本国逐师补给与组织度读数")
SRC_FORM = ("army", "依据：本国师模板读数")
SRC_ORDER = ("army", "依据：本国战区指挥读数")
SRC_LINE = ("mil_factory", "依据：本国生产线读数")
SRC_STOCK = ("army", "依据：本国装备库存读数")
SRC_VARIANT = ("army", "依据：同编号装备库存")
UNREAD = [("army", "未读取本国数据，无法核对师和生产线")]


@dataclass(frozen=True)
class Assessment:
    rows: list
    sources: list
    comparison: dict | None = None
    options: tuple = ()


def _assess(rows, sources, comparison=None, options=()):
    return Assessment(compact(rows, max_lines=ROWS), sources, comparison, options)


def _category(text):
    best = None
    for arch, label in CATEGORIES.items():
        at = text.find(label)
        if at >= 0 and (best is None or at < best[0] or (at == best[0] and len(label) > best[1])):
            best = (at, len(label), arch)
    return best[2] if best else None


NUMERALS = "第零一二三四五六七八九十百千万"
NUMBER_START = "0123456789零一二三四五六七八九十百千万"


def mentions(text, name):
    """A short name counts only in a clear reference, never inside an ordinary word such as 一下 or 装甲."""
    if not name:
        return False
    if len(name) == 1:
        return bool(re.search(r"(?:^|[\s“《:：，,]|(?:将领|将军|元帅|顾问|师名|部队))" + re.escape(name)
                              + r"(?=$|[\s”》?？。!！,，]|的|缺|补给|编制|组织度|装备|呢|怎么样|接下来|如何|能否|适合|怎么)",
                              text))
    return name in text


def _occurs(text, name):
    if len(name) == 1:
        return mentions(text, name)
    start = text.find(name)
    while start >= 0:
        if not start or name[0] not in NUMBER_START or text[start - 1] not in NUMERALS + "0123456789":
            return True
        start = text.find(name, start + 1)
    return False


def _names(text, divs):
    found = [d for d in divs if d.name and _occurs(text, d.name)]
    return [d for d in found if not any(o is not d and d.name in o.name and len(o.name) > len(d.name) for o in found)]


def _cut(name):
    name = name or "未命名的师"
    return name if len(name) <= 8 else name[:7] + "…"


def _gap(amount, required):
    if amount is None or required is None or required <= 0:
        return None
    return max(required - amount, 0)


def _score(division, metric, category):
    if metric == "missing":
        return _gap(*division.equipment.get(category, (None, None)))
    if metric == "ratio":
        if category is None:
            return division.ratio
        amount, required = division.equipment.get(category, (None, None))
        return None if amount is None or required is None else amount / required
    return division.supply_pct if metric == "supply" else division.organisation


def _ranked(divs, metric, category):
    scored = [(d, _score(d, metric, category)) for d in divs]
    scored = [(d, s) for d, s in scored if s is not None]
    scored.sort(key=lambda pair: pair[1], reverse=metric == "missing")
    return scored


def _note(divs, metric, category, refused):
    unknown = [d for d in divs if _score(d, metric, category) is None]
    parts = []
    if unknown:
        parts.append("未知不计入：" + "、".join(_cut(d.name) for d in unknown[:2]))
    if refused:
        parts.append(f"跳过{refused}个编号重复或缺失的师")
    text = "；".join(parts)
    if text and width(text) > CELLS:
        text = f"部分师未计入：未知{len(unknown)}个，跳过{refused}个"
    return text or None


def _short(division, metric, category, score):
    name = _cut(division.name)
    if metric == "missing":
        return f"{name} 缺{CATEGORIES[category]}{score:g}件"
    if metric == "ratio":
        label = CATEGORIES[category] if category else ""
        return f"{name} {label}装备率{round(score * 100, 1):g}%"
    if metric == "supply":
        return f"{name} 补给{score:g}%"
    return f"{name} 组织度{score:g}"


def _window(items, cursor, room):
    rest = len(items) - cursor
    if rest <= min(PAGE, room):
        return items[cursor:], False
    return items[cursor:cursor + min(PAGE, room - 1)], True


def _rank_block(scored, metric, category, cursor, note):
    room = ROWS - (1 if note else 0)
    window, more = _window(scored, cursor, room)
    counts = Counter(score for _, score in scored)
    rows = [("army", _short(d, metric, category, s) + (" 并列" if counts[s] > 1 else "")) for d, s in window]
    if more:
        rows.append(("army", "输入“继续”看下一页"))
    if note:
        rows.append(("army", note))
    return rows, cursor + len(window), window


def _rank_sources(metric):
    return [SRC_SUPPLY] if metric in ("supply", "org") else [SRC_EQ]


def _pct(value):
    return "未知" if value is None else f"{value:g}%"


def _num(value):
    return "未知" if value is None else f"{value:g}"


def _national_text(shortage, net):
    if shortage > 0 and net is not None and net > 0 and math.isfinite(shortage / net):
        return f"全国缺口{shortage:g} 日净增{net:g} 约{math.ceil(shortage / net)}天"
    return f"全国缺口{shortage:g} 日净增{_num(net)}，不估天数"


def _line_cat(line):
    return CATEGORIES.get(line.archetype, "装备")


def _positive(line):
    return [(res, need) for res, need in line.resources.items() if need is not None and need > 0]


def _line_short(line):
    base = f"第{line.number}条生产线"
    eff = f"效率{_pct(line.efficiency)}"
    shortfall = _positive(line)
    short = f" 缺{RESOURCES[shortfall[0][0]]}{shortfall[0][1]:g}" if shortfall else ""
    for text in (f"{base} {_line_cat(line)} {eff}{short}", f"{base} {eff}{short}"):
        if width(text) <= CELLS:
            return text
    return f"第{line.number}条 {eff}"


def _line_measures(line):
    measures = {}
    for name, value in (("active", line.active), ("requested", line.requested),
                        ("efficiency_pct", line.efficiency), ("daily_output", line.daily)):
        if value is not None:
            measures[name] = value
    for res, need in _positive(line):
        measures[f"{res}_need"] = need
    return measures


def _choose(gap, category, ls, stocks):
    matched = [line for line in ls if line.archetype == category]
    short = next((line for line in matched if _positive(line)), None)
    record = stocks.get(category)
    held = record.amount if record is not None else None
    if held is not None and held >= gap:
        return "reinforce", f"同类库存{held:g}不少于缺口{gap:g}，先查增援优先级", matched, short
    if short is not None:
        return "resource", "该线已标明资源缺口，先补资源", matched, short
    if matched:
        return "line", "同类生产线已读到，先看效率", matched, short
    return "check", "没有可匹配的生产线或库存", matched, short


def _formations_text(division, support_first=False, room=34):
    if division.regiments is None and division.support is None and not division.template:
        return "编制未知（模板未能唯一核对）"
    groups = [(division.support, SUPPORT), (division.regiments, FORMATIONS)] if support_first else \
        [(division.regiments, FORMATIONS), (division.support, SUPPORT)]
    names = []
    for counter, table in groups:
        for key, count in (counter or {}).items():
            names.append(table.get(key, "其他编制未译") + (f"×{count}" if count > 1 else ""))
    names = list(dict.fromkeys(names))
    head = "编制：" + (f"模板{_cut(division.template)} " if division.template else "")
    for shown in range(len(names), 0, -1):
        marker = f"…等{len(names) - shown}项未显示" if shown < len(names) else ""
        text = head + ("，".join(names[:shown]) or "营连未读取") + marker
        if width(text) <= room:
            return text
    return head + "营连未读取"


def _order_text(division, groups):
    found = groups.get(division.key, [])
    if len(found) > 1:
        return "作战计划归属不唯一，未显示"
    if not found:
        return "作战计划未知（战区中未找到该师）"
    order = found[0]
    training = " 演习" if order.training else ""
    return f"归属：{order.name or '未命名'} {order.stance or '姿态未知'}{training} 非虚拟计划{order.nonvirtual}项"


def _equipment_rows(division, category, detailed):
    name = _cut(division.name)
    branches = [(category, division.equipment.get(category, (None, None)))] if category else list(division.equipment.items())[:2]
    rows = []
    for arch, (amount, required) in branches:
        label = CATEGORIES.get(arch, "装备")
        gap = _gap(amount, required)
        if gap is None:
            rows.append(("army", f"{name} {label}读数未知", SRC_EQ))
        elif detailed:
            rows.append(("army", f"{name} 缺{label}{gap:g}件 需{required:g} 已配{amount:g}", SRC_EQ))
        else:
            rows.append(("army", f"{name} 缺{label}{gap:g}件", SRC_EQ))
    return rows or [("army", f"{name} 装备读数未知", SRC_EQ)]


def _resource_text(line):
    parts = [f"缺{RESOURCES[res]}{need:g}" for res, need in _positive(line)]
    parts += [f"{RESOURCES[res]}读数未知" for res, need in line.resources.items() if need is None]
    if parts:
        return " ".join(parts)
    return "无资源缺口" if line.resources else "资源读数未知"


class Readiness:
    def __init__(self):
        self.reset()

    def reset(self):
        self._last = {}
        self._page = None

    def answer(self, question, country):
        q = unicodedata.normalize("NFKC", question).strip()
        if q.startswith("装备核对:"):
            self.reset()
            return self._manual(q)
        if self._last.get("strategy") and ADJUST.fullmatch(q):
            return _assess(UNREAD, []) if country is None else self._adjust(country)
        if CONTINUE.fullmatch(q):
            if self._page is None:
                return None
            return _assess(UNREAD, []) if country is None else self._continue(country)
        if GENERIC_UNIT_GUIDE.search(q) and not RANK.search(q) and not ORDINAL.search(q):
            return self._forget()
        line_list = bool(LINE_LIST.search(q) and not LINE_ADVICE.search(q))
        related = bool(ORG_FOLLOW.search(q) or LINE_FOLLOW.search(q) or WHY_FOLLOW.search(q) or ORDINAL.search(q)
                       or RANK.search(q) or line_list or DIVISION_WORDS.search(q)
                       or (NATIONAL_WORDS.search(q) and _category(q)))
        if country is None:
            return _assess(UNREAD, []) if related else self._forget()
        if not (ORG_FOLLOW.search(q) or LINE_FOLLOW.search(q) or WHY_FOLLOW.search(q)):
            self._last = {}
        self._page = None
        divs, refused = divisions(country)
        names = _names(q, divs)
        if len(names) > 1:
            return _assess([("army", "问题里有多个师名，请只指定一个")], [])
        remainder = q
        for division in names:
            remainder = remainder.replace(division.name, "")
        if names:
            return self._division(names[0], q, _category(remainder), country)
        if UNKNOWN_DIV.search(remainder) and not GENERIC.search(remainder):
            self._last = {}
            return _assess([("army", "未找到该师，请用中文全名指定")], [])
        if ORG_FOLLOW.search(q):
            return self._org(q, country)
        if LINE_FOLLOW.search(q):
            return self._line_follow(country)
        if WHY_FOLLOW.search(q):
            return self._why(country)
        category = _category(remainder)
        if ORDINAL.search(q):
            return self._line_detail(int(ORDINAL.search(q)[1]), country)
        if NATIONAL_WORDS.search(q) and category:
            return self._national(q, category, country)
        if line_list and "师" not in q:
            return self._lines(country)
        if RANK.search(q) or DIVISION_WORDS.search(q):
            return self._rank(q, category, divs, refused, country)
        return self._forget() if not related else None

    def _forget(self):
        self._last = {}
        self._page = None
        return None

    def _manual(self, text):
        match = MANUAL.fullmatch(text)
        category = LABEL_TO_CATEGORY.get(match[1]) if match else None
        if category is None or any(value and (len(value.lstrip("-")) > 13 or abs(int(value)) > 10 ** 12)
                                   for value in match.groups()[1:]):
            return _assess([("army", "报告格式不完整，未读取任何数值，请按示例填写")], [])
        required, amount, held = int(match[2]), int(match[3]), int(match[4])
        gap = max(required - amount, 0)
        rows = [("army", f"{CATEGORIES[category]} 需求{required} 已配{amount} 缺{gap}件"),
                ("army", f"库存{held}" + (f" 日产{match[5]}" if match[5] else ""))]
        if match[6] is not None:
            rows.append(("mil_factory", _national_text(int(match[6]), None if match[7] is None else int(match[7]))))
        options = ("reinforce",) if gap and held >= gap else ("check",)
        return _assess(rows, [("army", "依据：玩家报告")], None, options)

    def _division(self, division, question, category, country):
        self._last = {"division": division.key, "category": category}
        groups = orders(country)
        rows = []
        if "补给" in question:
            rows.append(("supply", f"{_cut(division.name)} 补给{_pct(division.supply_pct)}", SRC_SUPPLY))
        if "组织度" in question:
            rows.append(("supply", f"{_cut(division.name)} 组织度{_num(division.organisation)}", SRC_SUPPLY))
        if "装备率" in question:
            score = division.ratio if category is None else _score(division, "ratio", category)
            label = CATEGORIES[category] if category else ""
            rows.append(("army", f"{_cut(division.name)} {label}装备率{_pct(None if score is None else round(score * 100, 1))}", SRC_EQ))
        if "作战计划" in question:
            rows.append(("army", f"{_cut(division.name)} {_order_text(division, groups)}", SRC_ORDER))
        if "编制" in question or "支援连" in question:
            room = CELLS - width(_cut(division.name)) - 1
            rows.append(("army", f"{_cut(division.name)} {_formations_text(division, '支援连' in question, room)}", SRC_FORM))
        if rows:
            rows += _equipment_rows(division, category, detailed=True)
        else:
            rows = _equipment_rows(division, category, detailed=True)
            rows.append(("supply", f"{_cut(division.name)} 补给{_pct(division.supply_pct)} 组织度{_num(division.organisation)}", SRC_SUPPLY))
            rows.append(("army", f"{_cut(division.name)} {_formations_text(division)}", SRC_FORM))
        rows = rows[:ROWS]
        return _assess([(icon, text) for icon, text, _ in rows], _unique_sources(rows))

    def _org(self, question, country):
        saved = dict(self._last)
        key = saved.get("division")
        if key is None:
            return _assess([("army", "请先指定一个师，例如“三师缺什么”")], [])
        division = next((d for d in divisions(country)[0] if d.key == key), None)
        if division is None:
            self._last = {}
            return _assess([("army", "未找到该师，请重新指定")], [])
        result = self._division(division, question, saved.get("category"), country)
        self._last = saved
        return result

    def _why(self, country):
        key = self._last.get("division")
        if key is None:
            return _assess([("army", "请先问哪个师最缺装备")], [])
        division = next((d for d in divisions(country)[0] if d.key == key), None)
        if division is None:
            self._last = {}
            return _assess([("army", "未找到该师，请重新指定")], [])
        category = self._last.get("category")
        if category is None or category not in division.equipment:
            return _assess([("army", "请先说明装备类别")], [])
        amount, required = division.equipment[category]
        gap = _gap(amount, required)
        if gap is None:
            return _assess([("army", "该师读数未知，无法给出原因")], [])
        if gap == 0:
            return _assess([("army", "该师无缺口，不需要追加工厂")], [SRC_EQ])
        primary, reason, _, _ = _choose(gap, category, lines(country), national(country))
        extra = {"reinforce": [SRC_STOCK], "resource": [SRC_LINE], "line": [SRC_LINE]}.get(primary, [])
        return _assess([("army", f"上一条的依据：{reason}")], [SRC_EQ] + extra)

    def _strategy(self, scored, category, country, note):
        top, gap = scored[0]
        if gap == 0:
            self._last = {"strategy": True, "division": top.key, "category": category, "had_line": False}
            return _assess([("army", f"{_cut(top.name)} {CATEGORIES[category]}无缺口，不需增援或加厂")], [SRC_EQ])
        ls, stocks = lines(country), national(country)
        primary, _, matched, short = _choose(gap, category, ls, stocks)
        options = (primary,) if primary == "check" else (primary, "check")
        rows = [("army", ACTIONS[primary]), ("army", f"{_cut(top.name)} 缺{CATEGORIES[category]}{gap:g}件")]
        tie = len(scored) > 1 and scored[1][1] == scored[0][1]
        full_note = note
        if tie:
            full_note = (note + "；" if note else "") + "与其他师并列"
        if full_note:
            rows.append(("army", full_note))
        line = short or (matched[0] if matched else None)
        ordered = ([line] if line is not None else []) + [v for v in matched if v is not line]
        if line is not None:
            rows.append(("mil_factory", _line_short(line)))
        record = stocks.get(category)
        if record is not None and record.shortage is not None:
            rows.append(("mil_factory", _national_text(record.shortage, record.net)))
        rows = rows[:ROWS]
        sources = [SRC_EQ]
        if line is not None and any(icon == "mil_factory" and text.startswith("第") for icon, text in rows):
            sources.append(SRC_LINE)
        if primary == "reinforce" or any(text.startswith("全国缺口") for _, text in rows):
            sources.append(SRC_STOCK)
        comparison = {"category": category,
                      "divisions": [{"gap": s, "fill_pct": round(d.equipment[category][0] / d.equipment[category][1] * 100)}
                                    for d, s in scored[:3]],
                      "lines": [_line_measures(l) for l in ordered[:3]]}
        self._last = {"strategy": True, "division": top.key, "category": category, "had_line": line is not None,
                      "line": line.key if line is not None else None,
                      "line_cat": line.archetype if line is not None else None,
                      "line_variant": line.variant if line is not None else None}
        return _assess(rows, sources, comparison, options)

    def _adjust(self, country):
        last = self._last
        division = next((d for d in divisions(country)[0] if d.key == last.get("division")), None)
        category = last.get("category")
        if division is None:
            self._last = {}
            return _assess([("army", "未找到该师，请重新指定")], [])
        if category not in division.equipment:
            self._last = {}
            return _assess([("army", "该师的装备类别已变化，请重新指定")], [])
        amount, required = division.equipment[category]
        gap = _gap(amount, required)
        if gap is None:
            self._last = {}
            return _assess([("army", "该师读数未知，请重新指定")], [])
        head = ("army", f"{_cut(division.name)} 缺{CATEGORIES[category]}{gap:g}件")
        if gap == 0:
            self._last = {"strategy": True, "division": division.key, "category": category, "had_line": False}
            return _assess([head, ("army", "该师已无缺口，无需为其加厂或增援")], [SRC_EQ])
        ls, stocks = lines(country), national(country)
        selected = None
        if last.get("had_line"):
            if last.get("line") is None:
                self._last = {}
                return _assess([("army", "原生产线没有稳定编号，请重新指定")], [])
            selected = next((l for l in ls if l.key == last["line"]), None)
            if selected is None:
                self._last = {}
                return _assess([("army", "未找到该生产线，请重新指定")], [])
            if selected.archetype != last.get("line_cat") or selected.variant != last.get("line_variant"):
                self._last = {}
                return _assess([("army", "所选生产线已改变，请重新指定")], [])
        primary, _, matched, short = _choose(gap, category, ls, stocks)
        if last.get("had_line") and short is not None and short.key != last.get("line"):
            self._last = {}
            return _assess([("army", "同类生产线出现新的缺口，请重新指定")], [])
        rows, sources = [("army", STEPS[primary]), head], [SRC_EQ]
        if primary == "resource":
            rows.append(("mil_factory", _line_short(short)))
            sources.append(SRC_LINE)
        elif primary == "reinforce":
            rows.append(("army", f"{CATEGORIES[category]}库存{stocks[category].amount:g}"))
            sources.append(SRC_STOCK)
        elif primary == "line":
            rows.append(("mil_factory", _line_short(selected or matched[0])))
            sources.append(SRC_LINE)
        self._last = {"strategy": True, "division": division.key, "category": category,
                      "had_line": bool(last.get("had_line")), "line": last.get("line"),
                      "line_cat": last.get("line_cat"), "line_variant": last.get("line_variant")}
        return _assess(rows, sources)

    def _rank(self, question, category, divs, refused, country):
        if "补给" in question:
            metric = "supply"
        elif "组织度" in question:
            metric = "org"
        elif "装备率" in question or category is None:
            metric = "ratio"
        else:
            metric = "missing"
        scored = _ranked(divs, metric, category)
        note = _note(divs, metric, category, refused)
        if LINE_WORDS.search(question) and INTENT.search(question) and category is None and metric == "ratio" \
                and "装备率" not in question:
            if not scored:
                return _assess([("army", "请指定一种装备，例如：哪个师最缺步兵装备，应该调哪条生产线")], [])
            top, ratio = scored[0]
            tie = " 并列" if len(scored) > 1 and scored[1][1] == ratio else ""
            self._last = {"division": top.key, "category": None}
            return _assess([("army", "已读师中装备率最低" + tie), ("army", _short(top, "ratio", None, ratio)),
                            ("mil_factory", "调线请指定一种装备，例如步兵装备")], [SRC_EQ])
        if not scored:
            self._last = {}
            label = CATEGORIES[category] if metric == "missing" else METRIC_LABEL[metric]
            return _assess([("army", f"已读到的师中没有可比的{label}数据")] + ([("army", note)] if note else []), [])
        if LINE_WORDS.search(question) and INTENT.search(question) and metric == "missing":
            return self._strategy(scored, category, country, note)
        rows, cursor, window = _rank_block(scored, metric, category, 0, note)
        self._page = ("rank", metric, category, cursor)
        self._last = {"division": window[0][0].key, "category": category}
        return _assess(rows, _rank_sources(metric))

    def _continue(self, country):
        kind = self._page
        divs, refused = divisions(country)
        if kind[0] == "rank":
            _, metric, category, cursor = kind
            scored = _ranked(divs, metric, category)
            if cursor >= len(scored):
                return _assess([("army", "没有更多")], [])
            rows, next_cursor, _ = _rank_block(scored, metric, category, cursor, _note(divs, metric, category, refused))
            self._page = ("rank", metric, category, next_cursor)
            return _assess(rows, _rank_sources(metric))
        ls, cursor = lines(country), kind[1]
        if cursor >= len(ls):
            return _assess([("army", "没有更多")], [])
        window, more = _window(ls, cursor, ROWS)
        rows = [("mil_factory", _line_short(l)) for l in window] + ([("army", "输入“继续”看下一页")] if more else [])
        self._page = ("lines", cursor + len(window))
        return _assess(rows, [SRC_LINE])

    def _lines(self, country):
        ls = lines(country)
        if not ls:
            return _assess([("mil_factory", "没有读到可核对的生产线")], [])
        window, more = _window(ls, 0, ROWS)
        rows = [("mil_factory", _line_short(l)) for l in window] + ([("army", "输入“继续”看下一页")] if more else [])
        self._page = ("lines", len(window))
        single = ls[0] if len(ls) == 1 else None
        self._last = {"line": single.key if single else None, "line_cat": single.archetype if single else None,
                      "line_variant": single.variant if single else None}
        return _assess(rows, [SRC_LINE])

    def _line_detail(self, number, country):
        line = next((l for l in lines(country) if l.number == number), None)
        if line is None:
            self._last = {}
            return _assess([("mil_factory", f"没有第{number}条生产线")], [])
        self._last = {"line": line.key, "line_cat": line.archetype, "line_variant": line.variant}
        return self._line_result(line, country)

    def _line_follow(self, country):
        if "line" not in self._last:
            return _assess([("mil_factory", "请先问生产线，再说“那条线”")], [])
        key = self._last["line"]
        if key is None:
            return _assess([("mil_factory", "请说明第几条生产线，例如“第2条生产线的库存和效率”")], [])
        line = next((l for l in lines(country) if l.key == key), None)
        if line is None:
            self._last = {}
            return _assess([("mil_factory", "未找到该生产线，请重新指定")], [])
        if line.archetype != self._last.get("line_cat") or line.variant != self._last.get("line_variant"):
            self._last = {}
            return _assess([("mil_factory", "所选生产线已改变，请重新指定")], [])
        return self._line_result(line, country)

    def _line_result(self, line, country):
        amount = variants(country).get(line.variant) if line.variant is not None else None
        if line.variant is None:
            stock = "库存未知（未记录装备编号）"
        elif amount is None:
            stock = "库存未知"
        else:
            stock = f"库存{amount:g}（同编号装备）"
        rows = [("mil_factory", f"第{line.number}条生产线 {_line_cat(line)} 效率{_pct(line.efficiency)}"),
                ("mil_factory", stock), ("mil_factory", _resource_text(line)),
                ("mil_factory", f"军工{_num(line.active)}/{_num(line.requested)} 日产{_num(line.daily)}")]
        known = line.efficiency is not None or bool(line.resources) or line.daily is not None or line.active is not None
        sources = ([SRC_LINE] if known else []) + ([SRC_VARIANT] if amount is not None else [])
        return _assess(rows, sources)

    def _national(self, question, category, country):
        label = CATEGORIES[category]
        record = national(country).get(category)
        ls = lines(country)
        matched = [l for l in ls if l.archetype == category]
        if "库存" in question:
            if record is not None and record.amount is not None:
                return _assess([("army", f"{label}库存{record.amount:g}")], [SRC_STOCK])
            return _assess([("army", f"{label}库存未知")], [])
        if "日产" in question:
            if any(l.archetype is None for l in ls):
                return _assess([("mil_factory", f"{label}日产未知（有生产线未分类）")], [])
            if matched and all(l.daily is not None for l in matched):
                return _assess([("mil_factory", f"{label}日产{sum(l.daily for l in matched):g}")], [SRC_LINE])
            return _assess([("mil_factory", f"{label}日产未知（对应生产线未全部读到）")], [])
        if "全国缺口" in question:
            if record is not None and record.shortage is not None:
                return _assess([("army", f"{label}全国缺口{record.shortage:g}")], [SRC_STOCK])
            return _assess([("army", f"{label}全国缺口未知")], [])
        if record is not None and record.shortage is not None:
            return _assess([("army", f"{label} " + _national_text(record.shortage, record.net))], [SRC_STOCK])
        return _assess([("army", f"{label}全国缺口未知，不估天数")], [])


def _unique_sources(rows):
    seen = []
    for _, _, source in rows:
        if source not in seen:
            seen.append(source)
    return seen
