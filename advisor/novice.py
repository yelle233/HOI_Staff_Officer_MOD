"""Beginner plain-language mode, HOI4 glossary, and in-game UI navigation hints."""

import re

from .answer import clean, private_text

UI_GUIDE = {
    "politics": ("political_power", "按 Q 打开政治：国策树、经济/征兵法案、内阁顾问、被占领土镇压"),
    "focus": ("focus", "按 Q → 点顶上国策横幅打开国策树（选后会自动推进）"),
    "research": ("research", "按 W 打开科研：点空槽选科技，留意年份超前惩罚"),
    "diplomacy": ("political_power", "按 E 打开外交：宣战、造宣称、拉阵营、查看他国关系"),
    "trade": ("civ_factory", "按 R 打开贸易：用民用工厂换短缺资源（缺口变红会白亏军工）"),
    "construction": ("civ_factory", "按 T 打开建造：建民工/军工/船坞/炼油厂/铁路/补给中心"),
    "production": ("mil_factory", "按 Y 打开生产：拖动军工/船坞排产线，关键装备置顶保效率；点型号图标改设计器"),
    "recruit": ("army", "按 U 打开招募与编制：修改师模板（需陆军经验）、训练新师并设部署省"),
    "logistics": ("mil_factory", "按 I 打开后勤：红字负数就是全国装备缺口，看缺什么就去 Y 加产线"),
    "officer": ("command_power", "按 O 打开军官团：点三军学说、将领精神、陆海空顾问加成"),
    "army_map": ("army", "按 F1 切陆军地图：看前线、红绿泡和补给状态"),
    "navy_map": ("civ_factory", "按 F2 切海军地图：给舰队分海域执行护航/巡逻/破交任务"),
    "air_map": ("army", "按 F3 切空军地图：绿色=我方制空，红色=敌方制空；把战斗机派过去争夺制空"),
    "supply_map": ("supply", "按 F4 切补给地图：红格=断补；点补给中心切「双卡车」，点黄/红铁路升级"),
    "battle_popup": ("army", "点前线红/绿数字泡泡打开战斗详情，悬停左侧己方红字修正即可看扣分原因"),
    "occupation": ("political_power", "按 Q → 点「占领区」：选「当地警察/秘密警察」压抵抗提顺从"),
    "alerts": ("army", "屏幕顶部彩色圆圈是警报栏：灰齿轮=空科研，绿瓶=没选国策，红桶=缺油"),
}

# (keywords_tuple, term_title, plain_explanation, ui_key)
_GLOSSARY_ITEMS = (
    (("作战宽度", "战斗宽度", "宽度", "18宽", "36宽", "宽"), "作战宽度", "一格战场能同时挤下几个师，常用18宽填线、30-36宽进攻，超宽会吃惩罚", "recruit"),
    (("组织度", "绿条"), "组织度（绿条）", "部队的士气和续航，归零就会自动撤退打不动；进攻前最好留30以上", "army_map"),
    (("软攻", "对人员杀伤"), "软攻（对人员）", "打步兵和填线师的主要伤害，火炮越多软攻越高", "production"),
    (("硬攻", "对装甲杀伤"), "硬攻（对装甲）", "打坦克/机械化部队的伤害，反坦克炮和坦克主炮加硬攻", "production"),
    (("装甲", "穿甲", "未击穿", "盾牌"), "装甲/穿甲", "我方装甲高于敌方穿甲就会触发「盾牌」免伤并大幅提升杀伤", "battle_popup"),
    (("民转军", "民工转军工"), "民转军", "前期建民用工厂滚雪球，临战（如1938年起）改建军用工厂爆装备", "construction"),
    (("制空", "绿空", "红空", "空中优势"), "制空权（绿空/红空）", "F3看空域颜色：绿空压制敌军防移速，红空我军吃重罚；优先造战斗机", "air_map"),
    (("cas", "近距支援", "对地攻击机"), "近距支援机（CAS）", "给正在打仗的陆军直接炸伤害，绿空配合CAS是最省人力的推线方式", "air_map"),
    (("红泡", "绿泡", "战斗泡泡"), "红泡/绿泡", "前线战斗小数字：绿泡=占优快赢，红泡=劣势掉血，黄泡=僵持消耗", "battle_popup"),
    (("双卡车", "摩托化补给", "补给中心"), "补给与双卡车", "补给中心切双卡车可扩大辐射并提补给上限，但消耗卡车库存", "supply_map"),
    (("填线师", "填线"), "填线师", "负责站住战线挨打拖时间的便宜步兵（常用9步+工兵/支援炮/防空）", "recruit"),
    (("消费品",), "消费品比例", "被锁定去维持民生的民工比例，越低你可用来建厂的民工越多", "politics"),
    (("稳定度",), "稳定度", "越高工厂产出和政治点越快；过低会出罢工或叛乱减益", "politics"),
    (("战争支持度", "战支"), "战争支持度", "决定能否切「战时经济」和「广泛征兵」，还能加攻击/投降界限", "politics"),
    (("政治点", "pp"), "政治点（PP）", "每天涨的内政货币，用来切法案、雇顾问、造宣称、点决议", "politics"),
    (("指挥点", "cp"), "指挥点（CP）", "打仗时用的战术点数，用来点将领特质、派联络官、激活强制进攻/固守", "officer"),
    (("军工组织", "mio"), "军工组织（MIO）", "1.20给装备产线挂的制造商加成，挂上去后研发和造出来的装备会变强", "production"),
    (("造宣称", "正当化", "战争目标"), "造宣称（战争目标）", "右键点别国→正当化战争目标，花政治点和时间才能合法宣战", "diplomacy"),
    (("破交", "袭击运输船"), "破交", "用潜艇在敌方海路咬掉它的运输船，让它买不到资源、海外断补", "navy_map"),
    (("顺从", "抵抗", "占领区"), "抵抗度/顺从度", "占领别国后抵抗太高会炸厂炸铁路，调高镇压法案；顺从高才能白嫖工厂", "occupation"),
    (("堑壕", "挖壕"), "堑壕加成", "部队原地不动会自动挖壕加防御，工兵连能大幅提高挖壕上限", "army_map"),
    (("计划加成",), "计划加成", "给军团画进攻线后原地等待，蓝条涨满再点执行会白送一大截攻击加成", "army_map"),
    (("合成炼油厂", "炼油厂"), "合成炼油厂", "造在地面同时产橡胶和燃料的工厂，买不到橡胶的陆权国必补", "construction"),
    (("铁人模式", "铁人"), "铁人模式", "开局勾选铁人会只能单存档且禁控制台，随军参谋面板也会自动隐藏", "alerts"),
    (("播放集", "playset"), "播放集（Playset）", "Paradox 启动器里勾选哪些模组一起启用的清单，必须勾选「随军参谋」", "alerts"),
)

NOVICE_SYSTEM = """
【新手白话模式已开启】
1. 回答必须让零基础新手一遍看懂：尽量少用黑话；若必须提到专业术语（如作战宽度、组织度、软攻、民转军、绿空、CAS、MIO、双卡车），第一次出现时紧跟简短括号白话解释。
2. 每条可执行建议尽量带上游戏内快捷键或点击位置（例如“按Y生产→拖产线置顶”“按F4补给地图→补给中心切双卡车”“按Q政治→切部分动员”）。
3. 结论直说“先做什么最划算”，不堆砌复杂公式。"""

_TOGGLE_ON = re.compile(r"^(?:请)?(?:开启|打开|启用|切到|切换到?)?(?:新手|白话)(?:模式)?[。！! ]*$")
_TOGGLE_OFF = re.compile(r"^(?:请)?(?:关闭|退出|关掉|停用)?(?:新手|白话)模式[。！! ]*$|^(?:请)?(?:切到|切换到?)?(?:老手|精简|专业)模式[。！! ]*$")
_NAV_ALL = re.compile(r"^(?:界面导航|快捷键(?:大全|列表)?|新手导航|按钮在哪(?:里)?|界面怎么用|新手指南)[？?。!！ ]*$")
_ASK_TERM = re.compile(r"(?:什么是|什么叫|解释一下|白话解释|名词解释)\s*([^\s？?。!！]{1,12})|^([^\s？?。!！]{1,12})(?:是什么意思|是什么|怎么理解|在哪(?:里)?点?|怎么打开)[？?。!！ ]*$", re.I)
_HAS_NAV_HINT = re.compile(r"按\s*(?:Q|W|E|R|T|Y|U|I|O|F[1-4])|顶栏|快捷键|界面")

_UI_TOPIC_MAP = (
    (re.compile(r"补给|断补|铁路|火车|卡车|后勤中心"), "supply_map"),
    (re.compile(r"空军|飞机|制空|绿空|红空|CAS|战斗机|轰炸机", re.I), "air_map"),
    (re.compile(r"海军|舰队|船坞|潜艇|驱逐舰|破交|制海"), "navy_map"),
    (re.compile(r"贸易|资源|进口|买不到|缺钢|缺铝|缺橡胶|缺油"), "trade"),
    (re.compile(r"建造|民工|建厂|炼油厂|民转军"), "construction"),
    (re.compile(r"生产|军工|产线|设计器|配装|效率"), "production"),
    (re.compile(r"后勤|装备缺口|步枪缺|缺装备"), "logistics"),
    (re.compile(r"编制|模板|招兵|训练|新师|填线"), "recruit"),
    (re.compile(r"科研|科技|研究"), "research"),
    (re.compile(r"学说|军官团|陆军经验|顾问"), "officer"),
    (re.compile(r"占领|抵抗|顺从|镇压"), "occupation"),
    (re.compile(r"国策"), "focus"),
    (re.compile(r"外交|宣战|宣称|阵营"), "diplomacy"),
    (re.compile(r"政治点|法案|动员|稳定|战支"), "politics"),
    (re.compile(r"红泡|绿泡|打不动|进攻|战斗"), "battle_popup"),
)


def toggle_novice_command(question: str) -> bool | None:
    """Return True to enable novice mode, False to disable, or None if not a toggle command."""
    text = clean(question)
    if not text:
        return None
    if re.match(r"^(?:请)?(?:关闭|退出|关掉|停用)", text) and ("新手" in text or "白话" in text):
        return False
    if _TOGGLE_OFF.fullmatch(text):
        return False
    if _TOGGLE_ON.fullmatch(text):
        return True
    return None


def lookup_term(text: str):
    """Find a matching glossary entry (title, explanation, ui_key) or None."""
    norm = clean(text).lower().replace(" ", "")
    if not norm:
        return None
    for keywords, title, explanation, ui_key in _GLOSSARY_ITEMS:
        for kw in keywords:
            if len(kw) == 1:
                if norm == kw:
                    return title, explanation, ui_key
            elif kw.lower() in norm:
                return title, explanation, ui_key
    return None


def _lookup_ui(text: str):
    norm = clean(text)
    for pat, key in _UI_TOPIC_MAP:
        if pat.search(norm):
            return key, UI_GUIDE[key]
    return None


def answer_novice(question: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]]] | None:
    """Instant local answer for UI navigation guides and HOI4 glossary questions."""
    q = clean(question)
    if not q or private_text(q):
        return None
    if _NAV_ALL.fullmatch(q):
        lines = [
            ("army", "结论：新手常用界面快捷键速查（顶栏从左到右）"),
            ("political_power", "Q政治/国策 · W科研 · E外交 · R贸易"),
            ("mil_factory", "T建造 · Y生产设计 · U编制招募 · I后勤缺口 · O学说"),
            ("supply", "右下地图：F1陆军 · F2海军 · F3空军 · F4补给(双卡车)"),
        ]
        return lines, [("army", "依据：钢铁雄心4 1.20 界面导航表")]

    # Direct UI-where questions
    if re.search(r"在哪(?:里)?(?:点|开|找|看)?|怎么打开|入口在哪|快捷键是什么", q):
        hit = _lookup_ui(q)
        if hit:
            _, (icon, nav) = hit
            return [(icon, f"结论：{nav}")], [("army", "依据：钢铁雄心4 1.20 界面导航表")]

    match = _ASK_TERM.search(q)
    if match:
        target = (match.group(1) or match.group(2) or "").strip()
        if not target:
            return None
        # Don't steal country/event/focus lookup questions
        if any(bad in target for bad in ("事件", "国策", "这个", "那个", "什么", "为什么", "下步", "局势")):
            return None
        entry = lookup_term(target)
        if entry:
            title, explanation, ui_key = entry
            icon, nav = UI_GUIDE[ui_key]
            return (
                [(icon, f"结论：{title} = {explanation}"), (icon, f"去哪看：{nav}")],
                [("army", "依据：新手白话术语表")],
            )
    return None


def ui_hints_for(question: str, facts: dict | None = None) -> list[str]:
    """Return up to 4 concise UI navigation strings relevant to the question and current facts."""
    hints = []
    seen = set()

    def add(key):
        if key in UI_GUIDE and key not in seen:
            seen.add(key)
            hints.append(UI_GUIDE[key][1])

    q = question or ""
    for pat, key in _UI_TOPIC_MAP:
        if pat.search(q):
            add(key)
            if len(hints) >= 2:
                break
    f = facts or {}
    if isinstance(f.get("idle_research"), (int, float)) and f["idle_research"] > 0:
        add("research")
    if isinstance(f.get("critical_supply"), (int, float)) and f["critical_supply"] > 0:
        add("supply_map")
    if isinstance(f.get("resource_shortage"), dict) and f["resource_shortage"]:
        add("trade")
    if isinstance(f.get("equipment_deficit"), (int, float)) and f["equipment_deficit"] >= 1000:
        add("logistics")
    if f.get("at_war") is True and len(hints) < 4:
        add("battle_popup")
    if not hints:
        add("alerts")
        add("politics")
    return hints[:4]


def append_ui_hint(lines: list[tuple[str, str]], question: str, facts: dict | None = None,
                   *, max_lines: int = 4) -> list[tuple[str, str]]:
    """Append one compact UI navigation hint when novice mode is on and lines lack one."""
    if not lines or len(lines) >= max_lines:
        return lines
    if any(_HAS_NAV_HINT.search(text) for _, text in lines):
        return lines
    hints = ui_hints_for(question, facts)
    if not hints:
        return lines
    hit = _lookup_ui(question)
    icon = hit[1][0] if hit else "army"
    return list(lines) + [(icon, "界面：" + hints[0])]
