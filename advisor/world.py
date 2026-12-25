"""Full-game read-only world intelligence for 随军参谋 (all countries, states, straits, and mechanics).

Only invoked when the user has enabled `full_intel` (default ON) in backend settings.
"""

from collections import Counter
import math
import re
import threading
import time
from pathlib import Path

from .answer import clean, private_text
from .copilot.clausewitz import Block, parse
from .copilot.errors import CopilotError
from .facts import TAG, _number, game_date

_LOC_ENTRY = re.compile(r'^\s*([A-Za-z0-9_]+):\d*\s*"([^"]{1,96})"', re.M)
_LOC_COLOR = re.compile(r"§[A-Za-z0-9!]|\\n")
_MARKUP = '$[]§£@"\\'

_RESOURCE_CN = {
    "steel": "钢",
    "oil": "油",
    "rubber": "橡胶",
    "aluminium": "铝",
    "tungsten": "钨",
    "chromium": "铬",
    "coal": "煤",
}
_RESOURCE_QUERY = {
    "钢": "steel", "钢铁": "steel",
    "油": "oil", "石油": "oil", "燃油": "oil", "燃料": "oil",
    "橡胶": "rubber",
    "铝": "aluminium",
    "钨": "tungsten",
    "铬": "chromium",
    "煤": "coal", "煤炭": "coal",
}
_IDEOLOGY_CN = {
    "fascism": "法西斯",
    "democratic": "民主",
    "communism": "共产",
    "neutrality": "中立",
}
_LAW_CN = {
    "civilian_economy": "民用经济",
    "low_economic_mobilisation": "前期动员",
    "partial_economic_mobilisation": "部分动员",
    "war_economy": "战时经济",
    "tot_economic_mobilisation": "总动员",
    "free_trade": "自由贸易",
    "export_focus": "鼓励出口",
    "limited_exports": "有限出口",
    "closed_economy": "封闭经济",
    "disarmed_nation": "非武装国家",
    "volunteer_only": "志愿兵役",
    "limited_conscription": "有限征兵",
    "extensive_conscription": "广泛征兵",
    "service_by_requirement": "按需服役",
    "all_adults_serve": "全民皆兵",
    "scraping_the_barrel": "刮地皮",
}

_COUNTRY_ALIASES = (
    ("德三", "GER"), ("德国", "GER"), ("纳粹德国", "GER"), ("第三帝国", "GER"), ("德意志", "GER"),
    ("苏联", "SOV"), ("毛子", "SOV"), ("苏维埃", "SOV"), ("苏俄", "SOV"),
    ("英国", "ENG"), ("大英", "ENG"), ("英帝国", "ENG"), ("不列颠", "ENG"),
    ("法国", "FRA"), ("法兰西", "FRA"),
    ("意大利", "ITA"), ("意呆", "ITA"),
    ("美国", "USA"), ("美帝", "USA"), ("美利坚", "USA"),
    ("日本", "JAP"), ("鬼子", "JAP"),
    ("民国", "CHI"), ("国军", "CHI"), ("国民党", "CHI"), ("常凯申", "CHI"),
    ("共军", "PRC"), ("延安", "PRC"), ("太祖", "PRC"),
    ("荷兰", "HOL"), ("荷属东印度", "INS"), ("东印度", "INS"), ("印尼", "INS"),
    ("马来亚", "MAL"), ("马来西亚", "MAL"), ("新加坡", "MAL"),
    ("印度", "RAJ"), ("英属印度", "RAJ"),
    ("波兰", "POL"), ("西班牙", "SPR"), ("土耳其", "TUR"), ("土鸡", "TUR"),
    ("瑞典", "SWE"), ("芬兰", "FIN"), ("挪威", "NOR"), ("丹麦", "DEN"),
    ("罗马尼亚", "ROM"), ("匈牙利", "HUN"), ("保加利亚", "BUL"),
    ("希腊", "GRE"), ("南斯拉夫", "YUG"), ("捷克", "CZE"), ("捷克斯洛伐克", "CZE"),
    ("奥地利", "AUS"), ("比利时", "BEL"), ("卢森堡", "LUX"),
    ("葡萄牙", "POR"), ("瑞士", "SWI"), ("爱尔兰", "IRE"),
    ("伊朗", "PER"), ("伊拉克", "IRQ"), ("沙特", "SAU"), ("阿富汗", "AFG"), ("埃及", "EGY"),
    ("巴西", "BRA"), ("阿根廷", "ARG"), ("墨西哥", "MEX"),
    ("加拿大", "CAN"), ("澳大利亚", "AST"), ("澳洲", "AST"), ("新西兰", "NZL"), ("南非", "SAF"),
    ("满洲", "MAN"), ("满洲国", "MAN"), ("伪满", "MAN"), ("蒙疆", "MEN"),
    ("暹罗", "SIA"), ("泰国", "SIA"), ("菲律宾", "PHI"), ("埃塞俄比亚", "ETH"),
)

_STRAIT_CN = {
    "SUEZ_CANAL": "苏伊士运河",
    "GIBRALTAR_STRAIT": "直布罗陀海峡",
    "DANISH_BELTS_STRAIT": "丹麦海峡",
    "BOSPHORUS_STRAIT": "博斯普鲁斯海峡",
    "DARDANELLES_STRAIT": "达达尼尔海峡",
    "PANAMA_CANAL": "巴拿马运河",
    "KIEL_CANAL": "基尔运河",
    "HORMUZ_STRAIT": "霍尔木兹海峡",
    "OTRANTO_STRAIT": "奥特朗托海峡",
    "MAGELLAN_STRAIT": "麦哲伦海峡",
}

_DEFAULT_STRAIT_RULES = (
    {
        "name": "SUEZ_CANAL",
        "required_provinces": (12049, 1155, 4073, 9947),
        "contested": {"army": False, "navy": False, "submarine": False, "trade": False},
        "enemy": {"army": False, "navy": False, "submarine": False, "trade": False},
        "friend": {"army": True, "navy": True, "submarine": True, "trade": True},
        "neutral": {"army": True, "navy": True, "submarine": True, "trade": True},
        "disabled_flags": ("SUEZ_CANAL_BLOCKED", "SUEZ_CANAL_BLOCKED_FOR_COUNTRY", "SUEZ_SANCTIONS_FLAG"),
    },
    {
        "name": "GIBRALTAR_STRAIT",
        "required_provinces": (4135, 9945),
        "contested": {"army": False, "navy": False, "submarine": True, "trade": False},
        "enemy": {"army": False, "navy": False, "submarine": True, "trade": False},
        "friend": {"army": True, "navy": True, "submarine": True, "trade": True},
        "neutral": {"army": True, "navy": True, "submarine": True, "trade": True},
        "disabled_flags": (),
    },
    {
        "name": "DANISH_BELTS_STRAIT",
        "required_provinces": (6287, 6364),
        "contested": {"army": False, "navy": False, "submarine": True, "trade": False},
        "enemy": {"army": False, "navy": False, "submarine": False, "trade": False},
        "friend": {"army": True, "navy": True, "submarine": True, "trade": True},
        "neutral": {"army": True, "navy": True, "submarine": True, "trade": True},
        "disabled_flags": (),
    },
    {
        "name": "BOSPHORUS_STRAIT",
        "required_provinces": (9833, 11829),
        "contested": {"army": False, "navy": False, "submarine": False, "trade": False},
        "enemy": {"army": False, "navy": False, "submarine": False, "trade": False},
        "friend": {"army": True, "navy": True, "submarine": True, "trade": True},
        "neutral": {"army": True, "navy": True, "submarine": True, "trade": True},
        "disabled_flags": (),
    },
    {
        "name": "DARDANELLES_STRAIT",
        "required_provinces": (849, 6864),
        "contested": {"army": False, "navy": False, "submarine": False, "trade": False},
        "enemy": {"army": False, "navy": False, "submarine": False, "trade": False},
        "friend": {"army": True, "navy": True, "submarine": True, "trade": True},
        "neutral": {"army": True, "navy": True, "submarine": True, "trade": True},
        "disabled_flags": (),
    },
    {
        "name": "PANAMA_CANAL",
        "required_provinces": (7617,),
        "contested": {"army": False, "navy": False, "submarine": False, "trade": False},
        "enemy": {"army": False, "navy": False, "submarine": False, "trade": False},
        "friend": {"army": True, "navy": True, "submarine": True, "trade": True},
        "neutral": {"army": True, "navy": True, "submarine": True, "trade": True},
        "disabled_flags": ("PANAMA_CANAL_BLOCKED",),
    },
    {
        "name": "KIEL_CANAL",
        "required_provinces": (6389, 317),
        "contested": {"army": False, "navy": False, "submarine": False, "trade": False},
        "enemy": {"army": False, "navy": False, "submarine": False, "trade": False},
        "friend": {"army": True, "navy": True, "submarine": True, "trade": True},
        "neutral": {"army": True, "navy": True, "submarine": True, "trade": True},
        "disabled_flags": ("KIEL_CANAL_BLOCKED",),
    },
    {
        "name": "HORMUZ_STRAIT",
        "required_provinces": (7982, 10885),
        "contested": {"army": False, "navy": False, "submarine": True, "trade": False},
        "enemy": {"army": False, "navy": False, "submarine": True, "trade": False},
        "friend": {"army": True, "navy": True, "submarine": True, "trade": True},
        "neutral": {"army": True, "navy": True, "submarine": True, "trade": True},
        "disabled_flags": (),
    },
    {
        "name": "OTRANTO_STRAIT",
        "required_provinces": (9914, 11837),
        "contested": {"army": False, "navy": False, "submarine": True, "trade": False},
        "enemy": {"army": False, "navy": False, "submarine": True, "trade": False},
        "friend": {"army": True, "navy": True, "submarine": True, "trade": True},
        "neutral": {"army": True, "navy": True, "submarine": True, "trade": True},
        "disabled_flags": (),
    },
)

_STATUS_CN = {
    "disabled": "已封锁/炸毁",
    "contested": "争夺中",
    "enemy": "敌方控制",
    "friend": "友方控制",
    "neutral": "中立控制",
}

_TRADE_RE = re.compile(r"贸易|资源|进口|买不到|买不了|购入|购买|海峡|运河|封锁|禁运|运输船|航线|断航|护航|钢铁|橡胶|石油|煤炭|铝|钨|铬")
_WORLD_RE = re.compile(r"全球|世界|局势|态势|各国|全图|阵营|大战|最强|排名|对比|敌国|敌军|对手|列强|紧张度|全面分析|全局|体检")
_STATE_RE = re.compile(r"地区|省份|地块|占领|控制|归属|抵抗|顺从|殖民地|工厂分布|哪[里个]产|谁控制|资源分布|要塞|港口|机场|海峡|运河|贸易|橡胶|石油|钢|铝|钨|铬|煤")
_COMBAT_RE = re.compile(r"战斗|进攻|推进|打不过|打不动|前线|战线|伤亡|损失|包围|战况|红泡|绿泡|泡泡")
_AIR_RE = re.compile(r"空军|制空|飞机|战斗机|轰炸机|空战|雷达|空域|空优")
_SUPPLY_RE = re.compile(r"补给|后勤|铁路|港口|补给中心|断补|断供|火车|卡车")
_WEATHER_RE = re.compile(r"天气|泥泞|严寒|季节|下雪|下雨|风暴|寒冬")
_BOP_RE = re.compile(r"权力平衡|平衡槽|派系平衡")
_RAID_RE = re.compile(r"突袭|核弹|核武|渗透|战略打击")
_DOCTRINE_RE = re.compile(r"学说|陆战学说|海战学说|空战学说")
_PEACE_RE = re.compile(r"和谈|和平会议|割地|战后|吞并|傀儡")
_EQUIP_RE = re.compile(r"装备|型号|变体|库存|缺口|产线|军工|船坞")
_TEMPLATE_RE = re.compile(r"编制|模板|师|宽度|\bwidth\b|配比|营连")
_WAR_COMPARE_RE = re.compile(r"能打|打不打|能不能打|早战|宣战|进攻|对比|打得过|胜算|实力|军力|开战|突袭|入侵|闪击|攻打")

_RAW_TAG_TOKEN = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{2})(?![A-Za-z0-9])")
_NON_COUNTRY_TOKENS = frozenset({"CAS", "NAV", "TAC", "STR", "SPA", "SPR", "MOD", "DLC", "API", "LLM", "PDF", "CSV", "FPS", "OCR", "PNG", "GUI", "RGB", "HEX", "UTF", "URL", "MIC", "MIO", "ORG", "DEF", "ATT", "MAN"})
_DATE_RE = re.compile(r"([12]\d{3})\.(\d{1,2})\.(\d{1,2})(?:\.(\d{1,2}))?")


def _safe_str(value, limit=32):
    if not isinstance(value, str):
        return ""
    text = _LOC_COLOR.sub("", value)
    text = "".join(c for c in text if c.isprintable() and c not in _MARKUP).strip()
    if not text or private_text(text):
        return ""
    return text[:limit]


def _num(value):
    return type(value) in (int, float) and math.isfinite(value) and -1e12 <= value <= 1e12


def _strip_ms(raw):
    if not isinstance(raw, str) or not raw:
        return ""
    _, sep, body = raw.partition("\x1f")
    return body if sep else raw


def _parse_block(text):
    if not isinstance(text, str) or not text or len(text) > 64 << 20:
        return None
    try:
        return parse(text.rstrip("\0"))
    except (CopilotError, ValueError, OverflowError):
        return None


def _parse_rule_perms(block):
    if not isinstance(block, Block):
        return {"army": True, "navy": True, "submarine": True, "trade": True}
    return {
        k: (block.get(k) != "no")
        for k in ("army", "navy", "submarine", "trade")
    }


def _collect_global_flags(block, out):
    if not isinstance(block, Block):
        return
    for entry in block.entries():
        if entry.key == "has_global_flag" and isinstance(entry.value, str):
            out.add(entry.value)
        elif isinstance(entry.value, Block):
            _collect_global_flags(entry.value, out)


def parse_adjacency_rules(text):
    """Parse HOI4 map/adjacency_rules.txt into structured strait/canal rules."""
    root = _parse_block(text)
    if root is None:
        return list(_DEFAULT_STRAIT_RULES)
    rules = []
    for block in root.blocks("adjacency_rule"):
        name = block.get("name")
        if not isinstance(name, str) or not name:
            continue
        req_block = block.block("required_provinces")
        provs = []
        if req_block is not None:
            for v in req_block.bare():
                if type(v) is int and v > 0:
                    provs.append(v)
        disabled = set()
        _collect_global_flags(block.block("is_disabled"), disabled)
        rules.append({
            "name": name,
            "required_provinces": tuple(provs),
            "contested": _parse_rule_perms(block.block("contested")),
            "enemy": _parse_rule_perms(block.block("enemy")),
            "friend": _parse_rule_perms(block.block("friend")),
            "neutral": _parse_rule_perms(block.block("neutral")),
            "disabled_flags": tuple(sorted(disabled)),
        })
    return rules or list(_DEFAULT_STRAIT_RULES)


class WorldAtlas:
    """Lazy loader for country names, state names, strategic region names, and strait/canal rules."""

    def __init__(self, game_dir):
        self.game_dir = Path(game_dir) if game_dir else None
        self._lock = threading.Lock()
        self._loaded = False
        self._countries = {}
        self._name_to_tag = {}
        self._states = {}
        self._regions = {}
        self._straits = list(_DEFAULT_STRAIT_RULES)

    def load(self):
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            countries = {}
            name_to_tag = {}
            states = {}
            regions = {}
            straits = list(_DEFAULT_STRAIT_RULES)
            if self.game_dir is not None:
                loc = self.game_dir / "localisation" / "simp_chinese"
                self._load_countries(loc / "countries_l_simp_chinese.yml", countries, name_to_tag)
                self._load_id_map(loc / "state_names_l_simp_chinese.yml", "STATE_", states)
                self._load_id_map(loc / "strategic_region_names_l_simp_chinese.yml", "STRATEGICREGION_", regions)
                adj_path = self.game_dir / "map" / "adjacency_rules.txt"
                try:
                    if adj_path.is_file():
                        straits = parse_adjacency_rules(adj_path.read_text(encoding="utf-8-sig", errors="replace"))
                except OSError:
                    pass
            for alias, tag in _COUNTRY_ALIASES:
                name_to_tag.setdefault(alias, tag)
            self._countries = countries
            self._name_to_tag = name_to_tag
            self._states = states
            self._regions = regions
            self._straits = straits
            self._loaded = True

    def _load_countries(self, path, countries, name_to_tag):
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            return
        for match in _LOC_ENTRY.finditer(text):
            key, val = match.group(1), match.group(2)
            cleaned = _safe_str(val, 20)
            if not cleaned:
                continue
            tag = None
            is_base = False
            if TAG.fullmatch(key):
                tag = key
                is_base = True
            else:
                for suf in ("_neutrality", "_democratic", "_fascism", "_communism"):
                    if key.endswith(suf):
                        base = key[:-len(suf)]
                        if TAG.fullmatch(base):
                            tag = base
                        break
            if not tag:
                continue
            if is_base or tag not in countries:
                countries[tag] = cleaned
            if len(cleaned) >= 2:
                name_to_tag.setdefault(cleaned, tag)

    def _load_id_map(self, path, prefix, target):
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            return
        plen = len(prefix)
        for match in _LOC_ENTRY.finditer(text):
            key, val = match.group(1), match.group(2)
            if not key.startswith(prefix):
                continue
            sid_text = key[plen:]
            if not sid_text.isdecimal():
                continue
            cleaned = _safe_str(val, 24)
            if cleaned:
                target[int(sid_text)] = cleaned

    def strait_rules(self):
        self.load()
        return self._straits

    def strait_province_ids(self):
        self.load()
        ids = set()
        for rule in self._straits:
            ids.update(rule["required_provinces"])
        return sorted(ids)

    def strait_name(self, name):
        return _STRAIT_CN.get(name, name)

    def country_name(self, tag):
        if not isinstance(tag, str) or not TAG.fullmatch(tag):
            return ""
        self.load()
        return self._countries.get(tag, tag)

    def state_name(self, sid):
        self.load()
        return self._states.get(sid, f"地区{sid}")

    def region_name(self, rid):
        self.load()
        return self._regions.get(rid, f"战略区{rid}")

    def resolve_mentioned_tags(self, question, known_tags=None):
        self.load()
        q = question or ""
        found_pos = {}
        masked = q

        def record(pos, tag):
            if known_tags is not None and tag not in known_tags:
                return
            if tag not in found_pos or pos < found_pos[tag]:
                found_pos[tag] = pos

        # Check built-in aliases first (longest first so "荷属东印度" wins over "印度").
        for alias, tag in sorted(_COUNTRY_ALIASES, key=lambda item: -len(item[0])):
            pos = masked.find(alias)
            if pos >= 0:
                record(pos, tag)
                masked = masked.replace(alias, "\x00" * len(alias))
        # Check localisation names (>= 2 chars).
        for name, tag in sorted(self._name_to_tag.items(), key=lambda item: -len(item[0])):
            if len(name) < 2 or name in ("王国", "帝国", "联邦", "公国", "联盟", "自由"):
                continue
            pos = masked.find(name)
            if pos >= 0:
                record(pos, tag)
                masked = masked.replace(name, "\x00" * len(name))
        # Check explicit 3-letter country TAGs.
        for m in _RAW_TAG_TOKEN.finditer(q):
            tag = m.group(1)
            if tag in _NON_COUNTRY_TOKENS and (known_tags is None or tag not in known_tags):
                continue
            if TAG.fullmatch(tag):
                record(m.start(), tag)
        return [tag for tag, _ in sorted(found_pos.items(), key=lambda item: item[1])][:8]

    def resolve_mentioned_states(self, question):
        self.load()
        q = question or ""
        hits = []
        for sid, name in self._states.items():
            if len(name) >= 2 and name in q and sid not in hits:
                hits.append(sid)
                if len(hits) >= 6:
                    break
        return hits


def parse_world_meta(text):
    root = _parse_block(text)
    meta = {
        "game_date": None,
        "game_year": None,
        "threat_pct": None,
        "global_flags": set(),
        "factions": [],
        "country_tags": [],
        "speed": None,
        "difficulty": None,
    }
    if root is None:
        return meta
    raw_date = root.get("date")
    if isinstance(raw_date, str):
        m = _DATE_RE.search(raw_date)
        if m:
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if 1 <= mo <= 12 and 1 <= d <= 31:
                meta["game_date"] = f"{y:04d}.{mo:02d}.{d:02d}"
                meta["game_year"] = y
    meta["speed"] = root.get("speed") if type(root.get("speed")) is int else None
    meta["difficulty"] = root.get("difficulty") if type(root.get("difficulty")) is int else None

    threat = root.block("threat")
    if threat is not None:
        for key in ("threat", "world_tension", "value", "current"):
            val = threat.get(key)
            if _num(val) and 0 <= val <= 100:
                meta["threat_pct"] = round(val * 100, 1) if val <= 1 else round(val, 1)
                break
        if meta["threat_pct"] is None:
            bare = [v for v in threat.bare() if _num(v) and 0 <= v <= 100]
            if len(bare) == 1:
                val = bare[0]
                meta["threat_pct"] = round(val * 100, 1) if val <= 1 else round(val, 1)

    flags = root.block("flags")
    if flags is not None:
        for entry in flags.entries():
            if isinstance(entry.key, str) and entry.key:
                meta["global_flags"].add(entry.key)
        for v in flags.bare():
            if isinstance(v, str) and v:
                meta["global_flags"].add(v)

    tags_block = root.block("country_tags")
    if tags_block is not None:
        seen = set()
        for v in tags_block.bare():
            if isinstance(v, str) and TAG.fullmatch(v) and v not in seen:
                meta["country_tags"].append(v)
                seen.add(v)

    factions_block = root.block("factions")
    if factions_block is not None:
        for fblock in factions_block.blocks("faction"):
            name = _safe_str(fblock.get("name") or fblock.get("id") or "", 24)
            leader = fblock.get("leader")
            if not (isinstance(leader, str) and TAG.fullmatch(leader)):
                leader = ""
            members = []
            mblock = fblock.block("members")
            if mblock is not None:
                for v in mblock.bare():
                    if isinstance(v, str) and TAG.fullmatch(v) and v not in members:
                        members.append(v)
            else:
                for v in fblock.values("members"):
                    if isinstance(v, str) and TAG.fullmatch(v) and v not in members:
                        members.append(v)
            if not leader and members:
                leader = members[0]
            if members or name:
                meta["factions"].append({
                    "name": name or (f"{leader}阵营" if leader else "阵营"),
                    "leader": leader,
                    "members": members,
                })
    return meta


def parse_provinces(text):
    root = _parse_block(text)
    out = {}
    if root is None:
        return out
    holder = root.block("provinces") or root
    for key, block in holder.children():
        if not key or not key.isdecimal():
            continue
        pid = int(key)
        ctrl = block.get("controller")
        vp = block.get("victory_points")
        out[pid] = {
            "controller": ctrl if isinstance(ctrl, str) and TAG.fullmatch(ctrl) else None,
            "victory_points": vp if _num(vp) and vp >= 0 else None,
        }
    return out


def _building_level(buildings_block, name):
    if not isinstance(buildings_block, Block):
        return 0
    total = 0
    for block in buildings_block.blocks(name):
        lvl = block.get("level")
        if _num(lvl) and lvl > 0:
            total += int(lvl)
    val = buildings_block.get(name)
    if _num(val) and val > 0:
        total += int(val)
    return total


def parse_states(text):
    """Parse states payload into per-state dicts and per-country aggregated stats."""
    root = _parse_block(text)
    states = {}
    agg = {}
    if root is None:
        return states, agg
    holder = root.block("states") or root
    for key, block in holder.children():
        if not key or not key.isdecimal():
            continue
        sid = int(key)
        owner = block.get("owner")
        ctrl = block.get("controller")
        owner = owner if isinstance(owner, str) and TAG.fullmatch(owner) else None
        ctrl = ctrl if isinstance(ctrl, str) and TAG.fullmatch(ctrl) else owner
        bldg = block.block("buildings")
        civ = _building_level(bldg, "industrial_complex")
        mil = _building_level(bldg, "arms_factory")
        docks = _building_level(bldg, "dockyard")
        infra = _building_level(bldg, "infrastructure")
        air_base = _building_level(bldg, "air_base")
        resources = {}
        res_block = block.block("resources")
        if res_block is not None:
            for e in res_block.entries():
                if e.key in _RESOURCE_CN and _num(e.value) and e.value > 0:
                    resources[e.key] = resources.get(e.key, 0) + e.value
        temp_res = block.block("temporary_resource_list")
        if temp_res is not None:
            for e in temp_res.entries():
                if e.key in _RESOURCE_CN and _num(e.value) and e.value > 0:
                    resources[e.key] = resources.get(e.key, 0) + e.value
        res_info = block.block("resistance")
        resistance = None
        compliance = None
        if res_info is not None:
            rv = res_info.get("resistance")
            cv = res_info.get("compliance")
            if _num(rv) and 0 <= rv <= 100:
                resistance = round(rv * 100, 1) if rv <= 1 else round(rv, 1)
            if _num(cv) and 0 <= cv <= 100:
                compliance = round(cv * 100, 1) if cv <= 1 else round(cv, 1)
        states[sid] = {
            "id": sid,
            "owner": owner,
            "controller": ctrl,
            "civ": civ,
            "mil": mil,
            "docks": docks,
            "infra": infra,
            "air_base": air_base,
            "resources": resources,
            "resistance": resistance,
            "compliance": compliance,
            "demilitarized": block.get("demilitarized") == "yes",
        }
        if owner:
            oa = agg.setdefault(owner, {"owned": 0, "controlled": 0, "civ": 0, "mil": 0, "docks": 0, "resources": Counter(), "occupied_lost": Counter(), "occupying": Counter()})
            oa["owned"] += 1
            if ctrl and ctrl != owner:
                oa["occupied_lost"][ctrl] += 1
        if ctrl:
            ca = agg.setdefault(ctrl, {"owned": 0, "controlled": 0, "civ": 0, "mil": 0, "docks": 0, "resources": Counter(), "occupied_lost": Counter(), "occupying": Counter()})
            ca["controlled"] += 1
            ca["civ"] += civ
            ca["mil"] += mil
            ca["docks"] += docks
            for rname, amt in resources.items():
                ca["resources"][rname] += amt
            if owner and owner != ctrl:
                ca["occupying"][owner] += 1
    return states, agg


def parse_own_relations(own_country, player, factions=()):
    """Extract own bilateral diplomatic relations (wars, allies, trade, embargo, wargoals, incoming threats)."""
    rel = {
        "wars": set(),
        "allies": set(),
        "embargoes": set(),
        "guarantees": set(),
        "puppets": set(),
        "wargoals": set(),
        "incoming_wargoals": set(),
        "trades": {},
        "attitudes": {},
    }
    if player:
        for fac in factions or ():
            members = fac.get("members") or ()
            if player in members:
                for m in members:
                    if m != player:
                        rel["allies"].add(m)
    if own_country is None or not player:
        return rel
    for holder_key in ("diplomacy", "relations", "active_wars"):
        holder = own_country.block(holder_key)
        if holder is None:
            continue
        sub = holder.block("active_relations") or holder
        for key, child in sub.children():
            if not key or not TAG.fullmatch(key) or key == player:
                continue
            if child.get("war") == "yes" or child.get("at_war") == "yes":
                rel["wars"].add(key)
            if child.get("military_access") == "yes" or child.get("ally") == "yes" or child.get("in_faction") == "yes":
                rel["allies"].add(key)
            if child.get("embargo") == "yes" or child.get("embargoed") == "yes":
                rel["embargoes"].add(key)
            if child.get("guarantee") == "yes" or child.get("is_guaranteeing") == "yes":
                rel["guarantees"].add(key)
            if child.get("puppet") == "yes" or child.get("subject") == "yes":
                rel["puppets"].add(key)
            if (child.get("is_wargoal") == "yes" or child.get("has_wargoal") == "yes"
                    or child.block("justifying_wargoal") is not None
                    or child.block("justify_war_goal") is not None
                    or child.block("wargoal") is not None):
                rel["wargoals"].add(key)
            att = child.get("attitude")
            if isinstance(att, str) and att:
                rel["attitudes"][key] = att
                if att == "attitude_hostile" and child.get("war") != "yes":
                    rel["incoming_wargoals"]  # kept separate; only explicit wargoals mark threats
            trade = child.block("trade")
            if trade is not None:
                tmap = {}
                for e in trade.entries():
                    if e.key in _RESOURCE_CN and _num(e.value) and e.value > 0:
                        tmap[e.key] = round(e.value, 1)
                if tmap:
                    rel["trades"][key] = tmap
    incoming = own_country.block("incoming_diplomatic_action")
    if incoming is not None:
        for entry in incoming.entries():
            if not isinstance(entry.value, Block):
                continue
            blk = entry.value
            sender = blk.get("from") or blk.get("sender") or blk.get("country") or blk.get("tag")
            kind = str(blk.get("type") or blk.get("action") or entry.key or "").lower()
            if isinstance(sender, str) and TAG.fullmatch(sender) and sender != player:
                if "wargoal" in kind or "justify" in kind or "war" in kind:
                    rel["incoming_wargoals"].add(sender)
                elif "embargo" in kind:
                    rel["embargoes"].add(sender)
    return rel


def evaluate_straits(rules, provinces_map, global_flags, player, relations, atlas):
    """Evaluate every HOI4 strait/canal passability rule against live province control and flags."""
    wars = relations.get("wars", set())
    allies = relations.get("allies", set())
    results = []
    for rule in rules:
        name = rule["name"]
        label = atlas.strait_name(name)
        provs = rule["required_provinces"]
        disabled_hit = [f for f in rule.get("disabled_flags", ()) if f in global_flags]
        controllers = {}
        for pid in provs:
            info = provinces_map.get(pid)
            if info and info.get("controller"):
                controllers[pid] = info["controller"]
        if disabled_hit:
            status = "disabled"
            perms = {"army": False, "navy": False, "submarine": False, "trade": False}
        elif not controllers:
            continue
        else:
            unique_ctrls = set(controllers.values())
            has_enemy = any(t in wars for t in unique_ctrls)
            has_friend = any(t == player or t in allies for t in unique_ctrls)
            if has_enemy and has_friend:
                status = "contested"
            elif has_enemy:
                status = "enemy"
            elif has_friend:
                status = "friend"
            else:
                status = "neutral"
            perms = dict(rule.get(status, {"army": True, "navy": True, "submarine": True, "trade": True}))
        ctrl_desc = "/".join(
            f"{atlas.country_name(t)}({t})" for t in sorted(set(controllers.values()))
        )
        blocked_modes = []
        if not perms["trade"]:
            blocked_modes.append("禁贸易")
        if not perms["navy"]:
            blocked_modes.append("禁水面舰")
        if not perms["submarine"] and perms["navy"] is False:
            blocked_modes.append("禁潜艇")
        if not perms["army"]:
            blocked_modes.append("禁陆军")
        mode_text = "、".join(blocked_modes) if blocked_modes else "可通行"
        prov_text = f"省{','.join(str(p) for p in sorted(controllers))}" if controllers else ""
        summary = f"{label}: {_STATUS_CN[status]}({ctrl_desc or '未知'})->{mode_text}"
        if disabled_hit:
            summary += f"[标志:{disabled_hit[0]}]"
        elif status in ("enemy", "contested") and prov_text:
            summary += f"[{prov_text}]"
        results.append({
            "name": name,
            "label": label,
            "status": status,
            "controllers": controllers,
            "perms": perms,
            "blocked": not perms["trade"] or not perms["navy"] or status in ("enemy", "contested", "disabled"),
            "summary": summary,
        })
    # Put blocked/enemy/contested/disabled straits first so LLM immediately sees trade bottlenecks.
    priority = {"disabled": 0, "enemy": 1, "contested": 2, "neutral": 3, "friend": 4}
    results.sort(key=lambda item: (0 if item["blocked"] else 1, priority.get(item["status"], 9), item["name"]))
    return results


def summarize_foreign_country(tag, text, atlas, state_agg, relations, focus_names=None):
    """Parse any country's live Clausewitz block into a compact, safe Chinese summary line."""
    country = _parse_block(text)
    if country is None:
        return None
    entries = country.entries()
    if len(entries) == 1 and entries[0].operator == "=" and isinstance(entries[0].value, Block):
        country = entries[0].value
    name = atlas.country_name(tag)
    parts = []

    rel_tags = []
    if tag in relations.get("wars", ()):
        rel_tags.append("敌对")
    elif tag in relations.get("allies", ()):
        rel_tags.append("盟友")
    if tag in relations.get("embargoes", ()):
        rel_tags.append("禁运")
    if tag in relations.get("puppets", ()):
        rel_tags.append("傀儡")
    if tag in relations.get("wargoals", ()):
        rel_tags.append("宣称目标")
    if tag in relations.get("trades", ()):
        t_res = "/".join(f"{_RESOURCE_CN[k]}{v:g}" for k, v in list(relations["trades"][tag].items())[:2])
        rel_tags.append(f"贸易({t_res})")
    if rel_tags:
        parts.append("关系:" + "/".join(rel_tags))

    politics = country.block("politics")
    if politics is not None:
        ruling = politics.get("ruling_party")
        if ruling in _IDEOLOGY_CN:
            parts.append(_IDEOLOGY_CN[ruling])
        ideas = politics.block("ideas")
        if ideas is not None:
            laws = [_LAW_CN[x] for x in ideas.bare() if isinstance(x, str) and x in _LAW_CN]
            if laws:
                parts.append("法案:" + "/".join(laws[:2]))
        pp = politics.get("political_power")
        if _num(pp):
            parts.append(f"PP{round(pp)}")
    elif _num(country.get("political_power")):
        parts.append(f"PP{round(country.get('political_power'))}")

    sa = (state_agg or {}).get(tag)
    if sa:
        parts.append(f"民{sa['civ']}军{sa['mil']}坞{sa['docks']}")
    else:
        prod = country.block("production")
        if prod is not None:
            mil = sum(l.get("active_factories") for l in prod.blocks("military_lines") if _num(l.get("active_factories")))
            docks = sum(l.get("active_factories") for l in prod.blocks("naval_lines") if _num(l.get("active_factories")))
            if mil or docks:
                parts.append(f"军{int(mil)}坞{int(docks)}")

    units = country.block("units")
    if units is not None:
        divs = len(units.blocks("division"))
        parts.append(f"{divs}师")
    ships = country.get("num_ships")
    if _num(ships) and ships >= 0:
        parts.append(f"舰{int(ships)}")
    convoys = country.get("convoys")
    if _num(convoys) and convoys >= 0:
        parts.append(f"运{int(convoys)}")
    mp = country.get("manpower")
    if _num(mp) and mp >= 0:
        parts.append(f"人力{int(mp)}")
    stab = country.get("stability")
    if _num(stab) and 0 <= stab <= 1:
        parts.append(f"稳{round(stab * 100)}%")
    ws = country.get("war_support")
    if _num(ws) and 0 <= ws <= 1:
        parts.append(f"战支{round(ws * 100)}%")
    fuel = country.block("fuel_status")
    if fuel is not None:
        fv, fm = fuel.get("fuel"), fuel.get("max_fuel")
        if _num(fv) and _num(fm) and fm > 0:
            parts.append(f"油{round(fv / fm * 100)}%")
    if country.get("at_war") == "yes":
        parts.append("交战")
    focus = country.block("focus")
    if focus is not None:
        cur = focus.get("current")
        if isinstance(cur, str) and cur and cur != "none":
            fname = _safe_str((focus_names or {}).get(cur, cur), 18)
            if fname:
                parts.append(f"国策:{fname}")
    if not parts:
        return None
    line = f"{name}({tag}): " + " ".join(parts)
    return line[:126]


def _combat_side_tag(value) -> str | None:
    if isinstance(value, str) and TAG.fullmatch(value):
        return value
    if isinstance(value, Block):
        for key in ("country", "tag", "owner"):
            v = value.get(key)
            if isinstance(v, str) and TAG.fullmatch(v):
                return v
    return None


def parse_player_combats(text, player, atlas):
    """Parse active land combats involving `player`, identifying red-bubble (losing) battles."""
    empty = {"total": 0, "own": 0, "red_count": 0, "summary": "", "details": []}
    if not text or not player:
        return empty
    root = _parse_block(text)
    if root is None:
        return empty
    holder = root.block("combat") or root
    land = holder.blocks("combat") or holder.blocks("land_combat")
    if not land:
        count = sum(1 for _, b in holder.children() if isinstance(b, Block))
        return {"total": count, "own": 0, "red_count": 0,
                "summary": f"全局战斗记录: {count}处" if count else "", "details": []}
    own = 0
    red_items = []
    for c in land:
        atk = _combat_side_tag(c.get("attacker")) or _combat_side_tag(c.block("attacker"))
        dfn = _combat_side_tag(c.get("defender")) or _combat_side_tag(c.block("defender"))
        if player not in (atk, dfn):
            continue
        own += 1
        is_atk = atk == player
        opp = dfn if is_atk else atk
        prog_raw = c.get("progress")
        prog = float(prog_raw) if _num(prog_raw) else None
        if prog is not None and 0 <= prog <= 1:
            prog_pct = round(prog * 100, 1)
        elif prog is not None and 0 <= prog <= 100:
            prog_pct = round(prog, 1)
        else:
            prog_pct = None
        is_red = False
        if prog_pct is not None:
            is_red = (prog_pct < 45) if is_atk else (prog_pct > 55)
        if not is_red:
            continue
        parts = ["进攻" if is_atk else "防守"]
        if opp:
            parts.append(f"vs{atlas.country_name(opp)}")
        if prog_pct is not None:
            # Show player's odds approximation
            win_pct = round(prog_pct if is_atk else 100 - prog_pct)
            parts.append(f"胜算约{win_pct}%")
        prov = c.get("province")
        if type(prov) is int and prov > 0:
            parts.append(f"省{prov}")
        if c.get("river") in ("yes", 1) or (_num(c.get("river")) and c.get("river") > 0):
            parts.append("渡河")
        fort = c.get("fort")
        if _num(fort) and fort > 0:
            parts.append(f"要塞{int(fort)}级")
        terrain = c.get("terrain")
        if isinstance(terrain, str) and terrain and len(terrain) <= 16:
            parts.append(terrain)
        red_items.append((prog_pct if is_atk else (100 - prog_pct) if prog_pct is not None else 50,
                          "红泡:" + " ".join(parts)))
    red_items.sort(key=lambda item: item[0])
    details = [txt for _, txt in red_items[:3]]
    red_count = len(red_items)
    if red_count:
        summary = f"全局进行中战斗: {len(land)}处(含本国{own}处, 红泡劣势{red_count}处)"
    else:
        summary = f"全局进行中战斗: {len(land)}处(含本国{own}处)"
    return {"total": len(land), "own": own, "red_count": red_count, "summary": summary, "details": details}


def parse_global_combat(text, player, atlas):
    info = parse_player_combats(text, player, atlas)
    return [info["summary"]] if info["summary"] else []


def parse_global_air(text, atlas, player=None):
    root = _parse_block(text)
    if root is None:
        return []
    holder = root.block("strategic_air") or root
    active = []
    own_bases = 0
    own_cap = 0
    for key, b in holder.children():
        if key == "air_base" and isinstance(b, Block):
            if player:
                countries_blk = b.block("countries")
                if countries_blk is not None:
                    if countries_blk.get("country") == player:
                        own_bases += 1
                        cap = b.get("capacity")
                        if _num(cap) and cap > 0:
                            own_cap += int(cap)
                    else:
                        for _, cb in countries_blk.children():
                            if isinstance(cb, Block) and cb.get("country") == player:
                                own_bases += 1
                                cap = b.get("capacity")
                                if _num(cap) and cap > 0:
                                    own_cap += int(cap)
                                break
            continue
        if not key or not key.isdecimal():
            continue
        rid = int(key)
        cnt = len(b.blocks("air_wing"))
        if cnt:
            active.append((cnt, f"{atlas.region_name(rid)}({cnt}队)"))
    out = []
    if own_bases:
        out.append(f"本国活跃空军基地: {own_bases}处(容量{own_cap})")
    if active:
        active.sort(reverse=True)
        out.append("空域活跃: " + "、".join(item for _, item in active[:4]))
    return out


def parse_global_supply(text):
    root = _parse_block(text)
    if root is None:
        return []
    holder = root.block("supply_system_2") or root
    nodes = len(holder.blocks("supply_node")) + len(holder.blocks("node"))
    rail = len(holder.blocks("rail_way")) + len(holder.blocks("railway"))
    parts = []
    if nodes:
        parts.append(f"补给中心{nodes}")
    if rail:
        parts.append(f"铁路段{rail}")
    return ["全球补给网: " + " ".join(parts)] if parts else []


def parse_global_weather(text, atlas):
    root = _parse_block(text)
    if root is None:
        return []
    holder = root.block("weather") or root
    harsh = []
    for key, b in holder.children():
        if not key or not key.isdecimal():
            continue
        rid = int(key)
        conds = []
        if b.get("mud") == "yes" or (_num(b.get("mud")) and b.get("mud") > 0):
            conds.append("泥泞")
        if b.get("snow") == "yes" or (_num(b.get("snow")) and b.get("snow") > 0):
            conds.append("积雪")
        if b.get("blizzard") == "yes":
            conds.append("暴雪")
        if conds:
            harsh.append(f"{atlas.region_name(rid)}({'/'.join(conds)})")
            if len(harsh) >= 4:
                break
    return ["恶劣天气区: " + "、".join(harsh)] if harsh else []


def parse_global_equipments(text):
    """Build global equipment variant_index -> equipment type token map.

    Real HOI4 1.20.2.1 format:
        equipments = { convoy_1 = { id = { id = 1 type = 70 } ... } ... }
    Keys use (vtype, vid) to match materiel._ref()'s (kind, raw) tuple order.
    """
    root = _parse_block(text)
    mapping = {}
    if root is None:
        return mapping
    holder = root.block("equipments") or root
    for key, block in holder.children():
        eq_type = key if isinstance(key, str) and key and key != "equipment" else block.get("type")
        if not isinstance(eq_type, str) or not eq_type:
            continue
        id_blk = block.block("id")
        if id_blk is not None:
            vid = id_blk.get("id")
            vtype = id_blk.get("type")
            if type(vid) is int and type(vtype) is int:
                mapping[(vtype, vid)] = eq_type
        else:
            raw_id = block.get("id")
            if type(raw_id) is int and raw_id >= 0:
                mapping[(None, raw_id)] = eq_type
    return mapping


def _count_template_children(block):
    if not isinstance(block, Block):
        return Counter()
    counts = Counter()
    for e in block.entries():
        if e.key is not None and isinstance(e.value, Block) and e.operator == "=":
            counts[e.key] += 1
    return counts


def parse_global_templates(text, player):
    """Parse world.section templates strictly for the player's own country.

    Returns dict[(vtype, vid), (regiments_counter, support_counter, template_name_or_None)].
    """
    root = _parse_block(text)
    out = {}
    if root is None or not isinstance(player, str) or not TAG.fullmatch(player):
        return out
    holder = root.block("division_templates") or root
    blocks = holder.blocks("division_template")
    if not blocks:
        blocks = [b for _, b in holder.children() if isinstance(b, Block)]
    for blk in blocks:
        owner = blk.get("country")
        orig = blk.get("original_tag")
        if owner != player and (owner is not None or orig != player):
            continue
        id_blk = blk.block("id")
        key = None
        if id_blk is not None:
            vid = id_blk.get("id")
            vtype = id_blk.get("type")
            if type(vid) is int and type(vtype) is int:
                key = (vtype, vid)
        else:
            raw_id = blk.get("id")
            if type(raw_id) is int and raw_id >= 0:
                key = (None, raw_id)
        if key is None:
            continue
        name = _safe_str(blk.get("name"), 24) if isinstance(blk.get("name"), str) else None
        regs = _count_template_children(blk.block("regiments"))
        sup = _count_template_children(blk.block("support"))
        if regs or sup:
            out[key] = (regs, sup, name or None)
    return out


def _country_quick_stats(tag, text, state_agg):
    """Extract numeric (divisions, civ, mil, docks, ships, convoys, fuel_pct, guarantors) from a raw country block."""
    stats = {
        "tag": tag,
        "divisions": None,
        "civ": 0,
        "mil": 0,
        "docks": 0,
        "ships": None,
        "convoys": None,
        "fuel_pct": None,
        "guarantors": set(),
    }
    sa = (state_agg or {}).get(tag)
    if sa:
        stats["civ"] = int(sa.get("civ", 0))
        stats["mil"] = int(sa.get("mil", 0))
        stats["docks"] = int(sa.get("docks", 0))
    country = _parse_block(text) if text else None
    if country is None:
        return stats
    entries = country.entries()
    if len(entries) == 1 and entries[0].operator == "=" and isinstance(entries[0].value, Block):
        country = entries[0].value
    units = country.block("units")
    if units is not None:
        stats["divisions"] = len(units.blocks("division"))
    ships = country.get("num_ships")
    if _num(ships) and ships >= 0:
        stats["ships"] = int(ships)
    convoys = country.get("convoys")
    if _num(convoys) and convoys >= 0:
        stats["convoys"] = int(convoys)
    fuel = country.block("fuel_status")
    if fuel is not None:
        fv, fm = fuel.get("fuel"), fuel.get("max_fuel")
        if _num(fv) and _num(fm) and fm > 0:
            stats["fuel_pct"] = round(fv / fm * 100, 1)
    if not sa:
        prod = country.block("production")
        if prod is not None:
            stats["mil"] = int(sum(l.get("active_factories") for l in prod.blocks("military_lines") if _num(l.get("active_factories"))))
            stats["docks"] = int(sum(l.get("active_factories") for l in prod.blocks("naval_lines") if _num(l.get("active_factories"))))
    for hkey in ("diplomacy", "relations"):
        holder = country.block(hkey)
        if holder is None:
            continue
        sub = holder.block("active_relations") or holder
        for otag, child in sub.children():
            if otag and TAG.fullmatch(otag) and otag != tag:
                if child.get("guaranteed_by") == "yes" or child.get("has_guarantee") == "yes":
                    stats["guarantors"].add(otag)
    return stats


def build_war_comparison(player, own_facts, target_tag, get_country, state_agg, factions, strait_eval, atlas):
    """Build concise pre-war force & industry comparison lines against target_tag (+ faction/guarantors)."""
    if not player or not target_tag or target_tag == player:
        return []
    target_raw = get_country(target_tag)
    if not target_raw:
        return []
    tgt = _country_quick_stats(target_tag, target_raw, state_agg)
    target_name = atlas.country_name(target_tag)
    own_name = atlas.country_name(player)

    fac_allies = []
    fac_name = ""
    for fac in factions or ():
        members = fac.get("members") or ()
        if target_tag in members:
            fac_name = fac.get("name") or "敌对阵营"
            fac_allies = [m for m in members if m != target_tag and m != player][:4]
            break

    ally_div = 0
    ally_civ = ally_mil = ally_docks = 0
    ally_ships = 0
    has_ally_div = False
    for mtag in fac_allies:
        mraw = get_country(mtag)
        ms = _country_quick_stats(mtag, mraw, state_agg)
        if ms["divisions"] is not None:
            ally_div += ms["divisions"]
            has_ally_div = True
        ally_civ += ms["civ"]
        ally_mil += ms["mil"]
        ally_docks += ms["docks"]
        if ms["ships"] is not None:
            ally_ships += ms["ships"]

    own_sa = (state_agg or {}).get(player)
    own_civ = int(own_sa["civ"]) if own_sa else None
    own_mil = int(own_sa["mil"]) if own_sa else (int(own_facts["active_mil"]) if _num(own_facts.get("active_mil")) else None)
    own_docks = int(own_sa["docks"]) if own_sa else (int(own_facts["active_docks"]) if _num(own_facts.get("active_docks")) else None)
    own_div = int(own_facts["divisions"]) if _num(own_facts.get("divisions")) else None
    own_ships = int(own_facts["num_ships"]) if _num(own_facts.get("num_ships")) else None
    own_conv = int(own_facts["convoys"]) if _num(own_facts.get("convoys")) else None

    lines = []
    if own_div is not None and tgt["divisions"] is not None:
        line = f"师数对比: {own_name}{own_div}师 vs {target_name}{tgt['divisions']}师"
        if has_ally_div:
            line += f"(含阵营共{tgt['divisions'] + ally_div}师)"
        lines.append(line[:110])

    own_ind = (f"民{own_civ}" if own_civ is not None else "民?") + (
        f"军{own_mil}" if own_mil is not None else "军?"
    ) + (f"坞{own_docks}" if own_docks is not None else "坞?")
    tgt_ind = f"民{tgt['civ']}军{tgt['mil']}坞{tgt['docks']}"
    if fac_allies and (ally_civ or ally_mil or ally_docks):
        tgt_ind += f"(含阵营民{tgt['civ']+ally_civ}军{tgt['mil']+ally_mil}坞{tgt['docks']+ally_docks})"
    lines.append(f"工业对比: {own_name}{own_ind} vs {target_name}{tgt_ind}"[:110])

    if own_ships is not None or tgt["ships"] is not None:
        o_s = f"{own_ships}舰" if own_ships is not None else "舰未知"
        t_s = f"{tgt['ships']}舰" if tgt["ships"] is not None else "舰未知"
        if ally_ships and tgt["ships"] is not None:
            t_s += f"(含阵营{tgt['ships']+ally_ships}舰)"
        if own_conv is not None or tgt["convoys"] is not None:
            o_c = f"/{own_conv}运" if own_conv is not None else ""
            t_c = f"/{tgt['convoys']}运" if tgt["convoys"] is not None else ""
        else:
            o_c = t_c = ""
        lines.append(f"海运对比: {own_name}{o_s}{o_c} vs {target_name}{t_s}{t_c}"[:110])

    if fac_allies:
        mem_txt = "、".join(atlas.country_name(m) for m in fac_allies[:3])
        lines.append(f"阵营预警: {target_name}属[{fac_name}], 盟友含{mem_txt}"[:110])
    if tgt["guarantors"]:
        g_txt = "、".join(atlas.country_name(g) for g in sorted(tgt["guarantors"])[:3])
        lines.append(f"独立保障预警: {target_name}受{g_txt}保障,宣战会卷入"[:110])

    blocked = [s["label"] for s in (strait_eval or ()) if s.get("blocked")]
    weak = []
    if _num(own_facts.get("fuel_pct")) and own_facts["fuel_pct"] < 35:
        weak.append(f"燃料仅{own_facts['fuel_pct']}%")
    if _num(own_facts.get("supply_min_pct")) and own_facts["supply_min_pct"] < 60:
        weak.append(f"最低补给{own_facts['supply_min_pct']}%")
    if _num(own_facts.get("equipment_deficit")) and own_facts["equipment_deficit"] >= 1500:
        weak.append(f"装备缺口{int(own_facts['equipment_deficit'])}")
    if isinstance(own_facts.get("resource_shortage"), dict) and own_facts["resource_shortage"]:
        weak.append("产线缺资源")
    if blocked:
        weak.append(f"海峡受阻({'/'.join(blocked[:2])})")
    if weak:
        lines.append("战前短板: " + "、".join(weak)[:100])
    return lines[:6]


def parse_global_section_generic(name, text):
    root = _parse_block(text)
    if root is None:
        return []
    holder = root.block(name) or root
    count = sum(1 for _ in holder.children())
    if count == 0:
        return []
    label = {
        "power_balance": "权力平衡活跃条目",
        "raids": "突袭系统活跃条目",
        "doctrine": "学说系统条目",
        "peace": "和平会议条目",
        "templates": "全局编制模板数",
    }.get(name, name)
    return [f"{label}: {count}"]


class WorldIntel:
    """Cached, read-only global intelligence collector wrapping the native plugin pipe."""

    def __init__(self, probe, atlas: WorldAtlas, clock=time.monotonic):
        self._probe = probe
        self._atlas = atlas
        self._clock = clock
        self.reset()

    def reset(self):
        self._meta_cache = (None, None)
        self._prov_cache = (None, None, ())
        self._state_cache = (None, None)
        self._country_cache = {}
        self._section_cache = {}
        self._prev_convoys = (None, None)
        self._prev_deficit = (None, None)

    def _get_meta(self, now):
        ts, data = self._meta_cache
        if ts is not None and now - ts < 10.0:
            return data
        raw = _strip_ms(self._probe("world.meta"))
        data = parse_world_meta(raw) if raw else None
        self._meta_cache = (now, data)
        return data

    def _get_provinces(self, ids, now):
        key = tuple(sorted(set(ids)))
        if not key:
            return {}
        ts, data, cached_key = self._prov_cache
        if ts is not None and cached_key == key and now - ts < 10.0:
            return data
        spec = ",".join(str(i) for i in key[:128])
        raw = _strip_ms(self._probe("provinces", spec))
        data = parse_provinces(raw) if raw else {}
        self._prov_cache = (now, data, key)
        return data

    def _get_states(self, now):
        ts, data = self._state_cache
        if ts is not None and now - ts < 25.0:
            return data
        raw = _strip_ms(self._probe("states"))
        data = parse_states(raw) if raw else ({}, {})
        self._state_cache = (now, data)
        return data

    def _get_country(self, tag, now):
        cached = self._country_cache.get(tag)
        if cached is not None and now - cached[0] < 15.0:
            return cached[1]
        raw = _strip_ms(self._probe("country.any", tag))
        if not raw:
            self._country_cache[tag] = (now, None)
            return None
        self._country_cache[tag] = (now, raw)
        return raw

    def _get_section(self, name, now):
        cached = self._section_cache.get(name)
        if cached is not None and now - cached[0] < 10.0:
            return cached[1]
        raw = _strip_ms(self._probe("world.section", name))
        self._section_cache[name] = (now, raw or "")
        return raw or ""

    def collect(self, question, player, own_country, own_facts, *, focus_names=None):
        now = self._clock()
        q = question or ""
        out = {}
        meta = self._get_meta(now)
        if meta:
            if meta.get("game_date") and not own_facts.get("game_date"):
                out["game_date"] = meta["game_date"]
            if meta.get("game_year") is not None and own_facts.get("game_year") is None:
                out["game_year"] = meta["game_year"]

        factions = meta["factions"] if meta else ()
        global_flags = meta["global_flags"] if meta else set()
        known_tags = set(meta["country_tags"]) if meta and meta["country_tags"] else None
        relations = parse_own_relations(own_country, player, factions)

        # Always inspect strait/canal control so blocked trade routes are immediately diagnosed.
        rules = self._atlas.strait_rules()
        strait_provs = self._atlas.strait_province_ids()
        provs_map = self._get_provinces(strait_provs, now) if strait_provs else {}
        strait_eval = evaluate_straits(rules, provs_map, global_flags, player, relations, self._atlas)
        want_trade = bool(_TRADE_RE.search(q))
        want_world = bool(_WORLD_RE.search(q))
        want_state = bool(_STATE_RE.search(q)) or want_trade or want_world

        strait_lines = []
        for item in strait_eval:
            if item["blocked"] or want_trade or want_world:
                strait_lines.append(item["summary"])
            if len(strait_lines) >= 10:
                break
        if strait_lines:
            out["strait_status"] = strait_lines

        # Global states (for factories ranking, resource producers, occupations, specific states).
        states_map, state_agg = ({}, {})
        mentioned_states = self._atlas.resolve_mentioned_states(q)
        if want_state or mentioned_states:
            states_map, state_agg = self._get_states(now)

        # World overview lines.
        overview = []
        if meta:
            head = []
            if meta.get("game_date"):
                head.append(f"日期{meta['game_date']}")
            if meta.get("threat_pct") is not None:
                head.append(f"世界紧张度{meta['threat_pct']}%")
            if meta.get("country_tags"):
                head.append(f"现存{len(meta['country_tags'])}国")
            if head:
                overview.append(" ".join(head))
            if global_flags:
                canal_flags = [f for f in sorted(global_flags) if "CANAL" in f or "BLOCKED" in f or "STRAIT" in f]
                if canal_flags:
                    overview.append("全局封锁标志: " + "、".join(canal_flags[:4]))
            for fac in factions[:3]:
                mem_text = "、".join(self._atlas.country_name(m) for m in fac["members"][:5])
                if len(fac["members"]) > 5:
                    mem_text += f"等{len(fac['members'])}国"
                overview.append(f"阵营[{fac['name']}]: {mem_text or fac['leader']}")
        if relations["wars"]:
            overview.append("本国交战: " + "、".join(f"{self._atlas.country_name(t)}({t})" for t in sorted(relations["wars"])[:6]))
        if state_agg and (want_world or not overview):
            ranked = sorted(
                state_agg.items(),
                key=lambda kv: (kv[1]["civ"] + kv[1]["mil"] + kv[1]["docks"]),
                reverse=True,
            )[:5]
            if ranked:
                top_str = " ".join(
                    f"{self._atlas.country_name(t)}({d['civ']}民{d['mil']}军{d['docks']}坞)"
                    for t, d in ranked
                )
                overview.append("工业前列: " + top_str)
        if overview:
            out["world_overview"] = overview[:6]

        # Foreign countries to fetch live.
        mentioned_tags = self._atlas.resolve_mentioned_tags(q, known_tags)
        targets = []
        for t in mentioned_tags:
            if t != player and t not in targets:
                targets.append(t)
        for t in sorted(relations["wars"]) + sorted(relations["wargoals"]) + sorted(relations["embargoes"]):
            if t != player and t not in targets:
                targets.append(t)
        if want_trade:
            for t in sorted(relations["trades"]):
                if t != player and t not in targets:
                    targets.append(t)
        if want_world and state_agg:
            ranked_tags = [
                t for t, _ in sorted(
                    state_agg.items(),
                    key=lambda kv: (kv[1]["civ"] + kv[1]["mil"] + kv[1]["docks"]),
                    reverse=True,
                )
            ]
            for t in ranked_tags:
                if t != player and t not in targets:
                    targets.append(t)
                    if len(targets) >= 6:
                        break
        foreign_lines = []
        for tag in targets[:6]:
            raw = self._get_country(tag, now)
            if not raw:
                continue
            line = summarize_foreign_country(tag, raw, self._atlas, state_agg, relations, focus_names=focus_names)
            if line:
                foreign_lines.append(line)
        if foreign_lines:
            out["foreign_countries"] = foreign_lines

        # Region intel: mentioned states + top resource controllers + active occupations.
        region_lines = []
        for sid in mentioned_states[:4]:
            st = states_map.get(sid)
            if not st:
                continue
            sname = self._atlas.state_name(sid)
            owner = f"{self._atlas.country_name(st['owner'])}({st['owner']})" if st["owner"] else "未知"
            ctrl = f"{self._atlas.country_name(st['controller'])}({st['controller']})" if st["controller"] else owner
            res_text = " ".join(f"{_RESOURCE_CN[k]}{v:g}" for k, v in st["resources"].items())
            seg = f"{sname}({sid}): 归属{owner}/控制{ctrl} 民{st['civ']}军{st['mil']}坞{st['docks']}"
            if res_text:
                seg += " 资源:" + res_text
            if st["resistance"] is not None and st["resistance"] > 0:
                seg += f" 抵抗{st['resistance']}%"
            region_lines.append(seg[:110])

        # Check resources either mentioned in question or short in own country.
        wanted_resources = []
        for word, rkey in _RESOURCE_QUERY.items():
            if word in q and rkey not in wanted_resources:
                wanted_resources.append(rkey)
        shortage_map = own_facts.get("resource_shortage")
        if isinstance(shortage_map, dict):
            for rkey, amt in shortage_map.items():
                if rkey in _RESOURCE_CN and _num(amt) and amt > 0 and rkey not in wanted_resources:
                    wanted_resources.append(rkey)
        if state_agg and wanted_resources:
            for rkey in wanted_resources[:3]:
                top = sorted(
                    ((t, d["resources"].get(rkey, 0)) for t, d in state_agg.items() if d["resources"].get(rkey, 0) > 0),
                    key=lambda kv: -kv[1],
                )[:4]
                if top:
                    desc = " ".join(f"{self._atlas.country_name(t)}({t}){int(amt)}" for t, amt in top)
                    region_lines.append(f"全球{_RESOURCE_CN[rkey]}主产控制: {desc}"[:110])

        # Active occupations involving the player or enemies.
        if state_agg and (want_world or want_state):
            occ = state_agg.get(player, {}).get("occupied_lost") if player else None
            if occ:
                lost_text = "、".join(f"{self._atlas.country_name(t)}({c}区)" for t, c in occ.most_common(4))
                region_lines.append("本国被占领土: " + lost_text)
            else:
                my_occ = state_agg.get(player, {}).get("occupying") if player else None
                if my_occ:
                    gain_text = "、".join(f"{self._atlas.country_name(t)}({c}区)" for t, c in my_occ.most_common(4))
                    region_lines.append("本国控制他国领土: " + gain_text)
        if region_lines:
            out["region_intel"] = region_lines[:8]

        # On-demand global mechanics sections.
        mechanics = []
        if want_trade:
            if relations["embargoes"]:
                mechanics.append("禁运对象: " + "、".join(f"{self._atlas.country_name(t)}({t})" for t in sorted(relations["embargoes"])[:4]))
            if relations["trades"]:
                parts = []
                for t, rmap in list(relations["trades"].items())[:4]:
                    rtxt = "/".join(f"{_RESOURCE_CN[k]}{v:g}" for k, v in list(rmap.items())[:2])
                    parts.append(f"{self._atlas.country_name(t)}({rtxt})")
                mechanics.append("当前贸易: " + "、".join(parts))
            if own_facts.get("convoys") is not None:
                mechanics.append(f"运输船余量: {int(own_facts['convoys'])}")
        if _COMBAT_RE.search(q):
            combat_info = parse_player_combats(self._get_section("combat", now), player, self._atlas)
            if combat_info["summary"]:
                mechanics.append(combat_info["summary"])
            if combat_info["details"]:
                out["combat_details"] = combat_info["details"]
        if _AIR_RE.search(q):
            mechanics.extend(parse_global_air(self._get_section("air", now), self._atlas, player=player))
        if _SUPPLY_RE.search(q):
            mechanics.extend(parse_global_supply(self._get_section("supply", now)))
        if _WEATHER_RE.search(q):
            mechanics.extend(parse_global_weather(self._get_section("weather", now), self._atlas))
        if _BOP_RE.search(q):
            mechanics.extend(parse_global_section_generic("power_balance", self._get_section("power_balance", now)))
        if _RAID_RE.search(q):
            mechanics.extend(parse_global_section_generic("raids", self._get_section("raids", now)))
        if _DOCTRINE_RE.search(q):
            mechanics.extend(parse_global_section_generic("doctrine", self._get_section("doctrine", now)))
        if _PEACE_RE.search(q):
            mechanics.extend(parse_global_section_generic("peace", self._get_section("peace", now)))
        if _TEMPLATE_RE.search(q):
            mechanics.extend(parse_global_section_generic("templates", self._get_section("templates", now)))
        if mechanics:
            out["world_mechanics"] = mechanics[:8]

        # Pre-war comprehensive enemy comparison when user asks if/how to fight a target country.
        if _WAR_COMPARE_RE.search(q) and targets:
            cmp_lines = build_war_comparison(
                player, own_facts, targets[0],
                lambda t: self._get_country(t, now),
                state_agg, factions, strait_eval, self._atlas,
            )
            if cmp_lines:
                out["war_comparison"] = cmp_lines

        # Global equipment variant lookup to enrich own production lines and stockpile if needed.
        has_unknown_line = any(
            isinstance(row, str) and "未识别型号" in row
            for field in ("mil_lines", "naval_lines")
            for row in (own_facts.get(field) or ())
        )
        missing_stock = not own_facts.get("equipment_stock")
        if has_unknown_line or missing_stock or _EQUIP_RE.search(q):
            eq_types = parse_global_equipments(self._get_section("equipments", now))
            if eq_types:
                out["global_variant_types"] = eq_types

        # Global division templates to resolve own 1.20.2.1 division_template_id references.
        if (not own_facts.get("army_composition") or _TEMPLATE_RE.search(q)) and player:
            tpl_map = parse_global_templates(self._get_section("templates", now), player)
            if tpl_map:
                out["global_templates"] = tpl_map

        return out

    def monitor_alerts(self, player, own_country, own_facts):
        """Proactive read-only full-map alert scan for HUD bubbles (strait block, embargo, wargoals, idle IC, resistance)."""
        if not player:
            return []
        now = self._clock()
        alerts = []
        meta = self._get_meta(now)
        factions = meta["factions"] if meta else ()
        global_flags = meta["global_flags"] if meta else set()
        relations = parse_own_relations(own_country, player, factions)

        # 1. Blocked/contested/disabled strait impacting trade.
        has_trade_pressure = (
            own_facts.get("at_war") is True
            or bool(own_facts.get("resource_shortage"))
            or bool(relations["trades"])
        )
        if has_trade_pressure:
            rules = self._atlas.strait_rules()
            strait_provs = self._atlas.strait_province_ids()
            provs_map = self._get_provinces(strait_provs, now) if strait_provs else {}
            for item in evaluate_straits(rules, provs_map, global_flags, player, relations, self._atlas):
                if item["blocked"] and not item["perms"]["trade"]:
                    status_cn = _STATUS_CN.get(item["status"], item["status"])
                    alerts.append(("supply", f"海峡受阻：{item['label']}{status_cn}，影响海路贸易"))
                    break

        # 2. Active trade embargoes.
        if relations["embargoes"]:
            names = "、".join(self._atlas.country_name(t) for t in sorted(relations["embargoes"])[:2])
            alerts.append(("civ_factory", f"贸易禁运：{names}对你禁运，注意替换进口源"))

        # 3. Sharp convoy drop / critically low convoys.
        convoys = own_facts.get("convoys")
        if _num(convoys) and convoys >= 0:
            prev_p, prev_c = self._prev_convoys
            if prev_p == player and prev_c is not None:
                drop = prev_c - convoys
                if drop >= 20 and prev_c > 0 and drop / prev_c >= 0.25:
                    alerts.append(("supply", f"运输船骤降：仅剩{int(convoys)}艘，注意护航或减海运"))
                elif convoys < 15 and has_trade_pressure:
                    alerts.append(("supply", f"运输船紧缺：仅剩{int(convoys)}艘，海运受限"))
            elif convoys < 15 and has_trade_pressure:
                alerts.append(("supply", f"运输船紧缺：仅剩{int(convoys)}艘，海运受限"))
            self._prev_convoys = (player, convoys)

        # 4. Incoming wargoal / justification threats.
        if relations["incoming_wargoals"]:
            names = "、".join(self._atlas.country_name(t) for t in sorted(relations["incoming_wargoals"])[:2])
            alerts.append(("army", f"邻国异动：{names}正对你准备宣称/有战争目标"))

        # 5. Idle military factories / dockyards compared to live controlled state totals.
        states_map, state_agg = self._get_states(now)
        own_sa = state_agg.get(player) if state_agg else None
        if own_sa:
            active_mil = own_facts.get("active_mil")
            active_docks = own_facts.get("active_docks")
            idle_mil = int(own_sa["mil"] - active_mil) if _num(active_mil) else 0
            idle_docks = int(own_sa["docks"] - active_docks) if _num(active_docks) else 0
            if idle_mil >= 3 or idle_docks >= 2:
                parts = []
                if idle_mil >= 3:
                    parts.append(f"{idle_mil}座军工")
                if idle_docks >= 2:
                    parts.append(f"{idle_docks}座船坞")
                alerts.append(("mil_factory", f"闲置产能：约{'/'.join(parts)}未分配产线"))

        # 6. Active red-bubble combat warning when at war.
        if own_facts.get("at_war") is True:
            cinfo = parse_player_combats(self._get_section("combat", now), player, self._atlas)
            red_cnt, own_cnt = cinfo["red_count"], cinfo["own"]
            if red_cnt >= 3 or (own_cnt >= 2 and red_cnt * 2 >= own_cnt):
                alerts.append(("army", f"前线红泡受阻：{red_cnt}/{own_cnt}场劣势，可问“红泡诊断”"))

        # 7. High occupation resistance (>= 50%) from own occupation_status or states map.
        res_hit = None
        if own_country is not None:
            occ = own_country.block("occupation_status")
            occ_map = occ.block("occupation") if occ is not None else None
            if occ_map is not None:
                for otag, ob in occ_map.children():
                    rv = ob.get("resistance")
                    if _num(rv):
                        pct = round(rv * 100, 1) if 0 < rv <= 1 else round(rv, 1)
                        if 50 <= pct <= 100:
                            res_hit = (self._atlas.country_name(otag) if TAG.fullmatch(otag or "") else str(otag), pct)
                            break
        if res_hit is None and states_map:
            for sid, st in states_map.items():
                if st.get("controller") == player and st.get("owner") != player:
                    pct = st.get("resistance")
                    if _num(pct) and 50 <= pct <= 100:
                        res_hit = (self._atlas.state_name(sid), pct)
                        break
        if res_hit is not None:
            alerts.append(("army", f"占领区高抵抗：{res_hit[0]}抵抗{round(res_hit[1])}%，尽快调高镇压"))

        # 7. Sudden equipment deficit jump (+2000 or more).
        deficit = own_facts.get("equipment_deficit")
        if _num(deficit) and deficit >= 0:
            prev_p, prev_d = self._prev_deficit
            if prev_p == player and prev_d is not None and (deficit - prev_d) >= 2000:
                alerts.append(("army", f"装备缺口骤增+{int(deficit - prev_d)}，检查前线损耗与产线"))
            self._prev_deficit = (player, deficit)

        return alerts[:6]
