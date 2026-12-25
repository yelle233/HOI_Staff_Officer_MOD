"""Red-bubble (losing battle) 5-dimension triage combining live facts, combat data, and OCR."""

import re

from .answer import clean, private_text
from .observation import ACTIONS, Observation

_RED_BUBBLE_RE = re.compile(
    r"红泡|红色泡泡|红泡诊断|红泡怎么变绿|变绿泡|为什么全是红泡|怎么全是红泡|全是红泡|绿泡"
)


def red_bubble_question(question: str) -> bool:
    q = clean(question)
    if not q or private_text(q):
        return False
    return bool(_RED_BUBBLE_RE.search(q))


def _num(facts: dict, key: str):
    v = facts.get(key)
    return v if type(v) in (int, float) else None


def _has_pure_infantry(facts: dict) -> bool:
    comp = facts.get("army_composition")
    if not isinstance(comp, list) or not comp:
        return False
    for row in comp:
        if isinstance(row, str) and "步×" in row and not any(tok in row for tok in ("炮×", "坦×", "机步×")):
            return True
    return False


def diagnose_red_bubble(question: str, facts: dict | None = None, *, combat_details=(),
                        obs: Observation | None = None, multi_mods=(),
                        novice_mode: bool = True) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Run a grounded 5-dimension triage for red-bubble (losing) combats."""
    f = facts or {}
    evidence = []
    actions = []
    sources = [("army", "依据：红泡五维诊断（补给/组织度装备/燃料/战斗修正/编制）")]

    # 1. Live red-bubble details from world combat section
    if combat_details:
        evidence.append("已读取到劣势战斗：" + "；".join(str(d)[:32] for d in list(combat_details)[:2]))
        sources.append(("army", "依据：全图实时战斗记录"))

    # 2. OCR combat tooltip modifiers (single Observation or multi_mods)
    if obs is not None and obs.modifier in ACTIONS and obs.percent is not None:
        evidence.append(f"本场红字修正：{obs.modifier} {obs.percent:g}%")
        actions.append(("army", ACTIONS[obs.modifier]))
        sources.append(("army", "依据：悬停战斗详情读数"))
    elif multi_mods:
        mods_text = "、".join(f"{name}{val:g}%" for name, val in list(multi_mods)[:3])
        evidence.append(f"本场修正：{mods_text}")
        first_mod = multi_mods[0][0]
        if first_mod in ACTIONS:
            actions.append(("army", ACTIONS[first_mod]))
        sources.append(("army", "依据：悬停战斗详情读数"))

    # 3. Supply dimension
    sup_min = _num(f, "supply_min_pct")
    crit = _num(f, "critical_supply")
    no_sup = _num(f, "no_supply_days_count")
    if (sup_min is not None and sup_min < 75) or (crit and crit > 0) or (no_sup and no_sup > 0):
        part = f"最低补给{sup_min:g}%" if sup_min is not None else ""
        if crit:
            part += (" " if part else "") + f"严重低补给{int(crit)}师"
        evidence.append(part)
        actions.append(("supply", "先停攻，按 F4 开补给地图→补给中心切双卡车/升铁路"))

    # 4. Org & Equipment dimension
    org_min = _num(f, "org_min")
    deficit = _num(f, "equipment_deficit")
    if org_min is not None and org_min <= 20:
        evidence.append(f"最低组织度{org_min:g}")
        actions.append(("organisation", "低绿条部队立刻停攻(按H)休整回组织度再打"))
    if deficit is not None and deficit >= 1000:
        evidence.append(f"装备缺口{int(deficit)}")
        actions.append(("mil_factory", "部队缺装白打仗：按 I 查后勤红字，去 Y 补短缺产线"))

    # 5. Fuel dimension
    fuel = _num(f, "fuel_pct")
    if fuel is not None and fuel < 20:
        evidence.append(f"燃料仅{fuel:g}%")
        actions.append(("fuel", "油荒让坦克/飞机战力归零：暂缓机动进攻，先买油或停演习"))

    # 6. Army composition check
    if _has_pure_infantry(f):
        actions.append(("army", "别用纯步填线师强推：改9步1炮/中坦突破，或配绿空+CAS砸"))

    # Deduplicate actions preserving priority
    dedup = []
    seen = set()
    for icon, txt in actions:
        if txt not in seen:
            seen.add(txt)
            dedup.append((icon, txt))

    if dedup:
        verdict = f"结论：红泡主因已定位（共命中{len(dedup)}项瓶颈），按顺序先修第1项"
    else:
        verdict = "结论：全国指标暂无明显红灯，红泡多半来自局部地形/红空/敌方工事"

    lines = [("army", verdict)]
    if evidence:
        lines.append(("army", "依据：" + "，".join(evidence[:3])))
    for idx, (icon, txt) in enumerate(dedup[:3], 1):
        lines.append((icon, f"{idx}. {txt}"))
    if not dedup:
        lines.append(("army", "1. 点开红泡，把鼠标悬停在左侧我方红字上按 Alt+C 再问"))
        lines.append(("army", "2. 按 F3 看该空域是否红空（敌方制空），先派战斗机+CAS"))
        lines.append(("army", "3. 避开渡河/山地/高要塞硬啃，改为多方向包夹"))
    elif len(lines) < 5 and not (obs and obs.modifier) and not multi_mods:
        lines.append(("army", f"{len(dedup[:3]) + 1}. 仍红泡时：点红泡悬停左侧红字按 Alt+C，按 F3 核对制空"))
    if novice_mode and len(lines) < 6 and not any("按 F4" in t or "按 F3" in t for _, t in lines):
        lines.append(("supply", "界面：F4补给地图查红格 · F3空军地图查红空 · I后勤查缺装"))
    return lines, sources


def combat_brief(facts: dict | None = None, combat_details=(), *, obs: Observation | None = None) -> list[str]:
    """Compact triage strings for injection into enriched['combat_diag']."""
    lines, _ = diagnose_red_bubble("红泡诊断", facts, combat_details=combat_details, obs=obs, novice_mode=False)
    return [text for _, text in lines[:6]]
