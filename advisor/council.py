"""Local command and government readings. Only static labels/rules survive a turn."""

from dataclasses import dataclass
from itertools import islice
from pathlib import Path
import re
import threading

from .answer import MAX_CELLS, clean, compact, private_text, width
from .copilot.clausewitz import Block, parse
from .copilot.errors import CopilotError
from .facts import TAG


_TOKEN = re.compile(r"[A-Za-z_][A-Za-z_0-9]{0,127}")
_TITLE = re.compile(r'\s*([A-Za-z_][A-Za-z_0-9]{0,127}):\d*\s*"([^"]{1,96})"\s*(?:#.*)?')
_SAFE_CHARS = re.compile(r"[\w .·'’()-]+")
_ECONOMY = {
    "civilian_economy": "民用经济", "low_economic_mobilisation": "前期动员",
    "partial_economic_mobilisation": "部分动员", "war_economy": "战时经济",
    "tot_economic_mobilisation": "总动员",
}
_TRADE = {"free_trade": "自由贸易", "export_focus": "重视出口",
          "limited_exports": "有限出口", "closed_economy": "封闭经济"}
_LAWS = _ECONOMY | _TRADE | {
    "disarmed_nation": "解除武装的国家",
    "volunteer_only": "志愿兵役制", "limited_conscription": "有限征兵",
    "extensive_conscription": "广泛征兵", "service_by_requirement": "按需求服兵役",
    "all_adults_serve": "所有成年人服兵役", "scraping_the_barrel": "榨干他们",
}
_LAW_GROUPS = {"laws": "法案", "economy": "经济", "economy_laws": "经济", "trade_laws": "贸易",
               "mobilization_laws": "征兵", "conscription_laws": "征兵"}
_SLOTS = {"political_advisor": "政治顾问", "theorist": "理论家", "army_chief": "陆军部长",
          "navy_chief": "海军部长", "air_chief": "空军部长", "high_command": "最高指挥部"}
_ACTIVE = {"active_decision", "active_timed_decision", "active_targeted_decision",
           "active_targeted_timed_decision", "timed_decision"}
_PEOPLE, _CHAIN = "本国人物记录", "本国部队与指挥链"
_LOC, _STATIC, _RULE = "本机中文本地化", "本机人物规则", "本机内政规则"
_IDEAS, _DECISIONS, _POSTS = "本国生效法案与国家精神", "本国决议记录", "本国顾问任命"
_MILITARY = {"指挥链", "将领", "进攻", "后勤"}
_CHECK = re.compile(r"改|换|条件|能选|花费|政治点|可用|可选|解锁|能否|聘请|雇用")
_EFFECT = re.compile(r"效果|影响|加成|减益")
_MODIFIERS = {
    "political_power_gain": "每日政治点", "stability_factor": "稳定度", "war_support_factor": "战争支持度",
    "industrial_capacity_factory": "工厂产出", "production_speed_buildings_factor": "建造速度",
    "consumer_goods_factor": "消费品工厂",
}
_Rows = list[tuple[str, str]]


def shortfall(cost, points):
    if all(type(v) in (float, int) and abs(v) <= 1e9 for v in (cost, points)) and cost >= 0:
        return max(0, cost - points)
    return None


def _one(block, *keys):
    entries = [e for e in block.entries() if e.key in keys] if isinstance(block, Block) else []
    if len(entries) == 1 and entries[0].operator == "=":
        return entries[0].value


def _blocks(block, *keys):
    if isinstance(block, Block):
        for e in block.entries():
            if e.operator == "=" and isinstance(e.value, Block) and (not keys or e.key in keys):
                yield e.key, e.value


def _own(block, tag):
    return all(not block.values(k) or (tag and _one(block, k) == tag) for k in ("country", "owner"))


def _section(country, key, tag):
    block = _one(country, key)
    if isinstance(block, Block) and _own(block, tag):
        return block


def _ref(block):
    kind, num = _one(block, "type"), _one(block, "id")
    if type(kind) is int and type(num) is int and 0 < kind < 2**32 and 0 <= num < 2**32 - 1:
        return kind, num


def _id(record):
    return _ref(_one(record, "id"))


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key is not None:
            result[key] = None if key in result else value
    return {k: v for k, v in result.items() if v is not None}


def _token(value):
    return isinstance(value, str) and _TOKEN.fullmatch(value)


def _safe(value):
    if (isinstance(value, str) and 0 < len(value) <= 96 and _SAFE_CHARS.fullmatch(value)
            and not private_text(value)):
        cleaned = clean(value)
        if cleaned:
            return cleaned


def _short(text, limit=14):
    return text if len(text) <= limit else text[:limit-1] + "…"


def _named(name, q):
    if _token(name):
        return name in re.findall(r"[A-Za-z_0-9]+", q)
    return bool(name and name in q)


def _modifiers(item):
    # A scoped or conditional block is not an unconditional national modifier.
    direct = _section(item, "modifier", None)
    if (not direct or not _own(item, None) or item.values("tag")
            or any(direct.values(k) for k in ("tag", "trigger", "limit"))):
        return ()
    result = []
    for key, label in _MODIFIERS.items():
        n = _one(direct, key)
        if type(n) in (int, float) and abs(n) <= 100:
            value = f"{n:+.8g}" if key == "political_power_gain" else f"{100*n:+.8g}%"
            result.append(label + value)
    return tuple(result)


@dataclass(frozen=True)
class _Rule:
    group: str
    cost: float | int | None
    name: str | None = None
    modifiers: tuple[str, ...] = ()


def game_texts(game, folder, suffix):
    """Bounded, symlink-free reads of one game folder. Yields decoded text, skipping unreadable files."""
    directory = game / folder
    if directory.is_symlink() or directory.parent.is_symlink():
        return
    budget = 48 << 20
    for path in islice(directory.glob("*." + suffix), 1024):
        try:
            if path.is_symlink() or not path.is_file():
                continue
            with path.open("rb") as stream:
                data = stream.read((3 << 20) + 1)
            budget -= len(data)
            if budget < 0:
                return
            if len(data) <= 3 << 20:
                yield data.decode("utf-8-sig")
        except (OSError, UnicodeError):
            continue


class _Rules:
    """Index direct definitions, never nested triggers or initial skills."""

    def __init__(self, game):
        self.game = game
        self._lock = threading.Lock()
        self._titles = None
        self._ideas = None
        self._decisions = None
        self._characters = None

    def _files(self, folder, suffix):
        return game_texts(self.game, folder, suffix)

    @property
    def titles(self):
        if self._titles is not None:
            return self._titles
        with self._lock:
            if self._titles is None:
                title_match = _TITLE.fullmatch
                self._titles = _unique(
                    (m[1], _safe(m[2])) for text in self._files("localisation/simp_chinese", "yml")
                    for line in text.splitlines() if '"' in line and (m := title_match(line)))
            return self._titles

    def _definitions(self, kind):
        for text in self._files("common/" + kind, "txt"):
            try:
                root = parse(text)
                if kind == "characters":
                    groups = _blocks(root, "characters")
                else:
                    groups = _blocks(_one(root, "ideas") if kind == "ideas" else root)
                for group, definitions in groups:
                    for key, item in _blocks(definitions):
                        if not _token(key) or not _token(group):
                            continue
                        name = None
                        if kind == "characters":
                            name = _safe(_one(item, "name"))
                            item = _one(item, "advisor")
                            if not _token(_one(item, "slot")):
                                item = None
                        cost = _one(item, "cost")
                        mods = _modifiers(item) if kind == "ideas" else ()
                        yield key, _Rule(group, cost if shortfall(cost, 0) is not None else None, name, mods)
            except CopilotError:
                continue

    @property
    def ideas(self):
        if self._ideas is not None:
            return self._ideas
        with self._lock:
            if self._ideas is None:
                self._ideas = _unique(self._definitions("ideas"))
            return self._ideas

    @property
    def decisions(self):
        if self._decisions is not None:
            return self._decisions
        with self._lock:
            if self._decisions is None:
                self._decisions = _unique(self._definitions("decisions"))
            return self._decisions

    @property
    def characters(self):
        if self._characters is not None:
            return self._characters
        with self._lock:
            if self._characters is None:
                self._characters = _unique(self._definitions("characters"))
            return self._characters

    def warmup(self):
        _ = self.titles
        _ = self.ideas
        _ = self.decisions
        _ = self.characters

    def title(self, key, sources):
        if key in self.titles:
            sources.add(_LOC)
            return self.titles[key]
        return _LAWS.get(key, _SLOTS.get(key, key))

    def person(self, person, sources):
        sources.add(_PEOPLE)
        name = _safe(_one(person, "name"))
        key = _one(person, "token")
        if not name and _token(key):
            rule = self.characters.get(key)
            if rule and rule.name:
                name = rule.name
                sources.add(_STATIC)
            else:
                name = key
        return self.title(name, sources) if name else "姓名未知"


def _roster(country, tag):
    chars = _section(country, "characters", tag)
    people = [p for _, p in _blocks(chars, "character") if _own(p, tag)]
    by_id = _unique((_id(p), p) for p in people)
    roles = _unique(
        (_id(role), (p, kind, role)) for p in people if not p.values("id") or _id(p) in by_id
        for kind, role in _blocks(p, "corps_commander", "field_marshal") if _own(role, tag))
    return roles, by_id


def _command(country, tag, rules, q):
    roles, _ = _roster(country, tag)
    theatres = [t for _, t in _blocks(_section(country, "theatres", tag), "theatre") if _own(t, tag)]
    groups = _unique((_id(g), (t, g)) for t in theatres for _, g in _blocks(t, "orders_group") if _own(g, tag))
    # A parent can contain direct child references without itself being referenced.
    armies = _unique((_id(g) if g.values("id") else g, (t, g))
                     for t in theatres for _, g in _blocks(t, "field_marshal_group") if _own(g, tag))
    parents = _unique((key, g) for t, g in armies.values() for _, r in _blocks(g, "orders_group")
                      if _own(r, tag) and (key := _ref(r)) in groups and groups[key][0] is t)

    def describe(group, marshal=False):
        sources = {_CHAIN}
        name = _short(_safe(_one(group, "name")) or ("集团军群" if marshal else "集团军"), 9)
        ref = _one(group, "leader")
        role = roles.get(_ref(ref)) if isinstance(ref, Block) and _own(ref, tag) else None
        if role and (not marshal or role[1] == "field_marshal"):
            leader = _short(rules.person(role[0], sources), 9)
        else:
            leader = "未任命指挥官" if ref == "none" else "指挥官未知"
        return name + "：" + leader, sources

    named = re.search(r"谁在?(?:指挥|带)(.+?)$|^(.+?)(?:的指挥官|的指挥链|由谁|是谁|谁带|谁指挥)", q.rstrip("？?。！!呢"))
    target = (named[1] or named[2]).strip(" “”") if named else None
    if target and "师" not in target:
        found = [(g, marshal) for pool, marshal in ((groups, False), (armies, True))
                 for _, g in pool.values() if _safe(_one(g, "name")) == target]
        if len(found) == 1:
            yield describe(*found[0])
            return
        if found:
            yield "编组重名，请先区分", {_CHAIN}
            return
    if "师" in q or target:
        units = [u for _, u in _blocks(_section(country, "units", tag), "division") if _own(u, tag)]
        matches = [u for u in units if (name := _safe(_one(u, "name"))) and
                   (name == target if target else name in q)]
        if len(matches) != 1:
            yield ("师名不唯一，请先区分" if matches else "未匹配本国师名，请核对全名"), {_CHAIN} if units else set()
            return
        key = _id(matches[0])
        owners = [g for _, g in groups.values() for _, m in _blocks(g, "member")
                  for _, ref in _blocks(m, "unit") if _own(m, tag) and _own(ref, tag) and _ref(ref) == key]
        if not key or sum(_id(u) == key for u in units) != 1 or len(owners) != 1:
            yield "师的指挥归属未知，请核对编组", {_CHAIN}
            return
        group = owners[0]
        yield _short(_one(matches[0], "name")) + "的指挥链", {_CHAIN}
        yield describe(group)
        if parent := parents.get(_id(group)):
            yield describe(parent, True)
        return
    for _, parent in armies.values():
        yield describe(parent, True)
        for key, (_, group) in groups.items():
            if parents.get(key) is parent:
                text, src = describe(group)
                yield "下辖：" + text, src
    for key, (_, group) in groups.items():
        if key not in parents:
            yield describe(group)


def _skill(role, *keys):
    value = _one(role, *keys)
    return value if type(value) is int and 0 <= value < 100 else None


def _leader_name(q):
    """Separate a full name from list/ranking language before inspecting the roster."""
    rank = re.search(r"将领|将军|元帅", q)
    if not rank:
        return None
    before, after = q[:rank.start()].strip(), q[rank.end():].strip()
    name = re.split(r"的?(?:特长|特质|属性|技能|等级|进攻|攻击|防御|计划|后勤|(?:最|更|比较)?适合|"
                    r"擅长|能否|是否|怎么样|有何|有哪些|有什么)",
                    after, maxsplit=1)[0].strip(" “”：:？?。！!呢")
    if name and not re.fullmatch(r"(?:的|们|中|里|谁|哪|位|些|个|更|都|有|推荐|列表|排名|名单)+", name):
        return name
    if before and not re.search(r"我|本国|目前|现有|现在|当前|的$|哪|谁|所有|查看|推荐|列出|适合|请问|有哪些", before):
        return before.strip(" “”")


def _leaders(country, tag, rules, topic, q, rank_filter):
    if re.search(r"初始|开局", q):
        yield "初始属性未知，仅核对本局将领读数", set()
        return
    roles, _ = _roster(country, tag)
    candidates = [(p, kind, r) for p, kind, r in roles.values() if not rank_filter or kind == "field_marshal"]
    target = _leader_name(q)
    if target:
        candidates = [c for c in candidates if rules.person(c[0], set()) == target]
        if len(candidates) != 1:
            if candidates:
                yield "将领重名，请先区分", {_PEOPLE}
            else:
                yield "将领未匹配，请核对本国将领全名", set()
            return
    if topic in ("进攻", "后勤"):
        key = "attack_skill" if topic == "进攻" else "logistics_skill"
        if target:
            person, _, role = candidates[0]
            src = set()
            value = _skill(role, key)
            yield f"{_short(rules.person(person, src))}：{topic}{value if value is not None else '未知'}", src
            yield "再核对特长与部队编制是否相符", set()
            return
        values = [(n, p) for p, _, r in candidates if (n := _skill(r, key)) is not None]
        if values:
            best = max(n for n, _ in values)
            winners = [p for n, p in values if n == best]
            for p in winners:
                src = set()
                name = _short(rules.person(p, src))
                tie = "并列" if len(winners) > 1 else ""
                yield f"已读将领中{name}{topic}{best}，{tie}最高", src
        return
    for p, kind, r in candidates:
        src = set()
        name = _short(rules.person(p, src))
        rank = "元帅" if kind == "field_marshal" else "将军"
        stats = [_skill(r, "skill", "level"), _skill(r, "attack_skill"), _skill(r, "defense_skill", "defence_skill"),
                 _skill(r, "planning_skill"), _skill(r, "logistics_skill")]
        level, attack, defense, plan, logistics = ("?" if n is None else n for n in stats)
        traits = _one(r, "traits")
        labels = [_short(rules.title(t, src)) for t in traits.bare() if _token(t)] if isinstance(traits, Block) else []
        detail = "、".join(labels) or "特长未知"
        yield f"{rank}{name} {level}级 攻{attack} 防{defense} 计划{plan} 后勤{logistics} {detail}", src


def _cost(country, tag, rule, source=_RULE):
    if not rule or rule.cost is None:
        yield "规则花费未知", set()
    else:
        politics = _section(country, "politics", tag)
        block = politics if politics and politics.values("political_power") else country
        points = _one(block, "political_power")
        gap = shortfall(rule.cost, points)
        yield f"规则基础花费：政治点数{rule.cost}", {source}
        if gap is not None:
            result = f"还差{gap:.12g}" if gap else "已够基础花费"
            yield f"现有{points}，{result}", {"本国政治点数"}
        else:
            yield "当前政治点数未知", set()
    yield "生效条件和实际花费请在界面核对", set()


def _advisors(country, tag, rules, q):
    _, people = _roster(country, tag)
    if _CHECK.search(q):
        named = [p for p in people.values() if _named(rules.person(p, set()), q)]
        if len(named) == 1:
            src = set()
            yield "核对人物：" + _short(rules.person(named[0], src)), src
            yield from _cost(country, tag, rules.characters.get(_one(named[0], "token")), _STATIC)
        else:
            yield "请指定一名本国人物，在界面核对", set()
        return
    for _, container in _blocks(_section(country, "characters", tag), "appointed_advisors"):
        if not _own(container, tag):
            continue
        posts = [container] if container.values("slot") else [p for _, p in _blocks(container, None)]
        for post in posts:
            ref = _one(post, "character")
            if not _own(post, tag) or not isinstance(ref, Block) or not _own(ref, tag):
                continue
            person = people.get(_ref(ref))
            src = {_POSTS}
            slot = _one(post, "slot")
            if not _token(slot):
                continue
            title = _short(rules.title(slot, src))
            name = _short(rules.person(person, src)) if person else "人选未知"
            yield f"在任{title}：{name}", src


def _decisions(country, tag):
    status = _section(country, "decision_status", tag)
    if isinstance(status, Block):
        for e in status.entries():
            if e.key not in _ACTIVE or e.operator != "=":
                continue
            record = e.value
            if isinstance(record, Block):
                if (not _own(record, tag) or _one(record, "state") in ("completed", "cancelled", "inactive")
                        or _one(record, "completed") == "yes" or _one(record, "active") == "no"):
                    continue
                key = _one(record, "decision")
            else:
                key = record
            if _token(key):
                days, state = _one(record, "days"), _one(record, "state")
                extra = f" {days}天" if type(days) in (int, float) and 0 <= days <= 1e9 else ""
                if type(state) is int and 0 <= state <= 1e9:
                    extra += f" 地区{state}"
                yield key, extra


def _family(key, definitions):
    if key in _LAWS:
        return "经济" if key in _ECONOMY else "贸易" if key in _TRADE else "征兵"
    return _LAW_GROUPS[definitions[key].group]


def _effects(rules, definitions, active, target, q):
    # An unknown explicit name must not silently select the sole unrelated active idea.
    if not target and re.fullmatch(
            r"(?:请问|我的|我国|本国|当前|现行|现在|目前|生效|的)*(?:国家精神|法案|(?:经济|贸易|征兵)法案?)"
            r"(?:的|有|什么|哪些|是|效果|影响|加成|减益|呢|[？?。！! ])*", q) and len(active) == 1:
        target = active[0][0]
    if not target or sum(k == target for k, _ in active) != 1:
        yield "请指定一项已生效的法案或国家精神", set()
        return
    src = {_IDEAS}
    rule = definitions[target]
    if rule:
        src.add(_RULE)
    title = _short(rules.title(target, src), 8)
    if not rule or not rule.modifiers:
        yield title + "：规则修正未知", src
        yield "请在政治界面核对具体效果", set()
        return
    # Keep each signed value with its label, reserving the last row for the caveat.
    rows = [title + " 规则修正："]
    for effect in rule.modifiers:
        text = rows[-1] + " " + effect
        if width(clean(text)) <= MAX_CELLS:
            rows[-1] = text
        else:
            rows.append(effect)
    for text in rows[:3]:
        yield text, src
    yield ("更多修正请在政治界面核对" if len(rows) > 3 else "请在政治界面核对叠加后的总值"), set()


def _government(country, tag, rules, topic, q, family):
    if topic == "顾问":
        yield from _advisors(country, tag, rules, q)
        return
    if topic == "决议":
        active = list(_decisions(country, tag))
        definitions = dict.fromkeys(k for k, _ in active) | rules.decisions
        source = _DECISIONS
    else:
        ideas = _section(_section(country, "politics", tag), "ideas", tag)
        groups = _LAW_GROUPS if topic == "法案" else {"country"}
        definitions = {k: v for k, v in rules.ideas.items() if v.group in groups}
        if topic == "法案":
            definitions = dict.fromkeys(_LAWS) | definitions
            if family:
                definitions = {k: v for k, v in definitions.items() if _family(k, definitions) == family}
        active = [(k, "") for k in ideas.bare() if k in definitions] if isinstance(ideas, Block) else []
        source = _IDEAS
    tokens = set(re.findall(r"[A-Za-z_0-9]+", q))
    matches = [k for k in definitions if k in tokens or _named(_LAWS.get(k), q) or _named(rules.titles.get(k), q)]
    if len(matches) > 1:
        yield "名称不唯一，请指定一项", set()
        return
    target = matches[0] if matches else None
    if topic in ("法案", "国家精神") and _EFFECT.search(q):
        yield from _effects(rules, definitions, active, target, q)
        return
    if target and sum(k == target for k, _ in active) > 1:
        src = {source}
        yield _short(rules.title(target, src), 8) + "有多条记录，请在界面区分", src
        return
    check = bool(_CHECK.search(q))
    for key, extra in active:
        if target and key != target:
            continue
        src = {source}
        if topic != "决议" and key not in _LAWS:
            src.add(_RULE)
        status = "进行中" if topic == "决议" else "现行" + topic
        yield status + "：" + _short(rules.title(key, src)) + ("" if target and check else extra), src
    if target:
        if not any(k == target for k, _ in active):
            src = {_RULE} if definitions[target] else set()
            prefix = "拟换法案：" if topic == "法案" else topic + "规则："
            if topic == "法案":
                current = [k for k, _ in active if _family(k, definitions) == _family(target, definitions)]
                if len(current) == 1:
                    src.add(_IDEAS)
                    prefix = "现行" + _short(rules.title(current[0], src), 8) + "，拟换"
            yield prefix + _short(rules.title(target, src), 8 if prefix.startswith("现行") else 14), src
        if check or (definitions[target] and definitions[target].cost is not None):
            yield from _cost(country, tag, definitions[target])
    elif check:
        yield "请指定名称，在界面核对条件", set()


def _topic(q):
    if re.search(r"国策|攻略|查(?:一下)?\s*资料|wiki|社区|联网|补丁|版本更新|更新日志|目标|敌[方军国]|他国|外国|盟友|"
                 r"有什么用|区别|机制|的关系|什么是|介绍|讲讲|(?:怎么|如何)更?换法案", q, re.I):
        return None
    if re.search(r"指挥官|谁在?指挥|谁带.+师|集团军群|指挥链|师.+谁带", q):
        return "指挥链"
    if re.search(r"将领|将军|元帅", q):
        if re.search(r"谁|哪|适合|推荐|最高", q):
            if "后勤" in q:
                return "后勤"
            if re.search(r"进攻|攻击", q):
                return "进攻"
        return "将领"
    for topic in ("顾问", "国家精神", "决议"):
        if topic in q:
            return topic
    law = (re.search(r"法案|征兵法|贸易法|经济法", q) or any(name in q for name in _LAWS.values())
           or any(key in _LAWS for key in re.findall(r"[A-Za-z_0-9]+", q)))
    if law and (_EFFECT.search(q) or re.search(r"现行|目前|现在|当前|我国|我的|本国|生效|改|换|能点|政治点|花费|还差", q)
                or re.fullmatch(r"(?:法案|征兵法|贸易法|经济法)[？?。！!]*", q)):
        return "法案"


class Council:
    def __init__(self, game_dir: Path):
        self.rules = _Rules(game_dir)
        self.reset()

    def reset(self):
        self._page = None

    def answer(self, question: str, country: Block | None, *, tag=None) -> tuple[_Rows, _Rows] | None:
        q = question.strip()
        topic, offset = _topic(q), 0
        category = None
        if topic == "法案" and (kind := re.search(r"(征兵|经济|贸易)法", q)):
            category = kind[1]
        elif topic in _MILITARY and "元帅" in q:
            category = "元帅"
        previous = self._page
        self.reset()
        if previous and re.fullmatch(r"(?:继续|下一页)[？?。！!]*", q):
            topic, offset, last_tag, category = previous
            q = ""
        if not topic:
            return None
        icon = "army" if topic in _MILITARY else "political_power"
        unknown = ([(icon, topic + "信息未知，请在界面核对")], [])
        if country is None:
            return unknown
        try:
            if country.values("tag"):
                local = _one(country, "tag")
                if not local or (tag is not None and tag != local):
                    return unknown
                tag = local
            if tag is not None and (not isinstance(tag, str) or not TAG.fullmatch(tag)):
                return unknown
            if offset and tag != last_tag:
                return unknown
            if topic == "指挥链":
                facts = _command(country, tag, self.rules, q)
            elif topic in _MILITARY:
                facts = _leaders(country, tag, self.rules, topic, q, category)
            else:
                facts = _government(country, tag, self.rules, topic, q, category)
            lines = ((row, src) for text, src in facts for row in compact([(icon, text)], max_lines=4))
            page = list(islice(lines, offset, offset + 5))
        except (CopilotError, OSError):
            return unknown
        if not page:
            return unknown
        if len(page) > 4:
            self._page = topic, offset + 3, tag, category
            page = page[:3] + [((icon, "输入“继续”查看后续"), set())]
        sources = sorted(set().union(*(src for _, src in page)))
        return [row for row, _ in page], [(icon, "依据：" + s) for s in sources[:4]]
