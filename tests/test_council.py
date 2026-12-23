"""Synthetic current-country records and local rule snippets only."""

import pytest

from advisor.answer import ICONS, width
from advisor.copilot.clausewitz import parse


def test_laws(tmp_path):
    from advisor.council import Council
    from advisor.copilot.clausewitz import parse
    body = parse("politics={ideas={war_economy limited_exports}}")
    rows, sources = Council(tmp_path).answer("目前的法案是什么", body)
    assert "战时经济" in str(rows) and "有限出口" in str(rows) and sources


@pytest.fixture
def desk(tmp_path):
    from advisor.council import Council
    return Council(tmp_path)


def ask(desk, q, text, **kwargs):
    rows, sources = desk.answer(q, parse(text) if text is not None else None, **kwargs)
    assert 1 <= len(rows) <= 4 and len(sources) <= 4
    assert all(i in ICONS and 0 < width(line) <= 44 for i, line in rows + sources)
    assert all(line.startswith("依据：") for _, line in sources)
    return " ".join(line for _, line in rows), str(sources)


COMMAND = """
units={division={id={id=3 type=51} name="第三师"}}
theatres={theatre={
 orders_group={id={id=5 type=53} name="第一军" member={unit={id=3 type=51}} leader={id=9 type=50}}
 field_marshal_group={id={id=6 type=54} name="北方集团军群"
    orders_group={id=5 type=53} leader={id=10 type=50}}
}}
"""
OFFICER = """
character={country=GER name="甲" id={id=17 type=74} token=GER_test
 corps_commander={id={id=9 type=50} skill=4 attack_skill=3 defense_skill=2
    planning_skill=1 logistics_skill=0 traits={test_trait}}}
"""
PEOPLE = "characters={" + OFFICER + """
 character={name="乙" country=GER field_marshal={id={id=10 type=50} attack_skill=1 logistics_skill=4}}
 character={country=FRA name="他国" corps_commander={id={id=11 type=50} attack_skill=9}}
 appointed_advisors={{slot=political_advisor character={id=17 type=74}}}
}"""


def install(root, directory, text):
    path = root / directory
    path.mkdir(parents=True)
    (path / ("test.yml" if "localisation" in directory else "test.txt")).write_text(text, encoding="utf-8-sig")


def test_chain_and_roster_are_separate(desk):
    chain, src = ask(desk, "谁指挥第三师", COMMAND + PEOPLE, tag="GER")
    assert all(word in chain for word in ("第三师", "第一军", "甲", "北方集团军群", "乙"))
    assert "指挥" in src and "人物" in src and "规则" not in src
    groups, _ = ask(desk, "集团军群", "tag=GER " + COMMAND + PEOPLE)
    assert "第一军" in groups and "北方集团军群" in groups and "乙" in groups
    missing, _ = ask(desk, "谁指挥第三师", COMMAND)
    assert "第一军" in missing and "未知" in missing and "未任命" not in missing
    empty, _ = ask(desk, "谁指挥第三师", COMMAND.replace("leader={id=9 type=50}", "leader=none"))
    assert "未任命" in empty


@pytest.mark.parametrize("broken", [
    COMMAND.replace("unit={id=3 type=51}", "unit={id=3 type=50}"),
    COMMAND.replace("id=3 type=51", "id=3"),
    COMMAND.replace("member=", "member={unit={id=3 type=51}} member="),
    COMMAND.replace("units={", 'units={division={id={id=7 type=51} name="第三师"}'),
    COMMAND.replace("theatre={", "theatre={orders_group={id={id=5 type=53}}"),
])
def test_bad_chain_cannot_assign_a_commander(desk, broken):
    assert "甲" not in ask(desk, "谁指挥第三师", broken + PEOPLE, tag="GER")[0]


def test_ref_scope_and_duplicates(desk):
    for people, tag in ((PEOPLE, None), (PEOPLE.replace("country=GER", "country=FRA"), "GER"),
                        (PEOPLE.replace("characters={", "characters={" + OFFICER), "GER"),
                        (PEOPLE.replace("id=9 type=50", "id=9 id=9 type=50"), "GER")):
        assert "甲" not in ask(desk, "谁指挥第三师", COMMAND + people, tag=tag)[0]
    wrong_group = COMMAND.replace("orders_group={id=5 type=53}", "orders_group={id=5 type=52}")
    assert "乙" not in ask(desk, "谁指挥第三师", wrong_group + PEOPLE, tag="GER")[0]
    assert "甲" not in ask(desk, "顾问", PEOPLE.replace("character={id=17 type=74}", "character={id=17 type=73}"),
                          tag="GER")[0]
    assert "甲" not in ask(desk, "顾问", "tag=FRA " + PEOPLE, tag="GER")[0]
    scoped = PEOPLE.replace("characters={", "characters={owner=FRA ")
    assert "甲" not in ask(desk, "顾问", scoped, tag="GER")[0]


def test_command_matches_full_name_and_only_requires_referenced_ids(desk):
    country = COMMAND.replace("第三师", "三师").replace("id={id=6 type=54}", "") + PEOPLE
    assert "甲" not in ask(desk, "谁指挥第十三师", country, tag="GER")[0]
    assert "乙" in ask(desk, "三师的指挥官是谁", country, tag="GER")[0]
    assert "乙" in ask(desk, "谁指挥北方集团军群", country, tag="GER")[0]


def test_current_skills_compare_and_appointment(tmp_path, desk):
    install(tmp_path, "localisation/simp_chinese", 'l_simp_chinese:\n test_trait:0 "山地专家"')
    row, src = ask(desk, "将领甲的特长", PEOPLE, tag="GER")
    assert all(v in row for v in ("甲", "4", "攻3", "防2", "计划1", "后勤0", "山地专家"))
    assert "本地化" in src and "他国" not in row and "乙" not in row
    assert "重名" in ask(desk, "将领甲的特长", PEOPLE.replace("乙", "甲"), tag="GER")[0]
    assert "攻3" not in ask(desk, "将领甲的初始属性", PEOPLE, tag="GER")[0]
    best, _ = ask(desk, "哪个将领适合进攻", PEOPLE, tag="GER")
    assert "甲" in best and "乙" not in best and "他国" not in best
    assert "乙" in ask(desk, "哪个将领适合后勤", PEOPLE, tag="GER")[0]
    ties = PEOPLE.replace("attack_skill=1", "attack_skill=3")
    assert "并列" in ask(desk, "哪个将领适合进攻", ties, tag="GER")[0]
    row, src = ask(desk, "顾问", PEOPLE, tag="GER")
    assert "政治顾问" in row and "甲" in row and "乙" not in row and "规则" not in src


@pytest.mark.parametrize("question", ["将领丙的特长", "将领丙适合进攻吗", "将军甲丙的特长", "丙元帅适合后勤吗",
                                     "将领中村的特长"])
def test_unknown_name_is_not_a_roster_or_ranking(desk, question):
    row, _ = ask(desk, question, PEOPLE, tag="GER")
    assert "请" in row and not any(w in row for w in ("甲", "乙", "最高", "继续"))


def test_named_recommendation_uses_exact_target(desk):
    row, _ = ask(desk, "将领乙适合进攻吗", PEOPLE, tag="GER")
    assert "乙" in row and "进攻1" in row and "甲" not in row and "最高" not in row
    row, _ = ask(desk, "将领甲乙的特长", PEOPLE.replace('name="乙"', 'name="甲乙"'), tag="GER")
    assert "甲乙" in row and "攻3" not in row and "重名" not in row
    assert "甲" in ask(desk, "将领中谁最适合进攻", PEOPLE, tag="GER")[0]
    assert "乙" in ask(desk, "哪位将领更适合后勤", PEOPLE, tag="GER")[0]
    assert "乙" in ask(desk, "我的将领有哪些特长", PEOPLE, tag="GER")[0]
    long = PEOPLE.replace("test_trait", "very_long_trait " * 20)
    assert "继续" not in ask(desk, "将领甲的特长", long, tag="GER")[0]
    assert desk.answer("继续", parse(long), tag="GER") is None


def test_no_static_skills_or_new_appointments(tmp_path, desk):
    install(tmp_path, "common/characters", '''characters={
        GER_test={name=local_name corps_commander={attack_skill=8} advisor={slot=political_advisor cost=120}}
        GER_test_extra={name="他人" corps_commander={attack_skill=9}}}''')
    install(tmp_path, "localisation/simp_chinese", 'local_name:0 "军官甲"')
    roster = PEOPLE.replace('name="甲"', "").replace("attack_skill=3", "")
    row, src = ask(desk, "将领特长", roster, tag="GER")
    assert "军官甲" in row and "8" not in row and "他人" not in row and "规则" in src
    assert "8" not in ask(desk, "哪个将领适合进攻", roster, tag="GER")[0]
    assert "军官甲" not in ask(desk, "顾问", "characters={" + OFFICER + "}", tag="GER")[0]
    assert "未知" in ask(desk, "将领特长", "characters={character={token=GER_test}}")[0]
    proposal = "political_power=90 characters={" + OFFICER + "}"
    row, src = ask(desk, "聘请顾问甲需要多少政治点", proposal, tag="GER")
    assert "还差30" in row and "界面" in row and "在任" not in row and "人物规则" in src
    assert "120" not in ask(desk, "聘请顾问甲需要多少政治点", proposal, tag="FRA")[0]


def test_law_proposal_and_national_spirit(tmp_path, desk):
    install(tmp_path, "common/ideas", """ideas={
        economy={war_economy={cost=150 available={custom_trigger=yes}}}
        country={gift={modifier={political_power_gain=999}}}
        political_advisor={other={cost=1}}}""")
    install(tmp_path, "localisation/simp_chinese", 'gift:0 "团结"\n other:0 "别人"')
    body = "politics={political_power=99.5 ideas={civilian_economy gift other}}"
    current, src = ask(desk, "目前的法案是什么", body)
    assert "民用经济" in current and "战时经济" not in current and "团结" not in current
    assert "政治点" not in src
    row, src = ask(desk, "为什么不能换战时经济？", body)
    assert all(w in row for w in ("民用经济", "战时经济", "150", "50.5", "界面"))
    assert "当前战时经济" not in row and "规则" in src and "政治点" in src
    row, src = ask(desk, "国家精神", body)
    assert "团结" in row and not any(w in row for w in ("999", "别人", "民用经济"))
    assert "本地化" in src and "政治点" not in src
    current = ask(desk, "当前贸易法案", "politics={ideas={war_economy limited_exports}}")[0]
    assert "有限出口" in current and "战时经济" not in current


def test_active_idea_effects_are_not_totals_or_prices(tmp_path, desk):
    install(tmp_path, "common/ideas", """ideas={
        country={gift={cost=150 modifier={political_power_gain=0.5 stability_factor=0.1
          war_support_factor=-0.025 industrial_capacity_factory=0.05
          production_speed_buildings_factor=0.15 consumer_goods_factor=-0.03}}
          other={modifier={stability_factor=0.87}}}
        economy={war_economy={cost=150 modifier={industrial_capacity_factory=0.2}}}}""")
    install(tmp_path, "localisation/simp_chinese", 'gift:0 "团结"\n other:0 "团体"')
    body = "politics={ideas={gift other war_economy} political_power=25}"
    row, src = ask(desk, "国家精神团结有什么效果", body)
    assert all(w in row for w in ("团结", "规则修正", "每日政治点+0.5", "稳定度+10%", "战争支持度-2.5%",
                                   "工厂产出+5%", "建造速度+15%", "消费品工厂-3%", "核对"))
    assert not any(w in row for w in ("87%", "150", "还差", "继续"))
    assert all(w in src for w in ("本国", "规则", "本地化")) and "政治点" not in src
    assert "规则修正" not in ask(desk, "国家精神团结", body)[0]
    assert "请指定" in ask(desk, "国家精神影响", body)[0]
    for question in ("战时经济有什么加成", "现行经济法案减益", "目前的法案有什么影响"):
        row, src = ask(desk, question, body)
        assert "规则修正" in row and "工厂产出+20%" in row and "150" not in row and "规则" in src


@pytest.mark.parametrize("definition", [
    "modifier={stability_factor=.1 stability_factor=.1}", "modifier={stability_factor=.1} modifier={}",
    "if={modifier={stability_factor=.1}}", "modifier={if={stability_factor=.1}}",
    "modifier={stability_factor=@script}", 'modifier={stability_factor=".1"}',
    "modifier={stability_factor>0.1}", "modifier={stability_factor=1e20}",
    "owner=FRA modifier={stability_factor=.1}", "modifier={country=FRA stability_factor=.1}",
    "modifier={trigger={always=no} stability_factor=.1}",
])
def test_unverified_effects_are_unknown(tmp_path, desk, definition):
    install(tmp_path, "common/ideas", "ideas={country={gift={" + definition + "}}}")
    row, _ = ask(desk, "国家精神效果", "politics={ideas={gift}}", tag="GER")
    assert "%" not in row and "未知" in row and "核对" in row


def test_no_effects_without_unique_current_idea(tmp_path, desk):
    install(tmp_path, "common/ideas", """ideas={country={
        gift={modifier={stability_factor=.1 stability_factor=.2 war_support_factor=-.1}}
        extra={modifier={stability_factor=.3}}
        dup={modifier={stability_factor=.4}} dup={modifier={stability_factor=.5}}}}""")
    row, _ = ask(desk, "国家精神的效果", "politics={ideas={gift}}")
    assert "战争支持度-10%" in row and "稳定度" not in row
    for query, politics in (("国家精神效果", "ideas={gift gift}"), ("国家精神效果", "ideas={dup}"),
                            ("国家精神效果", "owner=FRA ideas={gift}"), ("国家精神效果", "ideas={owner=FRA gift}"),
                            ("国家精神extra效果", "ideas={gift}"), ("国家精神missing效果", "ideas={gift}")):
        row, _ = ask(desk, query, "politics={" + politics + "}", tag="GER")
        assert "%" not in row and "请" in row


@pytest.mark.parametrize("cost", ["cost=@script", "cost>150", "cost=150 cost=150", "allowed={cost=150}",
                                   "cost=-150", "cost=1500000000"])
def test_unknown_or_ambiguous_cost_is_not_a_gap(tmp_path, desk, cost):
    install(tmp_path, "common/ideas", "ideas={economy={war_economy={" + cost + "}}}")
    row, src = ask(desk, "改为战时经济还差多少政治点", "political_power=50")
    assert "还差100" not in row and "界面" in row and "政治点" not in src


def test_decisions_only_current_and_no_cost_based_availability(tmp_path, desk):
    install(tmp_path, "common/decisions", "cat={mobilise={cost=75} mobilise_extra={cost=111} old={cost=5}}")
    install(tmp_path, "localisation/simp_chinese", 'mobilise:0 "动员"\n old:0 "旧令"')
    status = """political_power=80 decision_status={
        active_targeted_timed_decision={decision=mobilise days=12 state=27}
        completed_decision={decision=old} visible_decision={decision=mobilise_extra}}"""
    row, src = ask(desk, "决议", status)
    assert "动员" in row and "12天" in row and "旧令" not in row and "111" not in row
    assert "本地化" in src and "政治点" not in src
    row, _ = ask(desk, "动员决议需要多少政治点", status)
    assert "75" in row and "界面" in row and "可用" not in row and "111" not in row
    row, _ = ask(desk, "旧令决议能选吗", status)
    assert "进行中" not in row and "可用" not in row and "界面" in row
    row, _ = ask(desk, "mobilise_fake决议花费", status)
    assert "75" not in row


def test_duplicate_definitions_and_missing_points(tmp_path, desk):
    install(tmp_path, "common/decisions", "cat={debate={cost=5} debate={cost=9} fund={cost=48}}")
    row, _ = ask(desk, "debate决议花费", "political_power=3")
    assert "还差" not in row and "界面" in row
    row, src = ask(desk, "fund决议花费", "politics={political_power=35 political_power=40}")
    assert "48" in row and "未知" in row and "政治点" not in src


def test_decision_name_without_installed_rules(desk):
    text = """decision_status={active_decision=first active_decision=second
              active_timed_decision={decision=expired completed=yes}}"""
    row, _ = ask(desk, "second决议", text)
    assert "second" in row and "first" not in row
    assert "expired" not in ask(desk, "决议", text)[0]


def test_paging_uses_new_data_and_resets(desk):
    def people(prefix):
        return "characters={" + "".join(
            f'character={{name="{prefix}{i}" corps_commander={{id={{id={i} type=50}} skill={i}}}}}'
            for i in range(1, 8)) + "}"
    first, _ = ask(desk, "将领特长", people("原"))
    assert "继续" in first and "原1" in first
    next_page, _ = ask(desk, "继续", people("新"))
    assert "原" not in next_page and "新" in next_page and "新1" not in next_page
    desk.reset()
    assert desk.answer("继续", None) is None


def test_filtered_pages_retain_category_not_question(tmp_path, desk):
    install(tmp_path, "common/ideas", "ideas={trade_laws={five={} six={}}}")
    active = "politics={ideas={free_trade export_focus limited_exports war_economy closed_economy five six}}"
    first, _ = ask(desk, "请核对现行贸易法", active)
    assert "继续" in first and "请核对" not in repr(vars(desk))
    rest, _ = ask(desk, "继续", active)
    assert "战时经济" not in rest and "封闭经济" in rest and "six" in rest
    decisions = "decision_status={" + "active_decision=first active_decision=second " * 6 + "}"
    detail, _ = ask(desk, "second决议", decisions)
    assert "second" in detail and "first" not in detail and "继续" not in detail


def test_sanitized_and_local_only(desk, tmp_path):
    install(tmp_path, "localisation/simp_chinese", 'test_trait:0 "§Y[危险]"\n')
    rows, _ = ask(desk, "将领特长", PEOPLE.replace('name="甲"', 'name="password=危险"'), tag="GER")
    assert "危险" not in rows
    for q in ("指挥点多少", "查一下Wiki将领特长", "顾问国策怎么走", "法案有什么用", "征兵法案和人力的关系",
              "战时经济和民用经济的区别", "如何选择法案", "谁适合进攻", "进攻推不动", "出处",
              "怎么更换法案", "政治点数和法案的关系", "敌军将领特长", "查补丁将领调整"):
        assert desk.answer(q, None) is None
    for q in ("谁指挥第三师", "将领特长", "集团军群", "顾问", "国家精神", "决议", "为什么不能换法案"):
        row, src = ask(desk, q, None)
        assert "未知" in row and src == "[]"


def test_shortfall_bounds():
    from advisor.council import shortfall
    assert shortfall(100, 110) == 0 and shortfall(100, -1) == 101
    for bad in (True, "50", None, 10**10, float("nan"), float("inf")):
        assert shortfall(100, bad) is None and shortfall(bad, 80) is None
