import json
import math
import os
import re
import threading
import time
import unicodedata
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

import codec_hoi
import icons
import modinstall
import pipe_client
from . import aar, combat_diag, designer, health, novice, opener
from .answer import MAX_LINES, MAX_LOCAL_LINES, cells_for_panel, compact, private_text
from .capture import Capture
from .coach import PRIVATE_REPLY, Coach, _SCOPE
from .copilot.clausewitz import Block
from .council import _LAWS
from .diagnostics import Performance, calibration
from .dialogue import LOCAL_COMMAND, Desk
from .events import EventIndex, event_question
from .facts import TAG, direct_experience, game_date, read_country
from .focus import FocusIndex
from .guide import Alerts, diagnose
from .materiel import (CATEGORIES, FORMATIONS, RESOURCES as _MAT_RESOURCES, SUPPORT, active_efficiency, divisions,
                       line_variant, national, variant_types, variants)
from .observation import Observation, battle_lines, battle_topic, observe
from .playbook import CampaignCoach, audit_leaks, coach_nudges, select_playbook
from .references import VERSION, Library, extra_topic
from .settings import Store, read_percent
from .transport import chat, loopback, normalize, warmup_tls
from .world import WorldAtlas, WorldIntel

PLUGIN_VERSION = "0.2.0"
ALERT_INTERVAL = 10
ALERT_ACTIVE_INTERVAL = 5
ALERT_ROTATE_INTERVAL = 5.0
LOG_INTERVAL = 1
RETRY_SECONDS = 2
STEP_SECONDS = 0.03
HISTORY_ROUNDS = 10
ROUND_SEPARATOR = "§g————————————————————————§!"
MAX_ASKED = 44
MAX_SHOWN_ALERTS = 4
ALERTS_SHOWN_FIRST = 3
INPUT_BOX = "ai_advisor_input"
KEY_ENCODING = "AI_ADVISOR_ENCODING"
KEY_MARKERS = "AI_ADVISOR_MARKERS"
KEY_LOG = "AI_ADVISOR_LOG"
KEY_STATUS = "AI_ADVISOR_STATUS"
KEY_TITLE = "AI_ADVISOR_TITLE"
KEY_ALERT = "AI_ADVISOR_ALERT"
KEY_ALERT_TIP = "AI_ADVISOR_ALERT_TIP"
TITLE = "随军参谋"
DEFAULT_TOGGLE_TIP = "打开或关闭随军参谋面板（快捷键 Alt+C）"
RESTRICTED = "联机请先征得房主同意；本版本只读取你自己的国家数据。"
OFFLINE_HINT = "未设置模型，目前只显示本地判断。"
SETTINGS_HINT = "设置文件无法读取，请检查设置后重试。"
EVENT_UNCHECKED = "未能核对当前事件与选项"
EVENT_HINT = "鼠标放在弹窗中间，按 Alt+C 再问"
GENERIC_FAILURE = "这次没有得到回答，请稍后再试。"
FOCUS_UNKNOWN = "本地没有查到这个国策问题的可靠数据。"
UNCHECKED = "未读取本国数据，无法核对提示"
NO_ALERTS = "现在没有紧急提示。"
NO_MORE = "没有更多提示。"
MORE_HINT = "输入“更多提示”查看其余提醒"
PRIVATE_STATUS = "请移除路径或密钥后再提问"
STATUS_READY = "按回车发送"
STATUS_THINKING = "正在看局势…"
STATUS_READING_WORLD = "正在读取全图状态…"
STATUS_ANALYZING = "正在推演建议…"
STATUS_STREAMING = "正在接收回复…"
STATUS_NO_PLUGIN = "插件没有响应，请稍候"
STATUS_ALERT = "有新的紧急提示，输入“紧急提示”查看"
STATUS_RESOLVED = "紧急提示已全部解除"
STATUS_NEW_GAME = "检测到新的对局，已清空记录"
CLEAR_COMMAND = "清空对话"
ALERTS_COMMAND = "紧急提示"
MORE_COMMAND = "更多提示"
EXPORT_AAR_COMMANDS = frozenset({"导出复盘", "战后复盘", "导出战后复盘", "导出AAR", "复盘报告"})
ARMY = "army"
SINGLE_MARK = b"Launching SINGLEPLAYER-game"
MULTI_MARK = b"Launching MULTIPLAYER-game"
POUND = "£"
MARKUP = '$[]§£@"\\'
ICON_MAP = dict(icons.PRIORITY)
ICON_MAP.update({
    "focus": "GFX_pol_idea",
    "railway": "GFX_railways_texticon",
    "research": "GFX_research_icon",
    "war_support": "GFX_war_support_icon",
})
_LOCAL_READING = re.compile(r"(?:我(?:的|国)?|全国|现在|目前)*(?:人力|政治点数?|指挥点数?|战争支持度|稳定度|燃料(?:库存)?|组织度|空闲科研槽|补给率|建造在用|资源缺口)(?:还有|还剩|剩下|剩|有|是)?(?:多少|几个|几格|几点)?[？?。！!]*")
SOURCE_QUESTION = re.compile(r"(?:这个说法|这条|这个|这些)?(?:的)?(?:出处|来源|依据|从哪(?:里)?来(?:的)?|"
                             r"资料来源(?:是什么|在哪(?:里)?|哪里)?|这个说法从哪里来的)[？?。 ]*")
MANUAL_BATTLE = re.compile(r"我方(?:进攻|战斗)修正[：:]\s*(渡河|跨河|地形|补给不足|要塞|天气|城市战|夜战|山地)\s*(-[0-9]{1,3}(?:\.[0-9]{1,2})?)%[？?。 ]*")
LOOKUP = re.compile(r"查(?:一下)?\s*(?:wiki|攻略|资料|社区|更新日志|版本更新|补丁)|(?:社区|wiki)(?:攻略|怎么说)|"
                    r"^(?:版本更新|补丁说明|更新日志|联机误踢)[？?。 ]*$", re.I)
LOOKUP_TOPICS = (("渡河|跨河", "battle"), ("地形|山地", "terrain"), ("补给不足|补给|后勤", "supply"),
                 ("国策", "focus"), ("更新日志|版本更新|联机误踢|补丁说明|补丁", "patch"))
FOCUS_VISIBLE = re.compile(r"这个国策|这项国策|这个怎么走|为什么点不了|为啥点不了|灰色国策|这个点不了")
DEICTIC_FOCUS = re.compile(r"这个国策|这项国策|这个怎么走|灰色国策|这个点不了")
FOLLOW_ONLY = re.compile(r"为什么点不了|为啥点不了")
FOCUS_FOLLOW = re.compile(r"为什么|怎么|条件|点不了")
PAGING = re.compile(r"完整路线|继续")
AUTO_TOPIC = {"渡河": "battle", "跨河": "battle", "地形": "terrain", "山地": "terrain", "补给不足": "supply"}
EXTRA = {"渡河": "必须渡河时，先核对工兵支援", "跨河": "必须渡河时，先核对工兵支援",
         "地形": "先比较相邻省份的地形修正", "山地": "尽量从平缓方向进攻",
         "补给不足": "先查火车和卡车库存", "要塞": "先比较相邻省份的要塞等级"}
SEE_ALT_LINES = [(ARMY, "没读清这场战斗的己方修正"), (ARMY, "展开进攻修正，悬停后按 Alt+C"),
                 (ARMY, "也可照此格式输入实际数值："), (ARMY, "我方进攻修正：渡河 -30%")]
NO_SOURCES = [(ARMY, "上一条没有可核对的出处")]
_EMPTY = object()
DISCONNECT_PREFIXES = ("pipe unavailable", "cannot set message", "write failed", "read failed")
_LOC_ENTRY = re.compile(r'^\s*([A-Za-z_][A-Za-z0-9_]{0,127}):\d*\s*"([^"]{1,96})"', re.M)
_LOC_COLOR = re.compile(r"§[A-Za-z0-9!]|\\n")
_LOC_REF = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]{0,127})\$")
_LABEL_FILES = (
    "buildings_l_simp_chinese.yml",
    "equipment_l_simp_chinese.yml",
    "equip_naval_l_simp_chinese.yml",
    "equip_air_l_simp_chinese.yml",
    "research_l_simp_chinese.yml",
    "unit_l_simp_chinese.yml",
)
_FALLBACK_LABELS = dict(CATEGORIES)
_FALLBACK_LABELS.update({
    "industrial_complex": "民用工厂", "arms_factory": "军用工厂", "dockyard": "海军船坞",
    "infrastructure": "基础设施", "synthetic_refinery": "合成炼油厂", "fuel_silo": "储油罐",
    "air_base": "空军基地", "naval_base": "海军基地", "supply_node": "补给中心",
    "rail_way": "铁路", "bunker": "陆上要塞", "coastal_bunker": "海岸要塞",
    "anti_air_building": "防空炮", "radar_station": "雷达站", "nuclear_reactor": "核反应堆",
    "rocket_site": "火箭发射场", "dam": "水坝",
    "convoy": "运输船", "convoy_1": "运输船",
    "ship_hull_submarine": "潜艇", "ship_hull_light": "驱逐舰", "ship_hull_cruiser": "巡洋舰",
    "ship_hull_heavy": "主力舰", "ship_hull_carrier": "航空母舰",
    "submarine": "潜艇", "destroyer": "驱逐舰", "light_cruiser": "轻巡洋舰",
    "heavy_cruiser": "重巡洋舰", "battle_cruiser": "战列巡洋舰", "battleship": "战列舰", "carrier": "航空母舰",
    "small_plane_airframe": "轻型机身", "medium_plane_airframe": "中型机身", "large_plane_airframe": "重型机身",
    "cv_small_plane_airframe": "舰载轻型机身",
    "fighter_equipment": "战斗机", "cas_equipment": "近距支援机", "nav_bomber_equipment": "海军轰炸机",
    "tac_bomber_equipment": "战术轰炸机", "strat_bomber_equipment": "战略轰炸机",
    "heavy_fighter_equipment": "重型战斗机", "transport_plane_equipment": "运输机",
    "light_tank_chassis": "轻型坦克", "medium_tank_chassis": "中型坦克", "heavy_tank_chassis": "重型坦克",
    "modern_tank_chassis": "现代坦克", "mechanized_equipment": "机械化装备",
    "armored_car_equipment": "装甲车", "motorized_rocket_equipment": "火箭炮车",
    "railway_gun_equipment": "列车炮", "floating_harbor_equipment": "浮动港口",
})
_UNIT_SHORT = dict(FORMATIONS)
_UNIT_SHORT.update({
    "infantry": "步", "artillery_brigade": "炮", "artillery": "炮",
    "anti_tank_brigade": "反坦", "anti_tank": "反坦", "anti_air_brigade": "防空", "anti_air": "防空",
    "cavalry": "骑", "motorized": "摩步", "mechanized": "机步",
    "light_armor": "轻坦", "medium_armor": "中坦", "heavy_armor": "重坦", "modern_armor": "现坦",
    "mountaineers": "山地", "marine": "陆战", "paratrooper": "伞兵",
    "bicycle_battalion": "自行车", "camelry": "骆驼", "irregular_infantry": "非正规步",
    "militia": "民兵", "armored_car": "装甲车", "amphibious_mechanized": "两栖机步",
    "amphibious_armor": "两栖坦", "rocket_artillery_brigade": "火箭炮", "mot_artillery_brigade": "摩炮",
})
_SUPPORT_SHORT = dict(SUPPORT)
_SUPPORT_SHORT.update({
    "engineer": "工兵连", "artillery": "支援炮", "logistics_company": "后勤连", "logistics": "后勤连",
    "anti_air": "支援防空", "anti_tank": "支援反坦", "recon": "侦察连", "mot_recon": "摩侦",
    "armored_car_recon": "装甲侦察", "light_tank_recon": "轻坦侦察", "signal_company": "通讯连",
    "signal": "通讯连", "military_police": "宪兵连", "field_hospital": "野战医院",
    "maintenance_company": "维修连", "flame_tank": "喷火坦", "medium_flame_tank": "喷火坦",
    "light_flame_tank": "轻喷火坦", "heavy_flame_tank": "重喷火坦", "pioneer_support": "工兵连",
    "rangers_support": "游骑兵", "super_heavy_artillery": "超重炮",
})
_STEP_PREFIX = re.compile(r"^(\d{1,2}[\.、])\s*(.*)$")
_VERDICT_PREFIX = re.compile(r"^结论[:：]\s*(.*)$")
_NOISE_INTEL = re.compile(
    r"请重新说明|请先|请指定|请说明|未找到|无法确认|无法核对|无法判断|没读到|没有读到|没有更多|"
    r"输入“继续”|本地没有|本次明细|未读取|数据不全|画面已变化|报告格式不完整|展开进攻修正"
)


def _clean_loc_value(text):
    text = _LOC_COLOR.sub("", text)
    return "".join(c for c in text if c.isprintable() and c not in MARKUP).strip()


class _GameLabels:
    """Lazy, thread-safe reader for HOI4 Simplified Chinese equipment/building/research labels."""

    def __init__(self, game_dir):
        self.game_dir = Path(game_dir) if game_dir else None
        self._lock = threading.Lock()
        self._loaded = False
        self._table = {}

    def load(self):
        if self._loaded:
            return self._table
        with self._lock:
            if self._loaded:
                return self._table
            raw = {}
            if self.game_dir is not None:
                loc_dir = self.game_dir / "localisation" / "simp_chinese"
                for filename in _LABEL_FILES:
                    path = loc_dir / filename
                    try:
                        text = path.read_text(encoding="utf-8-sig", errors="replace")
                    except OSError:
                        continue
                    for match in _LOC_ENTRY.finditer(text):
                        key, val = match.group(1), match.group(2)
                        if key.endswith(("_desc", "_short", "_plural")):
                            continue
                        if key not in raw:
                            raw[key] = val
            resolved = {}
            for key, val in raw.items():
                if "$" in val:
                    val = _LOC_REF.sub(lambda m: raw.get(m.group(1), ""), val)
                cleaned = _clean_loc_value(val)
                if cleaned and len(cleaned) <= 24:
                    resolved[key] = cleaned
            self._table = resolved
            self._loaded = True
            return self._table

    def name(self, key, default=""):
        if not isinstance(key, str) or not key:
            return default
        table = self.load()
        if key in table:
            return table[key]
        if key in _FALLBACK_LABELS:
            return _FALLBACK_LABELS[key]
        base = re.sub(r"_\d+$", "", key)
        if base in table:
            return table[base]
        if base in _FALLBACK_LABELS:
            return _FALLBACK_LABELS[base]
        return default


def _own_block(block, player):
    if not isinstance(block, Block):
        return False
    for key in ("owner", "country"):
        entries = [e for e in block.entries() if e.key == key]
        if entries and not (len(entries) == 1 and entries[0].operator == "=" and entries[0].value == player):
            return False
    return True


def _safe_tech_id(value):
    return (re.fullmatch(r"[a-z][a-z0-9_]{0,63}", value) is not None and not private_text(value)
            and value not in ("slot", "technology", "research"))


def _finite_num(value, low=0):
    return type(value) in (int, float) and low <= value <= 1e12 and math.isfinite(value)


def _line_shortage(line, player):
    parts = []
    for holder in line.blocks("resources"):
        if not _own_block(holder, player):
            continue
        candidates = [holder] + [e.value for e in holder.entries()
                                 if e.key is None and isinstance(e.value, Block) and _own_block(e.value, player)]
        for rec in candidates:
            res = rec.get("resource")
            need = rec.get("need")
            if res in _MAT_RESOURCES and _finite_num(need) and need > 0:
                parts.append(f"{_MAT_RESOURCES[res]}{need:g}")
    return "缺" + "/".join(parts[:2]) if parts else ""


def _fmt_factories(active, req, unit):
    if type(active) is int and active >= 0:
        if type(req) is int and req >= 0 and req != active:
            return f"{active}/{req}{unit}"
        return f"{active}{unit}"
    if type(req) is int and req >= 0:
        return f"需{req}{unit}"
    return ""


_LABEL_PREFIX = re.compile(r"^(依据|现状|建议|操作|阶段)[:：](.*)$", re.S)
_LEAK_PREFIX = re.compile(r"^顺手提醒[:：]\s*(.*)$", re.S)
_TOPIC_ICONS = (
    (re.compile(r"燃料|燃油"), "fuel"), (re.compile(r"人力|兵员"), "manpower"), (re.compile(r"补给"), "supply"),
    (re.compile(r"铁路"), "railway"), (re.compile(r"稳定度"), "stability"),
    (re.compile(r"战争支持|战支"), "war_support"), (re.compile(r"组织度"), "organisation"),
    (re.compile(r"政治点|政治力量"), "political_power"), (re.compile(r"指挥点|指挥力"), "command_power"),
    (re.compile(r"国策"), "focus"), (re.compile(r"(?<!海)军工|军用工厂"), "mil_factory"),
    (re.compile(r"民工|民用工厂"), "civ_factory"), (re.compile(r"科研|科技"), "research"),
)
_DETAILED = re.compile(
    r"路线|攻略|全面|全局|体检|详细|展开|清单|所有|都有哪些|阶段计划|装备趋势|数据核对|性能|出处|继续|"
    r"怎么玩|怎么打|开局|早战|编制|配比|船坞|产线|分配|合理吗|规划|建议|思路|教学|带玩|下一步|该做什么|怎么办"
)


def _topic_icon(icon, text):
    """The exact topic in the text wins. Otherwise a named icon only where it describes the text."""
    if icon.startswith("flag:") or not icon:
        return icon
    if re.match(r"^(?:事件|建议选|未能核对当前事件|依据[:：]弹窗)", text):
        return ""
    for pattern, name in _TOPIC_ICONS:
        if pattern.search(text):
            return name
    if re.search(r"船坞|潜艇|舰队|运输船|造舰|空军|海军|战斗机|轰炸机", text):
        return ""
    if icon == ARMY and not re.search(r"陆军|师团|步兵|装甲师|进攻|战斗|阵地|部队", text):
        return ""
    return icon


def _model_lines(question, lines):
    detailed = _DETAILED.search(question) or event_question(question)
    limit = MAX_LINES if detailed else MAX_LOCAL_LINES
    if len(lines) > limit and lines and lines[-1] == _SCOPE:
        lines = list(lines[:limit - 1]) + [_SCOPE]
    # A model label alone is not evidence for a sprite; preserve verified national flags.
    return [(icon if icon.startswith("flag:") else _topic_icon(ARMY, text), text)
            for icon, text in compact(lines, max_lines=limit)]


def _effect_text(option):
    if not option["effects"]:
        return "效果未核实"
    text = "；".join(option["effects"])
    return text + "，另有效果待核对" if option["partial"] else text


def _render_event(popup, advice):
    options = popup["options"]
    lines = [(ARMY, f"事件：{popup['title']}")]
    sources = [(ARMY, "依据：弹窗文字与本机事件规则")]
    if advice is not None:
        index, reason = advice
        lines.append((ARMY, f"建议选：{options[index]['text']}" + (f"，{reason}" if reason else "")))
        sources.append((ARMY, "依据：本国摘要与模型建议，需核对"))
    for option in options:
        lines.append((ARMY, f"{option['text']}：{_effect_text(option)}"))
    return compact(lines), sources


def _extract_mil_lines(country, player, labels, types=None, amounts=None):
    prod = country.block("production")
    if prod is None or not _own_block(prod, player):
        return []
    out = []
    for index, line in enumerate(prod.blocks("military_lines"), 1):
        if not _own_block(line, player):
            continue
        eq = line.block("equipment")
        eq_type = eq.get("type") if eq is not None and _own_block(eq, player) else None
        arch = line.get("archetype")
        variant = line_variant(line, player)
        token = (types or {}).get(variant) if variant is not None else None
        direct = labels.name(eq_type) or labels.name(arch)
        title = labels.name(token) or direct
        if not title:
            title = f"第{index}条未识别型号" if variant is not None else "装备"
        active = line.get("active_factories")
        req = line.get("requested_factories")
        fac = _fmt_factories(active, req, "厂")
        notes = []
        eff_block = line.block("factory_efficiencies")
        eff = active_efficiency(active, eff_block.bare()) if eff_block is not None and _own_block(eff_block, player) else None
        if eff is not None:
            notes.append(f"效{round(eff)}%")
        daily = line.get("daily_output")
        if _finite_num(daily) and daily > 0:
            notes.append(f"日{daily:g}")
        else:
            speed, cost = line.get("speed"), line.get("cost")
            if _finite_num(speed) and speed > 0 and _finite_num(cost) and cost > 0:
                calc = round(speed / cost, 1)
                if calc > 0:
                    notes.append(f"日约{calc:g}")
        short = _line_shortage(line, player)
        if short:
            notes.append(short)
        amount = (amounts or {}).get(variant) if variant is not None else None
        if amount is not None:
            notes.append(f"变体库存{amount}")
        suffix = f"({','.join(notes)})" if notes else ""
        if fac or suffix:
            out.append(f"{title}: {fac}{suffix}")
    return out


def _extract_naval_lines(country, player, labels, types=None, amounts=None):
    prod = country.block("production")
    if prod is None or not _own_block(prod, player):
        return []
    out = []
    for block_key, prefix in (("naval_lines", ""), ("ship_refit_lines", "改装")):
        for line in prod.blocks(block_key):
            if not _own_block(line, player):
                continue
            eq = line.block("equipment")
            ship = line.block("ship")
            variant = line_variant(line, player)
            candidates = (
                (types or {}).get(variant) if variant is not None else None,
                eq.get("type") if eq is not None and _own_block(eq, player) else None,
                line.get("archetype"),
                ship.get("definition") if ship is not None and _own_block(ship, player) else None,
                ship.get("type") if ship is not None and _own_block(ship, player) else None,
                line.get("definition"),
                line.get("type"),
                line.get("ship"),
            )
            title = ""
            for cand in candidates:
                title = labels.name(cand)
                if title:
                    break
            if not title:
                title = (prefix + f"第{len(out) + 1}条未识别型号") if variant is not None else (
                    "舰船改装" if prefix else "舰船")
            elif prefix and not title.startswith(prefix):
                title = prefix + title
            fac = _fmt_factories(line.get("active_factories"), line.get("requested_factories"), "坞")
            short = _line_shortage(line, player)
            amount = (amounts or {}).get(variant) if variant is not None else None
            notes = [note for note in (short, f"变体库存{amount}" if amount is not None else "") if note]
            suffix = f"({','.join(notes)})" if notes else ""
            if fac or suffix:
                out.append(f"{title}: {fac}{suffix}")
    return out


def _extract_construction(country, player, labels):
    prod = country.block("production")
    if prod is None or not _own_block(prod, player):
        return []
    general = prod.block("general_lines")
    if general is None or not _own_block(general, player):
        return []
    grouped = {}
    for entry in general.entries():
        if entry.key != "building" or entry.operator != "=" or not isinstance(entry.value, Block):
            continue
        row = entry.value
        if not _own_block(row, player):
            continue
        btype = row.get("type")
        nested = row.block("building")
        if not isinstance(btype, str) and nested is not None and _own_block(nested, player):
            btype = nested.get("template")
        title = labels.name(btype) if isinstance(btype, str) else ""
        if not title:
            title = "建筑"
        is_repair = row.get("repair") == "yes"
        key = (("修复" + title) if is_repair else title)
        active = row.get("active_factories")
        prev_fac, prev_cnt, prev_unknown = grouped.get(key, (0, 0, 0))
        if type(active) is int and active >= 0:
            grouped[key] = (prev_fac + active, prev_cnt + 1, prev_unknown)
        else:
            grouped[key] = (prev_fac, prev_cnt + 1, prev_unknown + 1)
    out = []
    for title, (fac, cnt, unknown) in list(grouped.items())[:8]:
        if fac > 0:
            text = f"{title}: {fac}厂({cnt - unknown}处)"
            out.append(text + (f"，另有{unknown}处投入未知" if unknown else ""))
        elif unknown:
            out.append(f"{title}: 投入未知({unknown}处)")
        else:
            out.append(f"{title}: 排队{cnt}处")
    return out


def _extract_research(country, player, labels):
    tech = country.block("technology")
    slots = None
    if tech is not None and _own_block(tech, player):
        slots = tech.block("slots")
    if slots is None:
        slots = country.block("research") or country.block("research_status")
    if slots is None or not _own_block(slots, player):
        return []
    out = []
    for key, item in slots.children():
        if not _own_block(item, player):
            continue
        tech_id = item.get("technology") if isinstance(item.get("technology"), str) else key
        if not isinstance(tech_id, str) or tech_id.lower() in ("empty", "none"):
            continue
        title = labels.name(tech_id) or (_plain(tech_id) if _safe_tech_id(tech_id) else "")
        if not title:
            continue
        prog = item.get("progress")
        if _finite_num(prog) and 0 < prog <= 100:
            pct = round(prog * 100) if prog <= 1 else round(prog)
            out.append(f"{title}({pct}%)")
        else:
            out.append(title)
        if len(out) >= 8:
            break
    return out


def _extract_equipment_stock(country, player, labels, types=None, amounts=None):
    rows = []
    for arch, stock in national(country, player).items():
        if stock is None:
            continue
        title = labels.name(arch)
        if not title:
            continue
        parts = []
        if stock.shortage is not None:
            parts.append(f"缺{stock.shortage}")
        if stock.amount is not None:
            parts.append(f"库{stock.amount}")
        if stock.net is not None:
            parts.append(f"日净{stock.net:+}" if stock.net else "日净0")
        if parts:
            short = stock.shortage or 0
            rows.append((0 if short > 0 else 1, -short, f"{title}: {' '.join(parts)}"))
    for key, amount in (amounts or {}).items():
        if amount is None:
            continue
        name = labels.name((types or {}).get(key))
        rows.append((2, 0, f"{name or '未识别型号'}变体库存{amount}"))
    rows.sort(key=lambda item: (item[0], item[1]))
    return [text for _, _, text in rows]


def _extract_diplomacy(country, player):
    """Extract strictly own-country war/wargoal/faction status tags (never enemy troops/factories)."""
    if country is None or not player:
        return []
    out = []
    at_war = country.get("at_war")
    if at_war == "yes":
        out.append("状态: 交战中")
    elif at_war == "no":
        out.append("状态: 和平期")
    wars, wargoals = [], []
    for holder_key in ("diplomacy", "relations", "active_wars"):
        holder = country.block(holder_key)
        if holder is None or not _own_block(holder, player):
            continue
        for key, child in holder.children():
            if not key or not TAG.fullmatch(key) or key == player:
                continue
            if child.get("war") == "yes" and key not in wars:
                wars.append(key)
            if (child.get("is_wargoal") == "yes" or child.block("justifying_wargoal") is not None) and key not in wargoals:
                wargoals.append(key)
    faction = country.get("faction")
    if isinstance(faction, str) and faction.strip() and not private_text(faction):
        out.append("阵营: " + _plain(faction)[:20])
    if wars:
        out.append("交战对象: " + "、".join(wars[:6]))
    if wargoals:
        out.append("正在造宣称: " + "、".join(wargoals[:4]))
    return out[:4]


def _extract_navy_composition(country, player, labels):
    """Parse real HOI4 1.20.2.1 units -> fleet -> task_force -> ship -> definition counts."""
    units = country.block("units") if country is not None else None
    if units is None or not _own_block(units, player):
        return []
    counts = Counter()
    for fleet in units.blocks("fleet"):
        if not _own_block(fleet, player):
            continue
        for tf in fleet.blocks("task_force"):
            if not _own_block(tf, player):
                continue
            for ship in tf.blocks("ship"):
                if not _own_block(ship, player):
                    continue
                defn = ship.get("definition")
                if isinstance(defn, str) and defn:
                    name = labels.name(defn) or _FALLBACK_LABELS.get(defn, "") or defn
                    counts[name] += 1
    if not counts:
        return []
    return [f"{name}: {cnt}艘" for name, cnt in counts.most_common(6)]


def _extract_occupation_summary(country, player, atlas=None):
    """Parse real HOI4 1.20.2.1 occupation_status -> occupation -> TAG resistance/compliance."""
    occ = country.block("occupation_status") if country is not None else None
    if occ is None or not _own_block(occ, player):
        return []
    holder = occ.block("occupation")
    if holder is None:
        return []
    rows = []
    for otag, blk in holder.children():
        if not otag or not TAG.fullmatch(otag) or not isinstance(blk, Block):
            continue
        rv = blk.get("resistance")
        cv = blk.get("compliance")
        res_pct = None
        comp_pct = None
        if _finite_num(rv, low=0):
            res_pct = round(rv * 100, 1) if 0 < rv <= 1 else (round(rv, 1) if rv <= 100 else None)
        if _finite_num(cv, low=0):
            comp_pct = round(cv * 100, 1) if 0 < cv <= 1 else (round(cv, 1) if cv <= 100 else None)
        if res_pct is None and comp_pct is None:
            continue
        cname = atlas.country_name(otag) if atlas is not None else otag
        parts = []
        if res_pct is not None:
            parts.append(f"抵抗{res_pct:g}%")
        if comp_pct is not None:
            parts.append(f"顺从{comp_pct:g}%")
        rows.append((-(res_pct or 0), f"{cname}: {' '.join(parts)}"))
    rows.sort(key=lambda item: item[0])
    return [text for _, text in rows[:6]]


def _extract_army_composition(country, player, labels, extra_templates=None):
    divs, _ = divisions(country, player)
    if not divs:
        return []
    raw_divs = {}
    if extra_templates:
        units = country.block("units") if country is not None else None
        if units is not None and _own_block(units, player):
            for d in units.blocks("division"):
                if not _own_block(d, player):
                    continue
                id_blk = d.block("id")
                tid_blk = d.block("division_template_id")
                if id_blk is not None and tid_blk is not None:
                    dkey = (id_blk.get("type"), id_blk.get("id"))
                    tkey = (tid_blk.get("type"), tid_blk.get("id"))
                    if tkey in extra_templates:
                        raw_divs[dkey] = extra_templates[tkey]
                    elif (None, tid_blk.get("id")) in extra_templates:
                        raw_divs[dkey] = extra_templates[(None, tid_blk.get("id"))]
    counts = Counter()
    for div in divs:
        regs = div.regiments
        sup_list = div.support
        if not regs and div.key in raw_divs:
            regs, sup_list, _ = raw_divs[div.key]
        parts = []
        if regs:
            for unit, cnt in regs.most_common(3):
                uname = _UNIT_SHORT.get(unit) or labels.name(unit)
                if uname:
                    parts.append(f"{uname}×{cnt}")
        if sup_list:
            sup = [_SUPPORT_SHORT.get(s) or labels.name(s) for s in sup_list]
            sup = [s for s in sup if s][:2]
            if sup:
                parts.append("+".join(sup))
        if parts:
            counts["+".join(parts)] += 1
    return [f"{comp}: {cnt}师" for comp, cnt in counts.most_common(8)]


class Disconnected(Exception):
    pass


def _citation(ref):
    return "%s %s · %s" % (ref.label, ref.code, ref.version)


def _plain(text):
    return "".join(c for c in text if c.isprintable() and c not in MARKUP).strip()


def _is_disconnect(exc):
    if isinstance(exc, OSError):
        return True
    return isinstance(exc, pipe_client.ProbeError) and str(exc).startswith(DISCONNECT_PREFIXES)


def _status_dict(raw):
    if not isinstance(raw, str):
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _valid_pid(pid):
    return isinstance(pid, int) and not isinstance(pid, bool) and pid > 0


def _scan_log(path):
    single = multi = -1
    position = 0
    try:
        with open(path, "rb") as handle:
            for line in handle:
                found = line.rfind(SINGLE_MARK)
                if found >= 0:
                    single = position + found
                found = line.rfind(MULTI_MARK)
                if found >= 0:
                    multi = position + found
                position += len(line)
    except OSError:
        return (None, None)
    if single < 0 and multi < 0:
        return (None, None)
    if multi > single:
        return ("multi", multi)
    return ("single", single)


def _collect_icons(game_dir):
    available = icons.collect(game_dir)
    lower = {name.lower(): name for name in available}
    found = {}
    for concept, name in ICON_MAP.items():
        real = lower.get(name.lower())
        if real:
            found[concept] = icons.reference(real)
    return found


class Session:
    def __init__(self, client, coach, focus, game_log, clock=time.monotonic, *, auto_alerts=False, llm_first=False,
                 allow_full_intel=False, on_history=None, on_aar=None):
        self.client = client
        self.coach = coach
        self._focus_factory = focus
        self.game_log = Path(game_log)
        self.clock = clock
        self._on_history = on_history
        self._on_aar = on_aar
        self._hotkey_spec = "ALT+C"
        self._toggle_tip = DEFAULT_TOGGLE_TIP
        self._panel_size = self._read_panel_size()
        self._novice_mode = self._read_novice_mode()
        self.recorder = aar.CampaignRecorder()
        self._last_facts = {}
        self._last_combat_details = ()
        self.connected = False
        self.hint = ""
        self.game_dir = None
        self.focus = None
        self.desk = None
        self.labels = None
        self.atlas = None
        self.world_intel = None
        self.icons = {}
        self.pid = None
        self.encoding = "utf-8"
        self.pound = POUND.encode("utf-8")
        self.newline = b"\\n"
        self.written = {}
        self.notice = []
        self.history = []
        self.more = []
        self.alerts = Alerts()
        self._nudges = []
        self.campaign_coach = CampaignCoach()
        self._alert_index, self._alert_since = 0, None
        self.had_alerts = False
        self.paused = True
        self.auto_alerts = auto_alerts
        self.llm_first = llm_first
        self.allow_full_intel = allow_full_intel
        self.events = None
        self._capture_armed = False
        self._auto_probe = None
        self.anchor = None
        self.local = (None, None, 0)
        self._generation = 0
        self.player = None
        self.last_check = None
        self._stat = None
        self._scan = (None, None)
        self.capture = None
        self.capture_factory = Capture
        self.library = Library()
        self.sources = []
        self.supported = False
        self.exe = None
        self.battle_action = None
        self._ready_ticket = None

    # ------------------------------------------------------------ connect

    def connect(self, status):
        if self.desk is not None:
            self.close()
        self.connected = False
        self.hint = ""
        if status.get("plugin") != PLUGIN_VERSION:
            self.hint = "插件版本是 %s，需要 %s。请打开随军参谋.exe 重新安装插件。" % (status.get("plugin"), PLUGIN_VERSION)
            return False
        if status.get("supported") is False:
            self.hint = "游戏版本不受支持，已停用读取和输入。请使用 1.20.2.1.0f3f 或等待适配。"
            return False
        modules = status.get("modules")
        exe = status.get("exe")
        pid = status.get("pid")
        if not (_valid_pid(pid) and isinstance(modules, dict) and isinstance(exe, str) and exe):
            self.hint = "插件状态不完整，请重新启动游戏后再试。"
            return False
        if not (modules.get("text") and modules.get("box") and status.get("present")):
            self.hint = "游戏还没有准备好文字和面板功能，请进入主菜单或对局后稍等。"
            return False
        self.game_dir = Path(exe).parent
        self.performance = Performance()
        self.events = EventIndex(self.game_dir)
        self._capture_armed = False
        self.pid = pid
        self.encoding = self._read_encoding()
        if self.encoding is None:
            self.hint = "正在等待游戏加载文字，请稍候……"
            return False
        self._read_markers()
        try:
            self.icons = _collect_icons(self.game_dir)
        except OSError:
            self.icons = {}
        self.focus = self._focus_factory(self.game_dir) if self._focus_factory else None
        self.desk = Desk(self.game_dir)
        self.labels = _GameLabels(self.game_dir)
        self.atlas = WorldAtlas(self.game_dir)
        self.world_intel = WorldIntel(self._probe, self.atlas, self.clock)
        self.supported = status.get("supported") is True
        self.exe = exe
        self.close_capture()
        self._reset_visual()
        self.coach.reset()
        self.written = {}
        self.history = []
        self.more = []
        self.alerts = Alerts()
        self._nudges = []
        self.campaign_coach.reset()
        self.recorder.reset()
        self._last_facts = {}
        self._last_combat_details = ()
        self._panel_size = self._read_panel_size()
        self._novice_mode = self._read_novice_mode()
        self._alert_index, self._alert_since = 0, None
        self.had_alerts = False
        self.paused = True
        self._sync_hotkey()
        self._auto_probe = None
        self.anchor = None
        self.player = None
        self.last_check = None
        self.local = self._local_campaign()
        self.notice = self._build_notice()
        self.connected = True
        self._write_log()
        self._write(KEY_TITLE, TITLE)
        self._write(KEY_STATUS, STATUS_READY)
        self._write(KEY_ALERT, "")
        self._write(KEY_ALERT_TIP, self._toggle_tip)
        self._emit_history()
        self._emit_aar()
        return True

    def _read_panel_size(self):
        fn = getattr(self.coach.store, "panel_size", None)
        try:
            val = fn() if callable(fn) else "standard"
            return val if val in ("compact", "standard", "large") else "standard"
        except Exception:
            return "standard"

    def _read_novice_mode(self):
        fn = getattr(self.coach.store, "novice_mode_enabled", None)
        try:
            return (fn() is True) if callable(fn) else True
        except Exception:
            return True

    def _compact(self, lines, max_lines=MAX_LINES):
        return compact(lines, max_lines=max_lines, max_cells=cells_for_panel(self._panel_size))

    def _aar_markdown(self):
        f = self._last_facts or {}
        checklist = self.campaign_coach.summary(f) if f else ()
        leaks = audit_leaks(f) if f else ()
        op_sum = ""
        if f.get("game_year") == 1936:
            ev = opener.evaluate_opener(self.player, f, novice_mode=self._novice_mode)
            op_sum = f"1936开局进度：{ev['done']}/{ev['total']}项"
        return self.recorder.render_markdown(leaks=leaks, checklist=checklist, opener_summary=op_sum)

    def _emit_aar(self):
        cb = self._on_aar
        if callable(cb):
            try:
                cb(self._aar_markdown() if self.recorder.has_data() else "")
            except Exception:
                pass

    def _sync_hotkey(self):
        fn = getattr(self.coach.store, "hotkey", None)
        spec = "ALT+C"
        if callable(fn):
            try:
                val = fn()
                if isinstance(val, str) and val.strip():
                    spec = val.strip().upper()
            except Exception:
                spec = "ALT+C"
        self._hotkey_spec = spec
        self._toggle_tip = DEFAULT_TOGGLE_TIP if spec == "ALT+C" else f"打开或关闭随军参谋面板（快捷键 {spec}）"
        if spec != "ALT+C":
            from .settings import parse_hotkey
            vk, mods = parse_hotkey(spec)
            self._probe("hotkey.set", str(vk), str(mods))

    def _read_encoding(self):
        hex_text = self._probe("loc.hex", KEY_ENCODING)
        if not hex_text:
            return None
        return codec_hoi.detect_encoding(hex_text)

    def _read_markers(self):
        hex_text = self._probe("loc.hex", KEY_MARKERS)
        markers = codec_hoi.parse_markers(codec_hoi.from_hex(hex_text) or b"") if hex_text else None
        if markers and markers["pound"] and markers["linebreak"]:
            self.pound = markers["pound"]
            self.newline = markers["linebreak"]
        else:
            self.pound = POUND.encode(self.encoding, "replace")
            self.newline = b"\\n"

    def _build_notice(self):
        lines = []
        if self.local[0] != "single":
            lines.append(RESTRICTED)
        try:
            user_root = self.game_log.parent.parent
            if health.ironman_enabled(user_root) is True:
                lines.append("提示：上次开局为铁人模式，铁人下参谋面板会自动隐藏，请开非铁人局。")
        except Exception:
            pass
        try:
            profile = self.coach.store.load()
        except Exception:
            lines.append(SETTINGS_HINT)
        else:
            if profile is None:
                lines.append(OFFLINE_HINT)
        return lines

    # ------------------------------------------------------------ loop

    def step(self):
        if not self.connected:
            return
        try:
            self._step()
        except Disconnected:
            self.close()
            raise

    def _step(self):
        now = self.clock()
        if self.last_check is None or now - self.last_check >= LOG_INTERVAL:
            self.last_check = now
            local = self._local_campaign()
            if local != self.local:
                self._refresh(local, None)
        self._sync_capture(self.local)
        # Serve a queued question first: its fresh snapshot can also satisfy a due alert.
        ticket = self.capture.ticket() if self.capture is not None else None
        ready, self._ready_ticket = self._ready_ticket, None
        question = self._poll()
        if question is _EMPTY:
            self._ready_ticket = ticket
        elif question:
            started = self.clock()
            previous = self.history[0] if self.history else None
            self._handle(question, ticket if ticket == ready else None)
            if self.history and self.history[0] is not previous and self.history[0][0] not in ("性能", "性能诊断"):
                self.performance.answer_seconds = self.clock() - started
            return

        if self.paused and self.auto_alerts and self.local[0] in ("single", "multi"):
            if self._auto_probe is None or now - self._auto_probe >= ALERT_ACTIVE_INTERVAL:
                self._auto_probe = now
                player = self._read_player()
                if player is not None:
                    self.player = player
                    self.paused = False
                    self.anchor = now
                    self._check_alerts(now)
        if not self.paused and self._alert_due(now):
            self.anchor = now
            self._check_alerts(now)
        else:
            combined = self._combined_alerts()
            if len(combined) > 1 and self._alert_since is not None and now - self._alert_since >= ALERT_ROTATE_INTERVAL:
                self._alert_index = (self._alert_index + 1) % len(combined)
                self._alert_since = now
                self._write(KEY_ALERT, self._alert_bubble())

    def _alert_due(self, now):
        if self.paused:
            return self.auto_alerts and self.local[0] in ("single", "multi")
        interval = ALERT_ACTIVE_INTERVAL if self.alerts.active else ALERT_INTERVAL
        return self.anchor is not None and now - self.anchor >= interval

    def _poll(self):
        try:
            return self.client.call("submit.poll", INPUT_BOX)
        except pipe_client.ProbeError as exc:
            message = str(exc)
            if message == "empty":
                return _EMPTY
            if message == "timeout":
                self._write(KEY_STATUS, STATUS_NO_PLUGIN)
            elif _is_disconnect(exc):
                raise Disconnected(message) from None
            return None
        except OSError as exc:
            raise Disconnected(str(exc)) from None

    def _handle(self, raw, ticket=None):
        if private_text(raw) or self.coach.contains_key(raw):
            self._drop_frame()
            self.desk.change_topic()
            self.sources = []
            self._write(KEY_STATUS, PRIVATE_STATUS)
            return
        question = _plain(raw)
        if not question:
            return
        if question == CLEAR_COMMAND:
            self._drop_frame()
            self._clear()
            return
        local, player = self._sync()
        toggled = novice.toggle_novice_command(question)
        if toggled is not None:
            self._drop_frame()
            self._novice_mode = toggled
            fn = getattr(self.coach.store, "set_novice_mode", None)
            if callable(fn):
                try:
                    fn(toggled)
                except Exception:
                    pass
            msg = (
                "已开启新手白话模式：术语附白话解释并提示快捷键"
                if toggled
                else "已切换为老手精简模式：减少术语解释和界面提示"
            )
            self._push_round(question, self._compact([(ARMY, msg)]), player)
            return
        if question in EXPORT_AAR_COMMANDS:
            self._drop_frame()
            self.sources = []
            try:
                md = self._aar_markdown()
                path = aar.export_markdown(md, tag=player or self.recorder.tag)
                self._emit_aar()
                lines = [
                    (ARMY, "结论：战后复盘报告已导出为 Markdown"),
                    (ARMY, f"文件：{path.name}"),
                    (ARMY, "桌面端「对话记录」页也可随时一键导出"),
                ]
            except Exception:
                lines = [(ARMY, "导出复盘失败，请检查文档目录写入权限")]
            self._push_round(question, self._compact(lines), player)
            return
        if question in ("性能", "性能诊断"):
            self._drop_frame()
            self.sources = []
            self._push_round(question, self.performance.lines(), player)
            return
        self._write(KEY_STATUS, STATUS_THINKING)
        if question in (ALERTS_COMMAND, MORE_COMMAND):
            self._drop_frame()
            self.desk.change_topic()
            self.sources = []
            if question == ALERTS_COMMAND:
                self._alerts_command(player)
            else:
                self._more_command()
            return
        if SOURCE_QUESTION.fullmatch(question):
            self._drop_frame()
            self._push_round(question, self._compact(self.sources or NO_SOURCES), player)
            return
        report = unicodedata.normalize("NFKC", question).replace("\u2212", "-")
        report = re.sub(r"^(?:本场|这场(?:战斗)?|当前)\s*", "", report)
        manual = MANUAL_BATTLE.fullmatch(report)
        if manual or re.search(r"我方\s*(?:进攻|战斗)\s*修正(?:\s*:|\s+|.*[%\d])", report):
            self._drop_frame()
            self.desk.change_topic()
            self._reset_focus()
            self.coach.reset()
            lines = self._manual_battle(manual) if manual else []
            self.battle_action = EXTRA.get(manual[1], "展开己方进攻修正，核对其他减益") if lines else None
            self.sources = [(ARMY, "依据：玩家描述的战斗修正")] if lines else []
            if lines:
                self._accept(player)
            self._push_round(question, compact(lines or SEE_ALT_LINES), player)
            return
        previous, self.battle_action = self.battle_action, None
        if previous and re.fullmatch(r"(?:然后呢?|下一步呢?|具体(?:怎么做|怎么操作|点哪里)|怎么办|继续)[？?。！! ]*", question):
            self._drop_frame()
            self.sources = []
            self._push_round(question, compact([(ARMY, previous), (ARMY, "换了战斗请重新悬停后按 Alt+C")]), player)
            return
        read_at = self.clock()
        facts, country = self._read_country(player)
        if player and not re.match(r"^(?:数据核对|装备\s*核对)", question):
            if self.desk.strategy.observe(country, player):
                self._refresh(local, player)
                self.desk.strategy.observe(country, player)
        frame = self._take_frame(ticket)
        try:
            if question.startswith("数据核对"):
                self.desk.change_topic()
                report, question = question[len("数据核对"):], "数据核对"
                enriched = self._enrich_facts(facts, country, player)
                lines = compact(calibration(enriched, country, player, report))
                sources = [(ARMY, "依据：本机读取的本国数据")] if country is not None else []
            else:
                lines, sources = self._answer(raw, question, facts, frame, local, player, country)
        finally:
            self._drop_frame()
        if not self.connected:
            raise Disconnected("game process changed")
        if lines == [PRIVATE_REPLY]:
            self.sources = []
            self._write(KEY_STATUS, PRIVATE_STATUS)
            return
        self._require_process()
        after_local = self._local_campaign()
        after_player = self._read_player()
        if after_local != local or after_player != player:
            self._refresh(after_local, after_player)
            return
        self.sources = sources
        if facts:
            try:
                enriched_snap = self._enrich_facts(facts, country, player)
                self._last_facts = enriched_snap
                cname = self.atlas.country_name(player) if self.atlas is not None and player else (player or "")
                route = getattr(self.campaign_coach, "_route", None) or getattr(self.desk.strategy, "goal", None)
                self.recorder.observe(player, cname, enriched_snap, alerts=self._combined_alerts(), route=route)
            except Exception:
                pass
        if facts and self._alert_due(read_at):
            self.anchor = read_at
            self._update_alerts(facts, read_at)
        self._accept(player)
        self._push_round(question, lines, player)

    def _answer(self, raw, question, facts, frame, local, player, country):
        """Returns (lines, citations). Citations come only from evidence this answer actually used."""
        if LOOKUP.search(question) and not LOCAL_COMMAND.search(question):
            self.desk.change_topic()
            self._reset_focus()
            self.coach.reset()
            return self._lookup(question)
        valid = self._guard(frame, facts, local, player)

        def campaign():
            return self._same_campaign(local, player)

        if event_question(question) and not LOCAL_COMMAND.search(question):
            return self._event(facts, frame, valid, campaign)

        novice_reply = novice.answer_novice(question)
        if novice_reply is not None and not LOCAL_COMMAND.search(question):
            self.desk.change_topic()
            self.coach.reset()
            return self._compact(novice_reply[0]), novice_reply[1]

        def choose(report):
            if not (country is not None and player and self.supported and local[0] in ("single", "multi")):
                return None
            attempted = False

            def authorized():
                nonlocal attempted
                attempted = campaign() and self.supported
                return attempted

            choice = self.coach.compare(report.comparison, report.options, authorized)
            if not attempted:
                return None
            if not campaign():  # The final publish guard refreshes the campaign.
                return None, None
            # Even a refusal or timeout can outlive the selected division or line.
            _, fresh = self._read_country(player)
            return (choice if self.supported else None), fresh

        direct = _LOCAL_READING.fullmatch(question) or direct_experience(question)
        hint = None
        failed = False
        try:
            reply = self.desk.answer(question, country, facts, player, self.focus, choose)
            if reply is None and not direct:
                hint = self.desk.strategy.hint(question, facts | ({"tag": player} if player else {}))
        except Disconnected:
            raise
        except Exception:
            self.desk.change_topic()
            self._reset_focus()
            reply = [(ARMY, "本次明细无法核对，请重试")], []
            failed = True
        if self.llm_first and self._llm_ready() and not failed and not hint and not direct and (
                reply is None or question.rstrip("？?。 ") == "生产线效率"):
            return self._answer_llm_first(raw, question, facts, frame, player, country, valid, campaign,
                                          reply[0] if reply else ())
        if reply is not None:
            self.coach.reset()
            lines, sources = reply
            return self._compact(lines), sources
        if direct:
            try:
                direct_lines = diagnose(question, facts)
            except Exception:
                direct_lines = []
            if direct_lines:
                if not direct_experience(question):
                    direct_lines = direct_lines[:2]
                self.coach.remember_reading(question, facts)
                return self._compact(direct_lines), [(ARMY, "依据：本机读取的本国数据")]
        # Local 1936 opener, 1.20 designer blueprints, and red-bubble diagnostics work offline too.
        if opener.opener_question(question):
            enriched = self._enrich_facts(facts, country, player)
            lines, sources = opener.render_opener(player, enriched, novice_mode=self._novice_mode)
            self.coach.reset()
            return self._compact(lines), sources
        dtopic = designer.designer_topic(question)
        if dtopic is not None:
            enriched = self._enrich_facts(facts, country, player)
            techs = designer.extract_researched_techs(country, player)
            lines, sources = designer.recommend_template(dtopic, techs, enriched, novice_mode=self._novice_mode)
            self.coach.reset()
            return self._compact(lines), sources
        if combat_diag.red_bubble_question(question):
            enriched = self._enrich_facts(facts, country, player)
            obs = None
            if valid():
                resolve = getattr(self.focus, "resolve_title", None) or (lambda text: None)
                try:
                    obs = observe(frame, question, resolve)
                except Exception:
                    obs = None
            lines, sources = combat_diag.diagnose_red_bubble(
                question, enriched, combat_details=self._last_combat_details,
                obs=obs, novice_mode=self._novice_mode,
            )
            self.coach.reset()
            return self._compact(lines), sources
        if self.focus is not None:
            try:
                lines, sources = self._focus(question, facts, frame, valid, campaign)
            except Disconnected:
                raise
            except Exception:
                return [(ARMY, FOCUS_UNKNOWN)], []
            if lines:
                self.coach.reset()
                return self._compact(lines), sources
        topic = battle_topic(question)
        if topic:
            lines, sources = self._battle(question, facts, frame, player, valid)
            if lines:
                self.coach.reset()
                return self._compact(lines), sources
            if topic == "specific":
                self.coach.reset()
                return self._compact(SEE_ALT_LINES), []
        try:
            local_lines = diagnose(question, facts)
        except Exception:
            local_lines = []
        if self._novice_mode and local_lines:
            local_lines = novice.append_ui_hint(local_lines, question, facts)
        if hint:
            self.coach.reset()
            return self._compact([hint] + local_lines), [(ARMY, "依据：本局目标与可用的本国读数")]
        if not campaign():
            return [], []
        enriched = self._enrich_facts(facts, country, player)
        try:
            lines = self.coach.ask(raw, enriched, local_lines)
        except Exception:
            return [("", GENERIC_FAILURE)], []
        if lines == [PRIVATE_REPLY]:
            return lines, []
        return _model_lines(question, lines or []), []

    def _read_plugin_event(self):
        raw = self._probe("event.get")
        if not isinstance(raw, str) or not raw:
            return None
        try:
            data = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        title = data.get("title")
        options = data.get("options")
        if not isinstance(title, str) or not isinstance(options, list):
            return None
        return title, [item for item in options if isinstance(item, str)]

    def _event(self, facts, frame, valid, campaign=None):
        """Read the visible popup once (plugin live widgets first, OCR fallback). The model may only choose a visible label."""
        self.desk.change_topic()
        self.coach.reset()
        unchecked = ([(ARMY, EVENT_UNCHECKED), (ARMY, EVENT_HINT)], [])
        if self.events is None:
            self.events = EventIndex(self.game_dir)
        check_campaign = campaign if campaign is not None else valid
        # Try direct plugin widget read first (works while paused without OCR).
        try:
            live = self._read_plugin_event()
            if live is not None and check_campaign():
                title, options = live
                popup = self.events.match_text(title, options)
                if popup is not None and check_campaign():
                    enriched = self._enrich_facts(facts, None, facts.get("tag"))
                    advice = self.coach.advise_event(enriched, popup, check_campaign) if len(popup["options"]) >= 2 else None
                    if not check_campaign():
                        return unchecked
                    return _render_event(popup, advice)
        except Disconnected:
            raise
        except Exception:
            pass
        if not valid():
            return unchecked
        try:
            rows = frame.read()
            if not valid() or not rows:
                return unchecked
            popup = self.events.match(rows)
        except Disconnected:
            raise
        except Exception:
            return unchecked
        if popup is None or not valid():
            return unchecked
        advice = self.coach.advise_event(facts, popup, valid) if len(popup["options"]) >= 2 else None
        if not valid():
            return unchecked
        return _render_event(popup, advice)

    def _llm_ready(self):
        try:
            profile = self.coach.store.load()
            if not profile:
                return False
            key = self.coach.store.key(profile)
            return bool(key or loopback(urlsplit(normalize(profile).endpoint).hostname))
        except Exception:
            return False

    def _gather_local_intel(self, question, facts, frame, player, country, valid, campaign, line_rows=()):
        """Collect verified local game-file facts as context for the LLM without hijacking the answer."""
        intel = []

        def add_rows(rows):
            for _, text in rows or ():
                cleaned = _plain(text)
                if (not cleaned or private_text(cleaned) or _NOISE_INTEL.search(cleaned)
                        or cleaned in intel):
                    continue
                intel.append(cleaned)
                if len(intel) >= 6:
                    return

        if self.focus is not None and len(intel) < 6:
            try:
                rows, _ = self._focus(question, facts, frame, valid, campaign)
                add_rows(rows)
            except Disconnected:
                raise
            except Exception:
                pass
        if battle_topic(question) and len(intel) < 6:
            try:
                rows, _ = self._battle(question, facts, frame, player, valid)
                add_rows(rows)
            except Disconnected:
                raise
            except Exception:
                pass
        add_rows(line_rows)
        return intel

    def _full_intel_enabled(self):
        if not self.allow_full_intel:
            return False
        fn = getattr(self.coach.store, "full_intel_enabled", None)
        try:
            return (fn() is True) if callable(fn) else False
        except Exception:
            return False

    def _answer_llm_first(self, raw, question, facts, frame, player, country, valid, campaign, line_rows=()):
        """Route every gameplay question directly to the LLM, supplying live country facts + local game intel."""
        if not campaign():
            return [], []
        self.campaign_coach.note_question(question, player)
        enriched = self._enrich_facts(facts, country, player)
        world_used = False
        if self._full_intel_enabled() and self.world_intel is not None:
            self._write(KEY_STATUS, STATUS_READING_WORLD)
            focus_names = None
            if self.focus is not None:
                rules = getattr(self.focus, "_cached_rules", None)
                if rules is None and hasattr(self.focus, "_rules"):
                    try:
                        rules = self.focus._rules
                    except Exception:
                        rules = None
                if rules is not None and hasattr(rules, "names"):
                    focus_names = rules.names
            try:
                world_data = self.world_intel.collect(question, player, country, enriched, focus_names=focus_names)
            except Disconnected:
                raise
            except Exception:
                world_data = {}
            if world_data:
                if world_data.get("game_date") and not enriched.get("game_date"):
                    enriched["game_date"] = world_data["game_date"]
                if world_data.get("game_year") is not None and enriched.get("game_year") is None:
                    enriched["game_year"] = world_data["game_year"]
                for key in ("world_overview", "strait_status", "foreign_countries", "region_intel",
                            "world_mechanics", "war_comparison"):
                    if world_data.get(key):
                        enriched[key] = world_data[key]
                        world_used = True
                eq_map = world_data.get("global_variant_types")
                if eq_map and country is not None and player:
                    labels = self.labels or _GameLabels(self.game_dir)
                    try:
                        merged = dict(eq_map)
                        merged.update(variant_types(country, player))
                        amounts = {k: v for k, v in variants(country, player).items() if merged.get(k) is not None}
                        if any("未识别型号" in r for r in enriched.get("mil_lines", ())):
                            enriched["mil_lines"] = _extract_mil_lines(country, player, labels, merged, amounts)
                        if any("未识别型号" in r for r in enriched.get("naval_lines", ())):
                            enriched["naval_lines"] = _extract_naval_lines(country, player, labels, merged, amounts)
                        if not enriched.get("equipment_stock") and amounts:
                            stock_rows = _extract_equipment_stock(country, player, labels, merged, amounts)
                            if stock_rows:
                                enriched["equipment_stock"] = stock_rows
                    except Exception:
                        pass
                tpl_map = world_data.get("global_templates")
                if tpl_map and country is not None and player and not enriched.get("army_composition"):
                    labels = self.labels or _GameLabels(self.game_dir)
                    try:
                        comp = _extract_army_composition(country, player, labels, extra_templates=tpl_map)
                        if comp:
                            enriched["army_composition"] = comp
                    except Exception:
                        pass
        intel = self._gather_local_intel(question, facts, frame, player, country, valid, campaign, line_rows)
        if intel:
            enriched["local_intel"] = intel
        playbook = select_playbook(player, question, enriched)
        if playbook:
            enriched["playbook_120"] = playbook
        plan = self.campaign_coach.summary(enriched)
        if plan:
            enriched["campaign_plan"] = plan
        leaks = audit_leaks(enriched)
        if leaks:
            enriched["coach_leaks"] = leaks
        combat_details = ()
        if self._full_intel_enabled() and self.world_intel is not None:
            combat_details = tuple(world_data.get("combat_details") or ())
            if combat_details:
                self._last_combat_details = combat_details
        if self._novice_mode:
            ui_hints = novice.ui_hints_for(question, enriched)
            if ui_hints:
                enriched["ui_nav_hints"] = ui_hints
        if enriched.get("game_year") == 1936 or opener.opener_question(question):
            op_brief = opener.opener_brief(player, enriched)
            if op_brief:
                enriched["opener_checklist"] = op_brief
        dtopic = designer.designer_topic(question)
        if dtopic is not None:
            techs = designer.extract_researched_techs(country, player)
            bp = designer.designer_brief(question, techs, enriched)
            if bp:
                enriched["designer_blueprint"] = bp
        is_red_q = combat_diag.red_bubble_question(question)
        if is_red_q or combat_details:
            cd_brief = combat_diag.combat_brief(enriched, combat_details)
            if cd_brief:
                enriched["combat_diag"] = cd_brief
        if not campaign():
            return [], []
        try:
            fallback = [row for row in diagnose(question, facts) if row != _SCOPE]
        except Exception:
            fallback = []
        if is_red_q:
            fallback, _ = combat_diag.diagnose_red_bubble(
                question, enriched, combat_details=combat_details, novice_mode=self._novice_mode
            )
        elif dtopic is not None:
            techs = designer.extract_researched_techs(country, player)
            fallback, _ = designer.recommend_template(dtopic, techs, enriched, novice_mode=self._novice_mode)
        elif opener.opener_question(question):
            fallback, _ = opener.render_opener(player, enriched, novice_mode=self._novice_mode)
        else:
            fallback = [(ARMY, text) for text in intel] or fallback
            if self._novice_mode and fallback:
                fallback = novice.append_ui_hint(fallback, question, enriched)
        self._write(KEY_STATUS, STATUS_ANALYZING)

        def _on_progress(partial_lines):
            try:
                self._write(KEY_STATUS, STATUS_STREAMING)
                self._write_preview(question, partial_lines, player)
            except Exception:
                pass

        try:
            lines = self.coach.ask(raw, enriched, fallback, on_progress=_on_progress)
        except TypeError:
            try:
                lines = self.coach.ask(raw, enriched, fallback)
            except Exception:
                return [("", GENERIC_FAILURE)], []
        except Exception:
            return [("", GENERIC_FAILURE)], []
        if lines == [PRIVATE_REPLY]:
            return lines, []
        sources = [(ARMY, "依据：本国实时数据与AI综合分析")]
        if world_used:
            sources.append((ARMY, "依据：全图实时数据（国家/地区/海峡/机制）"))
        if intel:
            sources.append((ARMY, "依据：本机游戏规则补充"))
        return _model_lines(question, lines or []), sources

    def _enrich_facts(self, facts, country=None, player=None):
        if not facts and (country is None or not player):
            return facts
        enriched = dict(facts)
        current = facts.get("current")
        if isinstance(current, str) and self.focus is not None:
            rules = getattr(self.focus, "_cached_rules", None)
            if rules is None and hasattr(self.focus, "_rules"):
                try:
                    rules = self.focus._rules
                except Exception:
                    rules = None
            if rules is not None and hasattr(rules, "names"):
                title = rules.names.get(current)
                if title:
                    enriched["current_focus_name"] = title
        ideas = []
        if country is not None and player:
            try:
                politics = country.block("politics")
                if politics is not None and all(e.value == player for e in politics.entries() if e.key in ("owner", "country")):
                    ideas_block = politics.block("ideas")
                    if ideas_block is not None and all(e.value == player for e in ideas_block.entries() if e.key in ("owner", "country")):
                        ideas = [item for item in ideas_block.bare() if isinstance(item, str)][:40]
            except Exception:
                ideas = []
        if ideas:
            laws = []
            spirits = []
            titles = {}
            if self.desk is not None and hasattr(self.desk, "council"):
                try:
                    titles = self.desk.council.rules.titles
                except Exception:
                    titles = {}
            for key in ideas:
                if key in _LAWS:
                    laws.append(_LAWS[key])
                elif key in titles and len(spirits) < 6:
                    spirits.append(titles[key])
            if laws:
                enriched["active_laws"] = laws[:4]
            if spirits:
                enriched["active_spirits"] = spirits
        if country is not None and player:
            stamp = game_date(country)
            if stamp is not None:
                enriched["game_date"] = f"{stamp.year:04d}.{stamp.month:02d}.{stamp.day:02d}"
            labels = self.labels or _GameLabels(self.game_dir)
            try:
                types = variant_types(country, player)
                amounts = {key: amount for key, amount in variants(country, player).items()
                           if types.get(key) is not None}
            except Exception:
                types, amounts = {}, {}
            enriched.setdefault("tag", player)
            for key, fn in (
                ("diplomacy_status", lambda: _extract_diplomacy(country, player)),
                ("mil_lines", lambda: _extract_mil_lines(country, player, labels, types, amounts)),
                ("naval_lines", lambda: _extract_naval_lines(country, player, labels, types, amounts)),
                ("construction_queue", lambda: _extract_construction(country, player, labels)),
                ("active_research", lambda: _extract_research(country, player, labels)),
                ("equipment_stock", lambda: _extract_equipment_stock(country, player, labels, types, amounts)),
                ("army_composition", lambda: _extract_army_composition(country, player, labels)),
                ("navy_composition", lambda: _extract_navy_composition(country, player, labels)),
                ("occupation_summary", lambda: _extract_occupation_summary(country, player, self.atlas)),
            ):
                try:
                    items = fn()
                except Exception:
                    items = []
                if items:
                    enriched[key] = items
        return enriched

    def _guard(self, frame, facts, local, player):
        """One check before any frame-based step: recognised mode, same campaign, supported build, frame last."""
        def valid():
            return (frame is not None and local[0] in ("single", "multi") and self.supported
                    and player is not None and facts.get("tag") == player
                    and self._same_campaign(local, player) and frame.valid())
        return valid

    def _same_campaign(self, local, player):
        self._require_process()
        return (self.connected and self.local == local == self._local_campaign()
                and self.player == player == self._read_player())

    def _focus(self, question, facts, frame, valid, campaign):
        navigate = getattr(self.focus, "navigate", None)
        resolve = getattr(self.focus, "resolve_title", None) or (lambda text: None)
        target = getattr(self.focus, "target", None)
        follow = bool(target) and bool(FOLLOW_ONLY.search(question)) and not DEICTIC_FOCUS.search(question)
        visible = None
        if FOCUS_VISIBLE.search(question) and valid():
            try:
                visible = observe(frame, question, resolve).focus
            except Disconnected:
                raise
            except Exception:
                visible = None
            if visible and not valid():
                self._reset_focus()
                return [(ARMY, "画面已变化，请重新悬停国策后再问")], []
        if visible and DEICTIC_FOCUS.search(question):
            self._reset_focus()
        if FOCUS_VISIBLE.search(question) and visible is None and not follow and not getattr(
                self.focus, "matches", lambda q: False)(question):
            self._reset_focus()
            return [(ARMY, "没读到国策名称，请输入国策中文名或编号")], []
        rows = navigate(question, facts, visible=visible) if navigate else self.focus.answer(question, facts)
        if visible and not valid():
            self._reset_focus()
            return [(ARMY, "画面已变化，请重新悬停国策后再问")], []
        if not rows:
            return [], []
        sources = []
        if visible:
            sources.append(("focus", "依据：国策提示框"))
        if getattr(self.focus, "target", None):
            sources.append(("focus", "依据：本机国策规则"))
        refs = ()
        if (getattr(self.focus, "target", None) and FOCUS_FOLLOW.search(question)
                and not PAGING.search(question) and len(rows) < MAX_LOCAL_LINES):
            refs, _ = self._references("focus")
        if visible and not valid():
            self._reset_focus()
            return [(ARMY, "画面已变化，请重新悬停国策后再问")], []
        if refs and campaign():
            rows = list(rows) + [("focus", "参考：" + refs[0].hint)]
            sources.append(("focus", _citation(refs[0])))
        return rows, sources

    def _battle(self, question, facts, frame, player, valid):
        if not valid() or facts.get("tag") != player:
            return [], []
        store, send = self.coach.store, self.coach.send
        resolve = getattr(self.focus, "resolve_title", None) or (lambda text: None)
        try:
            obs = observe(frame, question, resolve, lambda png: read_percent(store, png, valid, send=send))
        except Disconnected:
            raise
        except Exception:
            return [], []
        lines = battle_lines(obs)
        if not lines or not valid():
            return [], []
        sources = [(ARMY, "依据：视觉模型读数，需核对" if obs.via_image else "依据：本场战斗窗口读数")]
        if (low := facts.get("critical_supply")) is not None and low > 0:
            lines.append(("supply", "全国另有低补给师，非本场判定"))
            sources.append(("supply", "依据：本国补给摘要"))
        extra = EXTRA.get(obs.modifier)
        if extra and not obs.via_image:
            lines[0] = self.coach.suggest(question, facts, [lines[0], (ARMY, extra)], valid) or lines[0]
        topic = AUTO_TOPIC.get(obs.modifier)
        if topic and len(lines) < MAX_LOCAL_LINES:
            refs, _ = self._references(topic)
            if refs and valid():
                lines.append((ARMY, refs[0].hint))
                sources.append((ARMY, _citation(refs[0])))
        if not valid():
            return [], []
        self.battle_action = extra if extra and lines[0][1] != extra else "展开己方进攻修正，核对其他减益"
        return lines[:MAX_LOCAL_LINES], sources

    def _manual_battle(self, match):
        lines = battle_lines(Observation(modifier=match[1], percent=float(match[2])))
        return [(icon, text.replace("本场", "按你描述", 1)) for icon, text in lines]

    def _lookup(self, question):
        topic = extra_topic(question) or next(
            (name for pattern, name in LOOKUP_TOPICS if re.search(pattern, question)), None)
        if topic is None:
            return compact([(ARMY, "请说明要查的主题，如渡河、补给、地形或补丁")]), []
        refs, message = self._references(topic)
        if message:
            return compact([(ARMY, message)]), []
        if not refs:
            return compact([(ARMY, "没有查到可核对的公开资料")]), []
        lines, sources = [], []
        for ref in refs[:2]:
            lines += [(ARMY, _citation(ref)), (ARMY, ref.hint)]
            sources.append((ARMY, _citation(ref)))
        return compact(lines, max_lines=MAX_LOCAL_LINES), sources

    def _references(self, topic):
        """Every public lookup passes here: known mode, supported build, valid player, web switch on."""
        if self.local[0] not in ("single", "multi") or not self.player:
            return (), "当前对局模式未识别，暂不联网查询"
        if not self.supported:
            return (), "版本未确认，暂不联网查询"
        if not self._web_enabled():
            return (), "联网查询未开启，可在设置中开启后再查"
        try:
            return tuple(self.library.lookup(topic, VERSION)), ""
        except Disconnected:
            raise
        except Exception:
            return (), ""

    def _web_enabled(self):
        try:
            return self.coach.store.web_enabled()
        except Exception:
            return False

    def _take_frame(self, ticket):
        if self.capture is None or ticket is None:
            return None
        frame = self.capture.take()
        return frame if frame is not None and frame.epoch == ticket else None

    def _drop_frame(self):
        self._ready_ticket = None
        if self.capture is not None:
            self.capture.reset()

    def _reset_focus(self):
        reset = getattr(self.focus, "reset", None)
        if reset:
            reset()

    def _reset_visual(self):
        self.sources = []
        self.battle_action = None
        self._drop_frame()
        self._reset_focus()

    def _sync_capture(self, local):
        wanted = (self.supported and self.connected and local[0] in ("single", "multi")
                  and not self.paused and self.player is not None and self._capture_armed)
        if wanted and self.capture is None:
            try:
                from .settings import parse_hotkey
                hk = parse_hotkey(self._hotkey_spec)
                capture = self.capture_factory(self.pid, self.exe, hotkey=hk, panel_size=self._panel_size)
                capture.eligible = lambda: self._capture_eligible(local)
                self.capture = capture.__enter__()
            except TypeError:
                try:
                    capture = self.capture_factory(self.pid, self.exe)
                    capture.eligible = lambda: self._capture_eligible(local)
                    self.capture = capture.__enter__()
                except Exception:
                    self.capture = None
            except Exception:
                self.capture = None
        elif not wanted:
            self.close_capture()

    def _capture_eligible(self, local):
        try:
            info = os.stat(self.game_log)
        except OSError:
            return False
        return (self.connected and not self.paused and self.local == local and self.player is not None
                and (info.st_mtime_ns, info.st_size, info.st_ino) == self._stat)

    def close_capture(self):
        self._ready_ticket = None
        if self.capture is not None:
            capture, self.capture = self.capture, None
            capture.__exit__(None, None, None)

    def close(self):
        self.connected = False
        if self.desk is not None:
            self.desk.reset()
        self.campaign_coach.reset()
        self.recorder.reset()
        self._last_facts = {}
        self._last_combat_details = ()
        if self.world_intel is not None:
            self.world_intel.reset()
        self.coach.reset()
        self.history.clear()
        self.more.clear()
        self._reset_visual()
        self.close_capture()

    def _accept(self, player):
        if player is None:
            return
        self.paused = False
        self._capture_armed = True
        if self.anchor is None:
            self.anchor = self.clock()

    # ------------------------------------------------------------ campaign identity

    def _local_campaign(self):
        try:
            info = os.stat(self.game_log)
        except OSError:
            if self._stat is not None:
                self._generation += 1
            self._stat = None
            self._scan = (None, None)
            return (None, None, self._generation)
        key = (info.st_mtime_ns, info.st_size, info.st_ino)
        if key != self._stat:
            if self._stat is not None and (key[2] != self._stat[2] or key[1] < self._stat[1]):
                self._generation += 1
            self._scan = _scan_log(self.game_log)
            self._stat = key
        return (*self._scan, self._generation)

    def _changed(self, local, player):
        return local != self.local or player != self.player

    def _sync(self):
        self._require_process()
        local = self._local_campaign()
        player = self._read_player()
        if self.player is None and not self.history and not self.more:
            self.player = player
        if self._changed(local, player):
            self._refresh(local, player)
        return local, player

    def _refresh(self, local, player):
        self.performance = Performance()
        self.coach.reset()
        self.desk.reset()
        self._reset_visual()
        self.close_capture()
        self._capture_armed = False
        self.history = []
        self.more = []
        self.alerts = Alerts()
        self._nudges = []
        self.campaign_coach.reset()
        self.recorder.reset()
        self._last_facts = {}
        self._last_combat_details = ()
        if self.world_intel is not None:
            self.world_intel.reset()
        self._alert_index, self._alert_since = 0, None
        self.had_alerts = False
        self.paused = True
        self._auto_probe = None
        self.anchor = None
        self.local = local
        self.player = player
        self.notice = self._build_notice()
        self._write_log()
        self._write(KEY_TITLE, TITLE)
        self._write(KEY_STATUS, STATUS_NEW_GAME)
        self._write(KEY_ALERT, "")
        self._write(KEY_ALERT_TIP, self._toggle_tip)
        self._auto_probe = None
        self._emit_history()
        self._emit_aar()

    def _clear(self):
        self.performance = Performance()
        self.campaign_coach.reset()
        if self.world_intel is not None:
            self.world_intel.reset()
        self.coach.reset()
        self.desk.reset()
        self._reset_visual()
        self.history = []
        self.more = []
        self._write_log()
        self._write(KEY_STATUS, STATUS_READY)
        self._emit_history()

    # ------------------------------------------------------------ alerts

    def _alerts_command(self, player):
        facts = self._read_facts(player)
        if not facts:
            self.more = []
            self._push_round(ALERTS_COMMAND, [(ARMY, UNCHECKED)], None)
            return
        self._accept(player)
        self._update_alerts(facts)
        active = list(self.alerts.active.values())
        if not active:
            self.more = []
            self._push_round(ALERTS_COMMAND, [(ARMY, NO_ALERTS)], player)
            return
        if len(active) > MAX_SHOWN_ALERTS:
            self.more = active[ALERTS_SHOWN_FIRST:]
            lines = active[:ALERTS_SHOWN_FIRST] + [(ARMY, MORE_HINT)]
        else:
            self.more = []
            lines = active
        self._push_round(ALERTS_COMMAND, lines, player)

    def _more_command(self):
        if not self.more:
            self._push_round(MORE_COMMAND, [(ARMY, NO_MORE)], None)
            return
        if len(self.more) <= MAX_SHOWN_ALERTS:
            lines, self.more = self.more, []
        else:
            lines = self.more[:ALERTS_SHOWN_FIRST] + [(ARMY, MORE_HINT)]
            self.more = self.more[ALERTS_SHOWN_FIRST:]
        self._push_round(MORE_COMMAND, lines, None)

    def _combined_alerts(self):
        items = list(self.alerts.active.values())
        seen = {body for _, body in items}
        for icon, body in self._nudges:
            if body not in seen:
                items.append((icon, body))
                seen.add(body)
        return items

    def _alert_tooltip(self, combined):
        if not combined:
            return self._toggle_tip
        rows = ["%d. %s" % (i, body) for i, (_, body) in enumerate(combined, 1)]
        return self._toggle_tip + "\\n\\n§Y未处理事项（共%d项）：§!\\n" % len(combined) + "\\n".join(rows)

    def _update_alerts(self, facts, now=None, country=None):
        before = self.alerts.active.copy()
        before_nudges = list(self._nudges)
        new = self.alerts.update(facts)
        if self.auto_alerts:
            event_title = ""
            try:
                live = self._read_plugin_event()
                if live is not None:
                    event_title = live[0]
            except Disconnected:
                raise
            except Exception:
                event_title = ""
            nudges = list(coach_nudges(facts, active_event_title=event_title))
            if self._full_intel_enabled() and self.world_intel is not None and self.player:
                try:
                    world_alerts = self.world_intel.monitor_alerts(self.player, country, facts)
                    seen_body = {body for _, body in nudges}
                    for item in world_alerts:
                        if item[1] not in seen_body:
                            nudges.append(item)
                            seen_body.add(item[1])
                except Disconnected:
                    raise
                except Exception:
                    pass
            self._nudges = nudges[:6]
        else:
            self._nudges = []
        if self.alerts.active != before:
            self.more = []
        combined = self._combined_alerts()
        before_combined = list(before.values()) + [n for n in before_nudges if n not in before.values()]
        now = self.clock() if now is None else now
        if combined != before_combined or len(combined) < 2:
            self._alert_index, self._alert_since = 0, now
        elif now - self._alert_since >= ALERT_ACTIVE_INTERVAL:
            self._alert_index = (self._alert_index + 1) % len(combined)
            self._alert_since = now
        self._write(KEY_TITLE, self._title())
        self._write(KEY_ALERT, self._alert_bubble())
        self._write(KEY_ALERT_TIP, self._alert_tooltip(combined))
        if self.had_alerts and not self.alerts.active:
            self._write(KEY_STATUS, STATUS_RESOLVED)
        elif new:
            self._write(KEY_STATUS, STATUS_ALERT)
        self.had_alerts = bool(self.alerts.active)

    def _alert_bubble(self):
        active = self._combined_alerts()
        if not active:
            return ""
        index = self._alert_index % len(active)
        icon, body = active[index]
        prefix = "§Y【紧急%d/%d】§!" % (index + 1, len(active)) if len(active) > 1 else "§Y【紧急】§!"
        return prefix + self._render(icon, body, self.player)

    def _check_alerts(self, now=None):
        self._require_process()
        local = self._local_campaign()
        player = self._read_player()
        if self._changed(local, player):
            self._refresh(local, player)
            return
        if player is None:
            self.paused = True
            return
        facts, country = self._read_country(player)
        if facts:
            self._update_alerts(facts, now, country=country)

    def _title(self):
        count = len(self.alerts.active)
        return "%s（%d）" % (TITLE, count) if count else TITLE

    # ------------------------------------------------------------ reads

    def _probe(self, cmd, *args):
        try:
            return self.client.call(cmd, *args)
        except (pipe_client.ProbeError, OSError) as exc:
            if _is_disconnect(exc):
                raise Disconnected(str(exc)) from None
            return None

    def _read_player(self):
        tag = self._probe("player")
        return tag if tag and TAG.fullmatch(tag) else None

    def _read_facts(self, player):
        return self._read_country(player)[0]

    def _read_country(self, player):
        if not player:
            return {}, None
        started = self.clock()
        body = self._probe("country", player)
        received = self.clock()
        if not isinstance(body, str) or not body:
            self.performance.read(None, received - started, None)
            return {}, None
        prefix, sep, text = body.partition("\x1f")
        result = read_country(player, text)
        self.performance.read(prefix if sep else None, received - started, self.clock() - received)
        return result

    def _require_process(self):
        status = _status_dict(self._probe("status"))
        if not status or status.get("pid") != self.pid or status.get("supported") is False:
            raise Disconnected("game process changed")
        self.performance.sample(status.get("present_count"), self.clock())

    # ------------------------------------------------------------ writes

    def _write(self, key, text):
        if self.written.get(key) == text:
            return
        data = codec_hoi.to_game_bytes(text, self.encoding, self.pound, self.newline)
        if self._probe("loc.set", key, data) is not None:
            self.written[key] = text

    def warmup(self):
        """Preload static focus/council rules, Chinese labels, and TLS certs in background."""
        focus = self.focus
        desk = self.desk
        labels = self.labels
        atlas = self.atlas

        def _work():
            try:
                warmup_tls()
            except Exception:
                pass
            if labels is not None:
                try:
                    labels.load()
                except Exception:
                    pass
            if atlas is not None:
                try:
                    atlas.load()
                except Exception:
                    pass
            if focus is not None and hasattr(focus, "warmup"):
                try:
                    focus.warmup()
                except Exception:
                    pass
            if desk is not None and hasattr(desk, "council") and hasattr(desk.council.rules, "warmup"):
                try:
                    desk.council.rules.warmup()
                except Exception:
                    pass

        threading.Thread(target=_work, name="advisor-warmup", daemon=True).start()

    def _write_log(self):
        parts = list(self.notice)
        for index, (asked, answers) in enumerate(self.history):
            if index > 0:
                parts.append("")
                parts.append(ROUND_SEPARATOR)
                parts.append("")
            parts.append("你：" + asked)
            parts.extend(answers)
        self._write(KEY_LOG, "\\n".join(parts))

    def _write_preview(self, question, preview_lines, player):
        asked = question if len(question) <= MAX_ASKED else question[:MAX_ASKED - 1] + "…"
        rendered = [self._render(icon, text, player, shown=idx == 0) for idx, (icon, text) in enumerate(preview_lines)]
        parts = list(self.notice) + ["你：" + asked] + rendered
        for asked_old, answers_old in self.history:
            parts.extend(["", ROUND_SEPARATOR, "", "你：" + asked_old, *answers_old])
        self._write(KEY_LOG, "\\n".join(parts))

    def _plain_transcript(self):
        if not self.history:
            return ""
        blocks = []
        for asked, answers in self.history:
            clean_ans = []
            for line in answers:
                txt = re.sub(r"§[A-Za-z0-9!]", "", line)
                txt = re.sub(r"£[A-Za-z0-9_]+\s?", "", txt)
                txt = re.sub(r"@[A-Z0-9]{3}\s?", "", txt)
                clean_ans.append(txt.rstrip())
            blocks.append("你：" + asked + "\r\n" + "\r\n".join(clean_ans))
        return ("\r\n" + ("─" * 28) + "\r\n").join(blocks)

    def _emit_history(self):
        cb = self._on_history
        if callable(cb):
            try:
                cb(self._plain_transcript())
            except Exception:
                pass

    def _format_body(self, body):
        verdict = _VERDICT_PREFIX.match(body)
        if verdict and verdict.group(1):
            return "§Y结论：§!" + verdict.group(1)
        leak = _LEAK_PREFIX.match(body)
        if leak and leak.group(1):
            return "§C顺手提醒：§!" + leak.group(1)
        label = _LABEL_PREFIX.match(body)
        if label:
            color = "g" if label.group(1) in ("依据", "现状") else "Y"
            return "§%s%s：§!%s" % (color, label.group(1), label.group(2))
        match = _STEP_PREFIX.match(body)
        if match:
            return "§Y%s§! %s" % (match.group(1), match.group(2)) if match.group(2) else body
        return body

    def _render(self, icon, body, player, shown=True):
        styled = self._format_body(body)
        if icon.startswith("flag:"):
            tag = icon[5:]
            return "@%s %s" % (tag, styled) if player and tag == player else styled
        name = self.icons.get(_topic_icon(icon, body)) if shown else None
        return "%s%s %s" % (POUND, name, styled) if name else styled

    def _push_round(self, question, lines, player):
        asked = question if len(question) <= MAX_ASKED else question[:MAX_ASKED - 1] + "…"
        rendered = []
        previous = None
        for idx, (icon, text) in enumerate(lines):
            if idx == 1 and _VERDICT_PREFIX.match(lines[0][1]) and _STEP_PREFIX.match(text):
                rendered.append("")
            elif idx > 0 and _LEAK_PREFIX.match(text):
                rendered.append("")
            key = icon if icon.startswith("flag:") else _topic_icon(icon, text)
            rendered.append(self._render(icon, text, player, shown=key != previous))
            previous = key
        self.history.insert(0, (asked, rendered))
        del self.history[HISTORY_ROUNDS:]
        try:
            key = ""
            profile = self.coach.store.load()
            if profile is not None:
                key = self.coach.store.key(profile) or ""
            gdate = (self._last_facts or {}).get("game_date") or ""
            self.recorder.record_round(asked, rendered, game_date=gdate, secret_key=key)
        except Exception:
            pass
        self._write_log()
        self._write(KEY_STATUS, STATUS_READY)
        self._emit_history()
        self._emit_aar()


def run(*, stop=None, report=print, on_history=None, on_aar=None, auto_follow=False):
    store = Store()
    coach = Coach(store, send=chat)
    game_log = modinstall.user_dir(modinstall.documents_dir()) / "logs" / "game.log"
    client = pipe_client.Client(pipe_client.PipeTransport())
    session = Session(client, coach, FocusIndex, game_log, auto_alerts=True, llm_first=True,
                      allow_full_intel=True, on_history=on_history, on_aar=on_aar)
    seen_game = False
    failures = 0
    last_hint = None

    def active():
        return stop is None or not stop.is_set()

    def wait(seconds):
        if stop is None:
            time.sleep(seconds)
        else:
            stop.wait(seconds)

    def say(hint):
        nonlocal last_hint
        if hint != last_hint:
            report(hint)
            last_hint = hint

    try:
        while active():
            status = _status_dict(_call_status(client))
            if status is None:
                if seen_game:
                    failures += 1
                    if failures == 1 or failures % 5 == 0:
                        if not modinstall.game_running():
                            if auto_follow:
                                seen_game = False
                                failures = 0
                                say("游戏已退出，已切回待机，等待下次启动游戏……")
                                wait(RETRY_SECONDS)
                                continue
                            say("游戏已退出，随军参谋也已结束。")
                            return 0
                    say("与游戏断开，等待重新连接……")
                else:
                    say("等待游戏启动……")
                wait(RETRY_SECONDS)
                continue
            seen_game = True
            failures = 0
            try:
                if not session.connect(status):
                    say(session.hint)
                    wait(RETRY_SECONDS)
                    continue
                say("已连接游戏，可以在面板里提问。")
                session.warmup()
                while active():
                    session.step()
                    wait(STEP_SECONDS)
            except Disconnected:
                session.connected = False
                session.close_capture()
                failures = 0
    except KeyboardInterrupt:
        report("已退出。")
    finally:
        session.close()
    return 0


def _call_status(client):
    try:
        return client.call("status")
    except (pipe_client.ProbeError, OSError):
        return None
