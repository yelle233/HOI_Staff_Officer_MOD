import json

from advisor.playbook import CampaignCoach, audit_leaks, coach_nudges, select_playbook, timeline_checklist


def test_select_playbook_covers_majors_minor_fallback_and_topics():
    ger = select_playbook("GER", "现在船坞该造什么", {})
    assert any("德三1.20" in s for s in ger)
    assert any("1.20海军" in s for s in ger)
    assert len(ger) <= 5

    minor = select_playbook("HUN", "步兵师怎么配编制", {})
    assert any("通用1.20" in s for s in minor)
    assert any("1.20陆军" in s for s in minor)

    overview = select_playbook("SOV", "下一步该做什么", {})
    assert any("苏联1.20" in s for s in overview)
    assert any("1.20工业" in s for s in overview)


def test_campaign_coach_tracks_route_passively_and_resets_cleanly():
    coach = CampaignCoach()
    coach.note_question("这局我想早战荷兰吗？", "GER")
    assert coach.summary({"tag": "GER", "game_year": 1936}) == ["阶段: 1936开局发育期"]

    coach.note_question("这局我想走历史线", "GER")
    summary = coach.summary(
        {"tag": "GER", "game_year": 1939, "at_war": True},
        trend_lines=[("mil_factory", "全国装备：较上次"), ("mil_factory", "步兵装备：库存-500，缺口+500")],
    )
    assert "本局路线: 历史线" in summary
    assert "阶段: 全面战争期" in summary
    assert any("步兵装备" in s for s in summary)

    # Privacy input never stored
    coach.note_question(r"这局我想看 C:\Users\secret\save.hoi4", "GER")
    assert "secret" not in str(coach.summary({"tag": "GER"}))

    # Tag switch clears route
    assert coach.summary({"tag": "FRA", "game_year": 1936}) == ["阶段: 1936开局发育期"]

    # Explicit clear works
    coach.note_question("准备打波兰", "GER")
    coach.note_question("取消本局路线", "GER")
    assert not any("本局路线" in s for s in coach.summary({"tag": "GER"}))


def test_audit_leaks_and_nudges_never_treat_missing_as_zero():
    assert audit_leaks({}) == []
    assert coach_nudges({}) == []

    facts = {
        "political_power": 180,
        "active_laws": ["民用经济"],
        "equipment_deficit": 4500,
        "game_year": 1938,
        "construction_queue": ["民用工厂: 15厂(1处)"],
        "active_mil": 12,
        "resource_shortage": {"steel": 6, "rubber": 4},
    }
    leaks = audit_leaks(facts, active_event_title="莱茵兰再武装")
    assert len(leaks) == 3
    assert any("莱茵兰再武装" in s for s in leaks)
    assert any("150" in s and "部分动员" in s for s in leaks)
    assert any("缺口较大" in s for s in leaks)

    nudges = coach_nudges(facts, active_event_title="莱茵兰再武装")
    assert len(nudges) == 3
    assert any("事件弹窗" in body for _, body in nudges)
    assert any("部分动员" in body for _, body in nudges)
    assert any("民转军" in body for _, body in nudges)

    # PP >= 300 leak when already on war economy
    high_pp = {"political_power": 350, "active_laws": ["战时经济"]}
    assert any("积压" in s for s in audit_leaks(high_pp))


def test_timeline_checklist_tracks_phase_milestones():
    early = timeline_checklist("GER", {
        "game_year": 1936, "idle_research": 0, "active_laws": ["民用经济"],
        "construction_queue": ["民用工厂: 15厂(1处)"],
    })
    assert any("[已完成]36开局: 科研槽满载" == s for s in early)
    assert any("[待补]36开局: 切部分动员/战时经济" == s for s in early)
    assert any("[已完成]36开局: 民工建造推进" == s for s in early)

    hol = timeline_checklist("GER", {"game_year": 1936, "divisions": 32, "political_power": 30}, route="早战荷兰")
    assert any("[已完成]早战荷兰: 师数≥30" == s for s in hol)
    assert any("[待补]早战荷兰: 政治点够造宣称" == s for s in hol)

    war = timeline_checklist("GER", {"game_year": 1940, "at_war": True, "fuel_pct": 20, "equipment_deficit": 1200, "active_docks": 8})
    assert any("[待补]战时: 燃料储备≥35%" == s for s in war)
    assert any("[已完成]战时: 控住装备缺口" == s for s in war)
    assert any("[已完成]战时: 保障船坞护航" == s for s in war)
