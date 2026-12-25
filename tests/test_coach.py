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
                    ("flag:GER\n", "继续"), ("focus:x", "修铁路"), ("army", "截断")], max_lines=4) == [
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
    reply(*[line("检查")] * 13),
])
def test_bad_format_gets_one_rewrite_without_echoing_bad_answer(bad):
    coach, send, _ = session(bad, OK)
    assert coach.ask(ASK, FACTS, []) == LOCAL
    assert send.call_count == 2
    assert send.call_args.args[2] == messages(ASK, brief(ASK, FACTS), [], repair=True)


def test_veteran_routes_with_gameplay_numbers_and_long_lines_pass_without_rewrite():
    route = reply(
        line("推荐36年开局直接早战荷兰", "army", "advice"),
        line("攒50政治点立刻造荷兰宣称，吞并拿荷属东印度橡胶", "political_power", "advice"),
        line("主力步兵用9步1炮加支援工兵连，装甲沿北部平原突破", "organisation", "advice"),
        line("开战前确认对方边境师数与英法保障", "supply", "advice"),
        line("走完莱茵兰70天国策后再接工业线补民工", "focus", "advice"),
        line("军工优先步枪火炮支援装备各配产线", "mil_factory", "advice"),
    )
    coach, send, _ = session(route)
    result = coach.ask("现在应该早战荷兰吗", FACTS, [])
    assert send.call_count == 1
    assert 6 <= len(result) <= 12
    assert "9步1炮" in str(result) and "50政治点" in str(result)


def test_tolerant_json_and_plain_text_fallback_keep_real_answer_on_second_try():
    prose_json = '好的，分析如下：\n{"lines":[{"text":"结论：10船坞偏散"},{"icon":"civ_factory","text":"1. 集中造潜艇"}]}\n供参考'
    coach, send, _ = session(prose_json, prose_json)
    result = coach.ask("我现在船坞分配合理吗", FACTS, LOCAL)
    assert send.call_count == 2
    assert result == [("civ_factory", "1. 集中造潜艇")]

    plain = "结论：船坞建议集中潜艇和运输船\n- 1. 潜艇分配6个船坞\n- 2. 运输船留2个船坞"
    coach2, send2, _ = session(plain, plain)
    result2 = coach2.ask("我现在船坞分配合理吗", FACTS, LOCAL)
    assert send2.call_count == 2
    assert len(result2) == 3 and "潜艇分配6个船坞" in result2[1][1]


def test_after_rewrite_replace_only_bad_icons_and_keep_only_safe_rows_in_order():
    bad = reply(line("看本国", "flag:GER"), line("本国国策", "focus:GER_now"),
                line("已走国策", "focus:GER_first"), line("其他", "flag:FRA"))
    coach, send, _ = session(bad)
    assert coach.ask(ASK, FACTS, []) == [("flag:GER", "看本国"), ("focus", "本国国策"),
                                         ("focus", "已走国策"), ("army", "其他")]
    assert send.call_count == 1
    mixed = reply(None, line("坏行", kind="wrong"), line("查" * 25, "focus:GER_bad"),
                  line("不要猜", "@GER"), line("未知"))
    coach, _, _ = session(mixed, mixed)
    assert coach.ask(ASK, FACTS, []) == [("army", "查" * 22), ("army", "查" * 3),
                                         ("army", "不要猜"), ("supply", "未知")]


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


def test_multiple_correctly_named_percentages_can_share_a_row():
    facts = FACTS | dict(supply_min_pct=70, fuel_pct=35, surrender_pct=12, stability_pct=30, war_support_pct=80)
    rows = ["补给70%，燃料35%", "补给70%燃料35%", "稳定度30%，战争支持度80%", "投降进度12%"]
    coach, send, _ = session(reply(*(line(text) for text in rows)))
    assert coach.ask("现在该做什么", facts, []) == [("supply", clean(text)) for text in rows]
    assert send.call_count == 1


def test_keep_actions_hypotheses_and_explicit_unknowns_without_duplicating_caveat():
    rows = ["检查地形和制空", "打开战斗详情", "可能是地形不利", "看不到具体战况，地形和制空未知"]
    coach, send, _ = session(reply(*(line(t, kind="advice") for t in rows[:-1]), line(rows[-1])))
    assert coach.ask(ASK, FACTS, LOCAL + [SCOPE]) == [("supply", clean(text)) for text in rows]
    assert send.call_count == 1


def test_even_max_lines_leave_room_for_diagnostic_scope_only_when_requested():
    rows = [f"建议{c}" for c in "甲乙丙丁戊己庚辛壬癸子丑"]
    model = reply(*(line(text, kind="advice") for text in rows))
    coach, send, _ = session(model, model, model)
    expected = [("supply", text) for text in rows]
    assert coach.ask(ASK, FACTS, LOCAL + [SCOPE]) == expected[:11] + [SCOPE]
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


def test_followups_send_current_full_facts():
    current = reply(line("补给60%"))
    coach, send, _ = session(OK, current)
    coach.ask(ASK, FACTS, [])
    new = FACTS | {"supply_min_pct": 60}
    assert coach.ask("为什么？", new, []) == [("supply", "补给60%")]
    assert send.call_args.args[2] == messages("为什么?", brief(ASK, new), [(ASK, "检查补给")])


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
    assert len(result) == 5 and "未读取对局" in result[0][1] and "通用建议" in str(result)
    assert all(icon in ICONS and width(text) <= 44 for icon, text in result)


def test_no_country_keeps_terrain_and_air_unknown_from_real_diagnose():
    local = diagnose(ASK, {})
    coach, send, _ = session(reply(line("先检查补给", kind="advice")))
    result = coach.ask(ASK, {}, local)
    texts = [text for _, text in result]
    assert texts[0].startswith("未读取对局") and "地形" in texts[0] and "制空未知" in texts[0]
    assert ("supply", "先检查补给") in result


def test_remembered_metric_sends_current_full_summary_without_stale_numbers():
    coach, send, _ = session(OK)
    coach.remember_reading("现在指挥点有多少？", {"tag": "GER", "command_power": 22})
    assert send.call_count == 0
    coach.ask("为什么？", {"tag": "GER", "command_power": 33, "manpower": 500}, [])
    assert send.call_count == 1
    payload = send.call_args.args[2]
    assert json.loads(payload[-1]["content"])["本国摘要"] == {"tag": "GER", "command_power": 33, "manpower": 500}
    assert "22" not in json.dumps(payload[1:], ensure_ascii=False)


def test_populated_facts_send_full_own_snapshot_without_enemy_data():
    ok = reply(line("检查补给", kind="advice"))
    coach, send, _ = session(ok)
    assert coach.ask("现在应该早战荷兰吗", FACTS, []) == [("supply", "检查补给")]
    payload = send.call_args.args[2]
    summary = json.loads(payload[-1]["content"])["本国摘要"]
    assert summary["tag"] == "GER" and summary["supply_min_pct"] == 35 and summary["political_power"] == 42
    assert "enemy" not in summary and "private" not in str(payload)
    assert all("未读取对局" not in message["content"] for message in payload)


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


UNSUPPORTED_READINGS = ["目前政治点有900点", "燃料库存95%", "敌方现有四十个师", "敌军有17个师", "目前政治点数为10%",
                        "1. 燃料95%，建议停训", "政治点九百", "预计三天后补齐", "政治点有42%，燃料10%",
                        "目前已分配90厂"]
GROUND_FACTS = FACTS | {"fuel_pct": 10, "stability_pct": 95}
LOCAL_STOCK = "步兵装备: 缺90 库10 日净0"
UNIT_FACTS = GROUND_FACTS | {"political_power": 12, "equipment_stock": [LOCAL_STOCK]}


@pytest.mark.parametrize("text", UNSUPPORTED_READINGS)
def test_unsupported_json_reading_is_rewritten_and_never_kept(text):
    bad = reply(line(text), line("燃料库存95%", kind="advice"))
    coach, send, _ = session(bad, bad)
    assert coach.ask(ASK, GROUND_FACTS, LOCAL) == LOCAL
    assert send.call_count == 2 and not coach._history


@pytest.mark.parametrize("text", UNSUPPORTED_READINGS)
def test_unsupported_plain_reading_is_rewritten_and_never_kept(text):
    bad = "- " + text + "\n- 燃料库存95%"
    coach, send, _ = session(bad, bad)
    assert coach.ask(ASK, GROUND_FACTS, LOCAL) == LOCAL
    assert send.call_count == 2 and not coach._history


def test_a_rejected_row_is_rewritten_but_a_supported_row_survives_the_retry():
    coach, send, _ = session(reply(line("政治点只有42点", kind="fact"), line("燃料库存95%", kind="advice")),
                             reply(line("政治点只有42点", kind="fact")))
    assert coach.ask(ASK, GROUND_FACTS, LOCAL) == [("supply", "政治点只有42点")]
    assert send.call_count == 2


@pytest.mark.parametrize("text", ["燃料库存10%，建议停训", "9步1炮可以先练", "36年开局可以直接早战",
                                  "攒50政治点造宣称", "70天国策可以先推进", "建议投入6个军工厂",
                                  "保留2个船坞造潜艇", "1. 修铁路可以先做"])
def test_gameplay_examples_and_supported_readings_are_kept(text):
    from advisor.answer import clean

    coach, send, _ = session(reply(line(text, kind="advice")))
    assert coach.ask(ASK, GROUND_FACTS, LOCAL) == [("supply", clean(text))]
    assert send.call_count == 1


@pytest.mark.parametrize("text", ["目前政治点燃料10%", "燃料缺口10%", "政治点12天", "燃料库存95%", "政治点12个师"])
def test_unit_ground_rejects_mixed_fields_and_swapped_units(text):
    bad = reply(line(text, kind="advice"))
    coach, send, _ = session(bad, bad)
    assert coach.ask(ASK, UNIT_FACTS, LOCAL) == LOCAL
    assert send.call_count == 2 and not coach._history


def test_verified_detail_row_is_accepted_only_as_the_exact_local_reading():
    coach, send, _ = session(reply(line(LOCAL_STOCK, kind="fact")))
    assert coach.ask(ASK, UNIT_FACTS, LOCAL) == [("supply", LOCAL_STOCK)]
    wrong = "步兵装备: 缺90 库90 日净0"
    bad = reply(line(wrong, kind="fact"))
    coach2, send2, _ = session(bad, bad)
    assert coach2.ask(ASK, UNIT_FACTS, LOCAL) == LOCAL and send2.call_count == 2


def test_duplicate_json_keys_in_prose_are_rejected_not_last_wins():
    prose = ('说明：\n{"lines":[{"icon":"army","kind":"advice","text":"政治点12天"}],'
             '"lines":[{"icon":"army","kind":"advice","text":"燃料库存10%，建议停训"}]}')
    coach, send, _ = session(prose, prose)
    assert coach.ask(ASK, UNIT_FACTS, LOCAL) == LOCAL and send.call_count == 2


def test_group_evidence_orders_verdict_before_evidence_and_steps():
    rows = reply(line("结论：燃料紧张", "focus", "advice"), line("1. 先停训", "research", "advice"),
                 line("燃料库存10%", "army", "fact"), line("2. 集中造潜艇", "army", "advice"))
    coach, send, _ = session(rows)
    assert coach.ask(ASK, UNIT_FACTS, LOCAL) == [
        ("focus", "结论:燃料紧张"), ("army", "依据:燃料库存10%"), ("research", "1. 先停训"), ("army", "2. 集中造潜艇")]


GROUND_READABLE = dict(tag="GER", political_power=12, fuel_pct=10, divisions=120)


@pytest.mark.parametrize("text", ["政治点10%燃料12", "燃料12政治点10%", "政治点12人", "燃料加了10%",
                                  "我军有六个装甲师", "敌军有三个装甲师"])
def test_grounding_readable_chinese_rejects_mixed_and_unbound_claims(text):
    rows, rewrite = answer.validate(reply(line(text, kind="advice")), GROUND_READABLE, GROUND_READABLE, "")
    assert rows == [] and rewrite is True


@pytest.mark.parametrize("text", [
    "建议填线用18宽9步",
    "38年起逐步转军工",
    "攒150政治点切战时经济",
    "中坦师组织度保持30以上",
])
def test_grounding_allows_standard_120_veteran_advice_examples(text):
    rows, rewrite = answer.validate(reply(line(text, kind="advice")), GROUND_READABLE, GROUND_READABLE, "")
    assert len(rows) == 1 and rewrite is False


@pytest.mark.parametrize("text", ["先拿下制空权再进攻", "建议依托地形防御", "装甲沿平原突破，利用地形",
                                  "目前有120个师", "现有120个师", "还剩120个师", "燃料10%，政治点12",
                                  "稳定度95%燃料10%"])
def test_grounding_readable_chinese_keeps_supported_or_qualitative_advice(text):
    facts = GROUND_READABLE | {"stability_pct": 95}
    rows, rewrite = answer.validate(reply(line(text, kind="advice")), facts, facts, "")
    assert rows and rewrite is False and any(clean(text) in t for _, t in rows)


@pytest.mark.parametrize("unit", ["天", "个师", "件", "个军工厂", "%", "个百分点", "小时", "个船坞"])
def test_wrap_keeps_game_quantity_with_unit(unit):
    rows = answer.compact([("army", "甲" * 21 + "12" + unit)])
    assert [text for _, text in rows] == ["甲" * 21, "12" + unit]


def test_same_address_cross_provider_switch_resets_history():
    coach, send, store = session(OK, OK)
    coach.ask("问题一", FACTS, [])
    store.load.return_value = replace(PROFILE, provider="openai")
    coach.ask("问题二", FACTS, [])
    assert send.call_args.args[2] == messages("问题二", brief("问题二", FACTS), [])


def test_full_intel_allows_world_and_enemy_metrics_without_scope_caveat():
    world_facts = FACTS | {
        "world_overview": ["日期1940.06.01 世界紧张度80%"],
        "strait_status": ["直布罗陀海峡: 敌方控制(联合王国(ENG))->禁贸易、禁水面舰[省4135,9945]"],
        "foreign_countries": ["联合王国(ENG): 关系:敌对 65师 舰180 运900"],
    }
    reply_text = reply(
        line("结论：直布罗陀海峡被英国封锁导致无法进口", "supply", "advice"),
        line("1. 英国目前有65师和180舰，世界紧张度80%", "army", "fact"),
        line("2. 改走陆路贸易或建合成炼油厂补橡胶", "civ_factory", "advice"),
    )
    coach, send, store = session(reply_text)
    store.full_intel_enabled.return_value = True
    result = coach.ask("为什么我买不到橡胶", world_facts, LOCAL + [SCOPE])
    assert send.call_count == 1
    assert SCOPE not in result
    assert any("直布罗陀海峡" in t for _, t in result)
    assert any("65师" in t and "180舰" in t for _, t in result)
    assert "全图情报模式已开启" in send.call_args.args[2][0]["content"]

