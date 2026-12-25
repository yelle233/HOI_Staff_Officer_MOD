"""HOI4 1.20 veteran playbook cards, passive campaign route coach, and missed-action leak detector."""

import re

from .answer import clean, private_text
from .facts import TAG
from .opener import opener_nudge

CORE_120_MECHANICS = {
    "army": "1.20陆军: 填线常用9步(18宽)+工兵/支援炮/支援防空；进攻可用9步1炮或30-36宽中坦配摩步机步,组织度保持30以上",
    "industry": "1.20工业: 主要大国36-37年优先建民工,38年起民转军；缺橡胶提前补合成炼油厂,关键产线置顶保效率",
    "naval": "1.20海军: 非海权国船坞优先集中潜艇破交、运输船与反潜驱逐舰,前期忌分散给慢速主力舰",
    "air": "1.20空军: 制空优先轻型机身多管重机枪战斗机配近距支援机,夺得制空权后再大规模推进",
    "politics": "1.20内政: 政治点优先切部分动员或战时经济、按资源余量切贸易法,尽早补工业与政治点顾问",
    "trade_straits": "1.20贸易海峡: 海路进口受海峡/运河控制(直布罗陀/苏伊士/丹麦/博斯普鲁斯/巴拿马/基尔)、交战禁运与运输船余量限制",
    "occupation": "1.20占领情报: 占领区选当地警察或秘密警察压抵抗提顺从,组建情报局加密防破译并设合作政府降消耗",
    "supply": "1.20补给后勤: 缺补给优先升补给中心摩托化、拉高连通首都的铁路等级、修扩沿海港口并配后勤连",
    "doctrine_special": "1.20学说特殊: 陆军经验尽早点学说关键槽位,军工组织(MIO)按主力装备选加成,特殊项目按战局缺口推进",
}

COUNTRY_PLAYBOOKS = {
    "GER": (
        "德三1.20节奏: 开局重进莱茵兰补政治点与战争支持,先补民工与工业科技,38年起转军工与合成炼油厂",
        "德三备战要点: 陆军以填线步兵配中坦突破师,空军主力轻型战斗机+CAS,船坞优先潜艇破交与运输船",
    ),
    "SOV": (
        "苏联1.20节奏: 优先推进大清洗与工业减益清理,36-38年拉满民工并提前布置防御纵深与补给铁路",
        "苏联备战要点: 填线步兵配支援防空反坦,主力工厂集中步枪/火炮/战斗机与中坦迎接全面战争",
    ),
    "USA": (
        "美国1.20节奏: 前期优先消除大萧条与解封经济法案,拉升科研与基建后再大规模转军工与造船",
        "美国备战要点: 发挥工业与海空军优势,重点爆战略/战术制空飞机、主力舰护航编队与装甲登陆师",
    ),
    "ENG": (
        "英国1.20节奏: 优先补护航驱逐舰与战斗机防制海破交与轰炸,稳住地中海与殖民地橡胶石油补给",
        "英国备战要点: 本土制空优先于陆军扩张,远征主力以精选装甲师和两栖部队打关键战场",
    ),
    "JAP": (
        "日本1.20节奏: 前期注意补给铁路、运输船与钢铝燃料平衡,陆军控制师规模避免装备与补给崩盘",
        "日本备战要点: 陆战重视步炮协同与补给摩托化,船坞保障驱逐舰护航与潜艇封锁线",
    ),
    "ITA": (
        "意大利1.20节奏: 工业有限需集中兵力与产线,先补基础步兵/火炮/战斗机并清理内部减益",
        "意大利备战要点: 地中海重视制空与海轰配合,防线优先守关键港口与狭窄地形",
    ),
    "CHI": (
        "民国1.20节奏: 前期工业吃紧,优先消除腐败/军事弱项并保步枪火炮不断档,依托河流山地防守",
        "民国备战要点: 以纯步填线配工兵防空/反坦稳住战线,避免过早盲目扩编坦克或海军",
    ),
    "PRC": (
        "共军1.20节奏: 初期工厂极少,集中全部军工产步兵装备与少量支援装备,靠地形与游击消耗换时间",
        "共军备战要点: 优先点出加产能与政治点的内政国策,待工业扩张后再补炮兵与机动兵力",
    ),
    "FRA": (
        "法国1.20节奏: 优先解决政治动荡与低稳定度,尽早补足战斗机与步兵防线装备应对西部冲击",
        "法国备战要点: 守线重视步兵填线+工兵+防空+反坦,确保铁路补给与预备队轮换",
    ),
    "DEFAULT": (
        "通用1.20节奏: 先稳定经济法案与政治点顾问,集中军工保步兵装备/火炮/支援装备三大基础件",
        "通用备战要点: 依托地形筑线防守,按本国资源缺口提前贸易或补炼油厂,避免产线过散",
    ),
}

_TOPIC_KEYWORDS = (
    ("trade_straits", re.compile(r"海峡|运河|封锁|禁运|买不到|买不了|购入|进口|航线|断航|贸易|直布罗陀|苏伊士|博斯普鲁斯|丹麦海峡|巴拿马|基尔")),
    ("occupation", re.compile(r"占领|抵抗|顺从|特工|情报|合作政府|游击|治安")),
    ("supply", re.compile(r"补给|铁路|港口|补给中心|后勤|断补|火车|卡车")),
    ("doctrine_special", re.compile(r"学说|军工组织|MIO|特殊项目|突袭|权力平衡", re.I)),
    ("naval", re.compile(r"船坞|海军|舰队|舰船|潜艇|驱逐舰|航母|运输船|海战|制海")),
    ("air", re.compile(r"空军|飞机|战斗机|轰炸机|制空|CAS|空战|运输机", re.I)),
    ("industry", re.compile(r"工厂|军工|民工|建造|产线|生产|炼油|橡胶|转军|工业|资源")),
    ("politics", re.compile(r"政治点|法案|经济|动员|顾问|国策|稳定|战争支持|事件|宣称")),
    ("army", re.compile(r"师|步兵|坦克|装甲|编制|模板|宽|进攻|防守|打|早战|组织度|填线")),
)

_CLEAR_ROUTE = re.compile(r"取消本局路线|重置路线|清空路线")
_ROUTE_HINT = re.compile(
    r"(?:这局|本局|我)(?:想|打算|准备)(?:走|玩|打|冲)?([^，。！？?!；;]{2,20})"
    r"|(走(?:历史|非历史|德皇|海军|空军|装甲|早战)线?|\d{2,4}年?早战[^\s，。！？?!]{0,8})"
)


def _int_or_none(value):
    return value if type(value) in (int, float) else None


def select_playbook(tag: str | None, question: str, facts: dict | None = None) -> list[str]:
    """Return up to 5 concise HOI4 1.20 veteran cards matching the player country and question."""
    key = tag if isinstance(tag, str) and TAG.fullmatch(tag) and tag in COUNTRY_PLAYBOOKS else "DEFAULT"
    cards = list(COUNTRY_PLAYBOOKS[key])
    q = question or ""
    picked = [topic for topic, pat in _TOPIC_KEYWORDS if pat.search(q)]
    if not picked:
        if facts and facts.get("active_docks"):
            picked = ["industry", "army"]
        else:
            picked = ["industry", "army"]
    for topic in picked:
        line = CORE_120_MECHANICS[topic]
        if line not in cards:
            cards.append(line)
        if len(cards) >= 5:
            break
    return cards[:5]


def _civ_only_1938(facts: dict) -> bool:
    year = _int_or_none(facts.get("game_year"))
    if year is None or year < 1938:
        return False
    queue = facts.get("construction_queue")
    if not isinstance(queue, list) or not queue:
        return False
    has_civ = any(isinstance(row, str) and "民用工厂" in row and "厂" in row for row in queue)
    has_mil = any(isinstance(row, str) and "军用工厂" in row and "厂" in row for row in queue)
    active_mil = _int_or_none(facts.get("active_mil"))
    return has_civ and not has_mil and (active_mil is None or active_mil < 25)


def _parse_occ_resistance(item: str):
    m = re.search(r"抵抗\s*(\d+(?:\.\d+)?)\s*%", item)
    return float(m.group(1)) if m else None


def timeline_checklist(tag: str | None, facts: dict, route: str | None = None) -> list[str]:
    """Return concise phase-aware milestone checklist items marked [已完成] or [待补]."""
    year = _int_or_none(facts.get("game_year"))
    at_war = facts.get("at_war") is True
    laws = [x for x in (facts.get("active_laws") or ()) if isinstance(x, str)]
    mil = _int_or_none(facts.get("active_mil"))
    docks = _int_or_none(facts.get("active_docks"))
    divs = _int_or_none(facts.get("divisions"))
    deficit = _int_or_none(facts.get("equipment_deficit"))
    fuel = _int_or_none(facts.get("fuel_pct"))
    idle_res = _int_or_none(facts.get("idle_research"))
    pp = _int_or_none(facts.get("political_power"))
    queue = [x for x in (facts.get("construction_queue") or ()) if isinstance(x, str)]
    checks = []

    if at_war:
        phase = "战时"
    elif year is not None and year >= 1938:
        phase = "38民转军"
    elif year is not None and year == 1937:
        phase = "37发育"
    else:
        phase = "36开局"

    if idle_res is not None:
        checks.append(f"[{ '已完成' if idle_res == 0 else '待补' }]{phase}: 科研槽满载")

    if tag == "GER" and isinstance(route, str) and "荷兰" in route:
        if divs is not None:
            checks.append(f"[{ '已完成' if divs >= 30 else '待补' }]早战荷兰: 师数≥30")
        if pp is not None:
            checks.append(f"[{ '已完成' if pp >= 50 else '待补' }]早战荷兰: 政治点够造宣称")
    elif phase in ("36开局", "37发育"):
        if laws:
            done_econ = any(x in ("部分动员", "战时经济", "总动员") for x in laws)
            checks.append(f"[{ '已完成' if done_econ else '待补' }]{phase}: 切部分动员/战时经济")
        if queue and tag in ("GER", "SOV", "USA", "ENG", "FRA"):
            has_civ = any("民用工厂" in r for r in queue)
            checks.append(f"[{ '已完成' if has_civ else '待补' }]{phase}: 民工建造推进")
    elif phase == "38民转军":
        if queue:
            has_mil = any("军用工厂" in r for r in queue)
            checks.append(f"[{ '已完成' if has_mil else '待补' }]38民转军: 开始转建军工")
        if mil is not None:
            target = 25 if tag in ("GER", "SOV", "USA", "ENG") else 12
            checks.append(f"[{ '已完成' if mil >= target else '待补' }]38备战: 在用军工≥{target}")
        if deficit is not None:
            checks.append(f"[{ '已完成' if deficit < 2000 else '待补' }]38备战: 装备缺口<2000")
    else:  # 战时
        if fuel is not None:
            checks.append(f"[{ '已完成' if fuel >= 35 else '待补' }]战时: 燃料储备≥35%")
        if deficit is not None:
            checks.append(f"[{ '已完成' if deficit < 2500 else '待补' }]战时: 控住装备缺口")
        if docks is not None and tag in ("GER", "ENG", "USA", "JAP", "ITA"):
            checks.append(f"[{ '已完成' if docks >= 5 else '待补' }]战时: 保障船坞护航")
    return checks[:3]


def audit_leaks(facts: dict, active_event_title: str = "") -> list[str]:
    """Detect high-signal missed actions strictly from verified own-country facts."""
    leaks = []
    if isinstance(active_event_title, str) and active_event_title.strip() and not private_text(active_event_title):
        title = clean(active_event_title)[:20]
        if title:
            leaks.append(f"当前有未处理事件弹窗({title}),可直接问怎么选")
    pp = _int_or_none(facts.get("political_power"))
    laws = facts.get("active_laws")
    law_list = [x for x in laws if isinstance(x, str)] if isinstance(laws, list) else []
    if pp is not None and pp >= 150 and any(x in ("民用经济", "前期动员") for x in law_list):
        leaks.append("政治点已够150且仍处民用经济/前期动员,可切部分动员或战时经济")
    elif pp is not None and pp >= 300:
        leaks.append("政治点积压较多,可及时补顾问/法案或决议")
    deficit = _int_or_none(facts.get("equipment_deficit"))
    if deficit is not None and deficit >= 3000:
        leaks.append("全国装备缺口较大,暂缓扩军先补短缺产线")
    if _civ_only_1938(facts):
        leaks.append("已到1938年仍纯建民工,注意逐步民转军")
    shortages = facts.get("resource_shortage")
    if isinstance(shortages, dict):
        total = sum(v for v in shortages.values() if type(v) in (int, float) and v > 0)
        if total >= 8:
            leaks.append("产线资源缺口较大,先贸易补缺免得白亏产能")
    occ_items = facts.get("occupation_summary")
    if isinstance(occ_items, list):
        for item in occ_items:
            if isinstance(item, str):
                pct = _parse_occ_resistance(item)
                if pct is not None and pct >= 50:
                    leaks.append("占领区抵抗已超50%,及时调高镇压法案")
                    break
    return leaks[:3]


def coach_nudges(facts: dict, active_event_title: str = "") -> list[tuple[str, str]]:
    """Proactive bottom-left HUD nudges (kept separate from critical Alerts)."""
    nudges = []
    if isinstance(active_event_title, str) and active_event_title.strip() and not private_text(active_event_title):
        title = clean(active_event_title)[:16]
        if title:
            nudges.append(("focus", f"事件弹窗：{title}，可问参谋怎么选"))
    op_nudge = opener_nudge(facts.get("tag"), facts)
    if op_nudge is not None and op_nudge[1] not in {b for _, b in nudges}:
        nudges.append(op_nudge)
    pp = _int_or_none(facts.get("political_power"))
    laws = facts.get("active_laws")
    law_list = [x for x in laws if isinstance(x, str)] if isinstance(laws, list) else []
    if pp is not None and pp >= 150 and any(x in ("民用经济", "前期动员") for x in law_list):
        nudges.append(("political_power", "政治点够150，可切部分动员/战时经济"))
    if _civ_only_1938(facts):
        nudges.append(("mil_factory", "已到38年，注意民转军补军工"))
    occ_items = facts.get("occupation_summary")
    if isinstance(occ_items, list):
        for item in occ_items:
            if isinstance(item, str):
                pct = _parse_occ_resistance(item)
                if pct is not None and pct >= 50:
                    nudges.append(("army", f"占领区抵抗{round(pct)}%，及时调高镇压"))
                    break
    return nudges


class CampaignCoach:
    """Passively tracks the player's stated campaign route and current phase without hijacking chat."""

    def __init__(self):
        self.reset()

    def reset(self):
        self._tag = None
        self._route = None

    def _sync(self, tag):
        if tag != self._tag:
            self._tag = tag if isinstance(tag, str) and TAG.fullmatch(tag) else None
            self._route = None

    def note_question(self, question: str, tag: str | None = None):
        self._sync(tag)
        if not isinstance(question, str) or private_text(question):
            return
        text = clean(question)
        if not text:
            return
        if _CLEAR_ROUTE.search(text):
            self._route = None
            return
        # Don't treat pure interrogatives about unknown topics as committing a route.
        if text.endswith("?") or "吗" in text or "怎么" in text or "如何" in text:
            return
        match = _ROUTE_HINT.search(text)
        if match:
            raw = (match.group(1) or match.group(2) or "").strip()
            raw = re.sub(r"^(?:我想|打算|准备)?(?:走|玩|打|冲)?", "", raw).strip()
            cleaned = clean(raw)[:24]
            if cleaned and len(cleaned) >= 2:
                self._route = cleaned

    def summary(self, facts: dict, strategy_goal: str | None = None, trend_lines=()) -> list[str]:
        self._sync(facts.get("tag"))
        items = []
        route = strategy_goal or self._route
        if isinstance(route, str) and route.strip():
            items.append(f"本局路线: {clean(route)[:24]}")
        year = _int_or_none(facts.get("game_year"))
        if facts.get("at_war") is True:
            items.append("阶段: 全面战争期")
        elif year is not None and year >= 1938:
            items.append(f"阶段: {int(year)}临战备战期")
        elif year is not None:
            items.append(f"阶段: {int(year)}开局发育期")
        elif _int_or_none(facts.get("completed_focus_count")) is not None:
            done = int(facts["completed_focus_count"])
            items.append("阶段: 中后期运营" if done >= 15 else "阶段: 前期推进")
        for _, text in trend_lines or ():
            if isinstance(text, str) and ("库存" in text or "缺口" in text) and "不足两次" not in text and "未读到" not in text:
                items.append(f"装备趋势: {clean(text)[:32]}")
                break
        for check in timeline_checklist(facts.get("tag"), facts, route=route):
            if check not in items:
                items.append(check)
        return items[:6]
