"""Offline guidance against synthetic country facts, without a game or provider."""

import pytest

from advisor.guide import Alerts, diagnose


ICONS = {
    "army", "manpower", "supply", "organisation", "stability", "war_support", "fuel",
    "civ_factory", "mil_factory", "political_power", "command_power", "focus", "railway", "research",
}


def checked(lines):
    assert isinstance(lines, list)
    for line in lines:
        assert isinstance(line, tuple)
        icon, text = line
        assert icon in ICONS
        assert 0 < len(text) <= 22
        assert not set(text) & set('$[]§£@"\\\n\r')
        assert any("\u4e00" <= char <= "\u9fff" for char in text)
    return "\n".join(text for _, text in lines)


def answer(question, **facts):
    lines = diagnose(question, facts)
    assert 1 <= len(lines) <= 4
    return checked(lines)


@pytest.mark.parametrize("icon,trigger,clear", [
    ("army", {"surrender_pct": 90}, {"surrender_pct": 89.99}),
    ("fuel", {"fuel_pct": 19.99}, {"fuel_pct": 20}),
    ("supply", {"critical_supply": 1}, {"critical_supply": 0}),
    ("supply", {"no_supply_days_count": 1}, {"no_supply_days_count": 0}),
    ("research", {"idle_research": 1}, {"idle_research": 0}),
    ("focus", {"current": None, "progress": 10}, {"current": None, "progress": 9.99}),
])
def test_alert_edges_unknowns_recovery_and_rearming(icon, trigger, clear):
    alerts = Alerts()
    assert alerts.update(clear) == []
    new = alerts.update(trigger)
    checked(new)
    assert [i for i, _ in new] == [icon]
    assert alerts.update({}) == alerts.update(trigger) == []
    assert list(alerts.active.values()) == new
    assert alerts.update(clear) == []
    assert not alerts.active
    assert alerts.update(trigger) == new


def test_combined_alerts_are_independent_and_surrender_is_only_progress():
    alerts = Alerts()
    facts = dict(surrender_pct=93, fuel_pct=5, idle_research=2, current=None, progress=10,
                 critical_supply=2, no_supply_days_count=4, equipment_deficit=50)
    new = alerts.update(facts)
    assert len(new) == len(alerts.active) == 5
    text = checked(new)
    assert "投降进度" in text and "93%" in text and "即将投降" not in text
    new = alerts.update(dict(facts, fuel_pct=6, equipment_deficit=60))
    assert len(new) == 1 and "装备" in checked(new)
    assert len(alerts.active) == 6 and "6%" in checked(list(alerts.active.values()))
    assert alerts.update({"critical_supply": 0, "fuel_pct": 20}) == []
    assert "补给" in checked(list(alerts.active.values()))
    assert alerts.update({"no_supply_days_count": 0}) == []
    assert len(alerts.active) == 4 and "补给" not in checked(list(alerts.active.values()))


def test_focus_needs_explicit_idle_state_and_days_not_just_a_missing_id():
    alerts = Alerts()
    assert alerts.update({"progress": 15}) == []
    assert alerts.update({"current": "GER_private", "progress": 15}) == []
    assert alerts.update({"current": None}) == []
    assert alerts.update({"current": None, "progress": 10})
    assert alerts.update({"current": None}) == alerts.update({"progress": 0}) == []
    assert alerts.active
    assert alerts.update({"current": "GER_private"}) == []
    assert not alerts.active


def test_equipment_comparisons_require_consecutive_observations():
    alerts = Alerts()
    for gap, triggered, active in [
        (4, False, False), (4, False, False), (None, False, False), (8, False, False),
        (9, True, True), (9, False, True), (12, False, True), (11, False, False),
        (12, True, True), (None, False, True), (3, False, True), (2, False, False),
        (0, False, False), (1, True, True), (None, False, True), (0, False, False),
    ]:
        new = alerts.update({} if gap is None else {"equipment_deficit": gap})
        assert len(new) == int(triggered)
        assert len(alerts.active) == int(active)
        if active:
            assert "装备" in checked(list(alerts.active.values()))


@pytest.mark.parametrize("supply", [
    {"critical_supply": 2}, {"no_supply_days_count": 3}, {"supply_min_pct": 74.99},
])
def test_attack_prioritises_supply_and_never_claims_to_see_the_battle(supply):
    facts = dict(supply, org_min=8, equipment_deficit=60)
    assert Alerts().update({"supply_min_pct": 35, "org_min": 8}) == []
    lines = diagnose("为什么打不动？", facts)
    assert lines[0][0] == "supply"
    assert 1 <= len(lines) <= 4
    text = checked(lines[:3])  # Coach can reserve the last line for an offline diagnostic.
    assert all(word in text for word in ("全国", "补给地图", "地形", "制空", "未知"))
    assert "主因" not in text
    assert "60" in checked(lines)


@pytest.mark.parametrize("facts", [
    {}, {"tag": "bad", "org_min": "invalid"}, {"tag": None, "command_power": 50},
])
def test_attack_without_a_player_or_measurements_gives_actionable_checks(facts):
    lines = diagnose("为什么打不动", facts)
    assert lines == [
        ("army", "未读取对局，战况、地形和制空未知"),
        ("supply", "先开补给地图，查前线铁路瓶颈"),
        ("organisation", "让低组织度的师停攻休整"),
    ]
    checked(lines)


def test_attack_preserves_unknowns_and_distinguishes_zero_from_no_reading():
    text = answer("进攻", tag="GER")
    assert "全国" in text and "补给率未知" in text and "组织度未知" in text
    text = answer("attack", org_min=0)
    assert "全国" in text and "组织度0" in text


def test_lower_priority_attack_checks_and_raw_organisation_threshold():
    facts = dict(supply_min_pct=75, critical_supply=0, org_min=10, equipment_deficit=46)
    lines = diagnose("Why is my offensive stalled?", facts)
    assert lines[0][0] == "organisation"
    text = checked(lines)
    assert "10" in text and "10%" not in text and "休整" in text and "全国" in text
    lines = diagnose("进攻不顺", dict(facts, org_min=10.01))
    assert "装备" in lines[0][1] and "46" in checked(lines)
    assert "全国" in checked(lines) and "未知" in checked(lines)


def test_supply_and_organization_questions_address_the_requested_metric():
    text = answer("补给怎么修", supply_min_pct=39.25, org_min=5)
    for clue in ("39.25%", "补给地图", "铁路", "摩托化"):
        assert clue in text
    text = answer("组织度", supply_min_pct=20, org_min=0)
    assert "最低" in text and "0" in text and "休整" in text and "%" not in text


def test_next_step_uses_the_most_urgent_observed_problem():
    facts = dict(surrender_pct=92, critical_supply=4, idle_research=2, fuel_pct=9)
    lines = diagnose("现在做什么", facts)
    assert "投降进度92%" in lines[0][1]
    assert "胜利点" in checked(lines)
    del facts["surrender_pct"]
    lines = diagnose("What should I do now?", facts)
    assert lines[0][0] == "supply" and "补给地图" in checked(lines)
    text = answer("现在该做什么", idle_research=2)
    assert "2" in text and "科研" in text and "选" in text
    assert "国策" in answer("现在做什么", current=None, progress=10)
    assert "4500" in answer("现在做什么", manpower=4500)


def test_state_uses_available_evidence_even_without_critical_alerts():
    assert "钢铁" in answer("下一步", resource_shortage={"steel": 3})
    assert "43%" in answer("What do I do now?", surrender_pct=43)
    text = answer("局势如何", divisions=28, political_power=-6, manpower=600)
    assert "28" in text and "-6" in text and "600" in text
    assert "装备缺口0" in answer("现在做什么", equipment_deficit=0)
    assert "9天" in answer("下一步", current=None, progress=9)
    text = answer("现在怎么办", critical_supply=3)
    assert "3" in text and "补给地图" in text


def test_production_keeps_line_usage_distinct_from_total_and_resources_from_equipment():
    text = answer("生产怎么调", active_mil=7, requested_mil=11, active_docks=99,
                  resource_shortage={"steel": 3, "rubber": 2}, equipment_deficit=400)
    for clue in ("生产线", "7", "11", "钢", "橡胶", "400"):
        assert clue in text
    assert "总" not in text and "99" not in text
    text = answer("production", active_mil=7)
    assert "7" in text and "未知" in text and "0" not in text
    assert "装备缺口" not in answer("生产", active_mil=1, requested_mil=7, resource_shortage={"oil": 3})


@pytest.mark.parametrize("resource,name", [
    ("steel", "钢"), ("oil", "石油"), ("rubber", "橡胶"), ("aluminium", "铝"),
    ("tungsten", "钨"), ("chromium", "铬"), ("coal", "煤"),
])
def test_resource_translation_and_action(resource, name):
    text = answer("缺资源吗", resource_shortage={resource: 3})
    assert name in text and "3" in text and "贸易" in text and resource not in text


@pytest.mark.parametrize("question,key,value,expected", [
    ("人力", "manpower", 0, "0"),
    ("manpower", "manpower", 1700, "1700"),
    ("科研", "idle_research", 0, "0"),
    ("research", "idle_research", 3, "3"),
    ("稳定度", "stability_pct", 24.8, "24.8%"),
    ("Stability", "stability_pct", 70, "70%"),
    ("战争支持", "war_support_pct", 49, "49%"),
    ("war support", "war_support_pct", 60, "60%"),
    ("燃料", "fuel_pct", 0, "0%"),
    ("fuel", "fuel_pct", 20, "20%"),
    ("organisation", "org_min", 12.5, "12.5"),
    ("organization", "org_min", 40, "40"),
    ("logistics", "supply_min_pct", 90, "90%"),
])
def test_direct_questions_use_measured_values(question, key, value, expected):
    text = answer(question, **{key: value})
    assert expected in text
    if key in {"stability_pct", "war_support_pct"}:
        assert "基础" in text and "修正" in text


@pytest.mark.parametrize("question,value", [
    ("指挥点", 0), ("指挥力", 23.75), ("指挥能力", 7), ("Command Power", 9.5),
])
def test_command_power_reports_points_and_how_to_check_them(question, value):
    lines = diagnose(question, {"command_power": value, "political_power": 99})
    assert lines == [
        ("command_power", f"指挥点数{value}"),
        ("command_power", "悬停顶栏指挥点，核对每日增长和占用"),
    ]
    checked(lines)


def test_combined_base_values_and_unknown_modified_values():
    text = answer("稳定度和战争支持怎么样", stability_pct=40, war_support_pct=52)
    assert text.count("基础") == 2 and "40%" in text and "52%" in text
    assert "修正" in text and "未知" in text


@pytest.mark.parametrize("question", [
    "为什么打不动", "补给", "组织度", "现在做什么", "生产", "resources",
    "人力", "科研", "稳定度", "战争支持", "燃料", "指挥点",
])
def test_missing_is_explicit_without_inferred_zero_or_untrusted_text(question):
    facts = dict(tag="GER", completed=["GER_private"], current="GER_private",
                 name="private", enemy={"fuel_pct": 77}, resource_shortage={"private": 77},
                 org_min="private", manpower={"ratio": 77}, fuel_pct=None)
    text = answer(question, **facts)
    assert "未知" in text and not any(raw in text for raw in ("0", "77", "private", "GER"))
    assert Alerts().update(facts) == []


def test_large_readings_many_shortages_and_unrelated_questions():
    large = 999999999999.99
    facts = dict(active_mil=large, requested_mil=large, equipment_deficit=large, manpower=large,
                 resource_shortage=dict.fromkeys(
                     ("oil", "steel", "rubber", "aluminium", "tungsten", "chromium", "coal"), large))
    for question in ("生产", "缺资源吗", "打不动", "人力", "现在做什么"):
        answer(question, **facts)
    answer("组织度", org_min=large)
    answer("attack", critical_supply=10**12)
    checked(Alerts().update(dict(idle_research=10**12, no_supply_days_count=10**12)))
    for unrelated in ("", "你好", "现在几点了", "外交怎么搞", "tell me a joke", "forgot my name"):
        assert diagnose(unrelated, facts) == []


def test_civilian_factory_questions_never_quote_military_lines_and_admit_unknown_count():
    facts = dict(tag="GER", active_mil=21, active_docks=7)
    text = " ".join(t for _, t in diagnose("民用工厂有多少", facts))
    assert "21" not in text and "可用民用工厂数量未知" in text and "建造界面" in text


def test_naval_questions_show_actual_active_docks_not_total_or_military_lines():
    facts = dict(tag="GER", active_mil=21, active_docks=7)
    text = " ".join(t for _, t in diagnose("造船厂", facts))
    assert "船坞7" in text and "21" not in text


def test_missing_active_docks_is_unknown_not_zero():
    text = " ".join(t for _, t in diagnose("船坞", dict(tag="GER", active_mil=21)))
    assert "船坞未知" in text


def test_military_shortage_answer_keeps_active_shortage_and_action():
    facts = dict(tag="GER", active_mil=21, requested_mil=25, resource_shortage={"steel": 3}, equipment_deficit=12)
    text = " ".join(t for _, t in diagnose("军工厂缺什么", facts))
    assert "生产线军工在用21" in text and "生产线缺钢铁3" in text and "查后勤" in text


@pytest.mark.parametrize("question", ["建造军工厂", "建造船坞", "民用工厂生产怎么调"])
def test_construction_and_civilian_questions_say_unknown_and_never_quote_industry_counts(question):
    text = " ".join(t for _, t in diagnose(question, dict(tag="GER", active_mil=21, active_docks=7)))
    assert "建造" in text and "未知" in text
    assert "21" not in text and "7" not in text


def test_experience_answer_is_exact_and_unknown_when_missing():
    text = " ".join(t for _, t in diagnose("陆军经验多少", dict(tag="GER", army_experience=9.999)))
    assert "陆军经验9.999" in text and "空军经验未知" not in text
    assert "未知" in " ".join(t for _, t in diagnose("空军经验多少", dict(tag="GER")))


def test_construction_usage_is_reported_only_when_known():
    known = " ".join(t for _, t in diagnose("建造在用多少", dict(tag="GER", construction_active=5)))
    assert "建造在用5" in known and "可用民用工厂数量未知" in known
    unknown = " ".join(t for _, t in diagnose("建造在用多少", dict(tag="GER")))
    assert "建造在用未知" in unknown and "可用民用工厂数量未知" in unknown
