"""HOI4 1.20 copy-paste designer blueprints matched to live researched technologies."""

import re

from .answer import clean, private_text
from .copilot.clausewitz import Block

_TECH_ID = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_SKIP_TECH_KEYS = frozenset({"owner", "country", "slots", "research", "progress", "technologies"})

_DESIGN_INTENT = re.compile(
    r"抄作业|设计器|怎么设计|怎么配|配装|模板|编制|挂什么连|配什么模块|飞机怎么配|坦克怎么配|舰船怎么配|潜艇怎么配|驱逐舰怎么配|师编制"
)
_NAMED_DIV = re.compile(r"(?:第[\d一二三四五六七八九十百]+(?:步兵|装甲|山地|骑兵)?师|它的编制|该师编制)")

_TOPIC_MATCHERS = (
    ("fighter", re.compile(r"战斗机|制空机|轻型战斗机|拦截机|fighter", re.I)),
    ("cas", re.compile(r"CAS|近距支援|对地|俯冲轰炸|支援机", re.I)),
    ("tank", re.compile(r"坦克|中坦|轻坦|重坦|装甲设计|底盘|tank", re.I)),
    ("submarine", re.compile(r"潜艇|破交潜艇|submarine", re.I)),
    ("destroyer", re.compile(r"驱逐舰|护航舰|反潜|destroyer", re.I)),
    ("division", re.compile(r"编制|填线|师模板|步炮|步兵师|装甲师|治安|驻军|营连|挂什么连")),
)


def _own_block(block, player):
    if not isinstance(block, Block):
        return False
    for key in ("owner", "country"):
        entries = [e for e in block.entries() if e.key == key]
        if entries and not (len(entries) == 1 and entries[0].operator == "=" and entries[0].value == player):
            return False
    return True


def _is_researched_entry(value) -> bool:
    if value in (1, "yes", True):
        return True
    if type(value) in (int, float) and value >= 1:
        return True
    if isinstance(value, Block):
        lvl = value.get("level")
        if type(lvl) in (int, float) and lvl >= 1:
            return True
        if value.get("researched") == "yes":
            return True
        # Presence of a non-empty tech record with no explicit unresearched flag
        if lvl is None and value.get("researched") != "no" and value.get("progress") is None:
            return True
    return False


def extract_researched_techs(country, player) -> set[str]:
    """Extract verified researched HOI4 technology IDs from the player's own country block."""
    if country is None or not player:
        return set()
    tech = country.block("technology")
    if tech is None or not _own_block(tech, player):
        return set()
    found = set()

    def scan(block):
        for entry in block.entries():
            key = entry.key
            if key is None:
                if isinstance(entry.value, str) and _TECH_ID.fullmatch(entry.value):
                    found.add(entry.value)
                continue
            if key in _SKIP_TECH_KEYS or not _TECH_ID.fullmatch(key):
                continue
            if isinstance(entry.value, Block) and not _own_block(entry.value, player):
                continue
            if _is_researched_entry(entry.value):
                found.add(key)

    sub = tech.block("technologies")
    if sub is not None and _own_block(sub, player):
        scan(sub)
    scan(tech)
    return found


def designer_topic(question: str) -> str | None:
    """Classify a designer/template request, avoiding hijacking named-division queries."""
    q = clean(question)
    if not q or private_text(q) or _NAMED_DIV.search(q):
        return None
    if re.fullmatch(r"(?:中坦|轻坦|战斗机|CAS|潜艇|驱逐舰|步兵|填线)(?:怎么配|怎么设计|模板|作业|编制)?[？?。!！ ]*", q, re.I):
        pass
    elif not _DESIGN_INTENT.search(q):
        return None
    for topic, pat in _TOPIC_MATCHERS:
        if pat.search(q):
            return topic
    return "overview"


def _year_baseline(year) -> set[str]:
    """Conservative fallback tech baseline when live technology block is absent."""
    y = int(year) if type(year) in (int, float) else 1936
    base = {
        "infantry_weapons", "gw_artillery", "tech_support", "tech_engineers",
        "iw_small_airframe", "aa_lmg", "engines_1", "early_bombs",
        "gwtank_chassis", "early_ship_hull_submarine", "early_ship_hull_light",
        "basic_torpedo", "basic_light_battery", "interwar_artillery",
    }
    if y >= 1938:
        base |= {"basic_small_airframe", "engines_2", "aa_hmg", "basic_medium_tank_chassis",
                 "artillery1", "interwar_antiair", "radio", "basic_ship_hull_submarine",
                 "basic_ship_hull_light", "sonar", "basic_depth_charges"}
    if y >= 1940:
        base |= {"improved_small_airframe", "engines_3", "survivability_studies", "range_improvements",
                 "improved_medium_tank_chassis", "tech_logistics_company", "improved_radio",
                 "improved_ship_hull_submarine", "basic_submarine_snorkel", "improved_ship_hull_light"}
    return base


def _pick_tier(techs: set[str], tiers: tuple[tuple[str, str], ...], default_label: str) -> tuple[str | None, str]:
    for tid, label in reversed(tiers):
        if tid in techs:
            return tid, label
    return None, default_label


def _build_fighter(techs: set[str]):
    frame_id, frame = _pick_tier(
        techs,
        (("iw_small_airframe", "战间轻型机身"), ("basic_small_airframe", "1936基础轻型机身"),
         ("improved_small_airframe", "1940改进轻型机身"), ("advanced_small_airframe", "1944先进轻型机身")),
        "基础轻型机身(待解锁)",
    )
    _, engine = _pick_tier(
        techs,
        (("engines_1", "1级单发"), ("engines_2", "2级单发"), ("engines_3", "3级单发"), ("engines_4", "4级单发")),
        "1级单发(待研)",
    )
    if "aa_hmg" in techs:
        weapon = "全槽4×重机枪(aa_hmg，性价比最高)"
    elif "aa_cannon_1" in techs or "aa_cannon_2" in techs:
        weapon = "机炮+重机枪混搭(缺重机枪时用)"
    else:
        weapon = "轻机枪(aa_lmg过渡，速研重机枪)"
    extras = []
    if "survivability_studies" in techs:
        extras.append("自封油箱+装甲板")
    else:
        extras.append("缺橡胶则装甲板优先")
    if "range_improvements" in techs:
        extras.append("航程不足挂副油箱")
    if "aa_hmg" not in techs:
        next_tech = "重机枪(aa_hmg，质变空战交换比)"
    elif "survivability_studies" not in techs:
        next_tech = "生存性研究(survivability_studies，解锁自封油箱)"
    elif "engines_3" not in techs:
        next_tech = "3级发动机(engines_3，提升航速与推重)"
    else:
        next_tech = "先进轻型机身(advanced_small_airframe)"
    return (
        "army",
        f"结论：1.20制空战斗机作业（{frame}）",
        [
            f"1. 机身：{frame} + 发动机：{engine}",
            f"2. 武器：{weapon}",
            f"3. 特殊槽：{'，'.join(extras)}",
            f"4. 下一步优先研：{next_tech}",
        ],
        "按 Y 生产→点战斗机图标进设计器抄配，F3 派往交战空域夺绿空",
        frame_id is not None,
    )


def _build_cas(techs: set[str]):
    _, frame = _pick_tier(
        techs,
        (("iw_small_airframe", "战间轻型机身"), ("basic_small_airframe", "1936基础轻型机身"),
         ("improved_small_airframe", "1940改进轻型机身"), ("advanced_small_airframe", "1944先进轻型机身")),
        "基础轻型机身(待解锁)",
    )
    _, engine = _pick_tier(
        techs,
        (("engines_1", "1级单发"), ("engines_2", "2级单发"), ("engines_3", "3级单发"), ("engines_4", "4级单发")),
        "1级单发",
    )
    if "heavy_bombs" in techs:
        bomb = "重型炸弹锁(heavy_bombs)挂满"
    elif "early_bombs" in techs:
        bomb = "炸弹锁(early_bombs)挂满"
    else:
        bomb = "轻炸弹过渡，先研early_bombs"
    extra = "俯冲刹车+装甲板(或副油箱拉航程)" if "range_improvements" in techs else "非战略油箱/装甲板凑载重"
    if "heavy_bombs" not in techs:
        next_tech = "重型炸弹(heavy_bombs)"
    elif "engines_3" not in techs:
        next_tech = "3级发动机(engines_3)"
    else:
        next_tech = "生存性研究(自封油箱保生存)"
    return (
        "army",
        f"结论：1.20近距支援机(CAS)作业（{frame}）",
        [
            f"1. 机身：{frame} + 发动机：{engine}",
            f"2. 武器：{bomb}，不混防空炮",
            f"3. 特殊槽：{extra}",
            f"4. 下一步优先研：{next_tech}",
        ],
        "按 Y 生产→CAS设计器保存，F3 挂「对地支援」配合绿空推进",
        True,
    )


def _build_tank(techs: set[str]):
    chassis_id, chassis = _pick_tier(
        techs,
        (("gwtank_chassis", "战间轻坦底盘(仅过渡)"), ("basic_light_tank_chassis", "1936轻坦底盘"),
         ("basic_medium_tank_chassis", "1938基础中坦底盘"), ("improved_medium_tank_chassis", "1940改进中坦底盘"),
         ("advanced_medium_tank_chassis", "1943先进中坦底盘")),
        "基础中坦底盘(待解锁)",
    )
    if "artillery2" in techs and "medium" in (chassis_id or ""):
        gun = "改进中型榴弹炮(高软攻砸步兵)"
    elif "artillery1" in techs and "medium" in (chassis_id or ""):
        gun = "中型榴弹炮(单人局首选高软攻)"
    elif "interwar_artillery" in techs:
        gun = "近距支援炮(前期高软攻过渡)"
    else:
        gun = "机枪/小炮过渡，速研火炮1解锁榴弹炮"
    turret = "三人炮塔(加突破与防御)" if "medium" in (chassis_id or "") else "双人/三人炮塔"
    radio = "2级无线电(improved_radio)" if "improved_radio" in techs else ("基础无线电(radio)" if "radio" in techs else "先研radio补突破协同")
    extras = f"{radio}+湿式弹药架(保可靠≥80%)+斜装甲"
    if "basic_medium_tank_chassis" not in techs:
        next_tech = "基础中坦底盘(basic_medium_tank_chassis)"
    elif "artillery1" not in techs:
        next_tech = "1939火炮(artillery1，解锁中型榴弹炮)"
    elif "radio" not in techs:
        next_tech = "无线电(radio，大幅加突破/协调)"
    else:
        next_tech = "改进中坦底盘(improved_medium_tank_chassis)"
    return (
        "mil_factory",
        f"结论：1.20主力坦克作业（{chassis}）",
        [
            f"1. 底盘/炮塔：{chassis} + {turret}",
            f"2. 主炮：{gun}",
            f"3. 模块：{extras}",
            f"4. 指标线：可靠性≥80%、速度≥8km/h；先研：{next_tech}",
        ],
        "按 Y 生产→坦克图标进设计器，配成后挂主力军工组织(MIO)",
        True,
    )


def _build_division(techs: set[str]):
    sup = []
    if "tech_engineers" in techs:
        sup.append("工兵连")
    if "interwar_artillery" in techs or "artillery1" in techs:
        sup.append("支援炮")
    if "interwar_antiair" in techs or "antiair1" in techs:
        sup.append("支援防空")
    if "tech_logistics_company" in techs:
        sup.append("后勤连")
    sup_text = "+".join(sup[:4]) if sup else "先点支援装备/工兵连"
    line_tpl = f"9步(18宽)+{sup_text}"
    atk_tpl = "9步1炮/2炮(21-24宽)+工兵/支援炮/防空" if ("interwar_artillery" in techs or "artillery1" in techs) else "先研火炮再升9步1炮"
    armor_tpl = (
        "8中坦+7机/摩步(30宽，组织度≥30)"
        if "basic_medium_tank_chassis" in techs
        else "先凑摩步+轻坦过渡，中坦出后转30宽"
    )
    gar_tpl = "纯骑兵+宪兵连(压抵抗)" if "tech_military_police" in techs else "纯骑兵(1~2营先压抵抗)"
    if "tech_engineers" not in techs:
        next_tech = "工兵连(tech_engineers，守线神器)"
    elif "interwar_antiair" not in techs:
        next_tech = "战间防空(interwar_antiair，防红空穿轻坦)"
    elif "tech_logistics_company" not in techs:
        next_tech = "后勤连(tech_logistics_company，省补给燃料)"
    else:
        next_tech = "火炮/中坦后续升级科技"
    return (
        "army",
        "结论：1.20按当前科技可用的四套师编制",
        [
            f"1. 填线守线：{line_tpl}",
            f"2. 步炮进攻：{atk_tpl}",
            f"3. 装甲突破：{armor_tpl}",
            f"4. 治安驻军：{gar_tpl}；优先研：{next_tech}",
        ],
        "按 U 招募与编制→选模板点「编辑」(改编制花陆军经验)",
        True,
    )


def _build_submarine(techs: set[str]):
    _, hull = _pick_tier(
        techs,
        (("early_ship_hull_submarine", "1922早期潜艇"), ("basic_ship_hull_submarine", "1936基础潜艇"),
         ("improved_ship_hull_submarine", "1940改进潜艇"), ("advanced_ship_hull_submarine", "1944先进潜艇")),
        "早期潜艇(待解锁)",
    )
    torp = "改进鱼雷发射管" if "improved_ship_torpedo_launcher" in techs else "基础鱼雷发射管"
    snorkel = "必装通气管(snorkel，隐蔽质变)" if ("basic_submarine_snorkel" in techs or "improved_submarine_snorkel" in techs) else "发动机拉满，速研通气管"
    next_tech = "通气管(basic_submarine_snorkel)" if "basic_submarine_snorkel" not in techs else "改进潜艇(improved_ship_hull_submarine)"
    return (
        "civ_factory",
        f"结论：1.20破交潜艇作业（{hull}）",
        [
            f"1. 船体：{hull}，槽位全堆鱼雷({torp})",
            f"2. 关键槽：{snorkel}",
            "3. 任务：F2 切海军地图派去敌方贸易航线「袭击运输船」",
            f"4. 下一步优先研：{next_tech}",
        ],
        "按 Y 生产→点潜艇图标改配装，别把船坞全分散造慢战列舰",
        True,
    )


def _build_destroyer(techs: set[str]):
    _, hull = _pick_tier(
        techs,
        (("early_ship_hull_light", "1922早期驱逐舰"), ("basic_ship_hull_light", "1936基础驱逐舰"),
         ("improved_ship_hull_light", "1940改进驱逐舰"), ("advanced_ship_hull_light", "1944先进驱逐舰")),
        "早期驱逐舰(待解锁)",
    )
    sonar = "改进声呐" if "improved_sonar" in techs else ("基础声呐" if "sonar" in techs else "先研声呐(sonar)")
    dc = "改进深水炸弹" if "improved_depth_charges" in techs else ("基础深水炸弹" if "basic_depth_charges" in techs else "先研深水炸弹")
    gun = "高平两用轻炮(dp)" if "basic_dp_light_battery" in techs else "1门便宜轻炮(控造价爆量)"
    next_tech = "声呐(sonar)" if "sonar" not in techs else ("深水炸弹(basic_depth_charges)" if "basic_depth_charges" not in techs else "改进驱逐舰(1940)")
    return (
        "civ_factory",
        f"结论：1.20反潜护航驱逐舰作业（{hull}）",
        [
            f"1. 船体：{hull} + {gun}",
            f"2. 反潜配置：{sonar} + {dc}",
            "3. 原则：护航舰别堆贵重主炮，靠数量护住运输船",
            f"4. 下一步优先研：{next_tech}",
        ],
        "按 Y 生产→驱逐舰设计器保存，F2 给运输船航线挂「护航」",
        True,
    )


_BUILDERS = {
    "fighter": _build_fighter,
    "cas": _build_cas,
    "tank": _build_tank,
    "division": _build_division,
    "submarine": _build_submarine,
    "destroyer": _build_destroyer,
}


def recommend_template(topic: str, researched_techs: set[str], facts: dict | None = None,
                       *, novice_mode: bool = True) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Return structured 1.20 blueprint lines matched to researched_techs (with year fallback)."""
    f = facts or {}
    has_live = bool(researched_techs)
    techs = set(researched_techs) if has_live else _year_baseline(f.get("game_year"))
    year = int(f["game_year"]) if type(f.get("game_year")) in (int, float) else 1936
    basis = (
        f"依据：已识别本国{len(researched_techs)}项已研科技"
        if has_live
        else f"依据：未读到科技明细，按{year}年基准（请游戏内按W核对）"
    )
    if topic not in _BUILDERS:
        lines = [
            ("mil_factory", "结论：请指定要抄作业的类型（1.20主流推荐）"),
            ("army", basis),
            ("army", "1. 陆军编制：问“编制模板”或“填线师怎么配”"),
            ("mil_factory", "2. 装备设计：问“战斗机/CAS/中坦/潜艇/驱逐舰怎么配”"),
        ]
        if novice_mode:
            lines.append(("army", "界面：按 Y 生产点型号图标改设计器，按 U 改师编制"))
        return lines, [("army", "依据：1.20设计器作业库")]

    icon, title, steps, ui_tip, _ = _BUILDERS[topic](techs)
    lines = [(icon, title), (icon, basis)] + [(icon, step) for step in steps]
    if novice_mode:
        lines.append((icon, "界面：" + ui_tip))
    sources = [(icon, "依据：本国已研科技与1.20设计器模板" if has_live else "依据：1.20年份基准设计器模板")]
    return lines, sources


def designer_brief(question: str, researched_techs: set[str], facts: dict | None = None) -> list[str]:
    """Compact blueprint strings for injection into enriched['designer_blueprint']."""
    topic = designer_topic(question)
    if topic is None or topic == "overview":
        return []
    lines, _ = recommend_template(topic, researched_techs, facts, novice_mode=False)
    return [text for _, text in lines[:6]]
