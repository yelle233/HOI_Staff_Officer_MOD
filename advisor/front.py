"""Local plan geometry. Neither a drawn line nor a division marker proves control."""

from contextlib import ExitStack
from functools import cached_property
import os
from pathlib import Path
import re
import struct

from .answer import compact
from .copilot.clausewitz import Block, parse
from .copilot.errors import CopilotError


_TERRAIN = {
    "plains": "平原", "hills": "丘陵", "mountain": "山地", "mountains": "山地",
    "forest": "森林", "jungle": "丛林", "marsh": "沼泽", "urban": "城市", "desert": "沙漠",
}
_RUN = re.compile(rb"(...)\1*+", re.S)  # Entire BGR pixels, including byte 0x0a.
_RIVER = re.compile(rb"[\x03-\x0b]")  # River body indices, not sources, junctions or background.


def _impassable(states):
    """An absent optional directory is fine; never use a partial exclusion list."""
    if states.parent.is_symlink() or states.is_symlink():
        raise ValueError
    try:
        files = os.scandir(states)
    except FileNotFoundError:
        return set()
    blocked = set()
    budget = 32 << 20
    with files:
        for i, entry in enumerate(files):
            if i >= 4096:
                raise ValueError
            if not entry.name.lower().endswith(".txt"):
                continue
            if not entry.is_file(follow_symlinks=False):
                raise ValueError
            limit = min(256 << 10, budget)
            with open(entry.path, "rb") as stream:
                data = stream.read(limit + 1)
            if len(data) > limit or b"\0" in data:
                raise ValueError
            budget -= len(data)
            if b"impassable" not in data.lower():
                continue
            document = parse(data.decode("utf-8-sig").lower())
            state = document.block("state")
            if not state or _one(document, "state") is not state or "impassable" in state.bare():
                raise ValueError
            flag = _one(state, "impassable")
            if not state.values("impassable") or flag == "no":
                continue
            provinces = _provinces(state)
            if flag != "yes" or not provinces:
                raise ValueError
            blocked.update(provinces)
    return blocked


def _definitions(path, blocked):
    colors, terrain = {}, {}
    seen = set()
    with path.open(encoding="utf-8-sig") as stream:
        if path.stat().st_size > 4 << 20:
            raise ValueError
        for i, line in enumerate(stream):
            if i > 65536 or len(line) > 512:
                raise ValueError
            if not line.strip() or line.startswith("#"):
                continue
            fields = [s.strip() for s in line.lower().split(";")]
            p, r, g, b = map(int, fields[:4])
            color = bytes((b, g, r))
            if not 0 <= p <= 65535 or p in seen or color in colors or len(fields) < 7:
                raise ValueError
            seen.add(p)
            colors[color] = None
            if (p and p not in blocked and fields[4] == "land" and fields[6] in _TERRAIN
                    and "impassable" not in fields):
                colors[color] = p
                terrain[p] = _TERRAIN[fields[6]]
    return colors, terrain


class _Bitmap:
    """Read only the requested logical scanline; the two files can have opposite signs."""

    def __init__(self, stream, bits):
        self.stream = stream
        magic, size, offset, dib, w, h, planes, depth, compression, used = struct.unpack(
            "<2sI4xIIiiHHI12xI4x", stream.read(54))
        palette = (used or 256) if bits == 8 else 0
        stride = (w * (bits // 8) + 3) & ~3
        if (magic != b"BM" or dib not in (40, 52, 56, 108, 124) or planes != 1
                or depth != bits or compression or not 0 < w <= 16384 or not 0 < abs(h) <= 16384
                or w * abs(h) > 32 << 20 or palette > 256 or offset < 14 + dib + 4 * palette
                or not offset + stride * abs(h) <= size <= 100 << 20 or size > stream.seek(0, 2)):
            raise ValueError
        self.shape = w, abs(h)
        self.offset = offset if h < 0 else offset + stride * (h - 1)
        self.step = stride if h < 0 else -stride
        self.length = w * (bits // 8)

    def row(self, y):
        self.stream.seek(self.offset + y * self.step)
        data = self.stream.read(self.length)
        if len(data) != self.length:
            raise ValueError
        return data


def _geography(root):
    blocked = _impassable(root.parent / "history" / "states")
    colors, terrain = _definitions(root / "definition.csv", blocked)
    edges, rivers = {}, set()
    previous = []
    runs = links = 0
    with ExitStack() as files:
        provinces = _Bitmap(files.enter_context((root / "provinces.bmp").open("rb")), 24)
        try:
            water = _Bitmap(files.enter_context((root / "rivers.bmp").open("rb")), 8)
            if water.shape != provinces.shape:
                water = None
        except (OSError, ValueError, struct.error):
            water = None
        for y in range(provinces.shape[1]):
            row = []
            river = water.row(y) if water else None
            for run in _RUN.finditer(provinces.row(y)):
                runs += 1
                if runs > 3_000_000 or links > 300_000:
                    raise ValueError
                p = colors.get(run[1])
                x, end = run.start() // 3, run.end() // 3
                if p:
                    # Only shared sides count. No diagonal, padding or wrap-around edges.
                    adjacent = edges.setdefault(p, set())
                    above = set(previous[x:end])
                    if x:
                        above.add(row[-1])
                    for q in above:
                        if q and q != p and q not in adjacent:
                            adjacent.add(q)
                            edges[q].add(p)
                            links += 1
                    if river and _RIVER.search(river, x, end):
                        rivers.add(p)
                row.extend([p] * (end - x))
            previous = row
    return terrain, edges, rivers, blocked


def _neck(graph, markers):
    """Iterative low-link DFS. A cut must separate markers on both sides, not just plan tips."""
    root = min(markers)
    entered, low = {root: 0}, {root: 0}
    count = {p: int(p in markers) for p in graph}
    stack = [(root, iter(graph[root]))]
    best = (0, 0)
    while stack:
        p, neighbors = stack[-1]
        q = next(neighbors, None)
        if q is None:
            stack.pop()
            if not stack:
                break
            parent = stack[-1][0]
            count[parent] += count[p]
            low[parent] = min(low[parent], low[p])
            if low[p] >= entered[parent]:
                other = len(markers) - count[p] - int(parent in markers)
                best = max(best, (min(count[p], other), -parent))
        elif q not in entered:
            entered[q] = low[q] = len(entered)
            stack.append((q, iter(graph[q])))
        elif len(stack) == 1 or q != stack[-2][0]:
            low[p] = min(low[p], entered[q])
    connected = len(entered) == len(graph)
    return connected, -best[1] if connected and best[0] else None


def _one(block, *keys):
    if isinstance(block, Block):
        entries = [e for e in block.entries() if e.key in keys]
        if len(entries) == 1 and entries[0].operator == "=":
            return entries[0].value


def _own(b, tag):
    return isinstance(b, Block) and all(not b.values(k) or (tag and _one(b, k) == tag)
                                        for k in ("country", "owner"))


def _blocks(block, key, tag):
    if _own(block, tag):
        for e in block.entries():
            if e.key == key and e.operator == "=" and _own(e.value, tag):
                yield e.value


def _ref(block, key, tag):
    ref = _one(block, key)
    if not _own(ref, tag):
        return None
    kind, number = _one(ref, "type"), _one(ref, "id")
    if type(kind) is int and type(number) is int and 0 < kind < 2**32 and 0 <= number < 2**32:
        return kind, number


def _provinces(record):
    provinces = _one(record, "provinces")
    entries = provinces.entries() if isinstance(provinces, Block) else []
    if all(e.key is None and type(e.value) is int and 0 < e.value <= 65535 for e in entries):
        return {e.value for e in entries}
    return set()


def _assigned(country, theatres, theatre, front_id, tag):
    members = {}
    for current in theatres:
        for group in _blocks(current, "orders_group", tag):
            units = {_ref(m, "unit", tag) for m in _blocks(group, "member", tag)}
            roots = {_ref(order, "root_front", tag) for order in _blocks(group, "order_instance", tag)
                     if not order.values("virtual_creator")
                     and (not order.values("virtual_order") or _one(order, "virtual_order") == "no")}
            selected = current is theatre and roots - {None} == {front_id}
            # Repetitions inside one group are harmless. Two groups, even across theatres, aren't.
            for unit in units:
                if unit:
                    members[unit] = selected and unit not in members
    if not any(members.values()):
        return []
    matched = {}
    for division in _blocks(_one(country, "units"), "division", tag):
        ref = _ref(division, "id", tag)
        if members.get(ref):
            matched[ref] = division if ref not in matched else None
    return [d for d in matched.values() if d is not None]


def _readings(divisions):
    locations, supply, org = set(), [], []
    for division in divisions:
        p = _one(division, "location")
        if type(p) is int and 0 < p <= 65535:
            locations.add(p)
        have, cap = _one(division, "army_current_supply_ratio"), _one(division, "max_supply")
        if type(have) in (int, float) and type(cap) in (int, float) and 0 <= have <= cap <= 1e12 and cap > 0:
            supply.append(have / cap)
        value = _one(division, "organisation", "organization")
        if type(value) in (int, float) and 0 <= value <= 1e12:
            org.append(value)
    supplies = "补给未知，请查补给中心和铁路"
    if supply:
        low = sum(s < 0.5 for s in supply)
        minimum = f"{100 * min(supply):g}%"
        if low and minimum == "50%":
            minimum = "<50%"
        supplies = f"补给样本{low}/{len(supply)}低于50%，最低{minimum}"
    organisation = f"最低组织度{min(org):g}" if org else "组织度未知"
    return locations, [("supply", supplies), ("organisation", organisation + "；控制未知，非命令")]


def _inspect(geography, plan, locations, sources):
    check = "对照师位置，查两翼和备用退路能否通行"
    if not plan or not locations:
        return "计划或师位置不足，无法判断", check
    if not geography:
        return "地图不可用，无法判断", check
    terrain, edges, rivers, blocked = geography
    if not plan.isdisjoint(blocked):
        sources.append(("army", "依据：本机州定义中的不可通行标记"))
        return "沿线有不可通行标记，无法判断", check
    sources.append(("army", "依据：本机省份地形和陆地像素相邻关系"))
    if not plan <= edges.keys():
        return "陆地资料不全，无法判断", check
    markers = {p for p in locations if p in plan or not plan.isdisjoint(edges.get(p, ()))}
    if not markers:
        return "沿线师位置不足，无法判断", check
    local = markers | plan
    graph = {p: edges[p] & local for p in local}
    connected, neck = _neck(graph, markers)
    if not connected or len(markers) < 2 or len(graph) < 3:
        summary = "无法判断，请核查退路"
    elif neck:
        summary = f"省{neck}为瓶颈候选，查退路"
    else:
        summary = "未见单点瓶颈，仍需查退路"
    p = neck or min(markers)
    detail = f"省{p}{terrain[p]}，请查侧翼接应和通行条件"
    if p in rivers or not rivers.isdisjoint(graph[p]):
        detail = f"省{p}{terrain[p]}，附近有河流像素，未确认渡河"
        sources.append(("army", "依据：本机该省或沿线相邻省的河流像素"))
    return summary, detail


_TOPIC = re.compile(r"战线.{0,6}部署|部署.{0,6}战线|突出部|包围圈|合围|侧翼|退路")
_NUMBER = re.compile(r"战线[:：#]?(\d+)|((?<!\d)\d++|(?<=第)[一二三四五六七八九十]++)(?:条|号)?战线")
_CHECKS = [("army", "无法定位本国战线，请核对计划和编入师"),
           ("army", "对照师位置，检查两翼和备用退路"),
           ("supply", "打开补给地图，检查补给中心及铁路")]


class Front:
    def __init__(self, game_dir: Path):
        self.game_dir = game_dir

    @cached_property
    def _map(self):
        try:
            return _geography(self.game_dir / "map")
        except (OSError, ValueError, struct.error, CopilotError):
            return None

    def answer(self, question: str, country: Block | None, *, tag=None) -> tuple[
            list[tuple[str, str]], list[tuple[str, str]]] | None:
        question = re.sub(r"\s+", "", question)
        choices = [a or b for a, b in _NUMBER.findall(question)]
        if not choices and not _TOPIC.search(question):
            return None
        try:
            # A nested country block at the root is a separate scope, not an owner flag.
            if country and not _own(country, tag):
                if country.values("owner") or any(not isinstance(v, Block) for v in country.values("country")):
                    return compact(_CHECKS), []
            theatres = list(_blocks(_one(country, "theatres"), "theatre", tag))
            fronts = [(t, f, ref) for t in theatres for f in _blocks(t, "front", tag)
                      if (ref := _ref(f, "id", tag))]
            if not fronts:
                return compact(_CHECKS), []
            sources = [("army", "依据：本国计划战线，按本次读取顺序编号")]
            number = 1 if len(fronts) == 1 and not choices else 0
            if len(choices) == 1:
                value = choices[0]
                if value.isdecimal() and len(value) <= 7:
                    number = int(value)
                elif len(value) == 1:
                    number = "一二三四五六七八九十".index(value) + 1
            if not 1 <= number <= len(fronts):
                return compact([("army", f"本国有{len(fronts)}条战线，请按编号选择"),
                                ("army", "例如：战线1的侧翼如何？")]), sources
            theatre, front, ref = fronts[number - 1]
            if sum(r == ref for _, _, r in fronts) != 1:
                return compact(_CHECKS), sources
            plan = _provinces(front)
            divisions = _assigned(country, theatres, theatre, ref, tag)
            if divisions:
                sources.append(("army", "依据：本国编入师位置和战备（字段待核实）"))
            locations, readiness = _readings(divisions)
        except CopilotError:
            return compact(_CHECKS), []
        geography = self._map if plan and locations else None
        summary, detail = _inspect(geography, plan, locations, sources)
        return compact([("army", f"战线{number}：{summary}"), ("army", detail)] + readiness), sources
