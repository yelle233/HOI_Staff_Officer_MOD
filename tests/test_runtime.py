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
from advisor.coach import Coach  # noqa: E402
from advisor.focus import FocusIndex  # noqa: E402
from advisor.settings import Store  # noqa: E402
from advisor.transport import ModelError  # noqa: E402

KEY = "AI_ADVISOR_ENCODING"
MARKERS_KEY = "AI_ADVISOR_MARKERS"
SINGLE = "Launching SINGLEPLAYER-game\n"
MULTI = "Launching MULTIPLAYER-game\n"
ALLOWED_CMDS = {"status", "loc.hex", "player", "country", "loc.set", "submit.poll"}
ALLOWED_KEYS = {"AI_ADVISOR_LOG", "AI_ADVISOR_STATUS", "AI_ADVISOR_TITLE"}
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


def test_icons_use_exact_mapping_and_fallback_to_army(tmp_path):
    rows = [("focus", "advice", "推进国策"), ("railway", "advice", "修铁路"), ("fuel", "advice", "补充燃料")]
    ctx = make(tmp_path, profile=True, model=model_reply(*rows))
    ask(ctx, "问题")
    text = ctx.client.last_log()
    assert "£pol_idea 推进国策" in text
    assert "£army_experience 修铁路" in text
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


def test_real_focus_index_without_rules_gives_hint_and_no_model(tmp_path):
    ctx = make(tmp_path, polls=["国策怎么走"])
    ctx.session.focus = FocusIndex(ctx.game)
    ctx.session.step()
    assert ctx.sent == [] and ctx.coach.asks == 0
    assert "请说出目标国策" in ctx.client.last_log()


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


def test_metric_follow_up_sends_only_the_current_reading(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": country_text("command_power=22")},
               model=model_reply(("supply", "advice", "先补充指挥点")), polls=["现在指挥点有多少？"])
    ctx.session.step()
    ctx.countries["GER"] = country_text("command_power=33 manpower=500")
    ask(ctx, "为什么？")
    assert len(ctx.sent) == 1
    assert json.loads(ctx.sent[0][-1]["content"])["本国摘要"] == {"tag": "GER", "command_power": 33}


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
    ctx.log_path.write_text(SINGLE + "more output\n", encoding="utf-8")
    ask(ctx, "第二问")
    assert "你：第一问" in ctx.client.last_log()
    assert "你：第二问" in ctx.client.last_log()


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
    ctx = make(tmp_path, polls=["Q1", "Q2", "Q3", "Q4", "Q5"])
    for _ in range(5):
        ctx.session.step()
    text = ctx.client.last_log()
    assert "你：Q1" not in text
    assert text.index("你：Q5") < text.index("你：Q4") < text.index("你：Q3") < text.index("你：Q2")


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
    assert "随军参谋 0.2.0 OK" in result.stdout


def test_check_fails_when_setup_page_is_missing(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(entry, "SETUP_PAGE", tmp_path / "missing.html")
    assert entry.main(["--check"]) == 1


def test_settings_failure_is_sanitized(monkeypatch, capsys):
    from advisor import settings
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(settings, "configure", lambda store: (_ for _ in ()).throw(ModelError("config")))
    assert entry.main(["--settings"]) == 1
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


def test_fuel_question_sends_only_fuel_from_a_populated_country(tmp_path):
    country = country_text(
        "fuel_status={fuel=10 max_fuel=100} manpower=3000 command_power=25 equipment_deficit=18 "
        "research_slot=2 research={ empty={ } } "
        "production={ military_lines={ active_factories=2 requested_factories=3 } }")
    ctx = make(tmp_path, profile=True, countries={"GER": country},
               model=model_reply(("fuel", "advice", "先暂停非必要演习")), polls=["燃料用得太快该怎么办"])
    ctx.session.step()
    assert json.loads(ctx.sent[0][-1]["content"])["本国摘要"] == {"tag": "GER", "fuel_pct": 10}
