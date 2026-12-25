"""1936 Day-1 opening companion checklist tailored by country and live own-country facts."""

import re

from .answer import clean, private_text
from .facts import TAG

_OPENER_RE = re.compile(
    r"1936开局|36开局|开局陪跑|开局怎么玩|开局步骤|开局体检|新手开局|开局第一步|开局 checklist|开局清单",
    re.I,
)

COUNTRY_OPENERS = {
    "GER": {
        "focus": "首点「莱茵兰」或经济线开局，尽快拿政治点与战争支持",
        "research": "电子工程+基础机床+集中/分散工业+步兵/火炮优先",
        "construction": "36-37年全力建民用工厂（高基建州优先）",
        "production": "步枪/支援/火炮置顶，轻坦与战斗机稳步拉线",
        "politics": "攒够150政治点优先雇静默的勤务兵/工业顾问与部分动员",
    },
    "SOV": {
        "focus": "尽早推进五年计划/政治清理线，别拖延大清洗节奏",
        "research": "电子计算+工业线+火炮+后续中坦线",
        "construction": "36-38年高基建区猛堆民用工厂，38年后民转军",
        "production": "保障步枪/火炮/支援装备不断档，空军集中轻型战斗机",
        "politics": "政治点优先稳稳定度与切部分动员/战时经济",
    },
    "USA": {
        "focus": "优先走消除大萧条与解锁工业槽位的关键国策",
        "research": "科研与工业优先，兼顾海军护航与轻型战斗机",
        "construction": "早期受法案限制先建基建/船坞/少量民工，解封后爆厂",
        "production": "步枪/运输船/驱逐舰与战斗机保持小量产线攒效率",
        "politics": "关注战争支持度与解除中立/萧条法案",
    },
    "ENG": {
        "focus": "先解开工业/重整军备国策，别过早把工厂分散到陆军",
        "research": "雷达/战斗机/护航反潜驱逐舰/工业效率",
        "construction": "本土建民工与雷达防空，预留殖民地资源保护",
        "production": "优先战斗机+护航驱逐舰+运输船，稳住本土制空制海",
        "politics": "尽早补政治点顾问并留意经济法案解锁条件",
    },
    "JAP": {
        "focus": "确定陆战/海战方向后速点工业与科研槽国策",
        "research": "电子+工业+步兵火炮+运输/补给相关科技",
        "construction": "先补民工与关键沿海补给港/铁路，控住钢铝缺口",
        "production": "步枪/火炮/运输船/战斗机优先，船坞别全砸慢战列舰",
        "politics": "留意军部与资源贸易，避免开战就断钢断油",
    },
    "ITA": {
        "focus": "速推埃塞俄比亚并清理内部工业/陆军减益国策",
        "research": "工业+电子+步炮+轻型战斗机",
        "construction": "集中建民工与炼油厂/基建，准备地中海长期战",
        "production": "军工少而精：步枪/火炮/支援/战斗机优先",
        "politics": "政治点优先切部分动员和工业顾问",
    },
    "CHI": {
        "focus": "优先消除腐败/军事弱项与加政治点的内政国策",
        "research": "步兵装备+工兵+火炮+基础工业",
        "construction": "民工极少，优先内陆安全区建少量军工/补给",
        "production": "几乎全部军工集中造步枪，其次支援装备和火炮",
        "politics": "攒政治点解军阀/改革陆军，依托河流山地打防守",
    },
    "PRC": {
        "focus": "先点加产能与政治点的内政/扩张国策",
        "research": "步兵装备+工业+基础支援",
        "construction": "民工紧缺，优先保证基础建造与补给线",
        "production": "集中军工产步兵装备，先稳住部队满装",
        "politics": "抓紧政治点补顾问并把握早期发育时机",
    },
    "FRA": {
        "focus": "尽早解决低稳定度/政治分裂减益与工业国策",
        "research": "工业+电子+步兵/反坦/防空+战斗机",
        "construction": "补少量民工后尽早转军工和关键防线工事/铁路",
        "production": "优先步枪/火炮/防空/反坦与轻型战斗机",
        "politics": "提高稳定度与政治点收益，稳住本土防御",
    },
    "DEFAULT": {
        "focus": "开局第1天务必选定一个国策（优先工业/科研槽/政治点）",
        "research": "所有科研槽塞满：电子工程+基础工业+主力装备",
        "construction": "36年优先建民用工厂滚雪球（小国可直接补军工）",
        "production": "步枪/支援/火炮置顶保效率，别同时开太多散线",
        "politics": "先看经济法案与顾问花费，攒政治点切部分动员",
    },
}


def opener_question(question: str) -> bool:
    q = clean(question)
    if not q or private_text(q):
        return False
    return bool(_OPENER_RE.search(q))


def _num(facts: dict, key: str):
    v = facts.get(key)
    return v if type(v) in (int, float) else None


def evaluate_opener(tag: str | None, facts: dict | None = None, *, novice_mode: bool = True) -> dict:
    """Evaluate the 6 Day-1 opening steps strictly from live own-country facts."""
    f = facts or {}
    key = tag if isinstance(tag, str) and TAG.fullmatch(tag) and tag in COUNTRY_OPENERS else "DEFAULT"
    guide = COUNTRY_OPENERS[key]

    cur_focus = f.get("current")
    done_focus_cnt = _num(f, "completed_focus_count") or 0
    focus_done = (isinstance(cur_focus, str) and bool(cur_focus)) or bool(f.get("current_focus_name")) or done_focus_cnt > 0

    idle_res = _num(f, "idle_research")
    research_done = (idle_res == 0) if idle_res is not None else bool(f.get("active_research"))

    queue = f.get("construction_queue")
    construction_done = isinstance(queue, list) and len(queue) > 0

    active_mil = _num(f, "active_mil")
    mil_lines = f.get("mil_lines")
    production_done = ((active_mil is not None and active_mil > 0)
                       or (isinstance(mil_lines, list) and len(mil_lines) > 0))

    shortages = f.get("resource_shortage")
    short_sum = sum(v for v in shortages.values() if type(v) in (int, float) and v > 0) if isinstance(shortages, dict) else 0
    trade_done = (short_sum < 4) if isinstance(shortages, dict) or production_done else False

    laws = [x for x in (f.get("active_laws") or ()) if isinstance(x, str)]
    pp = _num(f, "political_power")
    econ_ok = any(x in ("部分动员", "战时经济", "总动员") for x in laws)
    politics_done = econ_ok or (pp is not None and pp < 150)

    steps = [
        {"key": "focus", "status": "done" if focus_done else "todo", "icon": "focus",
         "title": "选定开局国策", "action": guide["focus"], "ui": "按 Q→点国策横幅"},
        {"key": "research", "status": "done" if research_done else "todo", "icon": "research",
         "title": "科研槽全部塞满", "action": guide["research"], "ui": "按 W 打开科研"},
        {"key": "construction", "status": "done" if construction_done else "todo", "icon": "civ_factory",
         "title": "排好建造队列", "action": guide["construction"], "ui": "按 T 打开建造"},
        {"key": "production", "status": "done" if production_done else "todo", "icon": "mil_factory",
         "title": "军工产线置顶保效率", "action": guide["production"], "ui": "按 Y 打开生产"},
        {"key": "trade", "status": "done" if trade_done else "todo", "icon": "civ_factory",
         "title": "补齐红字资源缺口", "action": "有红字资源缺口时用民工贸易进口" if not trade_done else "当前资源缺口可控",
         "ui": "按 R 打开贸易"},
        {"key": "politics", "status": "done" if politics_done else "todo", "icon": "political_power",
         "title": "规划政治点与法案", "action": guide["politics"], "ui": "按 Q 打开政治"},
    ]
    done = sum(1 for s in steps if s["status"] == "done")
    return {"tag": tag or "DEFAULT", "done": done, "total": len(steps), "steps": steps}


def render_opener(tag: str | None, facts: dict | None = None,
                  *, novice_mode: bool = True) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Return formatted panel lines for the 1936 opening companion."""
    ev = evaluate_opener(tag, facts, novice_mode=novice_mode)
    pending = [s for s in ev["steps"] if s["status"] == "todo"]
    completed = [s for s in ev["steps"] if s["status"] == "done"]
    head = (
        f"结论：1936开局陪跑（已完成 {ev['done']}/{ev['total']} 项），"
        + ("全部就绪可以开走时间！" if not pending else f"先做这{min(len(pending), 3)}件")
    )
    lines = [("focus", head)]
    if completed:
        names = "、".join(s["title"][:4] for s in completed[:4])
        lines.append(("army", f"依据：已就绪项：{names}"))
    ordered = pending if pending else completed
    for idx, step in enumerate(ordered[:4], 1):
        suffix = f"（{step['ui']}）" if novice_mode else ""
        lines.append((step["icon"], f"{idx}. [{ '待办' if step['status'] == 'todo' else '完成' }]{step['title']}：{step['action']}{suffix}"))
    sources = [("focus", "依据：1936开局陪跑清单与本国实时数据")]
    return lines, sources


def opener_brief(tag: str | None, facts: dict | None = None) -> list[str]:
    ev = evaluate_opener(tag, facts, novice_mode=False)
    out = [f"1936开局进度: {ev['done']}/{ev['total']}"]
    for s in ev["steps"]:
        mark = "已完成" if s["status"] == "done" else "待补"
        out.append(f"[{mark}]{s['title']}: {s['action'][:32]}")
    return out[:6]


def opener_nudge(tag: str | None, facts: dict | None = None) -> tuple[str, str] | None:
    """Gentle HUD nudge during 1936 when Day-1 critical items (focus/research) are still unset."""
    f = facts or {}
    year = _num(f, "game_year")
    if year is not None and int(year) != 1936:
        return None
    if (_num(f, "completed_focus_count") or 0) > 0:
        return None
    if "current" in f and f.get("current") is None:
        return ("focus", "1936开局：尚未选国策，按Q点开国策树")
    idle = _num(f, "idle_research")
    if idle is not None and idle > 0:
        return ("research", f"1936开局：还有{int(idle)}个空科研槽，按W选科技")
    return None
