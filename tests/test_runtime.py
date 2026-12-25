import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "probe"))

import codec_hoi  # noqa: E402
import icons  # noqa: E402
import modinstall  # noqa: E402
import pipe_client  # noqa: E402
from advisor import __main__ as entry  # noqa: E402
from advisor import runtime  # noqa: E402
from advisor.answer import clean  # noqa: E402
from advisor.coach import Coach  # noqa: E402
from advisor.focus import FocusIndex  # noqa: E402
from advisor.settings import Store  # noqa: E402
from advisor.capture import _png  # noqa: E402
from advisor.observation import Word  # noqa: E402
from advisor.references import Library  # noqa: E402
from advisor.transport import ModelError  # noqa: E402

KEY = "AI_ADVISOR_ENCODING"
MARKERS_KEY = "AI_ADVISOR_MARKERS"
SINGLE = "Launching SINGLEPLAYER-game\n"
MULTI = "Launching MULTIPLAYER-game\n"
ALLOWED_CMDS = {"status", "loc.hex", "player", "country", "loc.set", "submit.poll"}
ALLOWED_KEYS = {"AI_ADVISOR_LOG", "AI_ADVISOR_STATUS", "AI_ADVISOR_TITLE", "AI_ADVISOR_ALERT", "AI_ADVISOR_ALERT_TIP"}
GFX = """spriteTypes = {
    spriteType = { name = "GFX_pol_power" texturefile = "gfx/texticons/pol.dds" }
    spriteType = { name = "GFX_fuel_texticon" texturefile = "gfx/texticons/fuel.dds" }
    spriteType = { name = "GFX_pol_idea" texturefile = "gfx/texticons/idea.dds" }
    spriteType = { name = "GFX_army_experience" texturefile = "gfx/texticons/army.dds" }
    spriteType = { name = "GFX_random_texticon" texturefile = "gfx/texticons/random.dds" }
}
"""
FIVE_ALERTS = ("surrender_progress=0.95 fuel_status={fuel=10 max_fuel=100} focus={ progress=12 } "
               "units={ division={ army_current_supply_ratio=0.2 max_supply=1 } } research={ empty={ } }")
RESOLVED_TEXT = ("surrender_progress=0.5 fuel_status={fuel=80 max_fuel=100} focus={ progress=0 } "
                 "units={ division={ army_current_supply_ratio=0.9 max_supply=1 } } research_slot=1 "
                 "research={ filled={ } }")
THREE_ALERTS = "surrender_progress=0.95 fuel_status={fuel=10 max_fuel=100} focus={ progress=12 }"
NO_ALERTS_TEXT = "fuel_status={fuel=80 max_fuel=100}"
PRIVATE_STATUS = "请移除路径或密钥后再提问"
RESTRICTED = "联机请先征得房主同意"
OFFLINE = "未设置模型"
UNCHECKED = "未读取本国数据，无法核对提示"
MORE_HINT = "输入“更多提示”查看其余提醒"


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _value(x):
    if isinstance(x, Exception):
        raise x
    return x


class FakeClient:
    def __init__(self, replies, polls=()):
        self.replies = replies
        self.polls = list(polls)
        self.calls = []

    def call(self, cmd, *args):
        self.calls.append((cmd,) + args)
        if cmd == "submit.poll":
            item = self.polls.pop(0) if self.polls else pipe_client.ProbeError("empty")
            return _value(item)
        reply = self.replies.get(cmd)
        if callable(reply):
            return reply(*args)
        return _value(reply)

    def commands(self):
        return {c[0] for c in self.calls}

    def count(self, cmd, key=None):
        return len([c for c in self.calls if c[0] == cmd and (key is None or c[1] == key)])

    def log_values(self, key="AI_ADVISOR_LOG"):
        return [c[2].decode("utf-8") for c in self.calls if c[0] == "loc.set" and c[1] == key]

    def last_log(self):
        return self.log_values()[-1]

    def all_text(self):
        return "".join(self.log_values() + self.log_values("AI_ADVISOR_STATUS") + self.log_values("AI_ADVISOR_TITLE"))


class FakeFocus:
    def __init__(self, lines=(), error=None):
        self.lines = list(lines)
        self.error = error
        self.questions = []

    def answer(self, question, facts):
        self.questions.append(question)
        if self.error:
            raise self.error
        return list(self.lines)


class SpyCoach(Coach):
    def __init__(self, store, send):
        self.asks = 0
        self.resets = 0
        super().__init__(store, send=send)

    def ask(self, question, facts, local_lines):
        self.asks += 1
        return super().ask(question, facts, local_lines)

    def reset(self):
        self.resets += 1
        super().reset()


class FakeVault:
    def __init__(self, key):
        self.key = key

    def read(self, target):
        return self.key

    def write(self, target, value):
        self.key = value

    def delete(self, target):
        self.key = None


def country_text(*parts):
    return " ".join(parts)


def game_dir(tmp_path, gfx=GFX):
    game = tmp_path / "game"
    (game / "interface").mkdir(parents=True, exist_ok=True)
    (game / "interface" / "icons.gfx").write_text(gfx, encoding="utf-8")
    (game / "hoi4.exe").write_bytes(b"MZ")
    return game


def status_for(game, **over):
    status = {"plugin": "0.2.0", "modules": {"text": True, "box": True, "data": True},
              "present": True, "exe": str(game / "hoi4.exe"), "pid": 42}
    status.update(over)
    return status


class Ctx:
    pass


def make(tmp_path, *, polls=(), log=SINGLE, profile=False, model=None, focus=None, gfx=GFX, clock=None,
         countries=None, player="GER", pid=42, encoding="utf-8", markers=None, vault=None, settings_text=None):
    game = game_dir(tmp_path, gfx)
    log_path = tmp_path / "game.log"
    log_path.write_text(log, encoding="utf-8")
    store_path = tmp_path / "settings.json"
    if settings_text is not None:
        store_path.write_text(settings_text, encoding="utf-8")
    elif profile:
        store_path.write_text(json.dumps({"endpoint": "http://127.0.0.1:9/v1", "model": "m"}), encoding="utf-8")
    ctx = Ctx()
    ctx.state = {"pid": pid, "player": player}
    ctx.countries = countries if countries is not None else {"GER": country_text(*[
        "fuel_status={fuel=10 max_fuel=100}"])}
    ctx.sent = []

    def send(profile_obj, key, messages):
        ctx.sent.append(messages)
        if callable(model):
            return model()
        return _value(model)

    ctx.coach = SpyCoach(Store(path=store_path, vault=vault), send)
    markers_hex = (markers if markers is not None else "A£B§C\\nD".encode("utf-8")).hex()
    enc_hex = "补给测试".encode(encoding).hex()

    def loc_hex(key):
        if key == KEY:
            return enc_hex
        if key == MARKERS_KEY:
            return markers_hex
        return key.encode("utf-8").hex()

    replies = {
        "loc.hex": loc_hex,
        "loc.set": lambda key, value: "",
        "player": lambda: _value(ctx.state["player"]),
        "country": lambda tag: "1.0\x1f" + ctx.countries.get(tag, ""),
        "status": lambda: json.dumps({"pid": ctx.state["pid"]}),
    }
    ctx.client = FakeClient(replies, polls)
    ctx.clock = clock or FakeClock()
    ctx.log_path = log_path
    ctx.game = game
    focus_factory = (lambda _: focus) if focus is not None else (lambda _: FakeFocus())
    ctx.session = runtime.Session(ctx.client, ctx.coach, focus_factory, log_path, clock=ctx.clock)
    assert ctx.session.connect(status_for(game, pid=pid)) is True
    return ctx


def ask(ctx, text):
    ctx.client.polls.append(text)
    ctx.session.step()


def model_reply(*rows):
    return json.dumps({"lines": [{"icon": i, "kind": k, "text": t} for i, k, t in rows]}, ensure_ascii=False)


# ---------------------------------------------------------------- codec


def test_detect_encoding_and_from_hex():
    assert codec_hoi.detect_encoding("补给测试".encode("utf-8").hex()) == "utf-8"
    assert codec_hoi.detect_encoding("补给测试".encode("gb18030").hex()) == "gb18030"
    assert codec_hoi.detect_encoding("41424344") is None
    assert codec_hoi.from_hex("zz") is None


def test_markers_and_game_bytes_use_detected_pound_and_newline():
    markers = codec_hoi.parse_markers("A£B§C\\nD".encode("utf-8"))
    assert markers["pound"] == "£".encode("utf-8")
    assert markers["linebreak"] == b"\\n"
    assert codec_hoi.to_game_bytes("A£B\\nC", "utf-8", b"\xa3\xa3", b"\r\n") == b"A\xa3\xa3B\r\nC"


# ---------------------------------------------------------------- connect


def test_wrong_plugin_version_gives_actionable_hint(tmp_path):
    game = game_dir(tmp_path)
    session = runtime.Session(FakeClient({}), SpyCoach(Store(path=tmp_path / "s.json"), None),
                              lambda _: FakeFocus(), tmp_path / "g.log", clock=FakeClock())
    assert session.connect(status_for(game, plugin="0.1.0")) is False
    assert "0.2.0" in session.hint and "安装" in session.hint


def test_missing_text_module_refuses_without_writing(tmp_path):
    game = game_dir(tmp_path)
    client = FakeClient({})
    session = runtime.Session(client, SpyCoach(Store(path=tmp_path / "s.json"), None),
                              lambda _: FakeFocus(), tmp_path / "g.log", clock=FakeClock())
    assert session.connect(status_for(game, modules={"text": False, "box": True})) is False
    assert "loc.set" not in client.commands()
    assert "文字" in session.hint


def test_connect_waits_for_real_encoding_sample(tmp_path):
    state = {"ready": False}
    ctx = make(tmp_path)

    def loc_hex(key):
        if key == KEY:
            return ("补给测试" if state["ready"] else KEY).encode("utf-8").hex()
        return key.encode("utf-8").hex() if key != MARKERS_KEY else "A£B§C\\nD".encode("utf-8").hex()

    ctx.client.replies["loc.hex"] = loc_hex
    assert ctx.session.connect(status_for(ctx.game)) is False
    state["ready"] = True
    assert ctx.session.connect(status_for(ctx.game)) is True


def test_connect_does_not_read_player_or_country(tmp_path):
    ctx = make(tmp_path)
    assert "player" not in ctx.client.commands()
    assert "country" not in ctx.client.commands()


def test_gb18030_marker_pound_and_crlf_newline_are_used(tmp_path):
    markers = b"A" + b"\xa3\xa3" + b"B" + b"C" + b"\r\n" + b"D"
    ctx = make(tmp_path, encoding="gb18030", markers=markers)
    assert ctx.session.pound == b"\xa3\xa3"
    assert ctx.session.newline == b"\r\n"
    assert ctx.session.encoding == "gb18030"


def test_unreadable_markers_fall_back_to_literal_newline_and_utf8(tmp_path):
    ctx = make(tmp_path, markers=b"no markers at all")
    assert ctx.session.newline == b"\\n"
    assert ctx.session.pound == "£".encode("utf-8")


# ---------------------------------------------------------------- icons


def test_icons_follow_their_meaning_and_never_fall_back_to_army(tmp_path):
    rows = [("focus", "advice", "推进国策"), ("railway", "advice", "修铁路"), ("fuel", "advice", "补充燃料")]
    ctx = make(tmp_path, profile=True, model=model_reply(*rows))
    ask(ctx, "问题")
    text = ctx.client.last_log()
    assert "£pol_idea 推进国策" in text
    assert "£army_experience" not in text and "修铁路" in text
    assert "£fuel_texticon 补充燃料" in text
    assert "random" not in text


def test_missing_army_gives_no_icon(tmp_path):
    gfx = 'spriteType = { name = "GFX_fuel_texticon" texturefile = "gfx/texticons/fuel.dds" }'
    ctx = make(tmp_path, gfx=gfx, profile=True, model=model_reply(("railway", "advice", "修铁路")))
    ask(ctx, "问题")
    assert "修铁路" in ctx.client.last_log()
    assert "£" not in ctx.client.last_log()


def test_war_support_icon_only_from_its_exact_location(tmp_path):
    gfx = ('spriteType = { name = "GFX_war_support_icon" texturefile = "gfx/interface/war_support_icon.dds" }\n'
           'spriteType = { name = "GFX_other_icon" texturefile = "gfx/interface/other.dds" }\n'
           'spriteType = { name = "GFX_war_support_icon_copy" texturefile = "gfx/interface/war_support_icon.dds" }')
    game = game_dir(tmp_path, gfx)
    found = icons.collect(game)
    assert found == {"GFX_war_support_icon": "gfx/interface/war_support_icon.dds"}
    assert icons.pick(found)["war_support"] == "GFX_war_support_icon"
    ctx = make(tmp_path / "x", gfx=gfx)
    assert ctx.session.icons["war_support"] == "war_support_icon"


def test_flag_only_for_players_own_tag(tmp_path):
    ctx = make(tmp_path, focus=FakeFocus([("flag:FRA", "法国"), ("flag:GER", "德国")]))
    ask(ctx, "问题")
    text = ctx.client.last_log()
    assert "@GER 德国" in text
    assert "@FRA" not in text and "法国" in text


# ---------------------------------------------------------------- private text


def test_private_path_is_refused_before_any_read(tmp_path):
    ctx = make(tmp_path, profile=True, model=model_reply(("fuel", "advice", "不该出现")))
    ask(ctx, "看看 C:\\Users\\alice\\save.txt 的内容")
    assert ctx.sent == []
    assert "country" not in ctx.client.commands()
    assert "alice" not in ctx.client.all_text()
    assert PRIVATE_STATUS in ctx.client.log_values("AI_ADVISOR_STATUS")[-1]


def test_email_is_refused_and_not_echoed(tmp_path):
    ctx = make(tmp_path, profile=True, model=model_reply(("fuel", "advice", "不该出现")))
    ask(ctx, "把结果发到 alice@example.com 吗")
    assert ctx.sent == []
    assert "alice@example.com" not in ctx.client.all_text()


def test_configured_opaque_key_is_rejected_and_not_echoed(tmp_path):
    key = "opaque$token[foo]"
    store_path = tmp_path / "settings.json"
    store_path.write_text(json.dumps({"endpoint": "http://127.0.0.1:9/v1", "model": "m", "credential": True}),
                          encoding="utf-8")
    ctx = make(tmp_path, settings_text=store_path.read_text(encoding="utf-8"), vault=FakeVault(key),
               model=model_reply(("fuel", "advice", "不该出现")))
    ask(ctx, "我的密钥是 " + key + " 请帮忙")
    assert ctx.sent == []
    everything = ctx.client.all_text()
    assert key not in everything
    assert "请帮忙" not in everything
    assert PRIVATE_STATUS in ctx.client.log_values("AI_ADVISOR_STATUS")[-1]
    assert not {"country", "player"} & ctx.client.commands()


def test_long_question_is_truncated_only_for_display(tmp_path):
    long_q = "为什么打不动" * 8
    ctx = make(tmp_path, profile=True, model=model_reply(("fuel", "advice", "先补充燃料")))
    ask(ctx, long_q)
    shown = ctx.client.last_log()
    assert long_q not in shown
    assert long_q[:43] + "…" in shown
    assert long_q in json.dumps(ctx.sent[0], ensure_ascii=False)


# ---------------------------------------------------------------- offline welcome


def test_no_profile_welcome_shows_offline_hint_once(tmp_path):
    ctx = make(tmp_path)
    assert ctx.client.last_log().count(OFFLINE) == 1
    ask(ctx, "问题一")
    ask(ctx, "问题二")
    assert ctx.client.last_log().count(OFFLINE) == 1


def test_malformed_settings_are_treated_as_unconfigured(tmp_path):
    ctx = make(tmp_path, settings_text="{\"endpoint\":")
    assert OFFLINE in ctx.client.last_log()


def test_unreadable_settings_directory_does_not_crash(tmp_path):
    game = game_dir(tmp_path)
    log_path = tmp_path / "game.log"
    log_path.write_text(SINGLE, encoding="utf-8")
    settings_dir = tmp_path / "settings.json"
    settings_dir.mkdir()
    client = FakeClient({"loc.hex": lambda key: (("补给测试" if key == KEY else "A£B§C\\nD")).encode("utf-8").hex(),
                         "loc.set": lambda key, value: ""})
    session = runtime.Session(client, SpyCoach(Store(path=settings_dir), None), lambda _: FakeFocus(), log_path,
                              clock=FakeClock())
    assert session.connect(status_for(game)) is True
    assert "设置文件无法读取" in client.last_log()


# ---------------------------------------------------------------- campaign and identity


def test_player_switch_between_questions_clears_history_and_alerts(tmp_path):
    ctx = make(tmp_path, countries={"GER": country_text(THREE_ALERTS), "FRA": country_text(NO_ALERTS_TEXT)},
               polls=["第一问", "第二问"])
    ctx.session.step()
    ctx.state["player"] = "FRA"
    ctx.session.step()
    shown = ctx.client.last_log()
    assert "你：第一问" not in shown
    assert "你：第二问" in shown
    assert "燃料库存" not in ctx.client.all_text()


def test_reconnect_resets_history_and_coach_even_for_same_tag(tmp_path):
    ctx = make(tmp_path, polls=["旧问题"])
    ctx.session.step()
    resets = ctx.coach.resets
    assert ctx.session.connect(status_for(ctx.game)) is True
    assert ctx.coach.resets > resets
    assert "你：旧问题" not in ctx.client.last_log()


def test_marker_change_within_one_tick_leaks_nothing(tmp_path):
    ctx = make(tmp_path, polls=["第一问"])
    ctx.session.step()
    ctx.log_path.write_text(SINGLE + MULTI, encoding="utf-8")
    ask(ctx, "第二问")
    shown = ctx.client.last_log()
    assert "你：第一问" not in shown
    assert "你：第二问" in shown


def test_pid_change_after_model_aborts_then_reconnect_accepts_next_question(tmp_path):
    def model():
        ctx.state["pid"] = 43
        return model_reply(("fuel", "advice", "旧局回答"))

    ctx = make(tmp_path, profile=True, model=model, polls=["旧问题"])
    with pytest.raises(runtime.Disconnected):
        ctx.session.step()
    assert "旧局回答" not in ctx.client.all_text()
    assert ctx.coach.resets >= 1
    assert ctx.session.connect(status_for(ctx.game, pid=43)) is True
    ctx.coach.send = lambda *a: model_reply(("fuel", "advice", "新回答"))
    ask(ctx, "新问题")
    shown = ctx.client.last_log()
    assert "你：新问题" in shown and "新回答" in shown
    assert "你：旧问题" not in shown and "旧局回答" not in shown


def test_pid_change_before_send_aborts_without_writes(tmp_path):
    ctx = make(tmp_path, profile=True, model=model_reply(("fuel", "advice", "不该出现")))
    ctx.state["pid"] = 43
    before = ctx.client.count("loc.set")
    ctx.client.polls.append("问题")
    with pytest.raises(runtime.Disconnected):
        ctx.session.step()
    assert ctx.sent == []
    assert ctx.client.count("loc.set") == before


def test_pid_change_on_timer_aborts_without_title_writes(tmp_path):
    ctx = make(tmp_path, countries={"GER": country_text(THREE_ALERTS)}, polls=["第一问"])
    ctx.session.step()
    ctx.state["pid"] = 43
    before = ctx.client.count("loc.set")
    ctx.clock.t = 60
    with pytest.raises(runtime.Disconnected):
        ctx.session.step()
    assert ctx.client.count("loc.set") == before


def test_player_lost_after_model_discards_reply(tmp_path):
    def model():
        ctx.state["player"] = pipe_client.ProbeError("data module unavailable")
        return model_reply(("fuel", "advice", "旧局回答"))

    ctx = make(tmp_path, profile=True, model=model, polls=["问题"])
    ctx.session.step()
    assert "旧局回答" not in ctx.client.all_text()
    assert "检测到新的对局" in ctx.client.log_values("AI_ADVISOR_STATUS")[-1]


def test_player_lost_between_questions_clears_history(tmp_path):
    ctx = make(tmp_path, polls=["第一问", "第二问"])
    ctx.session.step()
    ctx.state["player"] = pipe_client.ProbeError("data module unavailable")
    ctx.session.step()
    shown = ctx.client.last_log()
    assert "你：第一问" not in shown
    assert "你：第二问" in shown
    assert [c[1] for c in ctx.client.calls if c[0] == "country"] == ["GER"]


def test_five_alerts_then_timer_change_clears_leftover_more(tmp_path):
    ctx = make(tmp_path, countries={"GER": country_text(FIVE_ALERTS)}, polls=["紧急提示"])
    ctx.session.step()
    assert MORE_HINT in ctx.client.last_log()
    ctx.countries["GER"] = country_text(RESOLVED_TEXT)
    ctx.clock.t = 60
    ctx.session.step()
    ask(ctx, "更多提示")
    assert "没有更多提示" in ctx.client.last_log()


def test_player_disappearing_drops_old_alerts(tmp_path):
    ctx = make(tmp_path, countries={"GER": country_text(THREE_ALERTS)}, polls=["第一问"])
    ctx.session.step()
    ctx.clock.t = 60
    ctx.session.step()
    assert ctx.client.log_values("AI_ADVISOR_TITLE")[-1] == "随军参谋（3）"
    ctx.state["player"] = pipe_client.ProbeError("data module unavailable")
    ctx.clock.t = 120
    ctx.session.step()
    assert ctx.client.log_values("AI_ADVISOR_TITLE")[-1] == "随军参谋"
    ask(ctx, "紧急提示")
    assert UNCHECKED in ctx.client.last_log()
    assert "燃料库存" not in ctx.client.last_log()


def test_alerts_command_clears_more_when_facts_unavailable(tmp_path):
    ctx = make(tmp_path, countries={"GER": country_text(FIVE_ALERTS)}, polls=["紧急提示"])
    ctx.session.step()
    ctx.state["player"] = pipe_client.ProbeError("data module unavailable")
    ask(ctx, "紧急提示")
    assert UNCHECKED in ctx.client.last_log()
    ask(ctx, "更多提示")
    assert "没有更多提示" in ctx.client.last_log()


def test_unchanged_alerts_write_nothing_extra(tmp_path):
    ctx = make(tmp_path, countries={"GER": country_text(THREE_ALERTS)}, polls=["第一问"])
    ctx.session.step()
    ctx.clock.t = 60
    ctx.session.step()
    titles = len(ctx.client.log_values("AI_ADVISOR_TITLE"))
    statuses = len(ctx.client.log_values("AI_ADVISOR_STATUS"))
    ctx.clock.t = 120
    ctx.session.step()
    assert len(ctx.client.log_values("AI_ADVISOR_TITLE")) == titles
    assert len(ctx.client.log_values("AI_ADVISOR_STATUS")) == statuses


def test_focus_answer_bypasses_model_and_shows_local_line(tmp_path):
    ctx = make(tmp_path, focus=FakeFocus([("focus", "下一步：测试")]), profile=True,
               model=model_reply(("fuel", "advice", "不该出现")), polls=["国策怎么走"])
    ctx.session.step()
    assert ctx.sent == [] and ctx.coach.asks == 0
    assert "下一步" in ctx.client.last_log()


def test_real_focus_index_open_focus_question_routes_to_veteran_coach(tmp_path):
    ctx = make(tmp_path, profile=True, model=model_reply(("focus", "advice", "先走莱茵兰再补工业")),
               polls=["德国开局国策怎么走"])
    ctx.session.focus = FocusIndex(ctx.game)
    ctx.session.step()
    assert len(ctx.sent) == 1 and ctx.coach.asks == 1
    assert "莱茵兰" in ctx.client.last_log()


def test_open_template_and_early_war_questions_send_full_own_snapshot(tmp_path):
    country = country_text(
        "stability=0.7 war_support=0.3 politics={political_power=50 ideas={partial_economic_mobilisation}} "
        "units={division={organisation=25 army_current_supply_ratio=0.5 max_supply=1}} "
        "fuel_status={fuel=80 max_fuel=100} production={military_lines={active_factories=20 requested_factories=20}}")
    ctx = make(tmp_path, profile=True, countries={"GER": country},
               model=model_reply(("army", "advice", "推荐36年早战荷兰"), ("organisation", "advice", "主力9步1炮配工兵")),
               polls=["现在应该早战荷兰吗", "步兵师怎么配编制"])
    ctx.session.step()
    summary = json.loads(ctx.sent[0][-1]["content"])["本国摘要"]
    assert summary["divisions"] == 1 and summary["active_mil"] == 20 and summary["active_laws"] == ["部分动员"]
    assert "36年早战荷兰" in ctx.client.last_log()
    ctx.session.step()
    assert len(ctx.sent) == 2 and "9步1炮" in ctx.client.last_log()


def test_focus_local_answer_with_configured_key_is_refused(tmp_path):
    key = "opaque$token[foo]"
    store_path = tmp_path / "settings.json"
    store_path.write_text(json.dumps({"endpoint": "http://127.0.0.1:9/v1", "model": "m", "credential": True}),
                          encoding="utf-8")
    raw = "国策 " + key + " 怎么走"
    ctx = make(tmp_path, settings_text=store_path.read_text(encoding="utf-8"), vault=FakeVault(key),
               focus=FakeFocus([("focus", "下一步：测试")]), polls=[raw])
    ctx.session.step()
    everything = ctx.client.all_text()
    assert key not in everything
    assert "下一步" not in everything
    assert PRIVATE_STATUS in ctx.client.log_values("AI_ADVISOR_STATUS")[-1]
    assert not {"country", "player"} & ctx.client.commands()


def test_connect_rejects_malformed_status_fields(tmp_path):
    ctx = make(tmp_path)
    assert ctx.session.connect(status_for(ctx.game, pid="42")) is False
    assert ctx.session.connect(status_for(ctx.game, pid=0)) is False
    assert ctx.session.connect(status_for(ctx.game, modules=[])) is False
    assert ctx.session.connect(status_for(ctx.game, exe=None)) is False
    assert ctx.session.connect(status_for(ctx.game)) is True


def test_unsupported_game_version_is_refused_without_writes(tmp_path):
    ctx = make(tmp_path)
    before = ctx.client.count("loc.set")
    assert ctx.session.connect(status_for(ctx.game, supported=False, present=False)) is False
    assert "不受支持" in ctx.session.hint and "1.20.2.1.0f3f" in ctx.session.hint
    assert ctx.client.count("loc.set") == before


def test_focus_exception_with_configured_key_is_refused_without_echo(tmp_path):
    key = "opaque$token[foo]"
    store_path = tmp_path / "settings.json"
    store_path.write_text(json.dumps({"endpoint": "http://127.0.0.1:9/v1", "model": "m", "credential": True}),
                          encoding="utf-8")
    raw = "国策 " + key + " 怎么走"
    ctx = make(tmp_path, settings_text=store_path.read_text(encoding="utf-8"), vault=FakeVault(key),
               focus=FakeFocus(error=RuntimeError("boom")), polls=[raw])
    ctx.session.step()
    assert key not in ctx.client.all_text()
    assert PRIVATE_STATUS in ctx.client.log_values("AI_ADVISOR_STATUS")[-1]


def test_local_metric_lookup_answers_without_any_model_call(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": country_text("command_power=22")},
               model=model_reply(("fuel", "advice", "不该出现")), polls=["现在指挥点有多少？"])
    ctx.session.step()
    assert ctx.sent == []
    assert "指挥点数22" in ctx.client.last_log()


def test_metric_follow_up_sends_current_full_snapshot(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": country_text("command_power=22")},
               model=model_reply(("supply", "advice", "先补充指挥点")), polls=["现在指挥点有多少？"])
    ctx.session.step()
    ctx.countries["GER"] = country_text("command_power=33 manpower=500")
    ask(ctx, "为什么？")
    assert len(ctx.sent) == 1
    assert json.loads(ctx.sent[0][-1]["content"])["本国摘要"] == {"tag": "GER", "command_power": 33, "manpower": 500}


def test_fuel_question_stays_model_eligible(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": country_text("fuel_status={fuel=10 max_fuel=100}")},
               model=model_reply(("fuel", "advice", "先暂停非必要演习")), polls=["燃料用得太快该怎么办"])
    ctx.session.step()
    assert len(ctx.sent) == 1
    assert "先暂停非必要演习" in ctx.client.last_log()


def test_accepted_focus_answer_resets_coach_context(tmp_path):
    ctx = make(tmp_path, focus=FakeFocus([("focus", "下一步：推进 GER_demo")]), profile=True,
               model=model_reply(("supply", "advice", "先检查补给")), polls=["国策怎么走"])
    before = ctx.coach.resets
    ctx.session.step()
    assert ctx.sent == []
    assert ctx.coach.resets > before


def test_log_replaced_at_same_marker_resets_session(tmp_path):
    ctx = make(tmp_path, log=SINGLE + "some extra")
    ask(ctx, "第一问")
    assert "你：第一问" in ctx.client.last_log()
    replacement = tmp_path / "replacement.log"
    replacement.write_text(SINGLE + "something else", encoding="utf-8")
    replacement.replace(ctx.log_path)
    ask(ctx, "第二问")
    assert "第一问" not in ctx.client.last_log()
    assert "你：第二问" in ctx.client.last_log()


def test_truncated_log_at_same_marker_resets_session(tmp_path):
    ctx = make(tmp_path, log=SINGLE + "some extra")
    ask(ctx, "第一问")
    ctx.log_path.write_text(SINGLE, encoding="utf-8")
    ask(ctx, "第二问")
    assert "第一问" not in ctx.client.last_log()
    assert "你：第二问" in ctx.client.last_log()


def test_ordinary_log_append_keeps_session(tmp_path):
    ctx = make(tmp_path, log=SINGLE)
    ask(ctx, "第一问")
    assert runtime.ROUND_SEPARATOR not in ctx.client.last_log()
    ctx.log_path.write_text(SINGLE + "more output\n", encoding="utf-8")
    ask(ctx, "第二问")
    shown = ctx.client.last_log()
    assert "你：第一问" in shown
    assert "你：第二问" in shown
    assert shown.count(runtime.ROUND_SEPARATOR) == 1
    assert shown.index("你：第二问") < shown.index(runtime.ROUND_SEPARATOR) < shown.index("你：第一问")


def test_collect_icons_oserror_falls_back_to_no_icons(tmp_path, monkeypatch):
    def broken(game_dir):
        raise OSError("gone")

    monkeypatch.setattr(runtime, "_collect_icons", broken)
    ctx = make(tmp_path)
    assert ctx.session.icons == {}
    ask(ctx, "问题")
    assert "你：问题" in ctx.client.last_log()


def test_alert_from_prior_tag_is_not_disclosed(tmp_path):
    ctx = make(tmp_path, countries={"GER": country_text(THREE_ALERTS), "FRA": country_text(NO_ALERTS_TEXT)},
               polls=["第一问"])
    ctx.session.step()
    ctx.clock.t = 60
    ctx.session.step()
    assert "随军参谋（3）" in ctx.client.log_values("AI_ADVISOR_TITLE")
    ctx.state["player"] = "FRA"
    ask(ctx, "紧急提示")
    last = ctx.client.last_log()
    assert "燃料" not in last
    assert "现在没有紧急提示" in last


def test_timer_losing_tag_pauses_background_checks(tmp_path):
    ctx = make(tmp_path, polls=["第一问"])
    ctx.session.step()
    ctx.state["player"] = pipe_client.ProbeError("data module unavailable")
    ctx.clock.t = 60
    ctx.session.step()
    before = ctx.client.count("country")
    ctx.state["player"] = "GER"
    ctx.clock.t = 120
    ctx.session.step()
    ctx.clock.t = 180
    ctx.session.step()
    assert ctx.client.count("country") == before


def test_timer_tag_change_pauses_checks_until_next_question(tmp_path):
    ctx = make(tmp_path, countries={"GER": country_text(THREE_ALERTS), "FRA": country_text(NO_ALERTS_TEXT)},
               polls=["第一问"])
    ctx.session.step()
    ctx.state["player"] = "FRA"
    ctx.clock.t = 60
    ctx.session.step()
    count = ctx.client.count("country")
    ctx.clock.t = 120
    ctx.session.step()
    assert ctx.client.count("country") == count


def test_no_country_read_without_tag(tmp_path):
    ctx = make(tmp_path, player=pipe_client.ProbeError("data module unavailable"), polls=["问题"])
    ctx.session.step()
    assert "country" not in ctx.client.commands()
    assert "你：问题" in ctx.client.last_log()


def test_log_scan_is_cached_by_stat(tmp_path, monkeypatch):
    scans = {"n": 0}
    original = runtime._scan_log

    def counting(path):
        scans["n"] += 1
        return original(path)

    monkeypatch.setattr(runtime, "_scan_log", counting)
    ctx = make(tmp_path)
    baseline = scans["n"]
    for step in range(5):
        ctx.clock.t = step + 1
        ctx.session.step()
    assert scans["n"] == baseline
    ctx.log_path.write_text(SINGLE + MULTI, encoding="utf-8")
    ctx.clock.t = 10
    ctx.session.step()
    assert scans["n"] == baseline + 1


# ---------------------------------------------------------------- restricted modes


def test_mp_warning_is_shown_once_not_per_round(tmp_path):
    ctx = make(tmp_path, log=MULTI, polls=["一", "二", "三"])
    assert ctx.client.last_log().count(RESTRICTED) == 1
    for _ in range(3):
        ctx.session.step()
    text = ctx.client.last_log()
    assert text.count(RESTRICTED) == 1
    assert text.count("你：") == 3
    assert text.count(OFFLINE) == 1


def test_unknown_mode_warns_and_still_reads_own_country(tmp_path):
    ctx = make(tmp_path, log="", polls=["问题"])
    ctx.session.step()
    assert RESTRICTED in ctx.client.last_log()
    assert [c[1] for c in ctx.client.calls if c[0] == "country"] == ["GER"]


# ---------------------------------------------------------------- alerts


def test_more_than_four_alerts_show_three_then_remainder_on_request(tmp_path):
    ctx = make(tmp_path, countries={"GER": country_text(FIVE_ALERTS)}, polls=["紧急提示"])
    ctx.session.step()
    shown = ctx.client.last_log()
    round_lines = shown.split("你：紧急提示\\n", 1)[1].split("\\n")
    assert len(round_lines) == 4
    assert round_lines[-1].endswith(MORE_HINT)
    assert "空闲科研槽" not in shown
    ask(ctx, "更多提示")
    newest = ctx.client.last_log().split("你：更多提示\\n", 1)[1].split("你：", 1)[0]
    assert "空闲科研槽" in newest
    assert "国策天数" in newest
    assert "投降进度" not in newest


def test_alert_list_without_facts_says_unchecked(tmp_path):
    ctx = make(tmp_path, player=pipe_client.ProbeError("data module unavailable"), polls=["紧急提示"])
    ctx.session.step()
    assert UNCHECKED in ctx.client.last_log()
    assert "现在没有紧急提示" not in ctx.client.last_log()


def test_alert_bubble_shows_active_alert_and_clears_when_resolved(tmp_path):
    ctx = make(tmp_path, countries={"GER": country_text(THREE_ALERTS)}, polls=["第一问"])
    assert ctx.client.log_values("AI_ADVISOR_ALERT")[-1] == ""
    ctx.session.step()
    ctx.clock.t = 10
    ctx.session.step()
    bubble = ctx.client.log_values("AI_ADVISOR_ALERT")[-1]
    assert "【紧急1/3】" in bubble and "投降进度" in bubble
    ctx.countries["GER"] = country_text(RESOLVED_TEXT)
    ctx.clock.t = 15
    ctx.session.step()
    assert ctx.client.log_values("AI_ADVISOR_ALERT")[-1] == ""


def test_enriched_country_details_and_structured_reply_formatting(tmp_path):
    rich = country_text(
        'production={'
        ' military_lines={ archetype=infantry_equipment active_factories=6 requested_factories=8 '
        '   factory_efficiencies={ 50 50 50 50 50 50 } daily_output=42 resources={ { resource=steel need=2 } } }'
        ' naval_lines={ equipment={ type=ship_hull_submarine_2 } active_factories=4 requested_factories=4 }'
        ' naval_lines={ archetype=convoy active_factories=2 requested_factories=2 }'
        ' general_lines={ building={ type=industrial_complex active_factories=15 } building={ type=arms_factory active_factories=0 } }'
        ' equipments={ equipment={ archetype=infantry_equipment amount=100 shortage=800 net_daily=30 } }'
        '} '
        'research_slot=2 technology={ slots={ basic_machine_tools={ progress=0.45 } empty={} } } '
        'units={ division={ id=1 name="secret custom name" regiments={ infantry={} infantry={} artillery={} } support={ engineer={} } } }'
    )
    reply_json = json.dumps({"lines": [
        {"icon": "army", "kind": "advice", "text": "结论：船坞分配偏散，优先补潜艇"},
        {"icon": "civ_factory", "kind": "advice", "text": "1. 潜艇提到6坞"},
        {"icon": "mil_factory", "kind": "advice", "text": "2. 步枪补齐2个军工"},
    ]}, ensure_ascii=False)
    ctx = make(tmp_path, profile=True, countries={"GER": rich}, model=reply_json)
    ask(ctx, "我现在船坞和军工分配合理吗")
    sent = json.loads(ctx.sent[-1][-1]["content"])["本国摘要"]
    assert any("潜艇" in s and "4坞" in s for s in sent["naval_lines"])
    assert any("运输船" in s and "2坞" in s for s in sent["naval_lines"])
    assert any("步兵装备" in s and "6/8厂" in s for s in sent["mil_lines"])
    assert any("民用工厂" in s and "15厂" in s for s in sent["construction_queue"])
    assert any("basic_machine_tools" in s and "45%" in s for s in sent["active_research"])
    assert any("步兵装备" in s and "缺800" in s for s in sent["equipment_stock"])
    assert any("步×2" in s and "1师" in s for s in sent["army_composition"])
    assert "secret custom name" not in str(sent)
    shown = ctx.client.last_log()
    assert "§Y结论：§!船坞分配偏散" in shown
    assert "\\n\\n" in shown and "§Y1.§! 潜艇提到6坞" in shown


def test_llm_first_mode_routes_directly_to_llm_with_local_intel_and_offline_fallback(tmp_path):
    rich = country_text(
        'command_power=35 production={'
        ' military_lines={ archetype=infantry_equipment active_factories=5 requested_factories=5 factory_efficiencies={ 60 60 60 60 60 } }'
        '}'
    )
    reply_json = json.dumps({"lines": [
        {"icon": "army", "kind": "advice", "text": "结论：先走完莱茵兰再接工业线"},
        {"icon": "mil_factory", "kind": "advice", "text": "1. 步兵装备保持5厂即可"},
    ]}, ensure_ascii=False)
    fake_focus = FakeFocus([("focus", "前置：重进莱茵兰，耗时70天"), ("army", "未找到该师")])
    ctx = make(tmp_path, profile=True, countries={"GER": rich}, focus=fake_focus, model=reply_json)
    ctx.session.llm_first = True

    # Focus-matching and line-listing questions go straight to LLM; a direct metric stays local.
    for q in ("吞并奥地利怎么走", "生产线效率"):
        ask(ctx, q)
    assert ctx.coach.asks == 2
    sent_focus = json.loads(ctx.sent[0][-1]["content"])["本国摘要"]
    assert "前置：重进莱茵兰，耗时70天" in sent_focus.get("local_intel", [])
    assert not any("未找到" in s for s in sent_focus.get("local_intel", []))
    sent_line = json.loads(ctx.sent[1][-1]["content"])["本国摘要"]
    assert any("效率60%" in s for s in sent_line.get("local_intel", []))
    assert "§Y结论：§!先走完莱茵兰再接工业线" in ctx.client.last_log()
    ask(ctx, "指挥点有多少")
    assert ctx.coach.asks == 2 and "指挥点数35" in ctx.client.last_log()

    # Offline (no profile): falls back cleanly to local rules.
    offline = make(tmp_path / "offline", profile=False, countries={"GER": rich},
                   focus=FakeFocus([("focus", "前置：重进莱茵兰")]))
    offline.session.llm_first = True
    ask(offline, "吞并奥地利怎么走")
    assert offline.coach.asks == 0
    assert "前置:重进莱茵兰" in offline.client.last_log()


def test_auto_alerts_and_llm_first_persist_across_connect_and_refresh(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": country_text(THREE_ALERTS)})
    ctx.session.auto_alerts = True
    ctx.session.llm_first = True
    assert ctx.session.connect(status_for(ctx.game, pid=42)) is True
    assert ctx.session.auto_alerts is True and ctx.session.llm_first is True
    ctx.session._refresh(("single", 99, 0), "GER")
    assert ctx.session.auto_alerts is True and ctx.session.llm_first is True


def test_alert_list_refreshes_on_request(tmp_path):
    ctx = make(tmp_path, countries={"GER": country_text(NO_ALERTS_TEXT)})
    ctx.countries["GER"] = country_text("fuel_status={fuel=10 max_fuel=100}")
    ask(ctx, "紧急提示")
    assert "燃料库存10%" in ctx.client.last_log()


def test_all_alerts_resolved_clears_status(tmp_path):
    ctx = make(tmp_path, countries={"GER": country_text(THREE_ALERTS)}, polls=["第一问"])
    ctx.session.step()
    ctx.clock.t = 60
    ctx.session.step()
    assert "随军参谋（" in ctx.client.log_values("AI_ADVISOR_TITLE")[-1]
    ctx.countries["GER"] = country_text(RESOLVED_TEXT)
    ctx.clock.t = 120
    ctx.session.step()
    assert ctx.client.log_values("AI_ADVISOR_TITLE")[-1] == "随军参谋"
    assert "紧急提示已全部解除" in ctx.client.log_values("AI_ADVISOR_STATUS")[-1]


def test_alert_checks_never_call_the_model(tmp_path):
    ctx = make(tmp_path, profile=True, model=model_reply(("fuel", "advice", "先补充燃料")), polls=["第一问"])
    ctx.session.step()
    asks = ctx.coach.asks
    sent = len(ctx.sent)
    ctx.clock.t = 60
    ctx.session.step()
    assert ctx.coach.asks == asks and len(ctx.sent) == sent


# ---------------------------------------------------------------- focus and commands


def test_focus_error_returns_local_unknown_without_model(tmp_path):
    ctx = make(tmp_path, focus=FakeFocus(error=RuntimeError("boom")), profile=True,
               model=model_reply(("fuel", "advice", "不该出现")), polls=["国策怎么走"])
    ctx.session.step()
    assert ctx.sent == [] and ctx.coach.asks == 0
    assert "不该出现" not in ctx.client.all_text()
    assert "本地没有查到" in ctx.client.last_log()


def test_clear_command_clears_history_without_model(tmp_path):
    ctx = make(tmp_path, profile=True, model=model_reply(("fuel", "advice", "旧回答")), polls=["旧问题", "清空对话"])
    ctx.session.step()
    asks = ctx.coach.asks
    ctx.session.step()
    assert ctx.coach.asks == asks and ctx.coach.resets >= 1
    assert "你：旧问题" not in ctx.client.last_log()


def test_history_keeps_four_rounds_newest_first(tmp_path):
    n = runtime.HISTORY_ROUNDS
    ctx = make(tmp_path, polls=[f"Q{i:02d}" for i in range(1, n + 2)])
    for _ in range(n + 1):
        ctx.session.step()
    text = ctx.client.last_log()
    assert "你：Q01" not in text
    assert text.index(f"你：Q{n + 1:02d}") < text.index(f"你：Q{n:02d}") < text.index("你：Q02")


def test_model_answer_is_sanitized_and_grounded(tmp_path):
    ctx = make(tmp_path, profile=True, model=model_reply(("fuel", "advice", "先补充$燃料[]再进攻")), polls=["为什么打不动？"])
    ctx.session.step()
    text = ctx.client.last_log()
    assert "先补充燃料再进攻" in text
    assert "$" not in text and "[" not in text


def test_coach_error_is_generic_and_panel_stays_usable(tmp_path):
    ctx = make(tmp_path, polls=["问题", "下一个"])

    def broken(question, facts, local):
        raise RuntimeError("sk-secret-token")

    ctx.session.coach.ask = broken
    ctx.session.step()
    assert "sk-secret-token" not in ctx.client.all_text()
    assert "这次没有得到回答" in ctx.client.last_log()
    ctx.session.step()


def test_empty_poll_is_a_noop_and_timeout_shows_hint(tmp_path):
    ctx = make(tmp_path, polls=[pipe_client.ProbeError("empty"), pipe_client.ProbeError("timeout")])
    ctx.session.step()
    assert "loc.set" not in {c[0] for c in ctx.client.calls[-1:]}
    ctx.session.step()
    assert "插件没有响应" in ctx.client.log_values("AI_ADVISOR_STATUS")[-1]


def test_pipe_loss_and_os_error_raise_disconnected(tmp_path):
    ctx = make(tmp_path, polls=[pipe_client.ProbeError("pipe unavailable (error 2)")])
    with pytest.raises(runtime.Disconnected):
        ctx.session.step()
    ctx2 = make(tmp_path / "b", polls=[OSError("gone")])
    with pytest.raises(runtime.Disconnected):
        ctx2.session.step()


def test_only_allowed_commands_and_keys(tmp_path):
    ctx = make(tmp_path, polls=["问题"])
    ctx.session.step()
    assert ctx.client.commands() <= ALLOWED_CMDS
    assert {c[1] for c in ctx.client.calls if c[0] == "loc.set"} <= ALLOWED_KEYS
    assert [c[1] for c in ctx.client.calls if c[0] == "country"] == ["GER"]


# ---------------------------------------------------------------- run loop


def test_run_quiet_retry_before_game_then_connect_then_exit_on_loss(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(modinstall, "documents_dir", lambda: tmp_path / "docs")
    game = game_dir(tmp_path)
    log = tmp_path / "docs" / "Paradox Interactive" / "Hearts of Iron IV" / "logs"
    log.mkdir(parents=True)
    (log / "game.log").write_text(SINGLE, encoding="utf-8")
    script = [pipe_client.ProbeError("pipe unavailable (error 2)")] * 3
    script += [status_for(game)]
    running = {"checks": 0}
    sleeps = []

    def fake_status_answer(cmd, *args):
        if cmd == "status":
            item = script.pop(0) if script else pipe_client.ProbeError("pipe unavailable (error 2)")
            if isinstance(item, Exception):
                raise item
            return json.dumps(item)
        if cmd == "loc.hex":
            return (("补给测试" if args[0] == KEY else "A£B§C\\nD")).encode("utf-8").hex()
        if cmd == "loc.set":
            return ""
        if cmd == "submit.poll":
            raise pipe_client.ProbeError("pipe unavailable (error 2)")
        raise pipe_client.ProbeError("empty")

    class RunClient:
        def __init__(self, transport):
            self.transport = transport

        def call(self, cmd, *args):
            return fake_status_answer(cmd, *args)

    def fake_game_running(list_processes=None):
        running["checks"] += 1
        return False

    def fake_sleep(seconds):
        sleeps.append(seconds)
        assert len(sleeps) < 200

    monkeypatch.setattr(runtime.pipe_client, "Client", RunClient)
    monkeypatch.setattr(runtime.pipe_client, "PipeTransport", lambda *a, **k: None)
    monkeypatch.setattr(modinstall, "game_running", fake_game_running)
    monkeypatch.setattr(runtime.time, "sleep", fake_sleep)
    assert runtime.run() == 0
    out = capsys.readouterr().out
    assert "已连接游戏" in out
    assert running["checks"] == 1
    assert out.count("等待游戏启动") == 1


def test_run_never_calls_game_running_before_game_seen(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(modinstall, "documents_dir", lambda: tmp_path / "docs")
    calls = {"n": 0}
    attempts = {"n": 0}

    class Down:
        def __init__(self, transport):
            pass

        def call(self, cmd, *args):
            attempts["n"] += 1
            if attempts["n"] > 5:
                raise KeyboardInterrupt
            raise pipe_client.ProbeError("pipe unavailable (error 2)")

    def tasklist(list_processes=None):
        calls["n"] += 1
        return False

    monkeypatch.setattr(runtime.pipe_client, "Client", Down)
    monkeypatch.setattr(runtime.pipe_client, "PipeTransport", lambda *a, **k: None)
    monkeypatch.setattr(modinstall, "game_running", tasklist)
    monkeypatch.setattr(runtime.time, "sleep", lambda s: None)
    assert runtime.run() == 0
    assert calls["n"] == 0
    assert "等待游戏启动" in capsys.readouterr().out


def test_non_dict_status_is_ignored_and_not_seen(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(modinstall, "documents_dir", lambda: tmp_path / "docs")
    attempts = {"n": 0}

    class Odd:
        def __init__(self, transport):
            pass

        def call(self, cmd, *args):
            attempts["n"] += 1
            if attempts["n"] > 3:
                raise KeyboardInterrupt
            return "[1, 2]"

    monkeypatch.setattr(runtime.pipe_client, "Client", Odd)
    monkeypatch.setattr(runtime.pipe_client, "PipeTransport", lambda *a, **k: None)
    monkeypatch.setattr(modinstall, "game_running", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no")))
    monkeypatch.setattr(runtime.time, "sleep", lambda s: None)
    assert runtime.run() == 0


# ---------------------------------------------------------------- launcher


def run_module(*args):
    return subprocess.run([sys.executable, "-m", "advisor", *args], cwd=str(ROOT), capture_output=True,
                          text=True, encoding="utf-8", timeout=120)


def test_help_is_portable_and_exits_zero():
    result = run_module("--help")
    assert result.returncode == 0
    assert "--settings" in result.stdout


def test_check_imports_runtime_and_settings_without_game():
    result = run_module("--check")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "随军参谋 0.4.2 OK" in result.stdout


def test_check_fails_when_setup_page_is_missing(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(entry, "SETUP_PAGE", tmp_path / "missing.html")
    assert entry.main(["--check"]) == 1


def test_web_settings_failure_is_sanitized(monkeypatch, capsys):
    from advisor import settings
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(settings, "configure", lambda store: (_ for _ in ()).throw(ModelError("config")))
    assert entry.main(["--web-settings"]) == 1
    out = capsys.readouterr().out
    assert "请检查接口地址" in out
    assert "Traceback" not in out


def test_windows_console_is_set_to_utf8(monkeypatch, capsys):
    calls = []

    class Stream:
        def __init__(self):
            self.buffer = []

        def reconfigure(self, **kwargs):
            calls.append(kwargs)

        def write(self, text):
            self.buffer.append(text)
            return len(text)

        def flush(self):
            pass

    stdout, stderr = Stream(), Stream()
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)
    monkeypatch.setattr(sys, "platform", "win32")
    assert entry.main(["--help"]) == 0
    assert calls and all(c.get("encoding") == "utf-8" for c in calls)


def test_fuel_question_sends_full_own_snapshot_from_populated_country(tmp_path):
    country = country_text(
        "fuel_status={fuel=10 max_fuel=100} manpower=3000 command_power=25 equipment_deficit=18 "
        "research_slot=2 research={ empty={ } } "
        "production={ military_lines={ active_factories=2 requested_factories=3 } }")
    ctx = make(tmp_path, profile=True, countries={"GER": country},
               model=model_reply(("fuel", "advice", "先暂停非必要演习")), polls=["燃料用得太快该怎么办"])
    ctx.session.step()
    summary = json.loads(ctx.sent[0][-1]["content"])["本国摘要"]
    assert summary["tag"] == "GER" and summary["fuel_pct"] == 10 and summary["manpower"] == 3000 and summary["active_mil"] == 2


# ---------------------------------------------------------------- task 4 integration


class FakeFrame:
    def __init__(self, rows, valid=True):
        self.rows, self._valid, self.hwnd, self.expires = rows, valid, 1, 0
        self.epoch, self.reads = id(self), 0

    def valid(self):
        return self._valid

    def read(self):
        self.reads += 1
        return self.rows if self._valid else []

    def crop(self, box):
        return b"\x89PNG-fake"


class FakeCapture:
    def __init__(self, frames=()):
        self.frames = list(frames)
        self.takes = self.resets = self.entered = self.exited = 0

    def ticket(self):
        return self.frames[0].epoch if self.frames else None

    def __enter__(self):
        self.entered += 1
        return self

    def __exit__(self, *exc):
        self.exited += 1

    def take(self):
        self.takes += 1
        return self.frames.pop(0) if self.frames else None

    def reset(self):
        self.resets += 1


def has_image(messages):
    return any(isinstance(message["content"], list) for message in messages)


def battle_rows(modifier, percent):
    return [[Word("我方进攻修正", (10, 0, 200, 20))], [Word(modifier, (10, 30, 200, 20))],
            [Word(percent, (10, 60, 60, 20))]]


class VisionFrame(FakeFrame):
    def __init__(self, rows, valid=True, on_crop=None, on_read=None):
        super().__init__(rows, valid)
        self.on_crop, self.on_read = on_crop, on_read

    def read(self):
        if self.on_read:
            self.on_read()
        return super().read()

    def crop(self, box):
        if self.on_crop:
            self.on_crop()
        return _png(bytes([0, 0, 0, 255] * (20 * 10)), 20, 10, mono=True)


LOOPBACK = "http://127.0.0.1:9/v1"


def vision_settings(enabled=True, web=False):
    data = {"endpoint": LOOPBACK, "model": "main", "web": web}
    if enabled:
        data["vision"] = {"endpoint": LOOPBACK, "model": "vl"}
    return json.dumps(data)


def visible_ctx(tmp_path, *, settings=None, frame=None, log=SINGLE, countries=None):
    ctx = make(tmp_path, settings_text=settings or vision_settings(), model="-30%",
               countries=countries or {"GER": "command_power=9"}, log=log)
    ctx.session.supported = True
    arm(ctx, FakeCapture([frame] if frame else []))
    return ctx


def vision_calls(ctx):
    return [call for call in ctx.sent if has_image(call)]


def test_consented_ambiguous_token_sends_exactly_one_crop(tmp_path):
    ctx = visible_ctx(tmp_path, frame=VisionFrame(battle_rows("渡河", "-3O%")))
    ask(ctx, "这场为什么打不动")
    assert len(vision_calls(ctx)) == 1 and "请核对" in ctx.client.last_log()


def test_disabled_vision_sends_no_crop_and_no_battle(tmp_path):
    ctx = visible_ctx(tmp_path, settings=vision_settings(enabled=False), frame=VisionFrame(battle_rows("渡河", "-3O%")))
    ask(ctx, "这场为什么打不动")
    assert not ctx.sent and "Alt+C" in ctx.client.last_log()


def test_revoking_consent_during_the_crop_sends_nothing(tmp_path):
    path = tmp_path / "settings.json"

    def revoke():
        data = json.loads(path.read_text(encoding="utf-8"))
        data.pop("vision")
        path.write_text(json.dumps(data), encoding="utf-8")

    ctx = visible_ctx(tmp_path, frame=VisionFrame(battle_rows("渡河", "-3O%"), on_crop=revoke))
    ask(ctx, "这场为什么打不动")
    assert not vision_calls(ctx) and "本场" not in ctx.client.last_log()


def test_player_change_during_the_read_sends_nothing(tmp_path):
    ctx = visible_ctx(tmp_path, frame=None)
    arm(ctx, FakeCapture([VisionFrame(battle_rows("渡河", "-3O%"),
                                                   on_read=lambda: ctx.state.update(player="FRA"))]))
    ask(ctx, "这场为什么打不动")
    assert not vision_calls(ctx) and "本场" not in ctx.client.last_log()


def test_missing_mode_or_player_takes_no_frame(tmp_path):
    ctx = visible_ctx(tmp_path, frame=VisionFrame(battle_rows("渡河", "-3O%")), log="")
    ask(ctx, "这场为什么打不动")
    assert ctx.session.capture is None and not ctx.sent
    ctx = visible_ctx(tmp_path / "no-tag", countries={"GER": ""}, frame=VisionFrame(battle_rows("渡河", "-3O%")))
    ask(ctx, "这场为什么打不动")
    assert not vision_calls(ctx) and "Alt+C" in ctx.client.last_log()


def test_construction_usage_is_a_local_reading(tmp_path):
    ctx = make(tmp_path, profile=True, polls=["建造在用多少"],
               countries={"GER": "production={ general_lines={ building={ active_factories=3 } } }"})
    ctx.session.step()
    assert "建造在用3" in ctx.client.last_log() and not ctx.sent


def write_focus_rules(game):
    focuses, chinese = game / "common/national_focus", game / "localisation/simp_chinese"
    focuses.mkdir(parents=True, exist_ok=True)
    chinese.mkdir(parents=True, exist_ok=True)
    (focuses / "test.txt").write_text("focus_tree = { focus = { id = GER_a cost = 1 } "
                                      "focus = { id = GER_b cost = 1 prerequisite = { focus = GER_a } } }",
                                      encoding="utf-8-sig")
    (chinese / "test.yml").write_text('l_simp_chinese:\n GER_a:0 "甲国策"\n GER_b:0 "乙国策"\n', encoding="utf-8-sig")


def test_visible_focus_uses_the_real_index_and_only_the_newest_answer_is_shown(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": "focus={ progress=0 }"})
    write_focus_rules(ctx.game)
    ctx.session.focus = FocusIndex(ctx.game)
    ctx.session.supported = True
    arm(ctx, FakeCapture([VisionFrame([[Word("乙国策", (10, 0, 100, 20))],
                                                    [Word("前置国策", (10, 30, 100, 20))]])]))
    ask(ctx, "这个国策为什么点不了")
    assert "甲国策" in " ".join(ctx.session.history[0][1]) and not ctx.sent
    ask(ctx, "完整路线")
    assert "乙国策" in " ".join(ctx.session.history[0][1])
    ctx.countries["GER"] = "focus={ completed=GER_a progress=0 }"
    ask(ctx, "继续")
    newest = " ".join(ctx.session.history[0][1])
    assert "进度变化" in newest and "乙国策" in newest and "甲国策" not in newest and not ctx.sent


def test_focus_with_no_name_gives_the_actionable_step(tmp_path):
    ctx = make(tmp_path, profile=True, polls=["这个国策为什么点不了"])
    ctx.session.focus = FakeFocus()
    ctx.session.supported = True
    arm(ctx, FakeCapture([]))
    ctx.session.step()
    assert "输入国策中文名或编号" in ctx.client.last_log() and not ctx.sent


def test_unsupported_build_never_fetches_references(tmp_path):
    fetched = []
    ctx = make(tmp_path, settings_text=vision_settings(enabled=False, web=True))
    ctx.session.library = Library(fetch=lambda url, timeout: fetched.append(url))
    ask(ctx, "查攻略 渡河")
    assert not fetched and "版本未确认" in ctx.client.last_log() and not ctx.sent


def arm(ctx, capture):
    """A session that already accepted a question in the current campaign, so the capture may open."""
    ctx.session.player = ctx.state["player"]
    ctx.session._accept(ctx.session.player)
    ctx.session.capture = capture
    if capture and not ctx.client.polls:
        ctx.session.step()


def battle_frame(modifier, percent, valid=True):
    return FakeFrame(battle_rows(modifier, percent), valid)


def test_source_request_never_calls_provider(tmp_path):
    ctx = make(tmp_path, profile=True, polls=["现在指挥点有多少？", "出处"],
               countries={"GER": "command_power=9"})
    ctx.session.step()
    ctx.session.step()
    assert not ctx.sent and "本国" in ctx.client.last_log()


def test_source_words_only_match_the_whole_question(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": "command_power=9"})
    ask(ctx, "现在指挥点有多少？")
    ask(ctx, "补给来源怎么查")
    assert "上一条没有可核对的出处" not in ctx.client.last_log()


def test_sources_are_cleared_by_clear_and_campaign_change(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": "command_power=9"})
    ask(ctx, "现在指挥点有多少？")
    ask(ctx, "清空对话")
    ask(ctx, "出处")
    assert "上一条没有可核对的出处" in ctx.client.last_log() and not ctx.sent
    ask(ctx, "现在指挥点有多少？")
    ctx.state["player"] = "FRA"
    ctx.countries["FRA"] = "command_power=3"
    ask(ctx, "出处")
    assert "上一条没有可核对的出处" in ctx.client.last_log()


def test_experience_and_construction_readings_stay_local(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": "experience_status={army_experience=9.999}"})
    ask(ctx, "陆军经验多少")
    assert "9.999" in ctx.client.last_log() and not ctx.sent


def test_manual_battle_report_is_local_and_cites_the_player(tmp_path):
    ctx = make(tmp_path, profile=True)
    ask(ctx, "我方进攻修正：渡河 -30%")
    text = ctx.client.last_log()
    assert "按你描述" in text and "渡河" in text and "-30%" in text and not ctx.sent
    ask(ctx, "出处")
    assert "玩家描述" in ctx.client.last_log() and not ctx.sent


def test_visible_battle_reading_uses_one_frame_and_never_uploads(tmp_path):
    ctx = make(tmp_path, profile=True)
    ctx.session.supported = True
    arm(ctx, FakeCapture([battle_frame("渡河", "-30%")]))
    ask(ctx, "这场为什么打不动")
    assert ctx.session.capture.takes == 1 and not any(has_image(call) for call in ctx.sent)
    assert "渡河" in ctx.client.last_log() and "本场" in ctx.client.last_log()


def test_identical_national_summaries_give_different_answers_per_battle(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": "manpower=500"})
    ctx.session.supported = True
    arm(ctx, FakeCapture([battle_frame("渡河", "-30%"), battle_frame("地形", "-15%")]))
    ask(ctx, "这场为什么打不动")
    first = ctx.client.last_log()
    ctx.session.step()
    ask(ctx, "这场为什么打不动")
    second = ctx.client.last_log()
    assert "本场渡河修正-30%" in first and not any(has_image(call) for call in ctx.sent)
    assert "本场地形修正-15%" in second and second.index("本场地形") < second.index("本场渡河")


@pytest.mark.parametrize("capture", [None, FakeCapture([]), FakeCapture([battle_frame("渡河", "-30%", valid=False)])])
def test_specific_battle_without_evidence_gives_the_concrete_next_step(tmp_path, capture):
    ctx = make(tmp_path, profile=True)
    arm(ctx, capture)
    ask(ctx, "这场为什么打不动")
    text = ctx.client.last_log()
    assert "Alt+C" in text and "进攻修正" in text and not ctx.sent


def test_stale_frame_never_publishes_a_battle_reading(tmp_path):
    ctx = make(tmp_path, profile=True)
    ctx.session.supported = True
    arm(ctx, FakeCapture([battle_frame("渡河", "-30%", valid=False)]))
    ask(ctx, "这场为什么打不动")
    assert "本场" not in ctx.client.last_log() and "Alt+C" in ctx.client.last_log() and not ctx.sent


def test_reference_lookup_needs_the_web_switch_and_fixed_sources(tmp_path):
    pages = {"https://hoi4.paradoxwikis.com/Land_battle":
             "<h1>Land battle</h1><p>River crossing: penalty for attacker and breakthrough.</p>"}
    fetched = []

    def fetch(url, timeout):
        fetched.append(url)
        return pages.get(url)

    off = make(tmp_path / "off", profile=True)
    off.session.supported = True
    off.session.library = Library(fetch=fetch)
    ask(off, "查攻略 渡河")
    assert "联网查询未开启" in off.client.last_log() and not fetched and not off.sent

    settings = json.dumps({"endpoint": "http://127.0.0.1:9/v1", "model": "m", "web": True})
    on = make(tmp_path / "on", settings_text=settings)
    on.session.supported = True
    on.session.library = Library(fetch=fetch)
    ask(on, "查攻略 渡河")
    text = on.client.last_log()
    assert "Wiki陆战" in text and "wiki-land" in text and "渡河会削弱进攻和突破" in text
    assert set(fetched) == {"https://hoi4.paradoxwikis.com/Land_battle",
                            "https://steamcommunity.com/sharedfiles/filedetails/?id=1247063630&l=english"}
    assert not on.sent


def test_capture_opens_only_for_a_supported_build_after_an_accepted_question(tmp_path):
    ctx = make(tmp_path)
    opened = []

    def factory(pid, exe):
        opened.append((pid, exe))
        return FakeCapture()

    ctx.session.capture_factory = factory
    game = ctx.game
    assert ctx.session.connect(status_for(game, supported=True)) is True
    ctx.clock.t += 2
    ctx.session.step()
    assert opened == []
    ask(ctx, "指挥点多少")
    ctx.clock.t += 2
    ctx.session.step()
    assert opened == [(42, str(game / "hoi4.exe"))] and ctx.session.capture.entered == 1
    ctx.session.close()
    assert ctx.session.capture is None and len(opened) == 1


def test_unknown_player_never_arms_the_capture(tmp_path):
    ctx = make(tmp_path)
    opened = []
    ctx.session.capture_factory = lambda pid, exe: opened.append(pid) or FakeCapture()
    assert ctx.session.connect(status_for(ctx.game, supported=True)) is True
    ctx.state["player"] = "bad"
    ask(ctx, "指挥点多少")
    ctx.clock.t += 2
    ctx.session.step()
    assert opened == []


def test_a_log_change_disarms_at_once_and_only_a_new_accepted_question_rearms(tmp_path):
    ctx = make(tmp_path)
    opened = []
    ctx.session.capture_factory = lambda pid, exe: opened.append(pid) or FakeCapture()
    assert ctx.session.connect(status_for(ctx.game, supported=True)) is True
    ask(ctx, "指挥点多少")
    ctx.clock.t += 2
    ctx.session.step()
    capture = ctx.session.capture
    assert capture is not None and capture.eligible is not None and capture.eligible()
    ctx.log_path.write_text(SINGLE + SINGLE, encoding="utf-8")
    assert capture.eligible() is False
    ctx.clock.t += 2
    ctx.session.step()
    assert ctx.session.capture is None
    ctx.session.step()
    assert len(opened) == 1
    ask(ctx, "指挥点多少")
    ctx.clock.t += 2
    ctx.session.step()
    assert len(opened) == 2 and ctx.session.capture is not None


def test_capture_factory_failures_never_break_the_dialogue(tmp_path):
    ctx = make(tmp_path, profile=True)
    attempts = []

    def broken(pid, exe):
        attempts.append(pid)
        raise AttributeError("missing Win32 symbol")

    ctx.session.capture_factory = broken
    ctx.session.supported = True
    ctx.clock.t += 2
    ctx.session.step()
    assert attempts == []
    ask(ctx, "指挥点多少")
    ctx.clock.t += 2
    ctx.session.step()
    assert len(attempts) == 1 and ctx.session.capture is None and ctx.session.connected


def test_reference_lookup_stays_off_while_the_mode_is_unknown(tmp_path):
    fetched = []
    settings = json.dumps({"endpoint": "http://127.0.0.1:9/v1", "model": "m", "web": True})
    ctx = make(tmp_path, settings_text=settings, polls=["查攻略 渡河"])
    ctx.session.library = Library(fetch=lambda url, timeout: fetched.append(url))
    ctx.log_path.write_text("", encoding="utf-8")
    ask(ctx, "查攻略 渡河")
    assert not fetched and not ctx.sent
    assert "未识别" in ctx.client.last_log()


def test_ordinary_mechanism_question_reaches_the_coach_with_web_off(tmp_path):
    ctx = make(tmp_path, profile=True, model=model_reply(("supply", "advice", "先检查补给线")))
    ask(ctx, "补给机制怎么理解")
    assert ctx.sent and "联网查询未开启" not in ctx.client.last_log()


def test_private_text_or_reminders_never_read_the_frame_or_the_web(tmp_path):
    fetched = []
    ctx = make(tmp_path, settings_text=vision_settings(enabled=False, web=True))
    ctx.session.supported = True
    ctx.session.library = Library(fetch=lambda url, timeout: fetched.append(url))
    ask(ctx, "我方进攻修正：渡河 -30%")
    arm(ctx, FakeCapture([battle_frame("渡河", "-30%")]))
    ask(ctx, "查攻略 C:\\Users\\me\\secret.txt")
    assert ctx.session.capture.takes == 0 and not fetched
    assert PRIVATE_STATUS in ctx.client.log_values("AI_ADVISOR_STATUS")[-1]
    ask(ctx, "出处")
    assert "上一条没有可核对的出处" in ctx.client.last_log()
    ask(ctx, "紧急提示")
    assert ctx.session.capture.takes == 0 and not fetched


def test_player_change_during_a_web_lookup_publishes_nothing_stale(tmp_path):
    land = "<h1>Land battle</h1><p>River crossing: penalty for attacker and breakthrough.</p>"
    ctx = make(tmp_path, settings_text=vision_settings(enabled=False, web=True))
    ctx.session.supported = True

    def fetch(url, timeout):
        ctx.state["player"] = "FRA"
        return land if url.endswith("Land_battle") else None

    ctx.session.library = Library(fetch=fetch)
    ask(ctx, "查攻略 渡河")
    assert "渡河会削弱进攻和突破" not in ctx.client.last_log()


def test_named_focus_adds_a_fixed_reference_and_cites_only_what_it_displayed(tmp_path):
    focus_page = "<h1>National focus</h1><p>Only a single focus can be taken at a time.</p>"
    fetched = []

    def fetch(url, timeout):
        fetched.append(url)
        return focus_page if url.endswith("National_focus") else None

    ctx = make(tmp_path, settings_text=vision_settings(enabled=False, web=True),
               countries={"GER": "focus={ progress=0 }"})
    write_focus_rules(ctx.game)
    ctx.session.focus = FocusIndex(ctx.game)
    ctx.session.supported = True
    ctx.session.library = Library(fetch=fetch)
    ask(ctx, "乙国策怎么走")
    text = ctx.client.last_log()
    assert "甲国策" in text and "参考" in text and "同一时间只能进行一项国策" in text and not ctx.sent
    ask(ctx, "出处")
    assert "wiki-focus" in ctx.client.last_log()
    count = len(fetched)
    ask(ctx, "乙国策怎么走")
    assert len(fetched) == count


def test_visible_battle_auto_reference_cites_only_the_displayed_source(tmp_path):
    pages = {
        "https://hoi4.paradoxwikis.com/Land_battle":
            "<h1>Land battle</h1><p>River crossing: penalty for attacker and breakthrough.</p>",
        "https://steamcommunity.com/sharedfiles/filedetails/?id=1247063630&l=english":
            "<p>Be careful if you are crossing rivers.</p>",
    }
    ctx = make(tmp_path, settings_text=vision_settings(enabled=False, web=True), model="2",
               countries={"GER": "command_power=9"})
    ctx.session.supported = True
    ctx.session.library = Library(fetch=lambda url, timeout: pages.get(url))
    arm(ctx, FakeCapture([battle_frame("渡河", "-30%")]))
    ask(ctx, "这场为什么打不动")
    lines = ctx.session.history[0][1]
    assert "工兵支援" in lines[0] and "本场渡河修正-30%" in lines[1]
    assert "渡河会削弱进攻和突破" in lines[2]
    assert not any(has_image(call) for call in ctx.sent)
    ask(ctx, "出处")
    assert "wiki-land" in ctx.client.last_log() and "steam-river" not in ctx.client.last_log()
    ask(ctx, "随便问个问题")
    ask(ctx, "出处")
    assert "上一条没有可核对的出处" in ctx.client.last_log()




def test_stale_frame_after_a_slow_reference_drops_the_route_and_target(tmp_path):
    focus_page = "<h1>National focus</h1><p>Only a single focus can be taken at a time.</p>"
    frame = VisionFrame([[Word("乙国策", (10, 0, 100, 20))], [Word("前置国策", (10, 30, 100, 20))]])

    def fetch(url, timeout):
        frame._valid = False
        return focus_page if url.endswith("National_focus") else None

    ctx = make(tmp_path, settings_text=vision_settings(enabled=False, web=True),
               countries={"GER": "focus={ progress=0 }"})
    write_focus_rules(ctx.game)
    ctx.session.focus = FocusIndex(ctx.game)
    ctx.session.supported = True
    arm(ctx, FakeCapture([frame]))
    ctx.session.library = Library(fetch=fetch)
    ask(ctx, "这个国策为什么点不了")
    text = ctx.client.last_log()
    assert "画面已变化" in text and "甲国策" not in text and "参考" not in text
    assert ctx.session.focus.target is None


def test_vision_battle_cites_the_model_reading_and_the_national_supply_summary(tmp_path):
    ctx = visible_ctx(tmp_path, frame=VisionFrame(battle_rows("渡河", "-3O%")),
                      countries={"GER": "units={ division={ army_current_supply_ratio=0.1 max_supply=1 } }"})
    ask(ctx, "这场为什么打不动")
    ask(ctx, "出处")
    text = ctx.client.last_log()
    assert "视觉模型读数" in text and "本国补给摘要" in text and "本场战斗窗口读数" not in text


def test_bare_follow_up_without_a_frame_keeps_the_named_goal(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": "focus={ progress=0 }"})
    write_focus_rules(ctx.game)
    ctx.session.focus = FocusIndex(ctx.game)
    ask(ctx, "乙国策怎么走")
    ask(ctx, "为什么点不了")
    text = ctx.client.last_log()
    assert "甲国策" in text and "请输入国策中文名" not in text and "没读到国策名称" not in text
    assert not ctx.sent


def focus_ctx(tmp_path, **kwargs):
    ctx = make(tmp_path, profile=True, countries={"GER": "focus={ progress=0 }"}, **kwargs)
    write_focus_rules(ctx.game)
    ctx.session.focus = FocusIndex(ctx.game)
    return ctx


def test_manual_battle_report_drops_the_named_goal(tmp_path):
    ctx = focus_ctx(tmp_path)
    ask(ctx, "乙国策怎么走")
    assert ctx.session.focus.target == "GER_b"
    ask(ctx, "我方进攻修正：渡河 -30%")
    assert ctx.session.focus.target is None


def test_lookup_drops_the_named_goal_even_when_the_web_is_off(tmp_path):
    ctx = focus_ctx(tmp_path)
    ctx.session.supported = True
    ask(ctx, "乙国策怎么走")
    ask(ctx, "查攻略 渡河")
    assert ctx.session.focus.target is None and "联网查询未开启" in ctx.client.last_log()


def test_unresolved_deictic_focus_drops_the_goal_and_asks_for_a_name(tmp_path):
    ctx = focus_ctx(tmp_path)
    ask(ctx, "乙国策怎么走")
    ask(ctx, "这个国策为什么点不了")
    assert ctx.session.focus.target is None and "输入国策中文名或编号" in ctx.client.last_log()


def test_sources_question_alone_keeps_the_named_goal(tmp_path):
    ctx = focus_ctx(tmp_path)
    ask(ctx, "乙国策怎么走")
    ask(ctx, "出处")
    assert ctx.session.focus.target == "GER_b"


def test_bare_because_follow_up_answers_from_the_current_target(tmp_path):
    ctx = focus_ctx(tmp_path)
    ask(ctx, "乙国策怎么走")
    ask(ctx, "为啥点不了")
    newest = " ".join(ctx.session.history[0][1])
    assert "甲国策" in newest and not ctx.sent


def test_a_frame_replaced_during_the_read_is_never_read_or_sent(tmp_path):
    first = battle_frame("渡河", "-30%")
    late = battle_frame("渡河", "-30%")
    ctx = visible_ctx(tmp_path, frame=first)
    capture = ctx.session.capture

    def swap(tag):
        capture.frames = [late]
        return "1.0\x1f" + ctx.countries.get(tag, "")

    ctx.client.replies["country"] = swap
    ask(ctx, "这场为什么打不动")
    assert first.reads == 0 and late.reads == 0 and not vision_calls(ctx)
    assert "本场" not in ctx.client.last_log() and "Alt+C" in ctx.client.last_log()


def test_a_campaign_log_change_during_a_lookup_publishes_nothing_with_the_same_tag(tmp_path):
    land = "<h1>Land battle</h1><p>River crossing: penalty for attacker and breakthrough.</p>"
    ctx = make(tmp_path, settings_text=vision_settings(enabled=False, web=True))
    ctx.session.supported = True

    def fetch(url, timeout):
        ctx.log_path.write_text(SINGLE + SINGLE, encoding="utf-8")
        return land if url.endswith("Land_battle") else None

    ctx.session.library = Library(fetch=fetch)
    ask(ctx, "查攻略 渡河")
    assert "渡河会削弱进攻和突破" not in ctx.client.last_log()


@pytest.mark.parametrize("report", ["我方战斗修正：渡河 -30％", "我方进攻修正：渡河 −30%", "我方进攻修正：渡河 -30%"])
def test_manual_reports_are_normalized_and_answered_locally(tmp_path, report):
    ctx = make(tmp_path, profile=True)
    ask(ctx, report)
    assert not ctx.sent and "按你描述" in ctx.client.last_log() and "-30%" in ctx.client.last_log()
    assert ctx.session.battle_action and "工兵支援" in ctx.session.battle_action
    ask(ctx, "出处")
    assert "玩家描述" in ctx.client.last_log() and not ctx.sent


@pytest.mark.parametrize("report", ["我方进攻修正：山谷 -30%", "我方进攻修正：渡河 30%", "我方进攻修正：渡河 -300%"])
def test_malformed_manual_reports_take_no_frame_and_cite_nothing(tmp_path, report):
    ctx = make(tmp_path, profile=True)
    ctx.session.supported = True
    frame = battle_frame("渡河", "-30%")
    arm(ctx, FakeCapture([frame]))
    ask(ctx, report)
    assert not ctx.sent and ctx.session.capture.takes == 0 and frame.reads == 0
    assert "没读清" in ctx.client.last_log() and ctx.session.battle_action is None
    ask(ctx, "出处")
    assert "上一条没有可核对的出处" in ctx.client.last_log()


@pytest.mark.parametrize("question", ["三军经验多少", "陆军经验值多少"])
def test_direct_experience_readings_are_local(tmp_path, question):
    ctx = make(tmp_path, profile=True, countries={"GER": "experience_status={army_experience=9.999}"})
    ask(ctx, question)
    assert not ctx.sent and "9.999" in ctx.client.last_log()


def test_experience_strategy_still_reaches_the_coach(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": "experience_status={army_experience=9.999}"},
               model=model_reply(("army", "advice", "先保留经验训练")))
    ask(ctx, "陆军经验怎么花")
    assert len(ctx.sent) >= 1


def test_follow_up_after_a_fuel_question_uses_the_manual_advice_not_the_old_answer(tmp_path):
    ctx = make(tmp_path, profile=True, model=model_reply(("fuel", "advice", "先暂停非必要演习")))
    ask(ctx, "燃料用得太快该怎么办")
    sent = len(ctx.sent)
    ask(ctx, "我方战斗修正：渡河 −30％")
    ask(ctx, "然后呢")
    newest = " ".join(ctx.session.history[0][1])
    assert "工兵支援" in newest and "先暂停非必要演习" not in newest and len(ctx.sent) == sent


def test_visible_battle_advice_answers_the_immediate_follow_up_locally(tmp_path):
    ctx = visible_ctx(tmp_path, frame=battle_frame("渡河", "-30%"))
    ask(ctx, "这场为什么打不动")
    sent = len(ctx.sent)
    ask(ctx, "然后呢")
    newest = " ".join(ctx.session.history[0][1])
    assert "工兵支援" in newest and len(ctx.sent) == sent


def test_another_topic_clears_the_battle_advice(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": "command_power=9"})
    ask(ctx, "我方战斗修正：渡河 -30%")
    ask(ctx, "指挥点多少")
    assert ctx.session.battle_action is None
    ask(ctx, "然后呢")
    assert "工兵支援" not in ctx.client.last_log()


def test_the_first_manual_report_starts_reminders_without_any_model_call(tmp_path):
    ctx = make(tmp_path, profile=True)
    ask(ctx, "我方进攻修正：渡河 -30%")
    assert ctx.session.paused is False
    sent = len(ctx.sent)
    ctx.clock.t += 61
    ctx.session.step()
    assert len(ctx.sent) == sent


def test_a_replacement_frame_grabbed_after_submission_is_never_used(tmp_path):
    ctx = visible_ctx(tmp_path, frame=VisionFrame(battle_rows("渡河", "-3O%")))
    ctx.client.polls.append("这场为什么打不动")
    late = VisionFrame(battle_rows("渡河", "-3O%"))
    ctx.session.capture.frames = [late]
    ctx.session.step()
    assert not vision_calls(ctx) and late.reads == 0
    assert "Alt+C" in str(ctx.session.history[0][1])


def test_a_question_queued_before_the_card_is_never_answered_with_it(tmp_path):
    ctx = make(tmp_path, profile=True)
    ctx.session.supported = True
    ctx.client.polls.append("这场为什么打不动")
    card = battle_frame("渡河", "-30%")
    ctx.session.capture = FakeCapture([card])
    ctx.session.player = ctx.state["player"]
    ctx.session._accept(ctx.session.player)
    ctx.session.step()
    assert card.reads == 0 and not any(has_image(call) for call in ctx.sent)
    assert "Alt+C" in str(ctx.session.history[0][1])


def test_a_timeout_is_not_an_empty_queue_and_confirms_nothing(tmp_path):
    ctx = visible_ctx(tmp_path, frame=None)
    card = VisionFrame(battle_rows("渡河", "-3O%"))
    arm(ctx, FakeCapture([card]))
    ctx.client.polls.extend([pipe_client.ProbeError("timeout"), "这场为什么打不动"])
    ctx.session.step()
    ctx.session.step()
    assert card.reads == 0 and not vision_calls(ctx)


@pytest.mark.parametrize("report", ["本场我方进攻修正：渡河 -30%", "这场战斗我方进攻修正：渡河 -30%",
                                    "当前我方进攻修正：渡河 -30%"])
def test_prefixed_manual_reports_are_valid_and_local(tmp_path, report):
    ctx = make(tmp_path, profile=True)
    ask(ctx, report)
    assert not ctx.sent and "按你描述" in ctx.client.last_log() and "-30%" in ctx.client.last_log()
    ask(ctx, "出处")
    assert "玩家描述" in ctx.client.last_log()


@pytest.mark.parametrize("report", ["请问我方进攻修正：渡河 -30%", "我方进攻修正：渡河 -30%，然后呢？"])
def test_other_leading_context_is_local_only_and_cites_nothing(tmp_path, report):
    ctx = make(tmp_path, profile=True)
    frame = battle_frame("渡河", "-30%")
    arm(ctx, FakeCapture([frame]))
    ask(ctx, report)
    assert not ctx.sent and frame.reads == 0 and "没读清" in ctx.client.last_log()
    ask(ctx, "出处")
    assert "上一条没有可核对的出处" in ctx.client.last_log()


@pytest.mark.parametrize("question", ["三军经验有多少点", "陆军经验有多少点", "陆军经验值还有几点",
                                      "我的空军经验值是多少点"])
def test_direct_experience_readings_are_local_and_branch_scoped(tmp_path, question):
    ctx = make(tmp_path, profile=True,
               countries={"GER": "experience_status={army_experience=9.999 air_experience=4 navy_experience=2}"})
    ask(ctx, question)
    newest = " ".join(ctx.session.history[0][1])
    assert not ctx.sent
    for name, value in (("陆军", "9.999"), ("海军", "2"), ("空军", "4")):
        assert (name + "经验" + value in newest) == ("三军" in question or name in question)


def test_strategy_and_veteran_experience_still_reach_the_coach(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": "experience_status={army_experience=9.999}"},
               model=model_reply(("army", "advice", "先保留经验训练")))
    ask(ctx, "陆军经验怎么花")
    ask(ctx, "老玩家经验还有多少")
    assert len(ctx.sent) == 2


# ---------------------------------------------------------------- campaign desks

READINESS_QUESTION = "哪个师最缺步兵装备，应该调哪条生产线？"
CHAIN = '''units={division={id={id=19 type=51} name="三师"
  equipment={equipment={archetype=infantry_equipment amount=760 required=1000}}}}
  production={military_lines={id=47 archetype=infantry_equipment active_factories=2
  requested_factories=3 factory_efficiencies={10 30 90} resources={resource=steel need=2}}
  equipments={equipment={archetype=infantry_equipment amount=0}}}'''


def newest(ctx):
    return " ".join(ctx.session.history[0][1])


def comparing(tmp_path, model, body=CHAIN, log=SINGLE):
    ctx = make(tmp_path, profile=True, countries={"GER": body}, model=model, log=log)
    ctx.session.supported = True
    ctx.session.capture_factory = lambda *_: FakeCapture([])
    return ctx


def test_temporary_detail_uses_exact_snapshot_validation():
    from advisor.facts import read_country, snapshot

    laws = "politics={ideas={war_economy limited_exports}}"
    for body in (laws, "GER={" + laws + "}", "country={tag=GER " + laws + "}"):
        facts, country = read_country("GER", body)
        assert facts == snapshot("GER", body) == {}
        assert country.block("politics").block("ideas").bare() == ["war_economy", "limited_exports"]
    for body in ("FRA={" + laws + "}", "tag=GER tag=GER " + laws, "tag=FRA " + laws,
                 "countries={" + laws + "}", "country={" + laws + "} tag=GER", "tag=GER {"):
        assert read_country("GER", body) == ({}, None)


def test_offline_readiness_chain_reads_once_and_sources_keep_selection(tmp_path):
    ctx = make(tmp_path, countries={"GER": CHAIN})
    ctx.session.supported = True
    ctx.session.capture_factory = lambda *_: FakeCapture([])
    ask(ctx, READINESS_QUESTION)
    assert all(s in newest(ctx) for s in ("三师", "240", "钢"))
    assert 1 <= len(ctx.session.history[0][1]) <= 4 and ctx.client.count("country") == 1
    ask(ctx, "出处")
    assert "本国" in newest(ctx) and ctx.client.count("country") == 1
    ask(ctx, "那条线呢")
    assert "20%" in newest(ctx) and ctx.client.count("country") == 2
    ask(ctx, "紧急提示")
    ask(ctx, "那条线呢")
    assert "20%" not in newest(ctx) and not ctx.sent and not ctx.coach.asks


def test_direct_supply_stock_and_line_measurements_are_local_and_fresh(tmp_path):
    body = CHAIN.replace("name=", "army_current_supply_ratio=0.35 max_supply=1 name=")
    ctx = comparing(tmp_path, "check", body.replace("amount=0", "amount=123"))
    for count, (question, value) in enumerate([("哪个师补给最低", "35%"), ("步兵装备库存多少", "123"),
                                              ("生产线效率", "20%")], 1):
        ask(ctx, question)
        assert value in newest(ctx) and ctx.client.count("country") == count
    ctx.countries["GER"] = body.replace("0.35", "0.42")
    ask(ctx, "三师补给多少")
    assert "42%" in newest(ctx) and not ctx.sent and not ctx.coach.asks


@pytest.mark.parametrize("llm_first", [False, True])
def test_goal_never_shared(tmp_path, llm_first):
    ctx = make(tmp_path, profile=True)
    ctx.session.llm_first = llm_first
    ask(ctx, "这局我想发展装甲部队")
    ask(ctx, "下一步做什么")
    assert not ctx.sent and "燃料" in newest(ctx)
    ask(ctx, "我的目标")
    assert "装甲" in newest(ctx)
    ask(ctx, "清空对话")
    ask(ctx, "我的目标")
    assert "装甲" not in newest(ctx) and not ctx.sent


def test_goals_inform_related_advice_not_direct_numeric_readings(tmp_path):
    ctx = make(tmp_path, profile=True)
    ask(ctx, "设定目标：装甲部队")
    ask(ctx, "我应该怎么分配军工")
    assert "燃料" in newest(ctx)
    ask(ctx, "燃料还有多少")
    assert "10%" in newest(ctx) and "装甲" not in newest(ctx)


def test_goal_progress_does_not_replace_active_focus(tmp_path):
    ctx = focus_ctx(tmp_path)
    ask(ctx, "本局目标：乙国策")
    ask(ctx, "甲国策怎么走")
    assert ctx.session.focus.target == "GER_a"
    ask(ctx, "下一步做什么")
    assert "乙国策" in newest(ctx) and ctx.session.focus.target == "GER_a" and not ctx.sent


def test_council_and_front_use_the_valid_current_country_only(tmp_path):
    laws = "politics={ideas={war_economy limited_exports}}"
    ctx = make(tmp_path, profile=True, countries={"GER": "GER={" + laws + "}", "FRA": "tag=GER " + laws})
    ask(ctx, "目前的法案是什么")
    assert "战时经济" in newest(ctx) and "有限出口" in newest(ctx)
    ask(ctx, "出处")
    assert "法案" in newest(ctx)
    ask(ctx, "这条战线能打包围圈吗")
    assert "无法" in newest(ctx) and not ctx.session.sources
    ctx.state["player"] = "FRA"
    ask(ctx, "目前的法案是什么")
    assert "战时经济" not in newest(ctx) and not ctx.sent


def test_only_active_topic_handles_continue(tmp_path):
    divs = " ".join(f'division={{id={i} name="甲{i}" army_current_supply_ratio={i} max_supply=10}}'
                    for i in range(1, 5))
    ctx = make(tmp_path, profile=True, countries={"GER": "units={" + divs + "}"})
    ask(ctx, "哪个师补给最低")
    assert "继续" in newest(ctx)
    ask(ctx, "出处")
    ask(ctx, "继续")
    assert "甲4" in newest(ctx) and not ctx.sent
    ask(ctx, "目前的法案是什么")
    ask(ctx, "那条线呢")
    assert "甲4" not in newest(ctx) and not ctx.sent


def test_fixed_lookups_do_not_receive_goals_or_detail_text(tmp_path):
    ctx = make(tmp_path, settings_text=vision_settings(enabled=False, web=True))
    ctx.session.supported = True
    ctx.session.capture_factory = lambda *_: FakeCapture([])
    topics = []
    ctx.session.library.lookup = lambda topic, version: topics.append(topic) or ()
    ask(ctx, "这局我想查 Wiki 生产秘密甲")
    ask(ctx, "装备核对：查攻略 生产秘密乙")
    assert not topics
    ask(ctx, "查 Wiki 秘密丙的生产线效率")
    assert topics == ["production"] and not ctx.sent


@pytest.mark.parametrize("colon", ["：", ":"])
def test_manual_reports_and_malformed_details_never_become_chat(tmp_path, colon):
    ctx = comparing(tmp_path, "check")
    ask(ctx, f"装备核对{colon}步兵装备 需求1000 已配760 库存0 日产12 全国缺口480 日净增8")
    assert "240" in newest(ctx) and "60" in newest(ctx)
    ask(ctx, "出处")
    assert "玩家" in newest(ctx)
    ctx.countries["GER"] = "country={tag=FRA}"
    for q in ("装备核对", f"装备核对{colon}私人文本", "那条线呢", "它的编制呢", "三师补给多少", "第19师", "本局目标"):
        ask(ctx, q)
    ctx.client.replies["country"] = b"invalid"
    ask(ctx, "第2条生产线库存")
    assert not ctx.sent and not ctx.coach.asks


def test_known_names_without_intent_do_not_reach_chat_or_later_history(tmp_path):
    body = '''units={division={name="铠甲星"}}
              theatres={theatre={orders_group={name="群星甲"} field_marshal_group={name="群星乙"
                        orders_group={name="群星丙"}}}}
              characters={character={name="艾森Ａ"}}
              production={military_lines={name="彩虹乙"}}'''
    ctx = make(tmp_path, profile=True, countries={"GER": body}, model=model_reply(("fuel", "advice", "暂停演习")))
    for name in ("铠甲星", "群星甲", "群星乙", "群星丙", "艾森A", "彩虹乙"):
        ask(ctx, name + "接下来呢")
        assert not ctx.sent and not ctx.coach.asks
    ask(ctx, "这局我想发展装甲部队")
    ask(ctx, "燃料用得太快该怎么办")
    assert len(ctx.sent) == 1 and len(ctx.sent[0]) == 2
    assert not any(s in str(ctx.sent) for s in ("铠甲星", "群星", "艾森", "彩虹乙", "装甲部队"))


def test_desk_failure_never_falls_back_to_chat(tmp_path, monkeypatch):
    ctx = comparing(tmp_path, "check")

    def error(*args):
        raise ValueError("private detail")

    monkeypatch.setattr(ctx.session.desk.readiness, "answer", error)
    ask(ctx, "三师补给多少")
    assert "本次明细无法核对" in newest(ctx) and not ctx.sent and not ctx.session.sources


@pytest.mark.parametrize("llm_first", [False, True])
def test_comparison_is_anonymous_then_normal_chat_has_no_private_context(tmp_path, llm_first):
    from advisor.readiness import ACTIONS

    body = CHAIN.replace('name="三师"', 'name="紫鹭" location=934311').replace("id=47", 'name="青松" id=856711')
    ctx = comparing(tmp_path, "check", body, log=MULTI)
    ctx.session.llm_first = llm_first
    ask(ctx, "这局我想发展装甲部队")
    ask(ctx, "紫鹭的补给")
    assert not ctx.sent
    ask(ctx, "秘密问句：" + READINESS_QUESTION)
    assert "紫鹭" in newest(ctx) and "240" in newest(ctx) and clean(ACTIONS["check"]) in newest(ctx)
    assert len(ctx.sent) == 1 and len(ctx.sent[0]) == 2 and ctx.client.count("country") == 4
    data = json.loads(ctx.sent[0][1]["content"])
    assert data["intent"] == "readiness" and data["category"] == "infantry_equipment"
    assert data["divisions"][0]["gap"] == 240 and data["lines"][0]["steel_need"] == 2
    assert data["divisions"][0]["ref"] == "D1" and data["lines"][0]["ref"] == "L1"
    ctx.coach.send = lambda _, key, messages: ctx.sent.append(messages) or model_reply(("fuel", "advice", "暂停演习"))
    ask(ctx, "燃料用得太快该怎么办")
    assert len(ctx.sent) == 2 and len(ctx.sent[1]) == 2
    assert all(term not in str(ctx.sent) for term in ("秘密问句", "紫鹭", "青松", "934311", "856711", "装甲部队"))


@pytest.mark.parametrize("supported,log", [(False, SINGLE), (True, "")])
def test_comparison_needs_recognized_build_and_mode(tmp_path, supported, log):
    ctx = comparing(tmp_path, "check", log=log)
    ctx.session.supported = supported
    ask(ctx, READINESS_QUESTION)
    assert "240" in newest(ctx) and not ctx.sent and ctx.client.count("country") == 1


@pytest.mark.parametrize("change", ["remove", "identity", "line", "amount", "stock"])
def test_slow_comparison_drops_stale_rows_and_selection_even_on_failure(tmp_path, change):
    def update():
        ctx.countries["GER"] = {
            "remove": "units={}",
            "identity": CHAIN.replace("id=19", "id=98"),
            "line": CHAIN.replace("id=47", "id=66"),
            "amount": CHAIN.replace("760", "900"),
            "stock": CHAIN.replace("amount=0", "amount=500"),
        }[change]
        if change == "amount":
            raise TimeoutError
        return "check"

    ctx = comparing(tmp_path, update)
    ask(ctx, READINESS_QUESTION)
    assert len(ctx.sent) == 1 and ctx.client.count("country") == 2
    assert "240" not in newest(ctx) and "重新" in newest(ctx) and not ctx.session.sources
    ask(ctx, "那条线呢")
    assert "20%" not in newest(ctx) and len(ctx.sent) == 1


def test_clock_and_unrelated_readings_do_not_invalidate_a_comparison(tmp_path):
    from advisor.readiness import ACTIONS

    def update():
        ctx.countries["GER"] += " manpower=42"
        ctx.client.replies["country"] = lambda tag: "2.0\x1f" + ctx.countries[tag]
        return "check"

    ctx = comparing(tmp_path, update)
    ask(ctx, READINESS_QUESTION)
    assert clean(ACTIONS["check"]) in newest(ctx) and "240" in newest(ctx)
    assert ctx.client.count("country") == 2


def test_comparison_player_switch_clears_goal_and_rechecks_new_country(tmp_path):
    def switch():
        ctx.state["player"] = "FRA"
        return "check"

    ctx = comparing(tmp_path, switch)
    ctx.countries["FRA"] = CHAIN.replace("三师", "四师").replace("760", "800")
    ask(ctx, "设定目标：装甲")
    ask(ctx, READINESS_QUESTION)
    assert len(ctx.sent) == 1 and not ctx.session.history and not ctx.session.sources
    ask(ctx, "我的目标")
    assert "装甲" not in newest(ctx)
    ask(ctx, "四师缺多少步兵装备")
    assert "200" in newest(ctx) and "三师" not in newest(ctx) and len(ctx.sent) == 1


def test_changed_campaign_before_comparison_sends_nothing(tmp_path):
    ctx = comparing(tmp_path, "check")

    def changed(tag):
        ctx.log_path.write_text(SINGLE + SINGLE, encoding="utf-8")
        return "1.0\x1f" + CHAIN

    ctx.client.replies["country"] = changed
    ask(ctx, READINESS_QUESTION)
    assert not ctx.sent and not ctx.session.history


def test_malformed_local_command_cannot_trigger_comparison_or_chat(tmp_path):
    ctx = comparing(tmp_path, "check")
    for q in ("装备核对 " + READINESS_QUESTION, "它的日产呢", "那条线的投入呢"):
        ask(ctx, q)
        assert not ctx.sent and not ctx.coach.asks


def test_invalid_choice_keeps_only_local_action_and_readings(tmp_path):
    from advisor.readiness import ACTIONS

    ctx = comparing(tmp_path, "check 伪造结果")
    ask(ctx, READINESS_QUESTION)
    assert len(ctx.sent) == 1 and ctx.client.count("country") == 2
    assert clean(ACTIONS["resource"]) in newest(ctx) and "伪造结果" not in newest(ctx)


def test_disconnect_during_comparison_drops_goal_selection_and_sources(tmp_path):
    def lose_connection():
        ctx.state["pid"] = 43
        return "check"

    ctx = comparing(tmp_path, lose_connection)
    ask(ctx, "设定目标：装甲")
    with pytest.raises(runtime.Disconnected):
        ask(ctx, READINESS_QUESTION)
    assert not ctx.session.connected and not ctx.session.history and not ctx.session.sources
    assert "装甲" not in str(ctx.session.desk.strategy.answer("我的目标", {"tag": "GER"}, None))
    assert len(ctx.sent) == 1


def test_hint_exception_fails_closed(tmp_path, monkeypatch):
    ctx = make(tmp_path, profile=True)

    def fail(*args):
        raise ValueError("local detail")

    monkeypatch.setattr(ctx.session.desk.strategy, "hint", fail)
    ask(ctx, "应该怎么安排生产")
    assert "本次明细无法核对" in newest(ctx) and not ctx.sent


@pytest.mark.parametrize("follow", ["然后呢", "具体怎么调", "继续"])
def test_a_strategy_follow_up_refreshes_locally_after_a_stock_change(tmp_path, follow):
    ctx = comparing(tmp_path, "resource")
    ask(ctx, READINESS_QUESTION)
    ask(ctx, "出处")
    sent = len(ctx.sent)
    ctx.countries["GER"] = CHAIN.replace("amount=0", "amount=320").replace("760", "800")
    ask(ctx, follow)
    text = newest(ctx)
    assert "增援" in text and "200" in text and "240" not in text
    assert len(ctx.sent) == sent and not ctx.coach.asks


def test_the_resource_follow_up_names_the_trade_step_and_the_steel_shortage(tmp_path):
    ctx = comparing(tmp_path, "resource")
    ask(ctx, READINESS_QUESTION)
    ask(ctx, "然后呢")
    text = newest(ctx)
    assert "贸易" in text and "钢" in text


def test_a_replaced_line_identity_asks_for_reselection_without_the_old_share(tmp_path):
    ctx = comparing(tmp_path, "resource")
    ask(ctx, READINESS_QUESTION)
    ctx.countries["GER"] = CHAIN.replace("id=47", "id=66")
    ask(ctx, "然后呢")
    assert "重新指定" in newest(ctx) and "20%" not in newest(ctx)


def test_a_retooled_line_asks_for_reselection_without_the_old_share(tmp_path):
    ctx = comparing(tmp_path, "resource")
    ask(ctx, READINESS_QUESTION)
    ctx.countries["GER"] = CHAIN.replace("military_lines={id=47 archetype=infantry_equipment",
                                         "military_lines={id=47 archetype=artillery_equipment")
    ask(ctx, "然后呢")
    assert "重新指定" in newest(ctx) and "20%" not in newest(ctx)


def test_an_explicitly_foreign_top_level_owner_reads_nothing():
    from advisor.facts import read_country
    body = "owner=FRA units={division={army_current_supply_ratio=0.1 max_supply=1 organisation=5}}"
    assert read_country("GER", "tag=GER " + body) == ({}, None)
    assert read_country("GER", "tag=GER owner=GER owner=GER units={}") == ({}, None)


def test_a_foreign_division_contributes_no_supply_or_organisation_aggregate():
    from advisor.facts import read_country
    body = ('tag=GER units={division={owner=FRA army_current_supply_ratio=0.1 max_supply=1 organisation=5}}')
    facts, _ = read_country("GER", body)
    assert "supply_min_pct" not in facts and "org_min" not in facts


def test_a_bare_resource_shortage_question_is_a_local_reading(tmp_path):
    ctx = comparing(tmp_path, "check")
    ask(ctx, "资源缺口")
    assert "钢" in newest(ctx) and not ctx.sent and not ctx.coach.asks


def test_a_short_name_does_not_hijack_ordinary_questions_but_explicit_ones_stay_local(tmp_path):
    body = 'units={division={id=1 name="一"}} characters={character={name="甲"}}'
    ctx = make(tmp_path, profile=True, countries={"GER": body}, model=model_reply(("army", "advice", "先看装甲")))
    ask(ctx, "我想了解一下装甲")
    assert ctx.sent
    sent = len(ctx.sent)
    ask(ctx, "一的装备呢")
    ask(ctx, "甲接下来呢")
    assert len(ctx.sent) == sent and "请说明" in newest(ctx)


def test_stacked_bubble_rotates(tmp_path):
    ctx = make(tmp_path, countries={"GER": THREE_ALERTS})
    ask(ctx, "紧急提示")
    for second, pos, label in [(0, 1, "投降进度"), (4.99, 1, "投降进度"), (5, 2, "燃料库存"),
                               (10, 3, "国策天数"), (15, 1, "投降进度")]:
        ctx.clock.t = second
        ctx.session.step()
        text = ctx.client.log_values(runtime.KEY_ALERT)[-1]
        assert f"{pos}/3" in text and label in text
    assert not ctx.sent


def test_a_changed_value_with_the_same_alerts_keeps_the_rotation(tmp_path):
    ctx = make(tmp_path, countries={"GER": THREE_ALERTS})
    ask(ctx, "紧急提示")
    ctx.clock.t = 5
    ctx.session.step()
    ctx.countries["GER"] = THREE_ALERTS.replace("fuel=10", "fuel=9")
    ctx.clock.t = 10
    ctx.session.step()
    assert "3/3" in ctx.client.log_values(runtime.KEY_ALERT)[-1]


def test_a_membership_change_restarts_at_the_first_alert(tmp_path):
    ctx = make(tmp_path, countries={"GER": THREE_ALERTS})
    ask(ctx, "紧急提示")
    ctx.clock.t = 5
    ctx.session.step()
    ctx.countries["GER"] = "surrender_progress=0.95 fuel_status={fuel=80 max_fuel=100} focus={ progress=12 }"
    ctx.clock.t = 10
    ctx.session.step()
    text = ctx.client.log_values(runtime.KEY_ALERT)[-1]
    assert "1/2" in text and "投降进度" in text


def test_one_remaining_alert_has_no_rotation_prefix_and_cleared_alerts_restart(tmp_path):
    ctx = make(tmp_path, countries={"GER": THREE_ALERTS})
    ask(ctx, "紧急提示")
    ctx.countries["GER"] = "surrender_progress=0.95 fuel_status={fuel=80 max_fuel=100} focus={ progress=0 }"
    ctx.clock.t = 5
    ctx.session.step()
    text = ctx.client.log_values(runtime.KEY_ALERT)[-1]
    assert "【紧急】" in text and "/" not in text
    ctx.countries["GER"] = RESOLVED_TEXT
    ctx.clock.t = 10
    ctx.session.step()
    assert ctx.client.log_values(runtime.KEY_ALERT)[-1] == ""
    ctx.countries["GER"] = THREE_ALERTS
    ctx.clock.t = 20
    ctx.session.step()
    assert "1/3" in ctx.client.log_values(runtime.KEY_ALERT)[-1]


VARIANT_BODY = (
    'units={division={id={id=19 type=51} name="秘密名字" equipment={equipment={archetype=infantry_equipment amount=760 required=1000}}}} '
    'production={ military_lines={ archetype=infantry_equipment active_factories=6 requested_factories=8 '
    '  equipment_variant_index={id=1058 type=70} } '
    '  naval_lines={ equipment={ type=ship_hull_submarine_2 } active_factories=3 requested_factories=3 } '
    '  general_lines={ building={ type=industrial_complex active_factories=15 } } '
    '  equipments={ equipment={id={id=1058 type=70} type=infantry_equipment amount=25} '
    '               equipment={archetype=infantry_equipment amount=25 shortage=90 net_daily=0} } } '
    'technology={ slots={ basic_machine_tools={ progress=0.45 } } }'
)


def llm_summary(ctx):
    return json.loads(ctx.sent[-1][-1]["content"])["本国摘要"]


def test_llm_summary_names_variant_stock_and_lines_without_raw_ids(tmp_path):
    reply = model_reply(("army", "advice", "检查产线"))
    ctx = comparing(tmp_path, reply, VARIANT_BODY)
    ctx.session.llm_first = True
    ask(ctx, "我现在的装备库存和产线分配怎么样")
    summary = llm_summary(ctx)
    assert any("步兵装备" in s and "6/8厂" in s for s in summary["mil_lines"])
    assert any("潜艇" in s and "3坞" in s for s in summary["naval_lines"])
    assert any("步兵装备变体库存25" in s for s in summary["equipment_stock"])
    assert any("库25" in s and "缺90" in s and "日净0" in s for s in summary["equipment_stock"])
    assert any("民用工厂" in s and "15厂" in s for s in summary["construction_queue"])
    assert "1058" not in str(summary) and "秘密名字" not in str(summary)


def test_unmapped_duplicate_and_foreign_variants_are_unrecognized_never_guessed(tmp_path):
    body = (
        'production={ '
        '  military_lines={ active_factories=2 requested_factories=2 equipment_variant_index={id=777 type=70} } '
        '  military_lines={ active_factories=4 requested_factories=4 equipment_variant_index={id=1058 type=70} } '
        '  equipments={ equipment={id={id=1058 type=70} type=infantry_equipment amount=11} '
        '               equipment={id={id=1058 type=70} type=infantry_equipment amount=12} '
        '               equipment={owner=FRA id={id=2001 type=70} type=infantry_equipment amount=99} } }'
    )
    ctx = comparing(tmp_path, model_reply(("army", "advice", "核对")), body)
    ctx.session.llm_first = True
    ask(ctx, "我现在的装备库存和产线分配怎么样")
    summary = llm_summary(ctx)
    assert any("未识别型号" in s for s in summary["mil_lines"])
    assert "777" not in str(summary) and "1058" not in str(summary) and "2001" not in str(summary)
    assert not any("变体库存11" in s or "变体库存12" in s or "变体库存99" in s for s in summary.get("equipment_stock", []))


def test_nested_building_template_names_the_construction_row(tmp_path):
    body = 'production={ general_lines={ building={ active_factories=15 building={ template=industrial_complex } } } }'
    ctx = comparing(tmp_path, model_reply(("army", "advice", "工厂")), body)
    ctx.session.llm_first = True
    ask(ctx, "我现在的民用工厂怎么样")
    assert any("民用工厂" in s and "15厂" in s for s in llm_summary(ctx)["construction_queue"])


def test_a_country_level_equipment_key_names_an_id_only_line(tmp_path):
    body = ('equipments={ infantry_equipment={id={id=1058 type=70}} } '
            'production={ military_lines={ active_factories=6 requested_factories=8 equipment_variant_index={id=1058 type=70} } }')
    ctx = comparing(tmp_path, model_reply(("army", "advice", "核对产线")), body)
    ctx.session.llm_first = True
    ask(ctx, "我现在的产线怎么样")
    summary = llm_summary(ctx)
    assert any("步兵装备" in s and "6/8厂" in s for s in summary["mil_lines"])
    assert "1058" not in str(summary)


TYPED_ONLY_BODY = (
    'production={military_lines={equipment_variant_index={id=1058 type=70} active_factories=6} '
    'naval_lines={equipment_variant_index={id=1059 type=70} active_factories=3} '
    'equipments={equipment={id={id=1058 type=70} type=infantry_equipment_1 amount=120} '
    'equipment={id={id=1059 type=70} type=ship_hull_submarine_2 amount=7}}}'
)


def test_typed_only_matching_structure_names_stock_and_lines(tmp_path):
    ctx = comparing(tmp_path, model_reply(("army", "advice", "核对")), TYPED_ONLY_BODY)
    ctx.session.llm_first = True
    ask(ctx, "我现在的装备库存和产线分配怎么样")
    summary = llm_summary(ctx)
    assert any("步兵装备" in s and "6厂" in s and "变体库存120" in s for s in summary["mil_lines"])
    assert any("潜艇" in s and "3坞" in s and "变体库存7" in s for s in summary["naval_lines"])
    assert "1058" not in str(summary) and "1059" not in str(summary)


def test_duplicate_designs_and_duplicate_owners_never_name_a_line(tmp_path):
    body = (
        'equipments={ infantry_equipment={id={id=1058 type=70}} infantry_equipment={id={id=1058 type=70}} } '
        'production={ military_lines={ equipment_variant_index={id=1058 type=70} active_factories=6 } '
        '}'
    )
    ctx = comparing(tmp_path, model_reply(("army", "advice", "核对")), body)
    ctx.session.llm_first = True
    ask(ctx, "我现在的产线分配怎么样")
    summary = llm_summary(ctx)
    assert any("第1条未识别型号" in s and "6厂" in s for s in summary["mil_lines"])
    assert not any("步兵装备" in s for s in summary["mil_lines"])


def test_a_stock_only_tagged_country_reaches_the_summary_with_its_tag(tmp_path):
    body = "production={ equipments={ equipment={archetype=infantry_equipment amount=40} } }"
    ctx = comparing(tmp_path, model_reply(("army", "advice", "库存够")), body)
    ctx.session.llm_first = True
    ask(ctx, "我现在的装备库存怎么样")
    summary = llm_summary(ctx)
    assert summary["tag"] == "GER" and any("库40" in s for s in summary["equipment_stock"])


def test_omitted_military_rows_are_reported_not_silently_dropped(tmp_path):
    lines = " ".join("military_lines={ archetype=infantry_equipment active_factories=1 requested_factories=1 }"
                     for _ in range(14))
    ctx = comparing(tmp_path, model_reply(("army", "advice", "产线")), "production={ " + lines + " }")
    ctx.session.llm_first = True
    ask(ctx, "我现在的产线怎么样")
    summary = llm_summary(ctx)
    assert len(summary["mil_lines"]) == 12 and summary["mil_lines_omitted"] == 2


def test_unknown_construction_factories_are_not_reported_as_queued(tmp_path):
    body = "production={ general_lines={ building={ type=industrial_complex } } }"
    ctx = comparing(tmp_path, model_reply(("army", "advice", "工厂")), body)
    ctx.session.llm_first = True
    ask(ctx, "我现在的民用工厂怎么样")
    rows = llm_summary(ctx)["construction_queue"]
    assert any("民用工厂" in s and "投入未知" in s for s in rows)
    assert not any("排队" in s for s in rows)


def test_research_labels_with_unsafe_shapes_are_not_displayed(tmp_path):
    body = "technology={ slots={ basic_machine_tools={ progress=0.45 } Bad_Label={ progress=0.1 } } }"
    ctx = comparing(tmp_path, model_reply(("army", "advice", "研究")), body)
    ctx.session.llm_first = True
    ask(ctx, "我现在在研究什么")
    research = llm_summary(ctx)["active_research"]
    assert any("basic_machine_tools" in s for s in research)
    assert not any("Bad_Label" in s for s in research)


def test_nested_template_with_owner_but_no_country_tag_names_the_row(tmp_path):
    body = ("production={ general_lines={ building={ active_factories=15 "
            "building={ template=industrial_complex owner=GER } } } }")
    ctx = comparing(tmp_path, model_reply(("army", "advice", "工厂")), body)
    ctx.session.llm_first = True
    ask(ctx, "我现在的民用工厂怎么样")
    assert any("民用工厂" in s and "15厂" in s for s in llm_summary(ctx)["construction_queue"])


def test_army_composition_uses_the_verified_player_without_a_country_tag(tmp_path):
    body = "units={ owner=GER division={ id=1 name=\"x\" regiments={ infantry={} } } }"
    ctx = comparing(tmp_path, model_reply(("army", "advice", "编制")), body)
    ctx.session.llm_first = True
    ask(ctx, "我现在的装备库存和产线分配怎么样")
    assert any("1师" in s for s in llm_summary(ctx)["army_composition"])


def country_shape_client(country_text, status=None, player="GER", country_error=None):
    status = {"pid": 42, "supported": True} if status is None else status
    country = (lambda *_: _value(country_error)) if country_error else (lambda *_: "\x1f" + country_text)
    return FakeClient({"status": json.dumps(status), "player": player, "country": country})


SHAPE_TEXT = (
    'production={ military_lines={ equipment_variant_index={id=1058 type=70} active_factories=6 } } '
    'units={ division={ id=1 name="secret name" regiments={ infantry={} } } } zzcustom={ secret=1 }'
)


def test_country_shape_cli_prints_schema_only(capsys):
    assert entry.show_country_shape(country_shape_client(SHAPE_TEXT)) == 0
    out = capsys.readouterr().out
    assert "production.military_lines:block" in out
    assert "production.military_lines.equipment_variant_index.id:int" in out
    assert all(term not in out for term in ("secret", "1058", "zzcustom", "GER"))


@pytest.mark.parametrize("client", [
    lambda: country_shape_client(SHAPE_TEXT, status={"pid": 42, "supported": False}),
    lambda: country_shape_client(SHAPE_TEXT, status={"pid": 0, "supported": True}),
    lambda: country_shape_client(SHAPE_TEXT, player="fra!"),
    lambda: country_shape_client(SHAPE_TEXT, country_error=pipe_client.ProbeError("secret C:\\Users\\x")),
])
def test_country_shape_cli_refuses_without_revealing_raw_data(capsys, client):
    assert entry.show_country_shape(client()) == 1
    out = capsys.readouterr().out
    assert "secret" not in out and "Users" not in out and "1058" not in out


class ExpiringFrame(FakeFrame):
    """The popup disappears right after its text is read, as when the player moves the mouse."""

    def read(self):
        rows = super().read()
        self._valid = False
        return rows


EVENT_TEXT = ('country_event={id=t.1 title=t.1.t desc=t.1.d option={name=t.1.a add_political_power=-10 '
              'add_stability=0.05 if={add_political_power=999}} option={name=t.1.b add_war_support=0.03} '
              'option={name=t.1.c trigger={always=no} add_political_power=777}}')
EVENT_LOC = ('l_simp_chinese:\n t.1.t:0 "资源谈判"\n t.1.d:0 "工厂需要更多原材料"\n t.1.a:0 "接受提议"\n'
             ' t.1.b:0 "拒绝提议"\n t.1.c:0 "不可见选项"\n')
POPUP_UNCHECKED = "未能核对当前事件与选项"


def popup_ctx(tmp_path, reply, texts=("资源谈判", "工厂需要更多原材料", "接受提议", "拒绝提议"), *,
              profile=True, event=EVENT_TEXT, loc=EVENT_LOC, frame=None):
    ctx = make(tmp_path, profile=profile, countries={"GER": "command_power=9 politics={political_power=13}"},
               model=reply)
    ctx.session.supported = True
    ctx.session.llm_first = True
    events = ctx.game / "events"
    events.mkdir()
    lang = ctx.game / "localisation" / "simp_chinese"
    lang.mkdir(parents=True)
    (events / "fixture.txt").write_text(event, encoding="utf-8-sig")
    (lang / "fixture.yml").write_text(loc, encoding="utf-8-sig")
    if frame is None:
        frame = FakeFrame([[Word(text, (12, 20 + 30 * i, 220, 20))] for i, text in enumerate(texts)])
    arm(ctx, FakeCapture([frame]))
    return ctx, frame


@pytest.mark.parametrize("question", ["这个事件怎么样", "这个事件该怎么选", "该怎么选"])
def test_popup_question_reads_the_frame_once_and_advises_a_visible_option(tmp_path, question):
    reply = json.dumps({"choice": 1, "reason": "先保政治点"}, ensure_ascii=False)
    ctx, frame = popup_ctx(tmp_path, reply)
    ask(ctx, question)
    assert frame.reads == 1 and len(ctx.sent) == 1
    sent = ctx.sent[-1][-1]["content"]
    for term in ("资源谈判", "工厂需要更多原材料", "接受提议", "拒绝提议",
                 "政治点-10", "稳定度+5个百分点", "战争支持度+3个百分点"):
        assert term in sent
    assert json.loads(sent)["本国摘要"]["political_power"] == 13
    assert all(term not in sent for term in ("999", "777", "不可见选项", "data:image", "PNG"))
    shown = ctx.client.last_log()
    assert "建议选:接受提议,先保政治点" in shown and "政治点-10" in shown
    ask(ctx, "出处")
    assert len(ctx.sent) == 1 and "弹窗" in ctx.client.last_log()


def test_a_single_option_news_is_shown_locally_without_a_model_call(tmp_path):
    event = 'news_event={id=t.2 title=t.1.t desc=t.1.d option={name=t.1.a add_political_power=-10}}'
    ctx, frame = popup_ctx(tmp_path, "unused", texts=("资源谈判", "接受提议"), event=event)
    ask(ctx, "这个事件怎么样")
    assert frame.reads == 1 and not ctx.sent
    shown = ctx.client.last_log()
    assert "接受提议" in shown and "政治点-10" in shown and "建议选" not in shown


def test_a_conditional_visible_option_never_shows_its_effects(tmp_path):
    reply = json.dumps({"choice": 1, "reason": "稳妥"}, ensure_ascii=False)
    ctx, frame = popup_ctx(tmp_path, reply, texts=("资源谈判", "接受提议", "拒绝提议", "不可见选项"))
    ask(ctx, "这个事件该怎么选")
    shown = ctx.client.last_log()
    assert "777" not in shown and "不可见选项:效果未核实" in shown


def test_a_popup_answer_without_a_profile_is_local_only(tmp_path):
    ctx, frame = popup_ctx(tmp_path, "unused", profile=False)
    ask(ctx, "这个事件怎么样")
    shown = ctx.client.last_log()
    assert not ctx.sent and "接受提议" in shown and "政治点-10" in shown and "建议选" not in shown


@pytest.mark.parametrize("case", ["expired", "title_only", "private", "duplicate"])
def test_unmatched_popups_are_never_guessed(tmp_path, case):
    texts = ("资源谈判", "接受提议", "拒绝提议")
    kwargs = {}
    if case == "expired":
        kwargs["frame"] = FakeFrame([[Word(text, (12, 20 + 30 * i, 220, 20))] for i, text in enumerate(texts)],
                                    valid=False)
    elif case == "title_only":
        texts = ("资源谈判",)
    elif case == "private":
        texts = ("资源谈判", "接受提议", "拒绝提议", "password 123")
    elif case == "duplicate":
        kwargs["event"] = EVENT_TEXT + " " + EVENT_TEXT
    ctx, frame = popup_ctx(tmp_path, "unused", texts=texts, **kwargs)
    ask(ctx, "这个事件怎么样")
    assert POPUP_UNCHECKED in ctx.client.last_log() and not ctx.sent
    assert "政治点" not in ctx.client.last_log()


class SwitchingFrame(FakeFrame):
    """The player changes right after the popup text is read."""

    def __init__(self, rows, on_read):
        super().__init__(rows)
        self.on_read = on_read

    def read(self):
        rows = super().read()
        self.on_read()
        return rows


def test_popup_player_switch_during_read_sends_nothing(tmp_path):
    texts = ("资源谈判", "接受提议", "拒绝提议")
    frame = SwitchingFrame([[Word(text, (12, 20 + 30 * i, 220, 20))] for i, text in enumerate(texts)],
                           on_read=lambda: ctx.state.update(player="FRA"))
    ctx, _ = popup_ctx(tmp_path, "unused", frame=frame)
    ask(ctx, "这个事件怎么样")
    assert not ctx.sent and "建议选" not in ctx.client.last_log() and "接受提议" not in ctx.client.last_log()


def test_unrelated_popup_text_never_enters_a_successful_request(tmp_path):
    reply = json.dumps({"choice": 1, "reason": "先保政治点"}, ensure_ascii=False)
    ctx, frame = popup_ctx(tmp_path, reply, texts=("资源谈判", "工厂需要更多原材料", "接受提议", "拒绝提议", "今天天气很好"))
    ask(ctx, "这个事件怎么样")
    assert len(ctx.sent) == 1 and "今天天气很好" not in str(ctx.sent)


def test_a_popup_with_an_ambiguous_title_is_unchecked(tmp_path):
    second = EVENT_TEXT.replace("id=t.1", "id=t.2").replace("name=t.1.c", "name=unresolved.dynamic")
    ctx, _ = popup_ctx(tmp_path, "unused", event=EVENT_TEXT + " " + second)
    ask(ctx, "该怎么选")
    assert not ctx.sent and POPUP_UNCHECKED in newest(ctx)


def test_a_popup_changed_during_the_read_is_not_answered(tmp_path):
    texts = ("资源谈判", "接受提议", "拒绝提议")
    frame = ExpiringFrame([[Word(text, (12, 20 + 30 * i, 220, 20))] for i, text in enumerate(texts)])
    ctx, _ = popup_ctx(tmp_path, "unused", frame=frame)
    ask(ctx, "这个事件怎么样")
    assert POPUP_UNCHECKED in ctx.client.last_log() and not ctx.sent


def test_a_model_answer_after_the_popup_changed_is_not_published(tmp_path):
    reply = json.dumps({"choice": 1, "reason": "先保政治点"}, ensure_ascii=False)
    ctx, frame = popup_ctx(tmp_path, reply)

    def send_then_expire(profile, key, messages):
        ctx.sent.append(messages)
        frame._valid = False
        return reply

    ctx.coach.send = send_then_expire
    ask(ctx, "这个事件怎么样")
    shown = ctx.client.last_log()
    assert len(ctx.sent) == 1 and POPUP_UNCHECKED in shown and "建议选" not in shown


@pytest.mark.parametrize("reply", [
    '{"choice": true, "reason": "先保政治点"}',
    '{"choice": 9, "reason": "先保政治点"}',
    '{"choice": 1, "reason": "take political power"}',
    '["choice", 1]',
    '{"choice": 1, "reason": "<b>先保</b>"}',
    "not json",
    '{"choice": 1, "choice": 2, "reason": "先保政治点"}',
    '{"choice": 1, "reason": "先保政治点 a@b.com"}',
    '{"choice": 1, "reason": "获得100政治点"}',
])
def test_a_malformed_event_choice_keeps_only_the_local_option_rows(tmp_path, reply):
    ctx, frame = popup_ctx(tmp_path, reply)
    ask(ctx, "这个事件怎么样")
    shown = ctx.client.last_log()
    assert "接受提议" in shown and "建议选" not in shown and "政治点-10" in shown


def test_a_provider_failure_keeps_the_known_option_effects(tmp_path):
    def fail():
        raise ModelError("provider down")

    ctx, frame = popup_ctx(tmp_path, fail)
    ask(ctx, "这个事件怎么样")
    shown = ctx.client.last_log()
    assert "建议选" not in shown and "政治点-10" in shown


@pytest.mark.parametrize("question", ["事件是怎么触发的", "国策该怎么选"])
def test_generic_event_or_focus_questions_do_not_read_the_popup(tmp_path, question):
    ctx, frame = popup_ctx(tmp_path, "unused")
    ask(ctx, question)
    assert frame.reads == 0


def test_auto_alerts_do_not_arm_the_popup_capture_without_a_question(tmp_path):
    ctx = make(tmp_path)
    ctx.session.auto_alerts = True
    ctx.session.supported = True
    opened = []
    ctx.session.capture_factory = lambda *a: opened.append(a) or FakeCapture()
    ctx.session.step()
    ctx.session.step()
    assert not opened
    ask(ctx, "紧急提示")
    ctx.session.step()
    assert len(opened) == 1


def test_country_shape_cli_rejects_changed_player(capsys):
    client = country_shape_client(SHAPE_TEXT)
    players = iter(["GER", "FRA"])
    client.replies["player"] = lambda: next(players)
    assert entry.show_country_shape(client) == 1
    out = capsys.readouterr().out
    assert "production" not in out and "FRA" not in out


def test_an_unnamed_naval_line_is_anonymous_not_a_generic_ship(tmp_path):
    body = ("production={ naval_lines={ equipment_variant_index={id=1059 type=70} "
            "active_factories=3 requested_factories=3 } }")
    ctx = comparing(tmp_path, model_reply(("army", "advice", "核对")), body)
    ctx.session.llm_first = True
    ask(ctx, "我现在的装备库存和产线分配怎么样")
    naval = llm_summary(ctx)["naval_lines"]
    assert any(s.startswith("第1条未识别型号") and "3坞" in s for s in naval)
    assert not any(s.startswith("舰船") for s in naval)


def test_known_and_unknown_construction_rows_of_one_type_are_counted_separately(tmp_path):
    body = ("production={ general_lines={ building={ type=industrial_complex active_factories=15 } "
            "building={ type=industrial_complex } } }")
    ctx = comparing(tmp_path, model_reply(("army", "advice", "工厂")), body)
    ctx.session.llm_first = True
    ask(ctx, "我现在的装备库存和产线分配怎么样")
    rows = llm_summary(ctx)["construction_queue"]
    assert any("民用工厂: 15厂(1处)" in s and "另有1处投入未知" in s for s in rows)


def test_late_game_amounts_are_not_rounded_or_scientific(tmp_path):
    body = ("production={ military_lines={ equipment_variant_index={id=1058 type=70} active_factories=6 } "
            "equipments={ equipment={id={id=1058 type=70} type=infantry_equipment_1 amount=1234567} "
            "equipment={archetype=infantry_equipment amount=1234567 shortage=5} } }")
    ctx = comparing(tmp_path, model_reply(("army", "advice", "核对")), body)
    ctx.session.llm_first = True
    ask(ctx, "我现在的装备库存和产线分配怎么样")
    summary = llm_summary(ctx)
    assert any("步兵装备" in s and "变体库存1234567" in s for s in summary["mil_lines"])
    assert any("库1234567" in s for s in summary["equipment_stock"])
    assert "e+" not in str(summary)


def test_conflicted_variant_evidence_is_not_attached_to_a_line(tmp_path):
    body = ("production={ military_lines={ archetype=infantry_equipment active_factories=6 "
            "equipment_variant_index={id=1058 type=70} } "
            "equipments={ equipment={id={id=1058 type=70} type=artillery_equipment_1 amount=120} } }")
    ctx = comparing(tmp_path, model_reply(("army", "advice", "核对")), body)
    ctx.session.llm_first = True
    ask(ctx, "我现在的装备库存和产线分配怎么样")
    mil = llm_summary(ctx)["mil_lines"]
    assert any("步兵装备" in s and "6厂" in s and "变体库存" not in s for s in mil)
    assert not any("火炮" in s for s in mil)


def test_conflicted_duplicate_design_keeps_the_amount_off_the_line(tmp_path):
    body = ("equipments={ infantry_equipment={id={id=1058 type=70}} infantry_equipment={id={id=1058 type=70}} } "
            "production={ military_lines={ equipment_variant_index={id=1058 type=70} active_factories=6 } "
            "equipments={ equipment={id={id=1058 type=70} amount=120} } }")
    ctx = comparing(tmp_path, model_reply(("army", "advice", "核对")), body)
    ctx.session.llm_first = True
    ask(ctx, "我现在的产线分配怎么样")
    mil = llm_summary(ctx)["mil_lines"]
    assert any(s.startswith("第1条未识别型号") and "6厂" in s for s in mil)
    assert not any("变体库存120" in s for s in mil)


def test_conflicted_numeric_and_typed_ids_never_match(tmp_path):
    body = ("production={ military_lines={ archetype=infantry_equipment active_factories=6 "
            "equipment_variant_index=1058 } "
            "equipments={ equipment={id={id=1058 type=70} type=infantry_equipment_1 amount=120} } }")
    ctx = comparing(tmp_path, model_reply(("army", "advice", "核对")), body)
    ctx.session.llm_first = True
    ask(ctx, "我现在的装备库存和产线分配怎么样")
    mil = llm_summary(ctx)["mil_lines"]
    assert any("步兵装备" in s and "6厂" in s and "变体库存" not in s for s in mil)


def test_id_only_line_and_stock_match_without_a_label_and_show_zero(tmp_path):
    body = ("production={ military_lines={ active_factories=6 equipment_variant_index={id=1058 type=70} } "
            "equipments={ equipment={id={id=1058 type=70} amount=0} } }")
    ctx = comparing(tmp_path, model_reply(("army", "advice", "核对")), body)
    ctx.session.llm_first = True
    ask(ctx, "我现在的产线分配怎么样")
    mil = llm_summary(ctx)["mil_lines"]
    assert any(s.startswith("第1条未识别型号") and "6厂" in s and "变体库存0" in s for s in mil)


def test_localized_variant_takes_precedence_over_its_generic_family(tmp_path):
    body = ('production={ military_lines={archetype=infantry_equipment equipment_variant_index={id=7 type=70} active_factories=2} '
            'naval_lines={archetype=ship_hull_submarine equipment_variant_index={id=8 type=70} active_factories=1} '
            'equipments={equipment={id={id=7 type=70} type=infantry_equipment_1 amount=257} '
            'equipment={id={id=8 type=70} type=ship_hull_submarine_2 amount=10}}}')
    ctx = comparing(tmp_path, model_reply(('army', 'advice', '核对')), body)
    ctx.session.llm_first = True
    loc = ctx.game / 'localisation' / 'simp_chinese'
    loc.mkdir(parents=True, exist_ok=True)
    (loc / 'equipment_l_simp_chinese.yml').write_text(
        'l_simp_chinese:\n infantry_equipment:0 "步兵装备"\n infantry_equipment_1:0 "步兵装备I"\n'
        ' ship_hull_submarine:0 "潜艇"\n ship_hull_submarine_2:0 "1936型潜艇"\n', encoding='utf-8-sig')
    ask(ctx, '我现在的装备库存和产线分配怎么样')
    summary = llm_summary(ctx)
    assert any('步兵装备I' in s and '变体库存257' in s for s in summary['mil_lines'])
    assert any('1936型潜艇' in s and '变体库存10' in s for s in summary['naval_lines'])


PANEL_ROWS = [("army", "advice", "结论：燃料紧张，建议停训"), ("army", "fact", "燃料库存10%"),
              ("army", "advice", "1. 修铁路"), ("mil_factory", "advice", "2. 安排军工"),
              ("army", "advice", "10船坞偏散"), ("army", "advice", "集中造潜艇")]


def test_model_fuel_row_takes_its_topic_icon_and_repeated_icons_are_suppressed(tmp_path):
    ctx = make(tmp_path, profile=True, model=model_reply(*PANEL_ROWS))
    ctx.session.llm_first = True
    ask(ctx, "现在燃料够吗")
    text = ctx.client.last_log()
    assert text.count("£fuel_texticon") == 1 and "£army_experience" not in text


def test_ordinary_model_reply_is_capped_and_detailed_reply_keeps_its_last_step(tmp_path):
    rows = PANEL_ROWS + [("army", "advice", "3. 打开科研槽")]
    ctx = make(tmp_path, profile=True, model=model_reply(*rows))
    ctx.session.llm_first = True
    ask(ctx, "现在燃料够吗")
    shown = [line for line in ctx.session.history[0][1] if line.strip()]
    assert len(shown) <= 4 and "燃料" in shown[0]
    assert all("10船坞偏散" not in line for line in shown)
    ask(ctx, "全面分析一下现在的局势")
    detailed = [line for line in ctx.session.history[0][1] if line.strip()]
    assert len(detailed) > 4 and "打开科研槽" in detailed[-1] and "集中造潜艇" in str(detailed)


def test_a_political_point_question_is_answered_locally_without_the_model(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": country_text("politics={political_power=42}")},
               model=model_reply(("army", "advice", "不应发送")))
    ctx.session.llm_first = True
    ask(ctx, "政治点还剩多少")
    assert not ctx.sent and "42" in ctx.client.last_log()


def test_group_evidence_renders_verdict_first_with_topic_icons_and_no_army_on_steps(tmp_path):
    rows = [("focus", "advice", "结论：燃料紧张"), ("research", "advice", "1. 先停训"),
            ("army", "fact", "燃料库存10%"), ("army", "advice", "2. 集中造潜艇")]
    ctx = make(tmp_path, profile=True, model=model_reply(*rows))
    ctx.session.icons.update({"research": "research_icon", "mil_factory": "mil_factory"})
    ctx.session.llm_first = True
    ask(ctx, "现在燃料够吗")
    text = ctx.client.last_log()
    assert "£research_icon" not in text
    assert "£pol_idea" not in text and "£army_experience" not in text
    assert text.count("£fuel_texticon") == 1 and "§g依据：§!" in text
    order = [text.index(part) for part in ("结论", "依据", "先停训", "集中造潜艇")]
    assert order == sorted(order)


def test_verified_focus_fallback_stays_local_when_model_fails(tmp_path):
    def fail():
        raise ModelError("provider down")

    fake_focus = FakeFocus([("focus", "前置：重进莱茵兰，耗时70天")])
    ctx = make(tmp_path, profile=True, focus=fake_focus, model=fail)
    ctx.session.llm_first = True
    ask(ctx, "吞并奥地利怎么走")
    shown = ctx.client.last_log()
    assert "重进莱茵兰" in shown and "这次没有得到回答" not in shown


def popup_rows(items, scale=1.0):
    """items: (text, column, line index). Boxes scale like the game's UI, so adjacency is tested at every size."""
    return [[Word(text, (round(column * scale), round((20 + line * 30) * scale), round(120 * scale), round(20 * scale)))]
            for text, column, line in items]


@pytest.mark.parametrize("scale", [0.75, 1.0, 1.5, 2.0])
def test_popup_wrapped_split_title_and_options_match_at_every_scale(tmp_path, scale):
    items = [("资源", 12, 0), ("谈判", 12, 1), ("接受", 12, 2), ("提议", 12, 3), ("拒绝提议", 12, 4)]
    ctx, _ = popup_ctx(tmp_path, "unused", frame=FakeFrame(popup_rows(items, scale)), profile=False)
    ask(ctx, "该怎么选")
    assert "政治点-10" in newest(ctx) and "接受提议" in newest(ctx) and not ctx.sent


def test_popup_reversed_options_are_never_taken_as_a_verified_order(tmp_path):
    items = [("资源谈判", 12, 0), ("拒绝提议", 12, 1), ("接受提议", 12, 2)]
    ctx, _ = popup_ctx(tmp_path, "unused", frame=FakeFrame(popup_rows(items)), profile=False)
    ask(ctx, "该怎么选")
    assert not ctx.sent and POPUP_UNCHECKED in newest(ctx) and "建议选" not in newest(ctx)


def test_popup_adjacent_fragments_must_share_a_column(tmp_path):
    items = [("资源谈判", 12, 0), ("接受", 12, 1), ("提议", 400, 2), ("拒绝提议", 12, 3)]
    ctx, _ = popup_ctx(tmp_path, "unused", frame=FakeFrame(popup_rows(items)), profile=False)
    ask(ctx, "该怎么选")
    assert not ctx.sent and POPUP_UNCHECKED in newest(ctx)


def test_popup_adjacent_fragments_with_a_large_gap_are_unchecked(tmp_path):
    items = [("资源谈判", 12, 0), ("接受", 12, 1), ("提议", 12, 9), ("拒绝提议", 12, 10)]
    ctx, _ = popup_ctx(tmp_path, "unused", frame=FakeFrame(popup_rows(items)), profile=False)
    ask(ctx, "该怎么选")
    assert not ctx.sent and POPUP_UNCHECKED in newest(ctx)


def stock_country(amount, shortage, fuel=None, date=None):
    parts = ["production={ equipments={ equipment={archetype=infantry_equipment amount=%d shortage=%d} } }"
             % (amount, shortage), "equipment_deficit=0", "units={ division={ id=1 army_current_supply_ratio=10 max_supply=10 } }"]
    if fuel is not None:
        parts.append("fuel_status={fuel=%d max_fuel=100}" % fuel)
    if date is not None:
        parts.append('date="%s"' % date)
    return country_text(*parts)


def test_equipment_trend_and_phase_plan_are_local(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": stock_country(75, 25, fuel=10)},
               model=model_reply(("army", "advice", "不应发送")))
    ctx.session.llm_first = True
    ask(ctx, "这局我想发展装甲部队")
    ask(ctx, "阶段计划")
    assert "先恢复战备" in newest(ctx) and not ctx.sent
    ctx.countries["GER"] = stock_country(95, 5, fuel=95)
    ask(ctx, "阶段计划")
    assert "分步推进" in newest(ctx) and "先恢复" not in newest(ctx) and not ctx.sent
    ask(ctx, "装备趋势")
    shown = newest(ctx)
    assert "库存+20" in shown and "缺口-20" in shown and "日均" not in shown and not ctx.sent


def test_trend_rollback_and_clear(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": stock_country(75, 25, fuel=10, date="1943.5.1")},
               model=model_reply(("army", "advice", "不应发送")))
    ctx.session.llm_first = True
    ask(ctx, "现在燃料多少")
    ctx.countries["GER"] = stock_country(95, 5, fuel=95, date="1943.4.1")
    ask(ctx, "装备趋势")
    assert "库存+20" not in newest(ctx) and "不足两次" in newest(ctx) and not ctx.sent
    ctx.state["player"] = "FRA"
    ctx.countries["FRA"] = stock_country(40, 0, fuel=50, date="1943.6.1")
    ask(ctx, "装备趋势")
    assert "95" not in newest(ctx) and "库存+" not in newest(ctx) and not ctx.sent
    ask(ctx, "装备趋势 查Wiki")
    assert "请单独发送" in newest(ctx) and "库存+" not in newest(ctx) and not ctx.sent


def test_popup_repeated_known_label_is_unchecked(tmp_path):
    items = [("资源谈判", 12, 0), ("接受提议", 12, 1), ("拒绝提议", 12, 2), ("接受提议", 12, 3)]
    ctx, _ = popup_ctx(tmp_path, "unused", frame=FakeFrame(popup_rows(items)), profile=False)
    ask(ctx, "该怎么选")
    assert not ctx.sent and POPUP_UNCHECKED in newest(ctx)


def test_phase_commands_stay_local_and_clear(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": stock_country(75, 25, fuel=10)},
               model=model_reply(("army", "advice", "不应发送")))
    ctx.session.llm_first = True
    ctx.session._lookup = lambda *a: pytest.fail("private command reached web")
    ask(ctx, "这局我想发展装甲部队")
    ask(ctx, "当前阶段 查Wiki 补给")
    assert not ctx.sent and "请单独发送" in newest(ctx)
    ask(ctx, "阶段计划 查Wiki 补给")
    assert not ctx.sent and "请单独发送" in newest(ctx)
    ctx.countries["GER"] = stock_country(95, 5, fuel=95)
    ask(ctx, "装备趋势")
    ask(ctx, "清空对话")
    ask(ctx, "装备趋势")
    assert "库存+" not in newest(ctx) and not ctx.sent
    ask(ctx, "我的目标")
    assert "装甲" not in newest(ctx)


@pytest.mark.parametrize("raw", [("资源谈判", "接受提议", "拒绝提议", "p@exam", "ple.com"),
                                 ("资源谈判", "接受提议", "拒绝提议", "sk-abc", "defghijkl")])
def test_split_private_event_text_never_reaches_a_request(tmp_path, raw):
    items = [(text, 12, index) for index, text in enumerate(raw)]
    ctx, _ = popup_ctx(tmp_path, "unused", frame=FakeFrame(popup_rows(items)), profile=True)
    ask(ctx, "该怎么选")
    assert not ctx.sent


def test_run_stops_on_the_first_waiting_hint_and_closes_the_session(tmp_path, monkeypatch):
    import threading

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    closed = []

    class FakePipe:
        def call(self, command, *args):
            raise pipe_client.ProbeError("no game")

    class SpySession(runtime.Session):
        def close(self):
            closed.append(True)
            super().close()

    monkeypatch.setattr(runtime.pipe_client, "Client", lambda transport: FakePipe())
    monkeypatch.setattr(runtime, "Session", SpySession)
    stop, hints = threading.Event(), []

    def report(text):
        hints.append(text)
        stop.set()

    assert runtime.run(stop=stop, report=report) == 0
    assert hints == ["等待游戏启动……"] and closed == [True]


def test_desktop_entries_open_the_native_window_and_never_a_browser(monkeypatch):
    import webbrowser
    from advisor import desktop

    calls = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(desktop, "open_window", lambda *, settings: calls.append(settings) or 0)
    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: pytest.fail("browser opened"))
    assert entry.main(["--desktop"]) == 0
    assert entry.main(["--settings"]) == 0
    assert calls == [False, True]


def test_plugin_event_get_matches_static_event_while_paused(tmp_path):
    from advisor.events import EventIndex

    game = game_dir(tmp_path)
    (game / "events").mkdir(parents=True, exist_ok=True)
    (game / "localisation" / "simp_chinese").mkdir(parents=True, exist_ok=True)
    (game / "events" / "demo.txt").write_text(
        'country_event = { id = demo.1 title = demo.1.t desc = demo.1.d '
        'option = { name = demo.1.a add_political_power = 50 } '
        'option = { name = demo.1.b add_stability = 0.05 } }',
        encoding="utf-8",
    )
    (game / "localisation" / "simp_chinese" / "demo_l_simp_chinese.yml").write_text(
        '\ufeffl_simp_chinese:\n'
        ' demo.1.t:0 "工业扩张会议"\n'
        ' demo.1.d:0 "部门提出了两份方案。"\n'
        ' demo.1.a:0 "优先加政治点"\n'
        ' demo.1.b:0 "优先稳民心"\n',
        encoding="utf-8",
    )
    ctx = make(tmp_path, profile=True, model='{"choice":1,"reason":"当前优先攒政治点"}',
               countries={"GER": country_text("date=1936.5.12.12 at_war=no politics={political_power=80}")})
    ctx.session.events = EventIndex(game)
    ctx.client.replies["event.get"] = lambda: json.dumps({
        "title": "工业扩张会议",
        "description": "部门提出了两份方案。",
        "options": ["优先加政治点", "优先稳民心"],
    }, ensure_ascii=False)
    # Works even while paused with no frame capture!
    ctx.session.paused = True
    ask(ctx, "这个事件该怎么选")
    shown = ctx.client.last_log()
    assert "工业扩张会议" in shown
    assert "建议选" in shown and "优先加政治点" in shown
    assert "政治点+50" in shown and "稳定度+5个百分点" in shown


def test_veteran_context_fields_and_leak_formatting_in_llm_first(tmp_path):
    rich = country_text(
        'date=1938.4.1.12 at_war=yes '
        'politics={ political_power=200 ideas={ civilian_economy } } '
        'diplomacy={ POL={ war=yes } HOL={ is_wargoal=yes } } '
        'production={ general_lines={ building={ type=industrial_complex active_factories=15 } } }'
    )
    reply_json = json.dumps({"lines": [
        {"icon": "army", "kind": "advice", "text": "结论：优先切战时经济并补齐步兵装备"},
        {"icon": "mil_factory", "kind": "advice", "text": "1. 改建军工保产线"},
        {"icon": "political_power", "kind": "advice", "text": "顺手提醒：政治点200，可切部分动员"},
    ]}, ensure_ascii=False)
    ctx = make(tmp_path, profile=True, countries={"GER": rich}, model=reply_json)
    ctx.session.llm_first = True
    ask(ctx, "我想走历史线")
    ask(ctx, "历史线现在怎么玩，下一步该做什么")
    sent = json.loads(ctx.sent[-1][-1]["content"])["本国摘要"]
    assert sent["game_date"] == "1938.04.01"
    assert any("交战中" in s for s in sent["diplomacy_status"])
    assert any("POL" in s for s in sent["diplomacy_status"])
    assert any("HOL" in s for s in sent["diplomacy_status"])
    assert any("德三1.20" in s for s in sent["playbook_120"])
    assert any("历史线" in s for s in sent["campaign_plan"])
    assert any("全面战争期" in s for s in sent["campaign_plan"])
    assert any("150" in s and "部分动员" in s for s in sent["coach_leaks"])
    shown = ctx.client.last_log()
    assert "§C顺手提醒：§!" in shown
    assert "\\n\\n" in shown


def test_stacked_alert_carousel_and_full_hover_tooltip(tmp_path):
    ctx = make(tmp_path, countries={"GER": country_text(THREE_ALERTS)})
    ctx.session.auto_alerts = True
    ctx.session.step()
    first = ctx.client.log_values("AI_ADVISOR_ALERT")[-1]
    assert "【紧急1/3】" in first
    tip = ctx.client.log_values("AI_ADVISOR_ALERT_TIP")[-1]
    assert "未处理事项（共3项）" in tip
    assert "1. " in tip and "2. " in tip and "3. " in tip
    ctx.clock.t = 5.0
    ctx.session.step()
    second = ctx.client.log_values("AI_ADVISOR_ALERT")[-1]
    assert "【紧急2/3】" in second
    # Resolving clears tooltip back to default
    ctx.countries["GER"] = country_text(RESOLVED_TEXT)
    ctx.clock.t = 15
    ctx.session.step()
    assert ctx.client.log_values("AI_ADVISOR_ALERT")[-1] == ""
    assert ctx.client.log_values("AI_ADVISOR_ALERT_TIP")[-1] == runtime.DEFAULT_TOGGLE_TIP


def test_full_intel_diagnoses_strait_blockade_and_respects_toggle(tmp_path):
    own = country_text(
        "convoys=100 "
        "diplomacy={ active_relations={ ENG={ war=yes } } } "
        "production={ military_lines={ active_factories=5 resources={ { resource=rubber need=8 } } } }"
    )
    reply_json = json.dumps({"lines": [
        {"icon": "supply", "kind": "advice", "text": "结论：直布罗陀海峡被ENG封锁且苏伊士已封锁"},
        {"icon": "civ_factory", "kind": "advice", "text": "1. 改建合成炼油厂补橡胶"},
    ]}, ensure_ascii=False)
    ctx = make(tmp_path, profile=True, countries={"GER": own}, model=reply_json)
    ctx.session.llm_first = True
    ctx.session.allow_full_intel = True
    ctx.client.replies.update({
        "world.meta": lambda: '1.0\x1fdate="1940.5.1.1" threat={threat=0.75} flags={SUEZ_CANAL_BLOCKED=1} country_tags={GER ENG MAL}',
        "provinces": lambda spec: "1.0\x1fprovinces={ 4135={controller=ENG} 9945={controller=ENG} 12049={controller=ENG} }",
        "states": lambda *args: "1.0\x1fstates={ 336={owner=MAL controller=MAL resources={rubber=240} buildings={industrial_complex={level=2}}} }",
        "country.any": lambda tag: "1.0\x1fpolitics={ruling_party=democratic political_power=80} units={division={}} num_ships=160 convoys=700 at_war=yes",
        "world.section": lambda name: f"1.0\x1f{name}={{}}",
    })
    ask(ctx, "为什么我买不到橡胶")
    sent_payload = json.loads(ctx.sent[-1][-1]["content"])["本国摘要"]
    assert sent_payload["game_date"] == "1940.05.01"
    assert any("直布罗陀海峡" in s and "禁贸易" in s for s in sent_payload["strait_status"])
    assert any("苏伊士运河" in s and "已封锁" in s for s in sent_payload["strait_status"])
    assert any("ENG" in s for s in sent_payload["foreign_countries"])
    assert any("MAL" in s and "橡胶" in s for s in sent_payload["region_intel"])
    assert "全图情报模式已开启" in ctx.sent[-1][0]["content"]
    assert "直布罗陀海峡" in ctx.client.last_log()

    # Toggling full_intel OFF stops all global read commands completely.
    ctx.coach.store.set_full_intel(False)
    ctx.client.calls.clear()
    ask(ctx, "现在燃料够吗")
    called = ctx.client.commands()
    assert not (called & {"world.meta", "provinces", "states", "country.any", "world.section"})

