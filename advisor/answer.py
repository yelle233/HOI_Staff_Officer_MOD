"""Validate model data before anything becomes panel text or conversation history."""

import json
import re
import unicodedata
from decimal import Decimal


ICONS = {
    "army", "manpower", "supply", "organisation", "stability", "war_support", "fuel",
    "civ_factory", "mil_factory", "political_power", "command_power", "focus", "railway", "research",
}
MAX_LINES = 12
MAX_LOCAL_LINES = 4
MAX_CELLS = 44
PANEL_CELLS = {"compact": 38, "standard": 44, "large": 58}


def cells_for_panel(panel_size: str) -> int:
    return PANEL_CELLS.get(panel_size, MAX_CELLS)
_FLAG = re.compile(r"flag:[A-Z][A-Z0-9]{2}")
_MARKUP = '$[]§£@"\\'
_PATH = re.compile(r"(?<![a-z])[a-z]:[\\/]|\\\\|(?<!:)//|/(?:home|users)/|~/|(?<!\S)/\S", re.I | re.ASCII)
_CREDENTIAL = re.compile(
    r"sk-[a-z0-9_./+=-]{8,}|authorization\s*:\s*bearer\b|"
    r"""(?:password|passwd|api[\s_-]*key|token|密钥|密码)["']?\s*[:=]""",
    re.I | re.ASCII,
)
_EMAIL = re.compile(r"(?<=[\w.+%-])@[\w-]+(?:\.[\w-]+)+")
_NUMBER = re.compile(r"((?:[+−-] *)?(?:\d+(?:\.\d+)?|\.\d+))(?: *([%‰千万亿kKmM]))?")
_QUANTITY = re.compile(_NUMBER.pattern + r"(?:\s*(?:个百分点|小时|天|年|月|周|件|辆|艘|架|人|点|格|"
                       r"个?(?:军工厂?|民用工厂|工厂|船坞|科研槽|师|厂|坞)))?")
_PERCENT_FIELDS = {
    "补给": "supply_min_pct", "燃料": "fuel_pct", "投降": "surrender_pct",
    "稳定": "stability_pct", "战争支持": "war_support_pct", "战支": "war_support_pct",
}
_PERCENT_TERM = re.compile("|".join(_PERCENT_FIELDS))
_CLAUSE_BREAK = re.compile(r"[,;。!?]|但|然而")
_COMBAT = re.compile(r"敌军|敌方|敌人|对手|对方|制空|地形|这场战斗|这场进攻|这条战线|所选|选中部队|具体战况")
_UNCERTAIN = re.compile(r"未知|无法判断|无法确认|无法确定|不能确定|不确定|看不到|无法看到|无法得知|不清楚")
_HYPOTHESIS = re.compile(r"是否|可能|也许|或许|假如|如果|若")
_ACTION = re.compile(
    r"检查|查看|排查|核对|观察|确认|留意|注意|先看|再看|打开|"
    r"争夺|争取|改善|提升|避开|夺取|确保|拿下|利用|依托|控制|压制|打击"
)


def _cells(char):
    return 2 if unicodedata.east_asian_width(char) in ("F", "W") else 1


def width(text: str) -> int:
    return sum(map(_cells, text))


def private_text(text: str) -> bool:
    """Check the original input: clean() would erase backslashes and email separators."""
    text = unicodedata.normalize("NFKC", text)
    return bool(_PATH.search(text) or _CREDENTIAL.search(text) or _EMAIL.search(text))


def clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return "".join(c for c in text if c.isprintable() and c not in _MARKUP).strip()


def _break_at(text, max_cells: int = MAX_CELLS):
    used = 0
    for index, char in enumerate(text):
        used += _cells(char)
        if used > max_cells:
            # A wrap or the four-line cut mustn't split a quantity from its unit: 35%, 12个师.
            for token in _QUANTITY.finditer(text[:index + 24]):
                if 0 < token.start() < index < token.end():
                    return token.start()
            return index
    return len(text)


def compact(lines: list[tuple[str, str]], max_lines: int = MAX_LINES,
            max_cells: int = MAX_CELLS) -> list[tuple[str, str]]:
    """Local lines may use a syntactically valid flag. Model flags are checked separately."""
    result = []
    for icon, text in lines:
        if not isinstance(icon, str) or (icon not in ICONS and not _FLAG.fullmatch(icon)):
            icon = "army"
        text = clean(text)
        while text:
            end = _break_at(text, max_cells=max_cells)
            result.append((icon, text[:end].rstrip()))
            if len(result) == max_lines:
                return result
            text = text[end:].lstrip()
    return result


def _unique_object(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate field")
    return data


def _extract_rows(content):
    """Return (rows, dirty). Strict JSON succeeds cleanly; messy JSON or fenced prose sets dirty=True."""
    stripped = content.strip()
    fence = re.fullmatch(r"```(?:json)?(.*)```", stripped, re.I | re.S)
    try:
        data = json.loads(fence[1] if fence else stripped, object_pairs_hook=_unique_object)
        if isinstance(data, dict) and data.keys() == {"lines"} and isinstance(data["lines"], list):
            return data["lines"], False
    except (ValueError, RecursionError):
        pass

    # Fallback 1: look for a fenced JSON block embedded in surrounding prose.
    for match in re.finditer(r"```(?:json)?\s*(.*?)```", stripped, re.I | re.S):
        try:
            data = json.loads(match.group(1), object_pairs_hook=_unique_object)
        except (ValueError, RecursionError):
            continue
        if isinstance(data, dict) and isinstance(data.get("lines"), list):
            return data["lines"], True
        if isinstance(data, list):
            return data, True

    # Fallback 2: scan for the first valid JSON object/list with lines inside prose.
    decoder = json.JSONDecoder(object_pairs_hook=_unique_object)
    for pos, ch in enumerate(stripped):
        if ch != "{":
            continue
        try:
            data, _ = decoder.raw_decode(stripped, pos)
        except (ValueError, RecursionError):
            continue
        if isinstance(data, dict) and isinstance(data.get("lines"), list):
            return data["lines"], True

    return [], True


_EXAMPLE = re.compile(
    r"\d{1,2}步(?:\d{1,2}炮|填线|纯步)?|\d{1,2}(?:[-~至到]\d{1,2})?宽|"
    r"(?:19)?\d{2}(?:[-~至到](?:19)?\d{2})?年(?=开局|早战|转军工|民转军|造民工|开战|前|初|中|底|起)|"
    r"\d{1,3}天(?=国策)|"
    r"(?:攒|满|够|花|需)?\d{1,3}政治点(?:数)?(?=.{0,10}(?:宣称|造战|造核|更换|切|法案|顾问|动员|经济))|"
    r"组织度(?:保持|不低于|至少|≥|>=|高于)\d{1,2}(?:以上)?|"
    r"(?:分配|提到|补齐|保留|留|改用|建议投入|保持|拉到|给)\d{1,3}个?(?:船坞|军工厂?|工厂|坞|厂)")
_OBSERVED = re.compile(r"已|目前|现有|当前|现在|实际|观测|预计|预测|敌|敌方|敌军")
_PREFIX = re.compile(r"^(?:结论|建议|依据|现状|操作|顺手提醒)[:：] *|^(?:[1-9]|1[0-2])[.、)](?!\d) *")


def _plain_fallback(content, key):
    """Last-resort extraction of clean Chinese bullet/prose lines when the model refuses JSON."""
    if not isinstance(content, str) or private_text(content) or (key and key in content):
        return []
    stripped = content.strip()
    if stripped.startswith(("{", "[")) and stripped.endswith(("}", "]")):
        return []
    rows = []
    for raw_line in stripped.splitlines():
        line = re.sub(r"^\s*(?:[-*•·]+)\s*", "", raw_line).replace("**", "").strip()
        if not line or any(tok in line for tok in ("```", "{", "}", '":')):
            continue
        if private_text(line) or (key and key in line):
            continue
        text = clean(line)
        if len(re.findall(r"[\u3400-\u9fff]", text)) < 2 or (key and key in text):
            continue
        rows.append(("army", text))
        if len(rows) == MAX_LINES:
            break
    return rows


def _rows(content):
    return _extract_rows(content)[0]


def _icon(icon, facts):
    if icon in ICONS or (_FLAG.fullmatch(icon) and icon[5:] == facts.get("tag")):
        return icon
    if icon.startswith("focus:"):
        focus = icon[6:]
        done = facts.get("completed")
        if focus and (focus == facts.get("current") or (isinstance(done, list) and focus in done)):
            return "focus"
    return None


def _measurements(selected):
    """Only values in this turn's brief are evidence. A tag such as D03 is not a count."""
    for field, value in selected.items():
        if type(value) in (int, float):
            yield Decimal(str(value)), "%" if field.endswith("_pct") else ""
        elif field == "resource_shortage":
            for amount in value.values():
                yield Decimal(str(amount)), ""


_COUNT_FIELDS = {
    "组织度": "org_min", "人力": "manpower", "兵员": "manpower", "装备缺口": "equipment_deficit",
    "政治点": "political_power", "政治力量": "political_power", "指挥点": "command_power",
    "指挥力": "command_power", "科研槽": "idle_research", "师数": "divisions",
    "海军工厂": "active_docks", "军工厂": "active_mil", "造船厂": "active_docks", "国策进度": "progress",
}
_CN_NUM = r'[零〇一二两三四五六七八九十百千万亿]'
_METRIC_LABEL = '|'.join((*_COUNT_FIELDS, *_PERCENT_FIELDS, '船坞', '军工', '民工', '燃油', '装备', '师', '钢铁', '橡胶', '石油', '科研'))
_CN_QUANTITY = re.compile(
    rf'(?:{_METRIC_LABEL})(?:率|值|数|还剩|还有|仅剩|只有|为|是|有|达|[:;,=\s])*{_CN_NUM}(?!步|下|些|旦|起|般)|'
    rf'{_CN_NUM}{{1,16}}(?:\s*个)?\s*(?:座|格|成|师|天|人|%|军工厂|工厂|科研槽|船坞|单位|部队|架|辆|艘)|'
    rf'{_CN_NUM}{{1,16}}(?:个)?(?:步兵|装甲|山地|机械化|摩托化|骑兵|空降)师|'
    rf'{_CN_NUM}{{2,}}|{_CN_NUM}(?=$|[,;。!?])'
)
_CN_IDIOMS = re.compile(r'千万(?=不|别|要|记|注意|小心)|万一(?=[^\d零〇一二两三四五六七八九十百千万亿])')
_RESOURCE_NAMES = {"钢": "steel", "石油": "oil", "橡胶": "rubber", "铝": "aluminium", "钨": "tungsten",
                   "铬": "chromium", "煤": "coal"}
_RESOURCE_CONTEXT = re.compile(r"缺|短缺|不足|需要|需求|消耗")
_COUNT_TERM = re.compile("|".join(_COUNT_FIELDS))
_RESOURCE_TERM = re.compile("|".join(_RESOURCE_NAMES))


def _match_readings(clause, values, numbers):
    # Labels bind in order. A shared value needs an explicit "均为/都是" and one number.
    if not values or any(value is None for value in values):
        return False
    expected = [Decimal(str(value)) for value in values]
    if expected == numbers:
        return True
    return (len(numbers) == 1 and len(expected) > 1 and ("均为" in clause or "都是" in clause)
            and all(value == numbers[0] for value in expected))


def _named_counts(clause, counts, selected):
    names = _COUNT_TERM.findall(clause)
    if "师数" in names or re.search(r"\d+\s*个?师", clause):
        # A total is not evidence for a qualified subset. Keep division claims separate.
        if any(name != "师数" for name in names) or len(counts) != 1:
            return False
        if re.search("断补|断供|断粮|无补给", clause):
            field = "no_supply_days_count"
        elif re.search("补给不足|补给严重|缺补给|低补给|补给短缺", clause):
            field = "critical_supply"
        elif re.fullmatch(r"(?:我军|本国|全国|总计|共计|共有|总共|共|合计|总|有|师数|为|是|目前|当前|现在|现有|还有|还剩|只剩|仅剩|一共|\s)*\d+\s*(?:个?师)?", clause):
            field = "divisions"
        else:
            return False
        return _match_readings(clause, [selected.get(field)], counts)
    values = [selected.get(_COUNT_FIELDS[name]) for name in names]
    if not values and _RESOURCE_CONTEXT.search(clause):
        shortages = selected.get("resource_shortage", {})
        values = [shortages.get(_RESOURCE_NAMES[name]) for name in _RESOURCE_TERM.findall(clause)]
    return _match_readings(clause, values, counts)


def _named_percentages(clause, percentages, selected):
    fields = [_PERCENT_FIELDS[name] for name in _PERCENT_TERM.findall(clause)]
    if not fields:
        return False
    return _match_readings(clause, [selected.get(field) for field in fields], percentages)


def scope_unknown(text):
    return any(_UNCERTAIN.search(part) and re.search(r"战况|战斗|地形|制空", part)
               for part in _CLAUSE_BREAK.split(text))


_WORLD_INTEL_FIELDS = (
    "world_overview", "strait_status", "foreign_countries", "region_intel", "world_mechanics",
    "war_comparison",
)
_LOCAL_DETAIL_FIELDS = ("equipment_stock", "mil_lines", "naval_lines", "local_intel", "construction_queue",
                        "active_research", "army_composition", "navy_composition", "occupation_summary",
                        "diplomacy_status", "playbook_120", "campaign_plan", "coach_leaks",
                        "ui_nav_hints", "designer_blueprint", "combat_diag", "opener_checklist") + _WORLD_INTEL_FIELDS


def _world_numbers(selected):
    """Collect every numeric token appearing verbatim in verified world/detail strings."""
    nums = set()
    for field in _LOCAL_DETAIL_FIELDS:
        items = selected.get(field)
        if not isinstance(items, (list, tuple)):
            continue
        for item in items:
            if not isinstance(item, str):
                continue
            for token in _NUMBER.finditer(item):
                try:
                    n = Decimal(token[1].replace(" ", "").replace("−", "-"))
                    nums.add(n)
                except Exception:
                    continue
    return nums


def _grounded(text, kind, selected, allowed, *, full_intel=False):
    # The brief uses Arabic numerals and "%" for percentages. Don't silently
    # accept spelled-out percentages or the digits in the player's country code.
    text = _PREFIX.sub("", text, count=1)
    if not (_COMBAT.search(text) and not full_intel) and any(
            text == clean(item) for field in _LOCAL_DETAIL_FIELDS
            for item in selected.get(field, ()) if isinstance(item, str)):
        return True
    if full_intel:
        tag = selected.get("tag")
        if tag and not tag.isalpha():
            text = re.sub(rf"(?<![A-Za-z0-9]){tag}(?![A-Za-z0-9])", "", text)
        allowed_nums = {n for n, _ in allowed} | _world_numbers(selected)
        for clause in _CLAUSE_BREAK.split(text):
            clause = _EXAMPLE.sub("", clause)
            for token in _NUMBER.finditer(clause):
                try:
                    n = Decimal(token[1].replace(" ", "").replace("−", "-"))
                except Exception:
                    return False
                if n not in allowed_nums:
                    return False
        return True
    if _CN_QUANTITY.search(_CN_IDIOMS.sub("", text)) or re.search(r"[百千]分之", text):
        return False
    tag = selected.get("tag")
    if tag and not tag.isalpha():
        text = re.sub(rf"(?<![A-Za-z0-9]){tag}(?![A-Za-z0-9])", "", text)
    # "地形未知" in one clause cannot excuse "敌方有17个师" in another.
    for clause in _CLAUSE_BREAK.split(text):
        if kind == "advice" and not _OBSERVED.search(clause):
            clause = _EXAMPLE.sub("", clause)
        combat = _COMBAT.search(clause)
        if combat and _NUMBER.search(clause):
            return False
        if combat and not _UNCERTAIN.search(clause):
            if kind == "fact" or _NUMBER.search(clause):
                return False
            if not (_HYPOTHESIS.search(clause) or _ACTION.search(clause, 0, combat.start())):
                return False
        percentages, counts = [], []
        for token in _NUMBER.finditer(clause):
            number = Decimal(token[1].replace(" ", "").replace("−", "-"))
            if (number, token[2] or "") not in allowed:
                return False
            if token[2] == "%":
                percentages.append(number)
            else:
                counts.append(number)
        if counts and percentages:
            return False
        if counts and re.search(r"\d\s*个?人", clause) and not re.search("人力|兵员", clause):
            return False
        if percentages and not counts and _COUNT_TERM.search(clause):
            return False
        if counts and not percentages and _PERCENT_TERM.search(clause) and not re.search(r"师数|\d+\s*个?师", clause):
            return False
        if percentages and re.search(r"燃料(?:短缺|缺口|消耗|日耗|增长)|增长率|增长了|提高了|降低了|下降了|减少了|增加了|加了|减了|上升了|回升了", clause):
            return False
        if counts and re.search(r"\d\s*(?:天|年|月|小时|周|吨|倍|架|辆|艘|公里|个百分点)", clause):
            return False
        if percentages and not _named_percentages(clause, percentages, selected):
            return False
        if counts and not _named_counts(clause, counts, selected):
            return False
    return True


def _plain_rows(content, key, selected, allowed, *, full_intel=False):
    rows = [(icon, text) for icon, text in _plain_fallback(content, key)
            if not private_text(text) and _grounded(text, "advice", selected, allowed, full_intel=full_intel)]
    return compact(rows, max_lines=MAX_LINES)


def validate(content, selected, facts, key, *, full_intel=False):
    """Validate structure, privacy and markup with tolerant JSON extraction and safe fallback."""
    rows, dirty = _extract_rows(content)
    rewrite = dirty or not 1 <= len(rows) <= MAX_LINES
    allowed = set(_measurements(selected))
    result = []
    for row in rows:
        if isinstance(row, str):
            rewrite = True
            raw, icon_raw, kind = row, "army", "advice"
        elif isinstance(row, dict):
            if row.keys() != {"icon", "kind", "text"}:
                rewrite = True
            if "kind" in row and row["kind"] not in ("fact", "advice"):
                rewrite = True
                continue
            kind = row.get("kind", "advice")
            icon_raw = row.get("icon", "army")
            raw = row.get("text")
            if not isinstance(icon_raw, str) or not isinstance(raw, str):
                rewrite = True
                continue
        else:
            rewrite = True
            continue
        if private_text(raw) or (key and key in raw):
            rewrite = True
            continue
        text = clean(raw)
        if not re.search(r"[\u3400-\u9fff]", text) or (key and key in text):
            rewrite = True
            continue
        if private_text(text) or not _grounded(text, kind, selected, allowed, full_intel=full_intel):
            rewrite = True
            continue
        icon = _icon(icon_raw, facts)
        result.append((icon or "army", text, kind))
        if len(result) == MAX_LINES:
            break
    if not result and not rows and '"lines"' not in content:
        fallback = _plain_rows(content, key, selected, allowed, full_intel=full_intel)
        if fallback:
            return fallback, True
        rewrite = True
    return _ordered(result), rewrite


def _ordered(result):
    """A model verdict leads; evidence follows it, then the numbered steps and the rest in their original order."""
    if not any(re.match(r"^结论[:：]", text) for _, text, _ in result):
        return compact([(icon, text) for icon, text, _ in result], max_lines=MAX_LINES)
    verdict, evidence, steps = [], [], []
    for icon, text, kind in result:
        if re.match(r"^结论[:：]", text):
            verdict.append((icon, text))
        elif re.match(r"^(?:依据|现状)[:：]", text):
            evidence.append((icon, text))
        elif kind == "fact" and not re.match(r"^\d+[.、)]", text):
            evidence.append((icon, "依据：" + text))
        else:
            steps.append((icon, text))
    return compact(verdict + evidence + steps, max_lines=MAX_LINES)
