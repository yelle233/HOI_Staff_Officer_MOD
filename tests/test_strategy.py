"""Local session tests; all country readings and focus rules here are synthetic."""

import pytest

from advisor.answer import ICONS, width
from advisor.focus import FocusIndex


def test_goal():
    from advisor.strategy import Strategy
    s = Strategy()
    assert s.answer("这局我想发展装甲部队", {"tag":"GER"}, None)
    assert "燃料" in str(s.answer("下一步做什么", {"tag":"GER","fuel_pct":3}, None))
    assert "装甲" not in str(s.answer("我的目标", {"tag":"FRA"}, None))


@pytest.fixture
def desk():
    from advisor.strategy import Strategy
    return Strategy()


GER = {"tag": "GER"}
LONG_TITLE = "很长的目标" * 12


def ask(desk, question, facts=GER, focus=None):
    rows, sources = desk.answer(question, facts, focus)
    assert isinstance(rows, list) and isinstance(sources, list)
    assert 1 <= len(rows) <= 4 and len(sources) <= 4
    assert all(icon in ICONS and 0 < width(text) <= 44 for icon, text in rows + sources)
    assert all(text.startswith("依据：") for _, text in sources)
    return "\n".join(text for _, text in rows), str(sources)


def test_only_explicit_commitments_and_no_question_memory(desk):
    for question in ("我想发展工业", "装甲怎么样？", "下一步做什么", "国策怎么走", "优先造什么？"):
        assert desk.answer(question, GER, None) is None
        assert desk.hint(question, GER) is None
    answer, sources = ask(desk, "本局目标：发展装甲部队，代号秘密甲")
    assert "装甲" in answer and "目标" in sources
    assert "秘密甲" not in str((answer, sources, vars(desk)))
    for question in ("这局我想知道怎么发展海军", "这局我想问下海军", "设定目标：不发展工业", "更换目标：秘密乙", "设定目标："):
        message, _ = ask(desk, question)
        assert "秘密乙" not in str((message, vars(desk)))
        assert "装甲" in ask(desk, "我的目标是什么？")[0]
    assert "工业" in ask(desk, "更换目标为发展工业")[0]
    assert "工业" in ask(desk, "这局的长期目标是什么？")[0]
    assert "装甲" not in ask(desk, "下一步做什么？")[0]
    ask(desk, "取消目标")
    assert "工业" not in ask(desk, "我的目标")[0]
    assert desk.answer("下一步做什么", GER, None) is None


def test_goals_do_not_survive_reset_missing_tag_or_a_country_switch(desk):
    for other in ({}, {"tag": "???"}, {"tag": "FRA"}):
        ask(desk, "设定目标：巩固防御")
        assert desk.hint("怎么安排生产？", other) is None
        assert "防御" not in ask(desk, "我的目标")[0]
    ask(desk, "这局我想发展海军", {})
    assert desk.answer("下一步做什么", GER, None) is None
    ask(desk, "这局我想发展海军")
    desk.reset()
    assert desk.hint("怎么安排生产？", GER) is None
    assert "海军" not in ask(desk, "我的目标")[0]


@pytest.mark.parametrize("goal, priority, reading", [
    ("发展装甲部队", "燃料", "3%"),
    ("专注防御", "补给", "12%"),
    ("发展工业", "钢", "7"),
    ("扩充空军", "橡胶", "4"),
    ("扩充海军", "船坞", "0"),
    ("准备进攻", "组织度", "6"),
])
def test_same_country_different_priorities_and_no_stale_evidence(desk, goal, priority, reading):
    facts = dict(GER, fuel_pct=3, supply_min_pct=12, org_min=6, active_docks=0,
                 resource_shortage={"steel": 7, "rubber": 4}, equipment_deficit=120)
    ask(desk, "这局我想" + goal)
    answer, sources = ask(desk, "下一步做什么", facts)
    assert priority in answer.splitlines()[0] and reading in answer
    assert "本国" in sources and "目标" in sources
    unknown, sources = ask(desk, "下一步呢")
    assert "核对" in unknown and "本国" not in sources
    assert not any(c.isdigit() for c in unknown)


def test_only_current_valid_aggregate_readings_can_reorder_advice(desk):
    ask(desk, "设定目标：装甲")
    facts = dict(GER, fuel_pct=90, equipment_deficit=432)
    answer, _ = ask(desk, "现在该做什么？", facts)
    assert "装备" in answer.splitlines()[0] and "432" in answer and "坦克缺" not in answer
    answer, _ = ask(desk, "下一步做什么", dict(facts, fuel_pct=0))
    assert "燃料" in answer.splitlines()[0] and "0%" in answer
    for value in (-1, False, 101, float("nan"), "秘密"):
        invalid, _ = ask(desk, "下一步做什么", dict(facts, fuel_pct=value))
        assert "装备" in invalid.splitlines()[0] and "秘密" not in invalid
    ask(desk, "更换目标：工业")
    answer, _ = ask(desk, "下一步", dict(GER, active_mil=2, requested_mil=9))
    assert all(term in answer for term in ("军工", "2", "9"))


def test_hint_only_for_general_strategy_not_readings_or_navigation(desk):
    ask(desk, "这局我想发展装甲部队")
    for question in ("我的目标", "下一步做什么", "燃料有多少？", "目前人力", "国策怎么走", "继续", "天气如何"):
        assert desk.hint(question, GER) is None
    for question in ("政治点数多少", "这场为什么打不动", "下一步国策选什么", "怎么样"):
        assert desk.answer(question, GER, None) is None
    for question in ("生产怎么安排？", "军工优先给谁", "有什么战略建议", "科研先点什么", "这局如何发展？"):
        assert desk.answer(question, GER, None) is None
        icon, line = desk.hint(question, dict(GER, fuel_pct=3))
        assert icon in ICONS and "装甲" in line and "燃料" in line and width(line) <= 44


@pytest.fixture
def focus(tmp_path):
    rules = tmp_path / "common/national_focus"
    titles = tmp_path / "localisation/simp_chinese"
    rules.mkdir(parents=True)
    titles.mkdir(parents=True)
    (rules / "test.txt").write_text("""
        focus_tree = {
            focus = { id = GER_a cost = 1 mutually_exclusive = { focus = GER_x } }
            focus = { id = GER_b cost = 1 prerequisite = { focus = GER_a } }
            focus = { id = GER_long cost = 1 prerequisite = { focus = GER_a } }
            focus = { id = GER_x cost = 1 }
            focus = { id = GER_c cost = 1 }
            focus = { id = GER_d cost = 1 }
            focus = { id = FRA_z cost = 1 }
        }
    """, encoding="utf-8")
    (titles / "test.yml").write_text("""
        GER_a:0 "起始国策"
        GER_b:0 "终点国策"
        GER_x:0 "另一条路"
        GER_c:0 "重复名称"
        GER_d:0 "重复名称"
        FRA_z:0 "别国国策"
    """ + f' GER_long:0 "{LONG_TITLE}"', encoding="utf-8")
    return FocusIndex(tmp_path)


def test_focus_goal_uses_local_route_with_current_and_completed_conflicts(desk, focus):
    facts = dict(GER, completed=[], current="GER_x")
    answer, sources = ask(desk, "本局目标：终点国策", facts, focus)
    assert "起始国策" in answer and "与当前国策互斥" in answer and "本机国策规则" in sources
    assert "终点国策" in ask(desk, "我的目标", facts, focus)[0]
    assert "与当前国策互斥" in ask(desk, "当前选择会锁死哪条路线？", facts, focus)[0]
    blocked = dict(GER, completed=["GER_x"])
    assert "与已完成国策互斥" in ask(desk, "下一步做什么", blocked, focus)[0]
    changed = dict(GER, completed=["GER_a"])
    answer, _ = ask(desk, "当前国策与目标冲突吗？", changed, focus)
    assert "互斥" not in answer and "终点国策" in answer
    assert "已完成" in ask(desk, "下一步", dict(GER, completed=["GER_b"]), focus)[0]


def test_goal_followup_preserves_manual_route_and_page(desk, focus):
    facts = dict(GER, completed=[])
    ask(desk, "本局目标：终点国策", facts, focus)
    focus.navigate("GER_x", facts)
    assert focus.navigate("继续", facts) == [("focus", "另一条路")]

    progress, _ = ask(desk, "下一步做什么", facts, focus)
    assert "起始国策" in progress and "14天" in progress
    assert "终点国策" in ask(desk, "我的目标", facts, focus)[0]
    assert focus.target == "GER_x"
    assert focus.navigate("继续", facts) == [("focus", "路线已列完")]


@pytest.mark.parametrize("command", ["取消目标", "更换目标：工业"])
def test_releasing_goal_preserves_manual_route_even_for_same_target(desk, focus, command):
    facts = dict(GER, completed=[])
    ask(desk, "本局目标：终点国策", facts, focus)
    focus.navigate("GER_b", facts)
    assert "终点国策" in str(focus.navigate("继续", facts))
    ask(desk, "下一步做什么", facts, focus)
    ask(desk, command, facts, focus)
    assert focus.target == "GER_b"
    assert focus.navigate("继续", facts) == [("focus", "路线已列完")]


def test_long_verified_title_cannot_push_the_route_warning_off_screen(desk, focus):
    answer, _ = ask(desk, "这局我想走国策：" + LONG_TITLE, dict(GER, completed=[], current="GER_x"), focus)
    assert "与当前国策互斥" in answer
    ask(desk, "取消目标", GER, focus)
    assert focus.target is None


def test_unrelated_or_ambiguous_titles_never_set_a_goal_or_invent_exclusions(desk, focus):
    facts = dict(GER, completed=[])
    for question in ("我想走终点国策", "终点国策怎么走", "下一步做什么", "继续"):
        assert desk.answer(question, facts, focus) is None
    assert focus.target is None
    for title in ("重复名称", "别国国策", "终点国策的前置", "我猜有冲突"):
        answer, _ = ask(desk, "设定目标：" + title, facts, focus)
        assert "互斥" not in answer and desk.answer("下一步", facts, focus) is None
    ask(desk, "设定目标：装甲", facts, focus)
    assert "互斥" not in ask(desk, "当前国策与目标冲突吗？", facts, focus)[0]
    assert desk.answer("终点国策怎么走", facts, focus) is None
