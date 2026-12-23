import json

import pytest

from advisor.facts import brief, messages, snapshot


COUNTRY = """
stability=0.45 war_support=0.62 politics={ political_power=123 name="private" }
focus={ completed=GER_first completed={ GER shared_step } current=GER_now progress=9 }
fuel_status={ fuel=10 max_fuel=50 }
research_slot=3 technology={ slots={ empty={points=5} empty={} artillery={} } }
units={
 division={ name="secret division" location=111 army_current_supply_ratio=0.4 max_supply=0.8 organisation=17 }
 division={ army_current_supply_ratio=0.6 max_supply=2 organization=0 out_of_supply_days=1 }
 division={ army_current_supply_ratio=0.1 max_supply=0 }
}
production={
 military_lines={ active_factories=2 requested_factories=3 resources={ { resource=steel need=2 } } }
 military_lines={ active_factories=5 requested_factories=5 resources={ resource=steel need=1 } }
 naval_lines={ active_factories=7 resources={ { resource="private" need=4 } } }
}
diplomacy={ ENG={ politics={political_power=999} name="secret" } }
"""


def test_measured_fields_and_units_are_not_interchangeable():
    data = snapshot("GER", COUNTRY)
    assert data == dict(tag="GER", stability_pct=45, war_support_pct=62, political_power=123,
                        completed=["GER_first", "shared_step"], current="GER_now", progress=9,
                        fuel_pct=20, idle_research=2, divisions=3, supply_sample=2, supply_min_pct=30,
                        critical_supply=1, no_supply_days_count=1, org_min=0, org_sample=2,
                        active_mil=7, requested_mil=8, active_docks=7, resource_shortage={"steel": 3})


def test_unknowns_are_not_zero_and_missing_divisors_do_not_make_percentages():
    data = snapshot("GER", "units={division={organisation=37}} research_slot=2 "
                    "technology={slots={foo={}}} fuel_status={fuel=30} "
                    "production={military_lines={active_factories=2} military_lines={}}")
    assert data == {"tag": "GER", "divisions": 1, "org_min": 37, "org_sample": 1}
    assert snapshot("ENG", "fuel_status={ fuel=0 max_fuel=100 }")["fuel_pct"] == 0
    assert snapshot("GER", "focus={progress=10}")["current"] is None


@pytest.mark.parametrize("value", [0, 12.75])
def test_command_power_is_measured_directly_on_the_country(value):
    nested = "politics={command_power=55} diplomacy={FRA={command_power=66}} manpower=200"
    assert snapshot("GER", nested) == {"tag": "GER", "manpower": 200}
    assert snapshot("GER", f"command_power={value} {nested}") == {
        "tag": "GER", "manpower": 200, "command_power": value}


@pytest.mark.parametrize("text", [
    "tag=GER manpower=500", "GER={manpower=500}", "country={tag=GER manpower=500}",
    "{tag=GER manpower=500}", "{manpower=500}\0",
])
def test_snapshot_accepts_only_one_country_layer(text):
    assert snapshot("GER", text) == {"tag": "GER", "manpower": 500}


@pytest.mark.parametrize("text", [
    "countries={ FRA={political_power=100} }", "FRA={political_power=100}", "units={",
    "tag=FRA politics={political_power=100}", "stability=1e999", "private=advice", "",
    42, b"manpower=3", ["manpower=3"],
    "tag=GER tag=GER manpower=3", "tag=GER tag=FRA manpower=3", "tag={} manpower=3",
    "tag!=GER manpower=3", "country={tag=GER tag=FRA manpower=3}", "GER={tag=FRA manpower=3}",
    "{tag=FRA manpower=3}", "{tag=GER tag=GER manpower=3}", "tag=FRA GER={manpower=3}",
    "manpower=3 FRA={manpower=4}", "GER={manpower=3} FRA={manpower=4}",
    "GER={manpower=3} GER={manpower=4}", "country={manpower=3} country={manpower=4}",
    "GER={manpower=3} country={manpower=4}", "country={manpower=3} manpower=4",
    "{manpower=3} {manpower=4}", "{manpower=3} manpower=4", "country={GER={manpower=3}}",
    "countries={GER={manpower=3}}", "GER={manpower=3 countries={FRA={manpower=4}}}",
    "country={manpower=3 FRA={manpower=4}}", "other={manpower=3}",
])
def test_malformed_or_wrong_country_never_infers_data_from_foreign_blocks(text):
    assert snapshot("GER", text) == {}


@pytest.mark.parametrize("question,key", [
    ("指挥点", "command_power"), ("指挥力", "command_power"), ("指挥能力", "command_power"),
    ("Command Power", "command_power"), ("人力", "manpower"), ("兵员", "manpower"),
    ("征兵", "manpower"), ("MANPOWER", "manpower"), ("军工厂", "active_mil"),
])
def test_single_topic_excludes_unrelated_fields(question, key):
    facts = dict(tag="GER", command_power=0, manpower=2500, political_power=50, active_mil=2, org_min=9)
    assert brief(question, facts) == {"tag": "GER", key: facts[key]}


def test_allowlist_is_applied_again_before_sending_and_questions_are_scoped():
    own = snapshot("GER", "GER={" + COUNTRY + "}")
    own.update(enemy={"production": 9999}, nickname="secret", path="private")
    own["resource_shortage"]["private"] = 88
    attack = brief("为什么打不动", own)
    assert attack["supply_min_pct"] == 30 and "political_power" not in attack
    economy = brief("军工厂缺资源吗", own)
    assert economy["resource_shortage"] == {"steel": 3} and "org_min" not in economy
    payload = json.dumps(messages("怎么修", brief("怎么修", own), []), ensure_ascii=False)
    for forbidden in ("private", "secret", "9999", "GER_now", "GER_first", "111"):
        assert forbidden not in payload
    assert "怎么修" in payload
    assert brief("现在该做什么", {"tag": "FRA", "active_mil": "private"}) == {"tag": "FRA"}


def test_thresholds_and_untrusted_fields():
    assert snapshot("GER", "units={division={army_current_supply_ratio=1 max_supply=2}}")["critical_supply"] == 0
    assert snapshot("GER", "fuel_status={fuel=1 max_fuel=0} stability=15") == {}
    assert snapshot("GER", "surrender_progress=0.91 equipment_deficit=100") == {
        "tag": "GER", "surrender_pct": 91, "equipment_deficit": 100}
    assert snapshot("GER", "focus={completed={FRA foreign} completed=GER_A current=none}") == {
        "tag": "GER", "current": None, "completed": ["GER_A"]}
    assert snapshot("GER", "manpower={ratio=50000}") == {}


@pytest.mark.parametrize("question,keys", [
    ("燃料用得太快该怎么办", "fuel_pct"), ("科研怎么选", "idle_research"), ("研究槽全满了吗", "idle_research"),
    ("组织度怎么恢复", "org_sample org_min"),
    ("前线补给不足", "supply_sample supply_min_pct critical_supply no_supply_days_count"),
    ("提高稳定度和战支", "stability_pct war_support_pct"), ("军工厂如何分配", "active_mil requested_mil"),
    ("海军造船", "active_docks"), ("怎样管理政治点数", "political_power"), ("你是谁", ""),
    ("组织度和燃料", "org_sample org_min fuel_pct"),
    ("生产怎么调", "active_mil requested_mil active_docks resource_shortage equipment_deficit"),
])
def test_populated_snapshot_only_shares_requested_measurements(question, keys):
    facts = snapshot("GER", COUNTRY) | dict(manpower=3000, command_power=25, equipment_deficit=18)
    assert brief(question, facts) == {"tag": "GER", **{k: facts[k] for k in keys.split()}}


def test_overview_question_shares_the_broad_fields():
    facts = snapshot("GER", COUNTRY) | dict(manpower=3000, command_power=25, equipment_deficit=18)
    shared = brief("现在该做什么", facts)
    assert {"fuel_pct", "idle_research", "org_min", "political_power", "manpower", "command_power",
            "equipment_deficit", "active_mil", "resource_shortage"} <= set(shared)


def test_naval_factories_select_docks_not_military_factories():
    facts = snapshot("GER", COUNTRY)
    assert brief("海军工厂怎么样", facts) == {"tag": "GER", "active_docks": facts["active_docks"]}


@pytest.mark.parametrize("raw", [
    "manpower=1 manpower=2", "stability!=1", "fuel_status={fuel=1 fuel=2 max_fuel=10}",
    "focus={current=GER_A current=GER_B}", "politics={political_power=20 political_power=40}",
    "units={division={organisation=1 organisation=2}}",
    "production={military_lines={active_factories=2 active_factories=4}}",
    "fuel_status={fuel=1 max_fuel=2} fuel_status={fuel=2 max_fuel=2}",
])
def test_ambiguous_measurements_are_not_evidence(raw):
    assert snapshot("GER", "command_power=15 " + raw) == {}


@pytest.mark.parametrize("question,keys", [
    ("军工厂缺什么？", "active_mil requested_mil resource_shortage equipment_deficit"),
    ("民用工厂有多少", ""), ("民工够吗", ""), ("建造什么", ""), ("civilian factories", ""),
    ("海军工厂", "active_docks"), ("造船厂", "active_docks"), ("船坞", "active_docks"),
    ("海军生产怎么调", "active_docks"),
    ("民用工厂生产怎么调", ""), ("民用工厂生产和燃料", "fuel_pct"), ("造船厂生产怎么调", "active_docks"),
    ("建造军工厂", ""), ("建造船坞", ""), ("造船厂生产和燃料", "active_docks fuel_pct"),
])
def test_factory_questions_share_only_their_own_measurements(question, keys):
    facts = snapshot("GER", COUNTRY) | dict(equipment_deficit=12)
    assert brief(question, facts) == {"tag": "GER", **{k: facts[k] for k in keys.split()}}


def test_military_shortage_question_shares_shortage_and_gap_without_unrelated_figures():
    facts = snapshot("GER", COUNTRY) | dict(equipment_deficit=12)
    assert brief("军工厂缺什么？", facts) == {"tag": "GER", "active_mil": 7, "requested_mil": 8,
                                           "resource_shortage": {"steel": 3}, "equipment_deficit": 12}


def test_xp_precision_duplicates_and_missing_fields_are_exact():
    facts = snapshot("GER", "experience_status={army_experience=9.999 navy_experience=0}")
    assert facts["army_experience"] == 9.999 and facts["navy_experience"] == 0
    assert "air_experience" not in facts
    assert not snapshot("GER", "experience_status={army_experience=1 army_experience=2}")
    assert not snapshot("GER", "experience_status={army_experience=1} experience_status={navy_experience=2}")
    assert snapshot("GER", "experience_status={army_experience=-1}").get("army_experience") is None


def test_construction_sum_needs_complete_nonnegative_integer_samples():
    complete = snapshot("GER", "production={general_lines={building={active_factories=2} building={active_factories=3}}}")
    assert complete["construction_active"] == 5
    assert "construction_active" not in snapshot("GER", "production={general_lines={building={active_factories=2} "
                                                        "building={active_factories=x}}}")
    assert "construction_active" not in snapshot("GER", "production={general_lines={building={active_factories=-1}}}")
    assert not snapshot("GER", "production={general_lines={building={active_factories=1}}} "
                               "production={general_lines={building={active_factories=2}}}")


def test_experience_is_only_shared_for_an_explicit_topic():
    facts = snapshot("GER", "experience_status={army_experience=9.999} other={army_experience=22}")
    assert facts["army_experience"] == 9.999
    assert brief("燃料", facts) == {"tag": "GER"}
    assert brief("陆军经验还差多少", facts) == {"tag": "GER", "army_experience": 9.999}
    assert "army_experience" not in brief("现在该做什么", facts)


def test_xp_cannot_come_from_other_scopes():
    facts = snapshot("GER", "experience_status={army_experience=9.999} other={army_experience=22}")
    assert facts["army_experience"] == 9.999
    assert brief("燃料", facts) == {"tag": "GER"}
    assert not snapshot("GER", "experience_status={army_experience=1 army_experience=2}")


def test_experience_values_are_exact_and_scoped_by_the_named_branch():
    facts = snapshot("GER", "experience_status={army_experience=9.999 air_experience=3 navy_experience=0}")
    assert facts["army_experience"] == 9.999 and facts["air_experience"] == 3 and facts["navy_experience"] == 0
    assert set(brief("陆军经验", facts)) == {"tag", "army_experience"}
    assert set(brief("空军经验", facts)) == {"tag", "air_experience"}
    assert set(brief("经验", facts)) == {"tag", "army_experience", "air_experience", "navy_experience"}
    assert "army_experience" not in brief("分享老玩家经验", facts)
    assert brief("陆军燃料", facts | {"fuel_pct": 5}) == {"tag": "GER", "fuel_pct": 5}
    assert brief("分享陆军编制经验", facts) == {"tag": "GER"}


def test_duplicate_or_malformed_construction_rows_never_give_partial_counts():
    assert not snapshot("GER", "production={general_lines={building={active_factories=2}}} "
                               "production={general_lines={building={active_factories=3}}}")
    assert not snapshot("GER", "production={general_lines={building={active_factories=2}} "
                               "general_lines={building={active_factories=3}}}")
    assert not snapshot("GER", "production={general_lines={building={active_factories=2 active_factories=3}}}")
    assert "construction_active" not in snapshot("GER", "production={general_lines={building={active_factories=2} "
                                                        "building=2}}")
    assert "construction_active" not in snapshot("GER", "production={general_lines={building={active_factories=2} "
                                                        "building={active_factories=x}}}")


def test_political_command_and_manpower_readings_keep_their_raw_values():
    facts = snapshot("GER", "command_power=9.999 political_power=9.999 manpower=17.5")
    assert facts["command_power"] == 9.999 and facts["political_power"] == 9.999 and facts["manpower"] == 17.5


def test_a_foreign_units_block_does_not_hide_the_own_production_reading():
    assert snapshot("GER", "units={owner=FRA division={organisation=1}} production={military_lines={active_factories=2}}") == {
        "tag": "GER", "active_mil": 2}


def test_a_foreign_line_is_skipped_while_own_divisions_still_count():
    assert snapshot("GER", "units={division={organisation=10}} production={military_lines={owner=FRA active_factories=17}}") == {
        "tag": "GER", "divisions": 1, "org_sample": 1, "org_min": 10}


def test_foreign_politics_and_resources_are_never_read():
    assert snapshot("GER", "politics={owner=FRA political_power=300} production={military_lines={active_factories=2 "
                    "resources={owner=FRA resource=steel need=3}}}") == {"tag": "GER", "active_mil": 2}


def test_all_foreign_divisions_omit_the_count_and_an_empty_units_block_keeps_zero():
    assert "divisions" not in snapshot("GER", "units={division={owner=FRA organisation=1}} "
                                       "production={military_lines={active_factories=2}}")
    assert snapshot("GER", "units={}") == {"tag": "GER", "divisions": 0}


def test_a_foreign_technology_slot_never_counts_as_an_idle_research_slot():
    assert "idle_research" not in snapshot("GER", "technology={slots={owner=FRA empty={}}}")
    assert "idle_research" not in snapshot("GER", "technology={slots={empty={owner=FRA}}}")
