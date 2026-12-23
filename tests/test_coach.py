import json
from dataclasses import replace
from unittest.mock import Mock

import pytest

from advisor import answer
from advisor.answer import ICONS, clean, compact, width
from advisor.coach import Coach
from advisor.guide import diagnose
from advisor.facts import brief, messages
from advisor.transport import ModelError, Profile


PROFILE = Profile("https://provider.invalid/v1", "main")
KEY = "sk-not-for-display"
ASK = "为什么打不动"
FACTS = dict(tag="GER", supply_min_pct=35, org_min=17, political_power=42,
             current="GER_now", completed=["GER_first"], enemy={"nickname": "private", "divisions": 81})
LOCAL = [("supply", "检查补给")]
UNKNOWN = [("army", "这个问题没查到可靠数据")]
PRIVATE = [("army", "请移除路径或密钥后再提问")]
SCOPE = ("army", "仅有全国数据，具体战况、地形和制空未知")


def line(text, icon="supply", kind="fact"):
    return {"text": text, "kind": kind, "icon": icon}


def reply(*lines):
    return json.dumps({"lines": lines}, ensure_ascii=False)


OK = reply(line("检查补给", kind="advice"))


def session(*answers, profile=PROFILE, key=KEY):
    store = Mock()
    store.load.return_value = profile
    store.key.return_value = key
    send = Mock(side_effect=answers)
    return Coach(store, send), send, store


def test_panel_safety_normalizes_before_removing_markup_and_wraps_without_clipping():
    assert ICONS == set("army manpower supply organisation stability war_support fuel civ_factory "
                        "mil_factory political_power command_power focus railway research".split())
    assert width("补给35%") == 7
    assert width("Ａ·！") == 5
    assert clean(' ＄［补］§£＠＂＼\t\n给\x00\x7f\u202e\u2028\ud800３５％ ') == "补给35%"
    assert compact([("missing", "$\n"), ("flag:D03", "军" * 21 + "A队"),
                    ("flag:GER\n", "继续"), ("focus:x", "修铁路"), ("army", "截断")]) == [
        ("flag:D03", "军" * 21 + "A"), ("flag:D03", "队"), ("army", "继续"), ("army", "修铁路")]
    assert compact([("supply", "查" * 21 + "35%")]) == [("supply", "查" * 21), ("supply", "35%")]


def test_only_current_scoped_facts_and_clean_plain_history_are_sent(capsys):
    response = reply(line("＄补给［只有］３５％§£@"), line("修铁路", "railway", "advice"))
    coach, send, _ = session("```json\n" + response + "\n```", OK)
    assert coach.ask(" ［为什么］\n打不动 ", FACTS, []) == [("supply", "补给只有35%"), ("railway", "修铁路")]
    assert send.call_args.args == (PROFILE, KEY, messages(ASK, brief(ASK, FACTS), []))
    coach.ask("政治点数呢", FACTS, [])
    history = send.call_args.args[2][1:-1]
    assert history[0] == {"role": "user", "content": ASK}
    assert history[1]["role"] == "assistant"
    assert history[1]["content"].split() == ["补给只有35%", "修铁路"]
    for call in send.call_args_list:
        assert all(s not in str(call.args[2]) for s in ("private", "GER_first", "GER_now", KEY))
    assert not any(capsys.readouterr())


@pytest.mark.parametrize("bad", [
    "错误正文", "[]", '{"lines":[]}', '{"lines":"错误正文"}',
    '{"lines":[],"lines":[{"kind":"advice","text":"错误正文","icon":"army"}]}',
    reply(None), reply({"text": "错误正文"}), reply(line("错误正文", kind="other")),
    reply(line("Check supply", kind="advice")),
    reply(line(1)), reply(line("错误正文", icon=[])), reply(line("错误正文") | {"extra": 1}),
    reply(line("错误正文")) + "\n解释", "```\n" + OK + "\n```\n```json\n" + OK + "\n```",
    reply(line("错误正文", icon="fake")), reply(line("补" * 23)), reply(*[line("检查")] * 5),
])
def test_bad_format_gets_one_rewrite_without_echoing_bad_answer(bad):
    coach, send, _ = session(bad, OK)
    assert coach.ask(ASK, FACTS, []) == LOCAL
    assert send.call_count == 2
    assert send.call_args.args[2] == messages(ASK, brief(ASK, FACTS), [], repair=True)


def test_after_rewrite_replace_only_bad_icons_and_keep_only_safe_rows_in_order():
    bad = reply(line("看本国", "flag:GER"), line("本国国策", "focus:GER_now"),
                line("已走国策", "focus:GER_first"), line("其他", "flag:FRA"))
    coach, send, _ = session(bad, bad)
    assert coach.ask(ASK, FACTS, []) == [("flag:GER", "看本国"), ("focus", "本国国策"),
                                         ("focus", "已走国策"), ("army", "其他")]
    assert send.call_count == 2
    mixed = reply(None, line("坏行", kind="wrong"), line("补给99%"), line("查" * 25, "focus:GER_bad"),
                  line("不要猜", "@GER"), line("未知"), line("截断"))
    coach, _, _ = session(mixed, mixed)
    assert coach.ask(ASK, FACTS, []) == [("army", "查" * 22), ("army", "查" * 3),
                                         ("army", "不要猜"), ("supply", "未知")]


@pytest.mark.parametrize("text", [
    "补给3%", "补给35", "补给-35%", "补给35.1%", "补给135%", "组织度17%", "政治点数42", "敌军81个师",
    "有3个师", "补给35%但有999个师", "组织度17万", "补给3５９％", "补给百分之九十", "组织度- 17",
])
def test_full_tokens_units_and_selected_numbers_are_required_even_in_advice(text):
    response = reply(line(text), line(text, kind="advice"))
    coach, send, _ = session(response, response)
    assert coach.ask(ASK, FACTS | {"tag": "D03"}, []) == UNKNOWN
    assert send.call_count == 2


def test_decimal_signed_counts_percent_and_nested_resources():
    response = reply(line("最低补给35.0 %"), line("组织度17.25", "organisation", "advice"),
                     line("政治点数-42", "political_power"), line("缺钢8", "mil_factory"))
    coach, send, _ = session(response)
    facts = FACTS | dict(org_min=17.25, political_power=-42, resource_shortage={"steel": 8})
    assert coach.ask("现在该做什么", facts, []) == [
        ("supply", "最低补给35.0 %"), ("organisation", "组织度17.25"),
        ("political_power", "政治点数-42"), ("mil_factory", "缺钢8")]
    assert send.call_count == 1


def test_own_dynamic_tag_is_not_a_statistic_and_gameplay_is_not_a_refusal():
    response = reply(line("D03最低补给35%", "flag:D03"), line("铁路无法满足需求", "railway", "advice"))
    coach, send, _ = session(response)
    assert coach.ask(ASK, FACTS | {"tag": "D03"}, []) == [
        ("flag:D03", "D03最低补给35%"), ("railway", "铁路无法满足需求")]
    assert send.call_count == 1


@pytest.mark.parametrize("text", [
    "补给35%", "燃料70%", "投降进度35%", "基础稳定度70%", "战争支持度12%",
    "补给35%，燃料70%", "补给35%燃料70%", "35%的补给", "补给和燃料均为35%", "组织度35%", "人力70%",
])
def test_percentages_belong_to_the_named_metric_not_the_whole_brief(text):
    facts = FACTS | dict(supply_min_pct=70, fuel_pct=35, surrender_pct=12, stability_pct=30, war_support_pct=80)
    bad = reply(line(text), line(text, kind="advice"))
    coach, send, _ = session(bad, bad)
    assert coach.ask("现在该做什么", facts, []) == UNKNOWN
    assert send.call_count == 2


@pytest.mark.parametrize("text", [
    "人力17", "装备缺口17", "军工厂已用17座", "政治点数17", "指挥点17", "空闲科研槽17",
    "地形未知且敌军有17个师", "制空未知敌军17个师", "战斗情况未知敌人有17个师", "师数17", "缺钢17", "组织度35%",
    "有17个单位", "钢铁产量17", "控制率35%",
    "人力：七", "人力，五", "造船厂：七", "补给，三", "船坞：三",
])
def test_named_counts_must_come_from_their_own_reading(text):
    facts = dict(tag="GER", org_min=17, fuel_pct=35, resource_shortage={"oil": 17})
    bad = reply(line(text), line(text, kind="advice"))
    coach, send, _ = session(bad, bad)
    assert coach.ask("局势", facts, []) == UNKNOWN
    assert send.call_count == 2


def test_resource_shortage_must_match_the_named_resource():
    facts = dict(tag="GER", resource_shortage={"oil": 17})
    bad = reply(line("缺钢17"), line("缺钢17", kind="advice"))
    coach, send, _ = session(bad, bad)
    assert coach.ask("局势", facts, []) == UNKNOWN
    assert send.call_count == 2


@pytest.mark.parametrize("facts, text", [
    (dict(tag="GER", manpower=17), "人力17"),
    (dict(tag="GER", idle_research=17), "空闲科研槽17"),
    (dict(tag="GER", divisions=17), "师数17"),
    (dict(tag="GER", command_power=17), "指挥点17"),
])
def test_matching_named_counts_are_kept(facts, text):
    coach, send, _ = session(reply(line(text)))
    assert coach.ask("局势", facts, []) == [("supply", text)]


def test_multiple_correctly_named_percentages_can_share_a_row():
    facts = FACTS | dict(supply_min_pct=70, fuel_pct=35, surrender_pct=12, stability_pct=30, war_support_pct=80)
    rows = ["补给70%，燃料35%", "补给70%燃料35%", "稳定度30%，战争支持度80%", "投降进度12%"]
    coach, send, _ = session(reply(*(line(text) for text in rows)))
    assert coach.ask("现在该做什么", facts, []) == [("supply", clean(text)) for text in rows]
    assert send.call_count == 1


@pytest.mark.parametrize("text", [
    "敌军17个师", "敌方补给35%", "对方组织度17", "制空35%", "地形惩罚35%", "这场战斗有17个师",
    "这场进攻补给35%", "这条战线组织度17", "所选部队补给35%", "选中部队组织度17",
    "敌方占优", "敌方有空中优势", "制空权不足", "制空落后", "制空已丢失", "地形不利", "主因是地形",
    "敌方有17个师，制空未知", "地形不利，检查补给", "先检查敌军是否有17个师", "敌方占优请检查补给",
])
def test_national_readings_never_establish_local_combat_claims(text):
    bad = reply(line(text), line(text, kind="advice"))
    coach, send, _ = session(bad, bad)
    assert coach.ask(ASK, FACTS, []) == UNKNOWN
    assert send.call_count == 2


def test_keep_actions_hypotheses_and_explicit_unknowns_without_duplicating_caveat():
    rows = ["检查地形和制空", "打开战斗详情", "可能是地形不利", "看不到具体战况，地形和制空未知"]
    coach, send, _ = session(reply(*(line(t, kind="advice") for t in rows[:-1]), line(rows[-1])))
    assert coach.ask(ASK, FACTS, LOCAL + [SCOPE]) == [("supply", clean(text)) for text in rows]
    assert send.call_count == 1


def test_even_four_successful_model_lines_leave_room_for_diagnostic_scope_only_when_requested():
    rows = ["最低补给35%", "检查地形和制空", "若敌方占优则休整", "修铁路"]
    model = reply(*(line(text, kind="advice") for text in rows))
    coach, send, _ = session(model, model, model)
    expected = [("supply", text) for text in rows]
    assert coach.ask(ASK, FACTS, LOCAL + [SCOPE]) == expected[:3] + [SCOPE]
    assert coach.ask(ASK, FACTS, []) == expected
    assert "具体战况" in send.call_args.args[2][2]["content"]
    assert coach.ask("补给还有什么办法", FACTS, LOCAL) == expected
    assert send.call_count == 3


@pytest.mark.parametrize("text", ["敌方情况未知", "无法判断这场进攻", "看不到地形和制空", SCOPE[1]])
def test_explicit_uncertainty_is_not_a_combat_claim(text):
    coach, send, _ = session(reply(line(text)))
    assert coach.ask(ASK, FACTS, []) == [("supply", clean(text))]
    assert send.call_count == 1


def test_unrelated_unknown_does_not_replace_the_combat_caveat():
    text = "装备缺口未知，检查地形和制空"
    coach, _, _ = session(reply(line(text, kind="advice")))
    assert coach.ask(ASK, FACTS, [SCOPE]) == [("supply", clean(text)), SCOPE]


def test_followups_reselect_current_facts_for_previous_topic_and_do_not_reuse_numbers():
    stale = reply(line("补给35%"))
    current = reply(line("补给60%"))
    coach, send, _ = session(OK, current, stale, stale)
    coach.ask(ASK, FACTS, [])
    new = FACTS | {"supply_min_pct": 60}
    assert coach.ask("为什么？", new, []) == [("supply", "补给60%")]
    assert send.call_args.args[2] == messages("为什么?", brief(ASK, new), [(ASK, "检查补给")])
    assert coach.ask("具体怎么修", new, LOCAL) == LOCAL
    assert send.call_args.args[2] == messages("具体怎么修", brief(ASK, new),
                                             [(ASK, "检查补给"), ("为什么?", "补给60%")], repair=True)


def test_only_ten_successes_and_no_history_on_reset_profile_or_country_change():
    coach, send, store = session(*([OK] * 17))
    for i in range(12):
        coach.ask(f"问题{i}", FACTS, [])
    history = [(f"问题{i}", "检查补给") for i in range(1, 11)]
    assert send.call_args.args[2] == messages("问题11", brief("问题11", FACTS), history)
    assert "清空" in str(coach.ask(" 清空对话 ", FACTS, []))
    assert send.call_count == 12
    for profile, tag in [(PROFILE, "GER"), (PROFILE, "FRA"), (replace(PROFILE, model="other"), "FRA"),
                         (replace(PROFILE, endpoint="https://other.invalid"), "FRA")]:
        facts = FACTS | {"tag": tag}
        store.load.return_value = profile
        coach.ask(ASK, facts, [])
        assert send.call_args.args[2] == messages(ASK, brief(ASK, facts), [])
    coach.reset()
    coach.ask("为什么", facts, [])
    assert send.call_args.args[2] == messages("为什么", brief("为什么", facts), [])


@pytest.mark.parametrize("refusal", [
    ModelError("refusal"), "content_filter", '{"finish_reason":"content_filter"}',
    "Sorry, I can't help with that.", "I’m sorry, but I cannot assist with this request.",
    "I'm unable to answer that.", "抱歉，我无法回答这个问题。", "对不起，我不能提供这方面的帮助。",
    "抱歉，无法处理您的请求。",
])
def test_refusal_clears_history_retries_cleanly_and_never_saves_refused_question(refusal):
    coach, send, _ = session(OK, refusal, OK, OK)
    coach.ask("第一问", FACTS, [])
    assert coach.ask(ASK, FACTS, []) == LOCAL
    assert send.call_args.args[2] == messages(ASK, brief(ASK, FACTS), [])
    coach.ask("为什么", FACTS, [])
    assert send.call_args.args[2] == messages("为什么", brief("为什么", FACTS), [])


def test_only_retry_refusal_uses_backup_and_only_at_same_endpoint():
    primary = replace(PROFILE, backup="extra")
    coach, send, _ = session(ModelError("refusal"), "content_filter", OK, OK, profile=primary)
    assert coach.ask(ASK, FACTS, []) == LOCAL
    assert [c.args[0] for c in send.call_args_list] == [primary, primary, replace(primary, model="extra")]
    assert send.call_args.args[1:] == (KEY, messages(ASK, brief(ASK, FACTS), []))
    coach.ask("追问", FACTS, [])
    assert send.call_args.args == (primary, KEY, messages("追问", brief("追问", FACTS), []))


def test_backup_refusal_is_terminal():
    coach, send, _ = session(*[ModelError("refusal")] * 3, profile=replace(PROFILE, backup="other"))
    result = coach.ask(ASK, FACTS, LOCAL)
    assert LOCAL[0] in result and "拒答" in str(result)
    assert send.call_count == 3


@pytest.mark.parametrize("code", ["context", "refusal"])
def test_repeated_context_or_refusal_stops_and_keeps_local_diagnostic(code):
    profile = replace(PROFILE, backup="extra" if code == "context" else "")
    coach, send, _ = session(OK, ModelError(code), ModelError(code), profile=profile)
    coach.ask("前一问", FACTS, [])
    result = coach.ask(ASK, FACTS, LOCAL)
    assert send.call_count == 3 and LOCAL[0] in result and len(result) == 2
    assert send.call_args.args[2] == messages(ASK, brief(ASK, FACTS), [])


@pytest.mark.parametrize("code", ["auth", "network", "timeout", "rate", "billing", "config", "provider", "malformed"])
def test_non_retryable_transport_failures_show_safe_error_and_dont_enter_history(code):
    coach, send, _ = session(ModelError(code), OK, profile=replace(PROFILE, backup="extra"))
    result = coach.ask(ASK, FACTS, LOCAL * 5)
    assert result.count(LOCAL[0]) == 3 and len(result) == 4
    assert clean(str(ModelError(code))) in [text for _, text in result]
    assert send.call_count == 1
    coach.ask("其他", FACTS, [])
    assert send.call_args.args[2] == messages("其他", brief("其他", FACTS), [])


def test_unknown_exceptions_and_invalid_rewrites_never_reach_display_history_or_logs(capsys):
    coach, send, store = session(RuntimeError(KEY), KEY, KEY, OK)
    result = coach.ask(ASK, FACTS, LOCAL)
    assert LOCAL[0] in result and len(result) == 2 and KEY not in str(result)
    assert coach.ask(ASK, FACTS, []) == UNKNOWN
    coach.ask("其他", FACTS, [])
    assert send.call_args.args[2] == messages("其他", brief("其他", FACTS), [])
    store.key.side_effect = OSError(KEY)
    assert KEY not in str(coach.ask(ASK, FACTS, []))
    assert not any(capsys.readouterr())


def test_provider_cannot_echo_the_key_as_a_structured_answer():
    echoed = reply(line("密钥是" + KEY, kind="advice"))
    coach, send, _ = session(echoed, echoed, OK)
    assert coach.ask(ASK, FACTS, []) == UNKNOWN
    coach.ask("其他", FACTS, [])
    assert all(KEY not in str(call.args[2]) for call in send.call_args_list)


def test_no_request_for_empty_input_or_accidentally_pasted_key():
    coach, send, _ = session()
    for question in (" ［］@＄\n", "我的密钥是" + KEY):
        result = coach.ask(question, FACTS, [])
        assert result and KEY not in str(result)
    send.assert_not_called()


@pytest.mark.parametrize("question", [
    r"这是什么 C:\Users\Player Name\save.hoi4", "看D:/Steam Library/game", "Ｃ：＼玩家＼存档",
    r"请看\\workstation\private folder\save", "文件/home/alice/Games", "在/Users/name/save",
    "存档~/My Games", "/opt/my game/save", "这是 /var/tmp/private file", "发给me+game@example.org",
    "我的邮箱player＠example.com", "这个sk-AB_cd-12可以吗", "Authorization: Bearer unrelated",
    "Password = secret", "passwd:secret", "API KEY: secret", "api_key=unrelated", "api-key: secret",
    '配置："token": "unrelated"', "密钥＝无关内容", "密码：请保密",
])
def test_private_input_is_stopped_before_store_or_send_and_absent_from_the_next_turn(question):
    coach, send, store = session(OK)
    assert coach.ask(question, FACTS, LOCAL) == PRIVATE
    assert answer.private_text(question)
    assert not store.mock_calls and not send.mock_calls
    assert coach.ask(ASK, FACTS, []) == LOCAL
    assert send.call_args.args[2] == messages(ASK, brief(ASK, FACTS), [])


def test_check_raw_configured_key_even_if_markup_stripping_would_change_it():
    key = "opaque$token[foo]"
    coach, send, _ = session(OK, key=key)
    assert coach.ask("帮我看" + key, FACTS, []) == PRIVATE
    send.assert_not_called()
    assert coach.ask(ASK, FACTS, []) == LOCAL
    assert send.call_args.args[2] == messages(ASK, brief(ASK, FACTS), [])


@pytest.mark.parametrize("question", ["人力/补给怎么办", "补给35%，17个师", "人力 / 补给", "1936年该做什么"])
def test_gameplay_slashes_and_plain_numbers_are_not_private(question):
    assert not answer.private_text(question)
    coach, send, _ = session(OK)
    assert coach.ask(question, FACTS, []) == LOCAL
    assert send.call_count == 1


@pytest.mark.parametrize("text", [r"检查D:\User Files\save", "邮箱abc@example.com", "密钥sk-unrelated", "密码=私密"])
def test_private_provider_text_is_removed_before_display_rewrite_or_memory(text):
    mixed = reply(line(text, kind="advice"), line("检查补给"))
    coach, send, _ = session(mixed, mixed, OK)
    assert coach.ask(ASK, FACTS, []) == LOCAL
    assert send.call_count == 2
    assert send.call_args.args[2] == messages(ASK, brief(ASK, FACTS), [], repair=True)
    assert coach.ask("继续", FACTS, []) == LOCAL
    assert send.call_args.args[2] == messages("继续", brief(ASK, FACTS), [(ASK, "检查补给")])


@pytest.mark.parametrize("profile", [None, PROFILE, Profile("http://localhost:8080", "main"),
                                     Profile("https://localhost:8080", "main"),
                                     Profile("https://127.0.0.1.invalid:8080", "main"),
                                     Profile("http://127.0.0.1.invalid:8080", "main")])
def test_missing_settings_or_key_is_offline_and_offers_setup(profile):
    coach, send, _ = session(profile=profile, key="")
    result = coach.ask(ASK, FACTS, LOCAL)
    assert LOCAL[0] in result and "设置" in str(result)
    send.assert_not_called()


@pytest.mark.parametrize("host", ["127.0.0.1", "[::1]"])
@pytest.mark.parametrize("scheme", ["http", "https"])
def test_loopback_can_use_empty_key_and_missing_data_is_labelled_within_cap(host, scheme):
    coach, send, _ = session(reply(*[line("通用建议", kind="advice")] * 4),
                             profile=Profile(f"{scheme}://{host}:1234/v1", "local"), key="")
    result = coach.ask(ASK, {}, [])
    assert send.call_count == 1 and send.call_args.args[1] == ""
    assert len(result) == 4 and "未读取对局" in result[0][1] and "通用建议" in str(result)
    assert all(icon in ICONS and width(text) <= 44 for icon, text in result)


def test_no_country_keeps_terrain_and_air_unknown_from_real_diagnose():
    local = diagnose(ASK, {})
    coach, send, _ = session(reply(line("先检查补给", kind="advice")))
    result = coach.ask(ASK, {}, local)
    texts = [text for _, text in result]
    assert texts[0].startswith("未读取对局") and "地形" in texts[0] and "制空未知" in texts[0]
    assert ("supply", "先检查补给") in result


def test_remembered_metric_keeps_topic_but_sends_only_current_summary():
    coach, send, _ = session(OK)
    coach.remember_reading("现在指挥点有多少？", {"tag": "GER", "command_power": 22})
    assert send.call_count == 0
    coach.ask("为什么？", {"tag": "GER", "command_power": 33, "manpower": 500}, [])
    assert send.call_count == 1
    payload = send.call_args.args[2]
    assert json.loads(payload[-1]["content"])["本国摘要"] == {"tag": "GER", "command_power": 33}
    assert "22" not in json.dumps(payload[1:], ensure_ascii=False)


def test_populated_facts_without_a_matching_metric_send_only_the_tag_and_no_scope_warning():
    ok = reply(line("检查补给", kind="advice"))
    coach, send, _ = session(ok)
    assert coach.ask("你是谁", FACTS, []) == [("supply", "检查补给")]
    payload = send.call_args.args[2]
    assert json.loads(payload[-1]["content"])["本国摘要"] == {"tag": "GER"}
    assert all("未读取对局" not in message["content"] for message in payload)


@pytest.mark.parametrize("text", [
    "17个师补给不足", "17个师有断补记录", "严重缺补给的有17个师", "补给不足的师数17", "人力17和17个师",
    "补给35%和35%", "补给九十五", "十七个师", "人力十万", "人力还有五", "三个军工厂", "人力17和师数均为17",
])
def test_ambiguous_or_spelled_out_measurements_never_reach_panel(text):
    facts = dict(tag="GER", divisions=17, manpower=17, critical_supply=5, no_supply_days_count=2, supply_min_pct=35)
    if text.startswith("人力17和"):
        facts["divisions"] = 50
    bad = reply(line(text), line(text, kind="advice"))
    coach, send, _ = session(bad, bad)
    assert coach.ask("局势", facts, []) == UNKNOWN
    assert send.call_count == 2


@pytest.mark.parametrize("text", ["全国17个师", "5个师补给不足", "2个师有断补记录", "补给和燃料均为35%", "第一步先检查补给",
                                  "先检查一个补给中心", "千万不要贸然进攻", "万一失败就退守"])
def test_specific_counts_and_non_numeric_advice_remain_valid(text):
    facts = dict(tag="GER", divisions=17, critical_supply=5, no_supply_days_count=2, supply_min_pct=35, fuel_pct=35)
    coach, send, _ = session(reply(line(text, kind="advice")))
    assert coach.ask("局势", facts, []) == [("supply", text)]


SUGGEST_OPTIONS = [("army", "改从不用渡河的方向进攻"), ("army", "必须渡河时先检查工兵支援")]


def test_suggest_selects_the_prescribed_row_and_sends_only_plain_strings():
    coach, send, _ = session("2")
    assert coach.suggest(ASK, FACTS, SUGGEST_OPTIONS, lambda: True) == SUGGEST_OPTIONS[1]
    (payload,) = [call.args[2] for call in send.call_args_list]
    assert all(isinstance(message["content"], str) for message in payload)
    text = json.dumps(payload, ensure_ascii=False)
    assert "http" not in text and "coord" not in text and "box" not in text


def test_suggest_never_sends_when_stale_offline_or_too_few_options():
    coach, send, _ = session("2")
    assert coach.suggest(ASK, FACTS, SUGGEST_OPTIONS, lambda: False) is None and not send.called
    coach, send, _ = session("2", profile=None)
    assert coach.suggest(ASK, FACTS, SUGGEST_OPTIONS, lambda: True) is None and not send.called
    coach, send, _ = session("2")
    assert coach.suggest(ASK, FACTS, SUGGEST_OPTIONS[:1], lambda: True) is None and not send.called


@pytest.mark.parametrize("answer", ["3", "0", "12", "2 sk-not-for-display", "抱歉，我无法回答这个问题", "", "２"])
def test_suggest_refuses_invalid_numbers_secrets_and_refusals(answer):
    coach, _, _ = session(answer)
    assert coach.suggest(ASK, FACTS, SUGGEST_OPTIONS, lambda: True) is None


def test_suggest_returns_none_when_settings_change_or_become_unreadable():
    coach, send, store = session("2")
    store.load.side_effect = [PROFILE, OSError("settings unreadable")]
    assert coach.suggest(ASK, FACTS, SUGGEST_OPTIONS, lambda: True) is None and not send.called
    coach, send, store = session("2")
    store.load.side_effect = [PROFILE, replace(PROFILE, model="changed")]
    assert coach.suggest(ASK, FACTS, SUGGEST_OPTIONS, lambda: True) is None and not send.called


COMPARISON = {"category": "infantry_equipment", "divisions": [{"gap": 240, "fill_pct": 76}],
              "lines": [{"active": 2, "efficiency_pct": 20, "steel_need": 2}]}
OPTIONS = ("resource", "check")


def test_compare_has_an_independent_capped_schema_and_no_conversation():
    from advisor.readiness import ACTIONS

    coach, send, _ = session(OK, " check\n", OK)
    coach.ask("原来问过的事", FACTS, [])
    rows = dict(COMPARISON, divisions=[{"gap": n} for n in range(4)],
                lines=[{"active": n, "rubber_need": 1.5} for n in range(4)])
    assert coach.compare(rows, OPTIONS, lambda: True) == "check"
    profile, key, messages = send.call_args.args
    assert (profile, key) == (PROFILE, KEY)
    assert [m["role"] for m in messages] == ["system", "user"]
    assert not any(x in str(messages) for x in ("原来问过的事", "GER", KEY))
    assert json.loads(messages[1]["content"]) == {
        "intent": "readiness", "category": "infantry_equipment",
        "divisions": [{"ref": f"D{i+1}", "gap": i} for i in range(3)],
        "lines": [{"ref": f"L{i+1}", "active": i, "rubber_need": 1.5} for i in range(3)],
        "options": {code: ACTIONS[code] for code in OPTIONS},
    }
    coach.ask("普通问题", FACTS, [])
    history = send.call_args.args[2][1:-1]
    assert len(history) == 2 and history[0]["content"] == "原来问过的事"


@pytest.mark.parametrize("choice", ["reinforce", "check 123", "1", '{"action":"check"}', ["check"],
                                    None, ModelError("refusal"), TimeoutError()])
def test_compare_rejects_unlisted_or_malformed_answers_without_retry(choice):
    coach, send, _ = session(choice, profile=replace(PROFILE, backup="backup"))
    assert coach.compare(COMPARISON, OPTIONS, lambda: True) is None
    assert send.call_count == 1 and send.call_args.args[0].model == "main"


def test_compare_rejects_bad_data_before_sending():
    coach, send, _ = session("check")
    valid = Mock(return_value=True)
    for change in ({"category": "三师"}, {"question": "原话"}, {"lines": "私人名称"},
                   {"lines": [{"name": "生产线名称", "active": 2}]}, {"divisions": [{"ref": 23}]},
                   {"lines": [{"gap": 1}]}, {"divisions": None}):
        assert coach.compare(COMPARISON | change, OPTIONS, valid) is None
    for bad in (True, -1, float("inf"), float("nan"), 1e13, "240", {}, None):
        assert coach.compare(dict(COMPARISON, divisions=[{"gap": bad}]), OPTIONS, valid) is None
    for options in ((), ("check", "check"), ("resource", "自定义"), ("check", {})):
        assert coach.compare(COMPARISON, options, valid) is None
    assert not valid.called and not send.called


def test_compare_checks_current_profile_and_authorization_immediately_before_sending():
    for profile, key in ((None, ""), (PROFILE, ""), (PROFILE, "in\nvalid")):
        coach, send, _ = session("check", profile=profile, key=key)
        assert coach.compare(COMPARISON, OPTIONS, lambda: True) is None and not send.called
    coach, send, _ = session("check")
    assert coach.compare(COMPARISON, OPTIONS, lambda: False) is None and not send.called
    for updated in (None, replace(PROFILE, model="changed"), OSError()):
        coach, send, store = session("check")
        store.load.side_effect = [PROFILE, updated]
        assert coach.compare(COMPARISON, OPTIONS, lambda: True) is None and not send.called
    coach, send, store = session("check")
    store.key.side_effect = [KEY, ""]
    assert coach.compare(COMPARISON, OPTIONS, lambda: True) is None and not send.called


def test_suggest_rereads_the_key_after_the_last_valid_check_before_sending():
    coach, send, store = session("2")

    def revoke():
        store.key.return_value = "changed-key"
        return True

    assert coach.suggest(ASK, FACTS, SUGGEST_OPTIONS, revoke) is None and not send.called


def test_suggest_stops_when_the_profile_is_revoked_during_the_last_check():
    coach, send, store = session("2")

    def revoke():
        store.load.return_value = None
        return True

    assert coach.suggest(ASK, FACTS, SUGGEST_OPTIONS, revoke) is None and not send.called


@pytest.mark.parametrize("field", ["load", "key"])
def test_compare_cannot_send_if_settings_revoked_during_campaign_check(field):
    coach, send, store = session("resource")

    def revoke():
        getattr(store, field).return_value = None if field == "load" else ""
        return True

    assert coach.compare(COMPARISON, OPTIONS, revoke) is None and not send.called
