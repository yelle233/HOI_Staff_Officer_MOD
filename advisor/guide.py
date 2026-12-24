"""Deterministic local guidance from one player's country facts."""

import re

from .facts import CIVILIAN, COMBAT_FIELDS, CONSTRUCTION, NAVAL, TAG, XP_BRANCHES, experience_fields


_SUPPLY_COUNTS = ("critical_supply", "no_supply_days_count")
_RESOURCES = {
    "steel": "钢铁", "oil": "石油", "rubber": "橡胶", "aluminium": "铝",
    "tungsten": "钨", "chromium": "铬", "coal": "煤炭",
}


def _number(facts, key):
    value = facts.get(key)
    low = -1e6 if key == "political_power" else 0
    limit = 100 if key.endswith("_pct") else 1e12
    if type(value) in (int, float) and low <= value <= limit:
        return value
    return None


def _show(value, unit=""):
    if value is None:
        return "未知"
    return str(int(value) if value == int(value) else value) + unit


def _supply_fact(facts):
    minimum = _number(facts, "supply_min_pct")
    critical = _number(facts, "critical_supply")
    out = _number(facts, "no_supply_days_count")
    if minimum is not None and minimum < 75:
        return f"样本最低补给率{_show(minimum, '%')}"
    if out:
        return f"{_show(out)}个师有断补记录"
    if critical:
        return f"{_show(critical)}个师补给不足一半"
    if minimum is None and (out == 0 or critical == 0):
        return "样本断补师数为0" if out == 0 else "样本补给不足一半的师为0"
    return f"样本最低补给率{_show(minimum, '%')}"


def _supply_notice(facts):
    text = _supply_fact(facts) + "，打开补给地图"
    return "supply", text if len(text) <= 22 else "有师补给严重不足，打开补给地图"


def _checks(facts):
    """Known observations in urgency order. None means resolved; absent means unknown."""
    checks = {}
    surrender = _number(facts, "surrender_pct")
    if surrender is not None:
        checks["surrender"] = ("army", f"投降进度{_show(surrender, '%')}，先守住胜利点") if surrender >= 90 else None
    counts = [_number(facts, key) for key in _SUPPLY_COUNTS]
    if any(n is not None for n in counts):
        checks["supply"] = _supply_notice(facts) if any(counts) else None
    fuel = _number(facts, "fuel_pct")
    if fuel is not None:
        checks["fuel"] = ("fuel", f"燃料库存{_show(fuel, '%')}，暂停非必要演习") if fuel < 20 else None
    idle = _number(facts, "idle_research")
    if idle is not None:
        checks["research"] = ("research", f"空闲科研槽{_show(idle)}，选科技") if idle > 0 else None
    if "current" in facts:
        days = _number(facts, "progress")
        if isinstance(facts["current"], str):
            checks["focus"] = None
        elif facts["current"] is None and days is not None:
            checks["focus"] = ("focus", "国策天数已存满，立即选择国策") if days >= 10 else None
    return checks


class Alerts:
    """One instance per campaign; update active readings without repeating notices."""

    def __init__(self):
        self.active = {}
        self._previous_gap = None
        self._supply = {}

    def update(self, facts: dict) -> list[tuple[str, str]]:
        # The two observations can disappear independently but share a warning.
        for key in _SUPPLY_COUNTS:
            count = _number(facts, key)
            if count is not None:
                self._supply[key] = count
        checks = _checks(facts | self._supply)

        gap = _number(facts, "equipment_deficit")
        previous, self._previous_gap = self._previous_gap, gap
        if gap is not None:
            if gap == 0 or (previous is not None and gap < previous):
                checks["equipment"] = None
            elif previous is not None and gap > previous:
                checks["equipment"] = ("mil_factory", "装备缺口扩大，查后勤并调整生产线")

        new = []
        for key, line in checks.items():
            if line is None:
                self.active.pop(key, None)
            else:
                if key not in self.active:
                    new.append(line)
                self.active[key] = line
        return new


def _risks(facts):
    """Possible national constraints, not a diagnosis of an individual battle."""
    minimum = _number(facts, "supply_min_pct")
    if any(_number(facts, key) for key in _SUPPLY_COUNTS) or (minimum is not None and minimum < 75):
        yield _supply_notice(facts)
    org = _number(facts, "org_min")
    if org is not None and org <= 10:
        yield "organisation", f"最低组织度{_show(org)}，让低组织度师停攻休整"
    gap = _number(facts, "equipment_deficit")
    if gap:
        text = f"装备缺口{_show(gap)}，查后勤并增产短缺装备"
        yield "mil_factory", text if len(text) <= 22 else f"装备缺口{_show(gap)}，增产"


def _attack(facts):
    tag = facts.get("tag")
    if not (isinstance(tag, str) and TAG.fullmatch(tag)) and not any(
            _number(facts, key) is not None for key in COMBAT_FIELDS):
        return [("army", "未读取对局，战况、地形和制空未知"),
                ("supply", "先开补给地图，查前线铁路瓶颈"),
                ("organisation", "让低组织度的师停攻休整")]
    lines = list(_risks(facts))
    if not lines:
        lines = [("supply", _supply_fact(facts)),
                 ("organisation", "样本最低组织度" + _show(_number(facts, "org_min"))),
                 ("army", "打开战斗详情，查看攻防修正")]
    elif len(lines) < 3 and lines[0][0] == "supply":
        lines.append(("railway", "查铁路瓶颈，给补给中心开启摩托化"))
    # Preserve scope even when the coach reserves line four for a diagnostic.
    lines.insert(2, ("army", "仅有全国数据，具体战况、地形和制空未知"))
    return lines


def _shortages(facts):
    known = facts.get("resource_shortage")
    if isinstance(known, dict):
        for key, name in _RESOURCES.items():
            need = _number(known, key)
            if need:
                yield name, _show(need)


def _resources(facts):
    items = list(_shortages(facts))
    if not items:
        return "生产线资源缺口未知", "打开生产界面，查看资源不足提示"
    text = "生产线缺" + "、".join(name + amount for name, amount in items)
    if len(text) > 22:
        text = "生产线缺" + "、".join(name for name, _ in items)
    return text, "打开贸易，优先进口短缺资源"


def _production(facts):
    active = _number(facts, "active_mil")
    requested = _number(facts, "requested_mil")
    usage = f"生产线军工在用{_show(active)}"
    demand = f"需求{_show(requested)}"
    lines = [("mil_factory", usage + "，" + demand)]
    if len(lines[0][1]) > 22:
        lines = [("mil_factory", usage), ("mil_factory", "军工" + demand)]
    gap = _number(facts, "equipment_deficit")
    if gap is not None and len(lines) == 1:
        lines.append(("mil_factory", "装备缺口" + _show(gap)))
    resources, action = _resources(facts)
    lines.append(("civ_factory", resources))
    if gap:
        action = "查后勤，优先增产缺口大的装备"
    elif active is not None and requested is not None and active < requested:
        action = "将关键装备生产线移到最上方"
    return lines + [("mil_factory", action)]


_METRICS = {
    "organisation": ("org_min", "样本最低组织度", "", "让低组织度的师停攻休整，恢复后再进攻"),
    "manpower": ("manpower", "可用人力", "", "先看增援需求，再检查征兵法和训练队列"),
    "research": ("idle_research", "空闲科研槽", "个", "打开科研界面，为空槽选择科技"),
    "stability": ("stability_pct", "基础稳定度", "%", "修正后数值未知，悬停顶栏查看修正"),
    "war_support": ("war_support_pct", "基础战争支持度", "%", "修正后数值未知，悬停顶栏查看修正"),
    "fuel": ("fuel_pct", "燃料库存占容量", "%", "检查燃料消耗，短缺时暂停非必要演习"),
    "army": ("divisions", "全国师数", "", "先在陆军界面核对前线各师状态"),
    "political_power": ("political_power", "政治点数", "", "在政治界面核对法案和顾问花费"),
    "command_power": ("command_power", "指挥点数", "", "悬停顶栏指挥点，核对每日增长和占用"),
    "mil_factory": ("equipment_deficit", "装备缺口", "", "查看后勤，按增援需求调整生产"),
}


def _metric(icon, facts):
    key, label, unit, action = _METRICS[icon]
    value = _number(facts, key)
    if icon == "research" and value == 0:
        action = "查看科研进度，提前选好下一项"
    return [(icon, label + _show(value, unit)), (icon, action)]


def _summary(metrics):
    """Up to three readings followed by one relevant next step."""
    return [fact for fact, _ in metrics[:3]] + [metrics[0][1]]


def _state(facts):
    warnings = [line for line in _checks(facts).values() if line]
    if warnings:
        return warnings[:3]
    risks = list(_risks(facts))
    if risks:
        return risks
    if any(_number(facts, key) is not None for key in ("active_mil", "requested_mil")):
        return _production(facts)
    if any(_shortages(facts)):
        return [("civ_factory", text) for text in _resources(facts)]
    days = _number(facts, "progress")
    if "current" in facts and facts["current"] is None and days is not None:
        return [("focus", f"国策已积累{_show(days)}天"), ("focus", "打开国策树，选择下一项国策")]
    metrics = [_metric(icon, facts) for icon, (key, *_) in _METRICS.items()
               if _number(facts, key) is not None]
    if metrics:
        return _summary(metrics)
    if any(_number(facts, key) is not None for key in ("supply_min_pct", *_SUPPLY_COUNTS)):
        return [("supply", _supply_fact(facts)), ("supply", "打开补给地图，核对前线各师补给")]
    surrender = _number(facts, "surrender_pct")
    if surrender is not None:
        return [("army", "投降进度" + _show(surrender, "%")), ("army", "检查重要胜利点的守备")]
    return [("army", "全国局势未知"), ("army", "先查看顶栏警报和后勤缺口")]


def diagnose(question: str, facts: dict) -> list[tuple[str, str]]:
    """Answer supported gameplay questions; leave unrelated ones to the coach."""
    question = question.lower()
    if re.search(r"打不动|打不过|推不动|进不去|进攻|战斗|攻不下|"
                 r"\b(attacks?|attacking|offensive|push|advance|battles?|combat|stalled|break through)\b", question):
        return _attack(facts)
    if re.search(r"补给|断补|后勤|铁路|\b(supply|supplies|logistics|railways?)\b", question):
        return [("supply", _supply_fact(facts)),
                ("railway", "打开补给地图，检查并升级瓶颈铁路"),
                ("supply", "卡车充足时给补给中心开启摩托化")]
    if CONSTRUCTION.search(question) or CIVILIAN.search(question):
        rows = [("civ_factory", "可用民用工厂数量未知"), ("civ_factory", "打开建造界面，核对可用民工")]
        if CONSTRUCTION.search(question):
            rows.insert(0, ("civ_factory", "建造在用" + _show(_number(facts, "construction_active"))))
        return rows
    if xp := experience_fields(question):
        labels = {key: name for name, key in XP_BRANCHES}
        return [("army", labels[key] + "经验" + _show(_number(facts, key))) for key in xp]
    if NAVAL.search(question):
        return [("civ_factory", "生产线在用船坞" + _show(_number(facts, "active_docks"))),
                ("civ_factory", "打开生产界面，查看舰船生产线")]
    if re.search(r"生产|军工|工厂|装备|\b(production|factory|factories|equipment|industry)\b", question):
        return _production(facts)
    if re.search(r"资源|贸易|钢铁|橡胶|石油|煤炭|铝|钨|铬|"
                 r"\b(resources?|trade|steel|rubber|oil|coal|alumini?um|tungsten|chromium)\b", question):
        return [("civ_factory", text) for text in _resources(facts)]
    metrics = []
    for icon, pattern in (
        ("organisation", r"组织度|\b(org|organi[sz]ation)\b"),
        ("manpower", r"人力|兵员|征兵|\bmanpower\b"),
        ("research", r"科研|研究槽|科技|\b(research|tech|technology)\b"),
        ("stability", r"稳定度|稳定性|\bstability\b"),
        ("war_support", r"战争支持|战支|\bwar[ _-]support\b"),
        ("fuel", r"燃料|\bfuel\b"),
        ("political_power", r"政治点数?|政治力量|\bpolitical power\b"),
        ("command_power", r"指挥点|指挥力|指挥能力|\bcommand power\b"),
    ):
        if re.search(pattern, question):
            metrics.append(_metric(icon, facts))
    if metrics:
        return _summary(metrics)
    if re.search(r"(现在|目前|接下来).{0,6}(做什么|做啥|干什么|干啥|怎么办|怎么做)|下一步|局势|现状|优先做|"
                 r"\b(what (should i do|do i do|to do|now|next)|status|overview|next steps?)\b", question):
        return _state(facts)
    return []
