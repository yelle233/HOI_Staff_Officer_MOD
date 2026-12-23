"""One local campaign goal. Re-evaluate national constraints on every turn."""

import re
from copy import copy

from .answer import compact
from .facts import TAG
from .guide import _number, _shortages, _show, _supply_fact


_SET = re.compile(r"(?:请)?(?:这局我想|本局目标|设定目标|更换目标)\s*(?:为|是|改成|改为)?[：:，, ]*(.*)")
_VIEW = re.compile(r"(?:查看|看看)?(?:我的|本局的?|这局的?)(?:长期)?目标(?:是什么|是啥|呢)?")
_CLEAR = re.compile(r"(?:请)?取消(?:本局|我的)?目标")
_NEXT = re.compile(r"(?:按(?:照)?(?:这个|本局|我的)?目标[，, ]*)?(?:我)?(?:(?:下一步|接下来)呢?|"
                   r"(?:下一步|接下来|现在|目前)?我?(?:应该|该|要)?(?:优先|先)?(?:做什么|做啥|干什么|干啥|怎么做|怎么办))")
_CONFLICT = re.compile(r"冲突|互斥|锁死|阻断")
_ADVICE = re.compile(r"建议|优先|该不该|应该|(?:怎么|如何)(?:安排|分|发展|生产|规划|打|准备|选|造|建|部署)|先(?:造|建|研究|发展|点)")
_RELATED = re.compile(r"战略|发展|生产|军工|工厂|工业|科研|研究|装备|补给|燃料|装甲|坦克|海军|空军|进攻|防御|防守|这局")
_GOAL_SOURCE = ("army", "依据：玩家设定的本局目标")

# Each goal has a different ordering of observed risks, then a safe manual check.
_PLANS = {
    "装甲部队": (r"装甲|坦克", ("fuel", "supply", "equipment", "钢铁", "factories"),
             ("mil_factory", "核对燃料储备、坦克和卡车产线")),
    "防御": (r"防御|防守|守住|坚守|防线", ("supply", "equipment", "manpower", "org"),
           ("supply", "核对防线补给、增援和堑壕")),
    "工业": (r"工业|军工|民工|工厂|经济", ("钢铁", "resources", "factories", "research"),
           ("civ_factory", "核对建造队列和军工分配")),
    "空军": (r"空军|制空|飞机|战斗机", ("橡胶", "铝", "fuel", "factories", "research"),
           ("mil_factory", "核对飞机产线、机场容量和燃料")),
    "海军": (r"海军|制海|舰队|舰船|造舰", ("docks", "fuel", "钢铁", "research"),
           ("civ_factory", "核对船坞分配、维修和舰队燃料")),
    "准备进攻": (r"进攻|反攻|攻势|突破|开战", ("org", "supply", "equipment", "manpower", "fuel"),
             ("army", "核对进攻部队组织度、补给和计划")),
}


def _risks(facts):
    """Same national warning thresholds as guide; never attribute them to a specific line or unit."""
    risks = {}
    fuel = _number(facts, "fuel_pct")
    if fuel is not None and fuel < 20:
        risks["fuel"] = ("fuel", "先保燃料，暂停非必要演习", f"全国燃料库存占容量{_show(fuel)}%")
    supply = _number(facts, "supply_min_pct")
    if ((supply is not None and supply < 75) or _number(facts, "critical_supply")
            or _number(facts, "no_supply_days_count")):
        risks["supply"] = ("supply", "先查补给地图和铁路瓶颈", _supply_fact(facts))
    org = _number(facts, "org_min")
    if org is not None and org <= 10:
        risks["org"] = ("organisation", "先让低组织度的师休整", "样本最低组织度" + _show(org))
    if deficit := _number(facts, "equipment_deficit"):
        risks["equipment"] = ("mil_factory", "先查后勤中的装备缺口与增援", "全国装备缺口" + _show(deficit))
    if _number(facts, "manpower") == 0:
        risks["manpower"] = ("manpower", "先查增援和征兵法案", "可用人力为0")
    if _number(facts, "active_docks") == 0:
        risks["docks"] = ("civ_factory", "先核对船坞和造舰队列", "生产线在用船坞为0")
    active, requested = _number(facts, "active_mil"), _number(facts, "requested_mil")
    if active is not None and requested is not None and active < requested:
        risks["factories"] = ("mil_factory", "先查军工分配和产线顺序", f"军工在用{_show(active)}，请求{_show(requested)}")
    if idle := _number(facts, "idle_research"):
        risks["research"] = ("research", "先安排相关科技研究", "空闲科研槽" + _show(idle))
    for name, amount in _shortages(facts):
        row = ("civ_factory", f"先查{name}供给和受影响产线", f"全国产线合计缺{name}{amount}")
        risks.setdefault("resources", row)
        risks[name] = row
    return risks


def _advice(goal, facts):
    _, priorities, (icon, check) = _PLANS[goal]
    risks = _risks(facts)
    for key in priorities:
        if key in risks:
            symbol, action, reading = risks[key]
            rows = [(symbol, goal + "：" + action), (symbol, reading), (icon, "再" + check)]
            return compact(rows), [_GOAL_SOURCE, (symbol, "依据：本国当前读数")]
    return compact([(icon, goal + "：" + check)]), [_GOAL_SOURCE]


class Strategy:
    def __init__(self):
        self.reset()

    def reset(self):
        self._tag = self._goal = self._focus_id = None

    def _sync(self, facts):
        tag = facts.get("tag")
        if tag != self._tag:
            self.reset()
            if isinstance(tag, str) and TAG.fullmatch(tag):
                self._tag = tag

    def _route(self, title, key, facts, focus):
        # Share cached rules, not the player's manual route or its page cursor.
        route = copy(focus)
        route.reset()
        rows = route.navigate(key, facts)
        sources = [("focus", "依据：本机国策规则")]
        if route.target == key:
            self._goal = title if len(title) <= 14 else title[:13] + "…"
            self._focus_id = key
        if self._focus_id == key:
            sources.insert(0, _GOAL_SOURCE)
            if isinstance(facts.get("completed"), list):
                sources.append(("focus", "依据：本国国策进度"))
            if len(rows) < 4:
                rows = [("focus", "本局目标：" + self._goal)] + rows
        return compact(rows), sources

    def answer(self, question: str, facts: dict, focus) -> tuple[list[tuple[str, str]], list[tuple[str, str]]] | None:
        self._sync(facts)
        text = question.strip(" \t\r\n。！!？?")
        if _CLEAR.fullmatch(text):
            self.reset()
            return [("army", "已取消本局目标")], []
        if _VIEW.fullmatch(text):
            if not self._goal:
                return [("army", "尚未设定本局目标")], []
            return compact([("army", "本局目标：" + self._goal)]), [_GOAL_SOURCE]
        if match := _SET.fullmatch(text):
            if not self._tag:
                return [("army", "本国未确认，暂不能设定目标")], []
            goal = match[1].strip()
            resolve = getattr(focus, "resolve_title", None)
            if resolve and goal:
                title = re.sub(r"^(?:走|完成|解锁)?国策[：: ]*|^(?:走|完成|解锁)", "", goal).strip("《》“” ")
                for candidate in dict.fromkeys((goal, title)):
                    if key := resolve(candidate):
                        return self._route(candidate, key, facts, focus)
            matches = [name for name, (pattern, *_) in _PLANS.items() if re.search(pattern, goal)]
            if len(matches) != 1 or re.search(r"不|别|取消|避免|放弃|问|了解|知道|怎么|如何|是否|什么|吗|国策", goal):
                return [("army", "请指定一个目标或完整国策名"),
                        ("army", "可选装甲、防御、工业、空军、海军、进攻")], []
            self._focus_id = None
            self._goal = matches[0]
            return _advice(self._goal, facts)
        if not self._goal:
            return None
        conflict = _CONFLICT.search(text) and ("目标" in text or text.startswith(("当前选择", "当前国策")))
        if not conflict and not _NEXT.fullmatch(text):
            return None
        if self._focus_id:
            if focus is None:
                return [("focus", "暂无法核对目标路线，请查看国策树")], [_GOAL_SOURCE]
            return self._route(self._goal, self._focus_id, facts, focus)
        if conflict:
            return [("focus", "请用完整国策名设定目标再核对路线")], [_GOAL_SOURCE]
        return _advice(self._goal, facts)

    def hint(self, question: str, facts: dict) -> tuple[str, str] | None:
        self._sync(facts)
        text = question.strip(" \t\r\n。！!？?")
        if (not self._goal or _SET.match(text) or _NEXT.fullmatch(text) or "目标" in text
                or re.search(r"国策|多少|几个|几点|剩余|还剩|查看|查询|读数", text)
                or not _RELATED.search(text) or not _ADVICE.search(text)):
            return None
        if self._focus_id:
            return "focus", "按本局目标，先核对国策前置和条件"
        return _advice(self._goal, facts)[0][0]
