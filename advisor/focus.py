"""Read vanilla focus rules once; plan only against the player's supplied facts."""

from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
import operator
from pathlib import Path
import re

from .copilot.clausewitz import parse, Block
from .copilot.errors import CopilotError


POINT_DAYS = 7  # NDefines.NFocus.FOCUS_POINT_DAYS
MAX_COMBINATIONS = 20_000
ID = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
TAG = re.compile(r"([A-Z][A-Z0-9]{2})(?:_|$)")
TITLE = re.compile(r'\s*(\w+):\d*\s*"([^"$\[\]§£@\\\r\n]+)"')
COMPARE = {"=": operator.eq, "==": operator.eq, "!=": operator.ne,
           ">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}
NUMERIC = {
    "has_political_power": ("political_power", "政治点数", "political_power"),
    "num_divisions": ("divisions", "师数", "army"),
    "has_manpower": ("manpower", "人力", "army"),
}


@dataclass
class _Focus:
    owners: set[str]
    shared: bool
    days: int | None
    needs: list[list[str]]
    available: list[Block]
    uncertain: bool


def _tags(block: Block) -> set[str]:
    """Only positive country selectors, not arbitrary mentions in the tree."""
    tags = set()
    for entry in block.entries():
        if entry.key in ("original_tag", "tag") and entry.operator == "=" and isinstance(entry.value, str):
            tags.add(entry.value)
        if entry.key in ("modifier", "OR", "AND") and isinstance(entry.value, Block):
            tags.update(_tags(entry.value))
    return tags


def _variables(block):
    return {key: value for key, value in block.scalars().items() if key.startswith("@")}


def _days(cost, variables):
    seen = set()
    while isinstance(cost, str) and cost in variables and cost not in seen:
        seen.add(cost)
        cost = variables[cost]
    if isinstance(cost, (int, float)) and 0 <= cost <= 1_000_000:
        return int(cost * POINT_DAYS)
    return None


class _Rules:
    def __init__(self, game):
        self.nodes = {}
        self.conflicts = defaultdict(set)
        self.names = {}
        self.duplicates = set()
        shared_roots = defaultdict(set)
        for path in sorted((game / "common/national_focus").glob("*.txt")):
            try:
                root = parse(path.read_text(encoding="utf-8-sig", errors="replace"))
                variables = _variables(root)
                for focus in root.blocks("shared_focus"):
                    self._add(focus, set(), variables, shared=True)
                for tree in root.blocks("focus_tree"):
                    owners = set().union(*(_tags(c) for c in tree.blocks("country")))
                    if not owners and (match := TAG.match(str(tree.get("id")))):
                        owners = {match[1]}
                    costs = variables | _variables(tree)
                    for focus in tree.blocks("focus"):
                        self._add(focus, owners, costs)
                    for key in tree.values("shared_focus"):
                        if isinstance(key, str):
                            shared_roots[key].update(owners)
            except (OSError, CopilotError, RecursionError):
                # A bad file is not evidence for a route. Missing links fail closed.
                continue

        # Importing a shared root also imports its connected shared focuses.
        adjacent = defaultdict(set)
        for key, node in self.nodes.items():
            if node.shared:
                for group in node.needs:
                    for parent in group:
                        adjacent[parent].add(key)
                        adjacent[key].add(parent)
        for root, owners in shared_roots.items():
            pending = [root]
            while pending:
                key = pending.pop()
                node = self.nodes.get(key)
                if node and node.shared and not owners <= node.owners:
                    node.owners.update(owners)
                    pending.extend(adjacent[key])

        for path in sorted((game / "localisation/simp_chinese").glob("*.yml")):
            try:
                with path.open(encoding="utf-8-sig", errors="replace") as lines:
                    for line in lines:
                        match = TITLE.match(line)
                        if match and match[1] in self.nodes and match[2].isprintable():
                            self.names[match[1]] = match[2].strip()
            except OSError:
                continue

    def _add(self, block, owners, costs, shared=False):
        key = block.get("id")
        if not isinstance(key, str) or not ID.fullmatch(key):
            return
        if key in self.nodes:
            self.duplicates.add(key)
            return
        if not shared and not owners and (match := TAG.match(key)):
            owners = {match[1]}
        needs = []
        for group in block.values("prerequisite"):
            ids = group.values("focus") if isinstance(group, Block) else []
            needs.append(ids if all(isinstance(x, str) for x in ids) else [])
        for group in block.blocks("mutually_exclusive"):
            for other in group.values("focus"):
                if isinstance(other, str):
                    self.conflicts[key].add(other)
                    self.conflicts[other].add(key)
        available = block.blocks("available")
        uncertain = (len(available) != len(block.values("available"))
                     or block.block("allow_branch") is not None or block.block("bypass") is not None)
        self.nodes[key] = _Focus(owners, shared, _days(block.get("cost"), costs), needs, available, uncertain)

    def match(self, question):
        keys = {key for key in re.findall(r"[A-Za-z0-9_]+", question) if key in self.nodes}
        if keys:
            return keys
        # Short titles can also be ordinary words in unrelated questions.
        explicit = re.search(r"国策|路线|前置|互斥|走|点什么|怎么点|解锁|多少天", question)
        standalone = question.strip(" \t\r\n？?。！!")
        matches = [key for key, name in self.names.items() if name and name in question
                   and (explicit or name == standalone or len(name) >= 4)]
        longest = max((len(self.names[key]) for key in matches), default=0)
        return {key for key in matches if len(self.names[key]) == longest}

    def label(self, key):
        title = self.names.get(key) or key
        return title if len(title) <= 14 else title[:13] + "…"


class _Uncertain(Exception):
    """Never publish a shortest route after a partial search."""


def _notices(rules, key, facts, done):
    """Separate failed direct comparisons from checks we cannot decide."""
    node = rules.nodes[key]
    failed = []
    unknown = node.uncertain or (node.shared and not node.owners)
    for block in node.available:
        for entry in block.entries():
            name, op, value = entry.key, entry.operator, entry.value
            if name == "has_army_size" and isinstance(value, Block):
                parts = value.entries()
                if len(parts) == 1 and parts[0].key == "size":
                    name, op, value = "num_divisions", parts[0].operator, parts[0].value
            if name == "always" and op == "=" and value == "yes":
                continue
            if name == "has_completed_focus" and op == "=" and isinstance(value, str):
                if value not in done:
                    title = rules.label(value) if value in rules.nodes else "指定国策"
                    failed.append(("focus", "未满足：需完成" + title))
            elif name in NUMERIC and isinstance(value, (int, float)):
                field, label, icon = NUMERIC[name]
                actual = facts.get(field)
                if type(actual) not in (int, float):
                    unknown = True
                elif not COMPARE[op](actual, value):
                    line = f"未满足：{label}{op}{value}"
                    failed.append((icon, line if len(line) <= 22 else f"未满足：{label}要求"))
            else:
                # Base stability/war support are not the effective percentages.
                unknown = True
    return failed, unknown


def _requirement_hint(target: _Focus) -> tuple[str, str] | None:
    """Quote one direct rule, never infer deployed manpower from the reserve."""
    negative = set()
    for block in target.available:
        for entry in block.entries():
            if entry.operator != "=":
                continue
            if entry.key in ("has_war", "is_subject") and entry.value == "no":
                negative.add(entry.key)
            if entry.key == "has_army_manpower" and isinstance(entry.value, Block):
                parts = entry.value.entries()
                if len(parts) != 1 or parts[0].key != "size":
                    continue
                size = parts[0]
                if size.operator in (">", ">=") and isinstance(size.value, int) and size.value >= 0:
                    text = f"需核对：陆军人力{size.operator}{size.value}"
                    if len(text) <= 22:
                        return "army", text
    if "is_subject" in negative:
        return "focus", "需核对：和平且非附属国" if "has_war" in negative else "需核对：非附属国"
    return None


def _route(rules, target, facts, done):
    """Enumerate distinct dependency sets, not shortest paths to individual parents."""
    current = facts.get("current")
    progress = facts.get("progress")
    memo, costs, warnings = {}, {}, {}
    visiting = set()
    budget = MAX_COMBINATIONS
    blocked = set()

    def expand(key):
        nonlocal budget
        if key in memo:
            return memo[key]
        if key in visiting or len(visiting) >= 128:
            raise _Uncertain("前置循环或过深，请核对国策树")
        node = rules.nodes.get(key)
        if not node or key in rules.duplicates or node.days is None:
            raise _Uncertain("国策资料不全，无法核算路线")
        if facts.get("tag") not in node.owners and (not node.shared or node.owners):
            blocked.add("前置归属不明，请核对本国国策树")
            return set()
        if rules.conflicts[key] & done:
            blocked.add("与已完成国策互斥，请换分支")
            return set()
        if any(e.key == "always" and e.operator == "=" and e.value == "no"
               for block in node.available for e in block.entries()):
            blocked.add("固定条件未满足，请核对其他分支")
            return set()
        costs[key] = node.days
        if key == current and type(progress) in (int, float) and 0 <= progress <= node.days:
            costs[key] -= int(progress)
        warnings[key] = _notices(rules, key, facts, done)
        visiting.add(key)
        plans = {frozenset([key])}
        for group in node.needs:
            if not group:
                raise _Uncertain("缺少前置资料，请核对国策树")
            if done.intersection(group):
                continue
            # One prerequisite block is OR; different blocks must all hold.
            choices = set()
            for parent in group:
                choices.update(expand(parent))
            combined = set()
            for plan in plans:
                for choice in choices:
                    budget -= 1
                    if budget < 0:
                        raise _Uncertain("分支过多，无法确认最短路线")
                    if any(rules.conflicts[item] & choice for item in plan):
                        blocked.add("前置路线互斥，请换分支")
                    else:
                        combined.add(plan | choice)
            plans = combined
        visiting.remove(key)
        memo[key] = plans
        return plans

    plans = expand(target)
    if not plans:
        return [("focus", reason) for reason in sorted(blocked)]

    def score(plan):
        unmet = any(warnings[k][0] for k in plan)
        return unmet, sum(costs[k] for k in plan), len(plan), sorted(plan)

    plan = min(plans, key=score)
    first = min((k for k in plan if all(done.intersection(g) for g in rules.nodes[k].needs)),
                key=lambda k: (k != current, bool(warnings[k][0]), warnings[k][1], k))
    action = "继续：" if first == current else "下一步："
    if any(warnings[first]):
        action = "先核对："
    duration = f"{len(plan)}项，基础{sum(costs[k] for k in plan)}天"
    if current in plan and not (type(progress) in (int, float) and 0 <= progress <= rules.nodes[current].days):
        duration += "，进度未知"
    if len(duration) > 22:
        raise _Uncertain("路线数据异常，请核对国策树")
    result = [("focus", action + rules.label(first)), ("focus", duration)]
    failed = [line for k in sorted(plan, key=lambda k: (k != first, k)) for line in warnings[k][0]]
    notes = []
    if current and rules.conflicts.get(current, set()) & plan:
        notes.append("与当前国策互斥")
    if any(warnings[k][1] for k in plan):
        notes.append("部分条件未知")
    if failed:
        result.extend(failed[:1 if notes else 2])
    elif warnings[target][1] and (hint := _requirement_hint(rules.nodes[target])):
        result.append(hint)
    if notes:
        result.append(("focus", "，".join(notes) + "，请核对国策树"))
    return result


class FocusIndex:
    def __init__(self, game):
        self.game = Path(game)

    @cached_property
    def _rules(self):
        return _Rules(self.game)

    def answer(self, question: str, facts: dict) -> list[tuple[str, str]]:
        rules = self._rules
        keys = rules.match(question)
        if not keys:
            if "国策" not in question:
                return []
            current = facts.get("current")
            if current in rules.nodes:
                return [("focus", "当前国策：" + rules.label(current))]
            return [("focus", "请说出目标国策的中文名或编号")]

        tag = facts.get("tag")
        own = {k for k in keys if tag in rules.nodes[k].owners}
        national = {k for k in own if not rules.nodes[k].shared}
        choices = national or own or {k for k in keys if rules.nodes[k].shared and not rules.nodes[k].owners}
        if not tag or not choices:
            return [("focus", "无法确认是本国国策，请核对目标")]
        if len(choices) != 1 or choices & rules.duplicates:
            return [("focus", "国策名称有歧义，请指定国策编号")]
        target = choices.pop()
        completed = facts.get("completed")
        if not isinstance(completed, list):
            return [("focus", "完成进度未知，请先核对前置国策")]
        done = set(completed)
        if target in done:
            return [("focus", "已完成：" + rules.label(target))]
        try:
            return _route(rules, target, facts, done)
        except _Uncertain as exc:
            return [("focus", str(exc))]
        except CopilotError:
            return [("focus", "国策条件读取失败，请核对国策树")]
