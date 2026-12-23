import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "probe"))

import icons  # noqa: E402
import modinstall  # noqa: E402
import pipe_client  # noqa: E402
import probe  # noqa: E402
from report import Report, redact  # noqa: E402


class FakeTransport:
    def __init__(self, replies):
        self.replies = replies
        self.sent = []

    def exchange(self, data):
        fields = data.split(b"\x1f")
        self.sent.append([f.decode("utf-8", "replace") for f in fields])
        cmd = fields[0].decode("utf-8")
        reply = self.replies.get(cmd, "ERR\x1funknown")
        if callable(reply):
            reply = reply(fields)
        return reply.encode("utf-8")

    def calls(self, cmd):
        return [f for f in self.sent if f[0] == cmd]


def quiet(_):
    pass


def no_sleep(_):
    pass


def hexof(text, enc="utf-8"):
    return text.encode(enc).hex()


def test_sanitize_strips_formatting_and_control_chars():
    assert probe.sanitize('a$b[c]d§e£f@g"h\\i\n\tj') == "abcdefghij"


def test_render_uses_icon_name_without_gfx_prefix_and_literal_line_break():
    lines = [("supply", "一"), ("manpower", "二"), ("fuel", "三"), ("army", "四"), ("stability", "五")]
    text = probe.render("问题", lines, {"supply": "GFX_supply", "manpower": "GFX_manpower"})
    assert text == "问题\\n£supply 一\\n£manpower 二\\n三\\n四"


def test_render_flag_is_at_tag_with_space_and_no_exclamation():
    text = probe.render(None, [("army", "没有图标"), ("flag:GER", "德国")], {})
    assert text == "没有图标\\n@GER 德国"


def test_render_drops_forbidden_characters_from_question():
    assert probe.render("$[x]", [], {}) == "x"


def test_to_game_bytes_puts_pound_bytes_in_place_of_marker():
    assert probe.to_game_bytes("A£B", "gb18030", b"\xa3\xa3") == b"A\xa3\xa3B"
    assert probe.to_game_bytes("补给", "gb18030", b"\xa3\xa3") == "补给".encode("gb18030")


def test_parse_markers_splits_on_letters():
    data = "A£B§C\\nD".encode("utf-8")
    assert probe.parse_markers(data) == {
        "pound": b"\xc2\xa3",
        "section": b"\xc2\xa7",
        "linebreak": b"\\n",
    }
    assert probe.parse_markers(b"nothing") is None


@pytest.mark.parametrize(
    "hex_text, expected",
    [
        (hexof("补给测试"), "utf-8"),
        (hexof("补给测试", "gb18030"), "gb18030"),
        ("41424344", None),
        ("zz", None),
    ],
)
def test_detect_encoding(hex_text, expected):
    assert probe.detect_encoding(hex_text) == expected


def test_multiplayer_uses_last_launch_line():
    assert probe.multiplayer("Launching SINGLEPLAYER-game\nLaunching MULTIPLAYER-game\n") is True
    assert probe.multiplayer("Launching MULTIPLAYER-game\nLaunching SINGLEPLAYER-game\n") is False
    assert probe.multiplayer("nothing") is None


def test_launch_lines_are_capped():
    text = "\n".join("Launching SINGLEPLAYER-game %d" % i for i in range(30))
    assert len(probe.launch_lines(text)) == probe.LAUNCH_LINES_MAX


def test_client_returns_body_and_raises_on_err():
    client = pipe_client.Client(FakeTransport({"player": "OK\x1fGER", "box.get": "ERR\x1fnot seen"}))
    assert client.call("player") == "GER"
    with pytest.raises(pipe_client.ProbeError, match="not seen"):
        client.call("box.get", "ai_advisor_input")


def test_client_sends_str_and_bytes_arguments_raw():
    transport = FakeTransport({"loc.set": "OK\x1f"})
    pipe_client.Client(transport).call("loc.set", "AI_ADVISOR_LOG", b"\xc2\xa3x\\ny")
    assert transport.sent == [["loc.set", "AI_ADVISOR_LOG", "£x\\ny"]]
    raw = []

    class Raw:
        def exchange(self, data):
            raw.append(data)
            return b"OK\x1f"

    pipe_client.Client(Raw()).call("loc.set", "K", b"\xa3\xa3")
    assert raw == [b"loc.set\x1fK\x1f\xa3\xa3"]


def test_client_rejects_garbage_reply():
    client = pipe_client.Client(FakeTransport({"player": lambda f: "nonsense"}))
    with pytest.raises(pipe_client.ProbeError):
        client.call("player")


def write_gfx(folder, text, name="gfx.gfx"):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")


def test_icons_collect_full_map_from_base_and_dlc(tmp_path):
    write_gfx(
        tmp_path / "interface",
        """spriteTypes = {
            spriteType = { name = "GFX_manpower_texticon" texturefile = "gfx/texticons/manpower.dds" }
            spriteType = { name = "GFX_flag_big" texturefile = "gfx/flags/big.dds" }
            # spriteType = { name = "GFX_commented" texturefile = "gfx/texticons/c.dds" }
            spriteType = { name = "GFX_text_icon_x" texturefile = "gfx/other/x.dds" }
        }""",
    )
    write_gfx(
        tmp_path / "dlc" / "dlc1" / "interface",
        'spriteType = { name = "GFX_FUEL_TEXTICON" texturefile = "GFX\\\\texticons\\\\fuel.dds" }',
    )
    write_gfx(
        tmp_path / "integrated_dlc" / "idlc" / "interface",
        'spriteType = { name = "GFX_army_experience" texturefile = "gfx/texticons/army.dds" }',
    )
    found = icons.collect(tmp_path)
    assert found == {
        "GFX_manpower_texticon": "gfx/texticons/manpower.dds",
        "GFX_text_icon_x": "gfx/other/x.dds",
        "GFX_FUEL_TEXTICON": "GFX/texticons/fuel.dds",
        "GFX_army_experience": "gfx/texticons/army.dds",
    }


def test_icons_pick_priority_then_substring_then_fill():
    available = {
        "GFX_pol_power": "a",
        "GFX_army_experience": "b",
        "GFX_manpower_texticon": "c",
        "GFX_supply_texticon": "d",
        "GFX_fuel_texticon": "e",
        "GFX_fuel_other_long": "f",
    }
    picked = icons.pick(available)
    assert picked["political_power"] == "GFX_pol_power"
    assert picked["army"] == "GFX_army_experience"
    assert picked["manpower"] == "GFX_manpower_texticon"
    assert picked["supply"] == "GFX_supply_texticon"
    assert picked["fuel"] == "GFX_fuel_texticon"
    assert "stability" in picked and picked["stability"] in available


def test_icons_pick_substring_shortest_wins():
    picked = icons.pick({"GFX_stab_a_long_name": "a", "GFX_stability_x": "b", "GFX_organisation_icon": "c"})
    assert picked["stability"] == "GFX_stability_x"
    assert picked["organisation"] == "GFX_organisation_icon"


def test_icons_fill_gives_every_sample_concept_an_icon():
    for names in (["GFX_only_one", "GFX_second"], ["GFX_a1", "GFX_bb22", "GFX_ccc333", "GFX_dddd4444"]):
        picked = icons.pick({n: "x" for n in names})
        for concept in icons.SAMPLE_CONCEPTS:
            assert concept in picked
    assert icons.pick({}) == {}


def test_icons_reference_drops_gfx_prefix():
    assert icons.reference("GFX_supply") == "supply"
    assert icons.reference("plain") == "plain"


@pytest.mark.parametrize(
    "text, expected",
    [
        ('path "C:\\\\Users\\\\Alice\\\\Steam"', 'path "~\\\\Steam"'),
        ("C:/Users/Alice/x", "~/x"),
        ("c:\\users\\alice\\x", "~\\x"),
        ("C:\\Users\\Alice\\Steam", "~\\Steam"),
    ],
)
def test_redact_handles_json_escaped_forward_and_any_case(text, expected):
    home = "C:\\Users\\Alice"
    result = redact(text, home)
    assert result == expected
    assert "alice" not in result.lower()


def test_report_redacts_home_in_written_files(tmp_path):
    home = str(tmp_path / "home" / "alice")
    report = Report(tmp_path / "out", home=home)
    report.write("summary.txt", "exe at " + home + "\\Steam\\hoi4.exe")
    assert (tmp_path / "out" / "summary.txt").read_text(encoding="utf-8") == "exe at ~\\Steam\\hoi4.exe"


def test_missing_patterns_counts_ambiguity_and_either_box_dtor():
    ok = {"rva": 16, "count": 1}
    scan = {name: ok for name in ["loc_loader", "localize", "tag_parse", "country_by_id", "tag_name",
                                  "writer_ctor", "mem_file", "box_insert", "box_set"]}
    scan["box_dtor"] = {"rva": None, "count": 0}
    scan["box_dtor_old"] = {"rva": 32, "count": 1}
    assert probe.missing_patterns(scan) == []
    scan["loc_loader"] = {"rva": None, "count": 2}
    scan["box_dtor_old"] = {"rva": None, "count": 0}
    assert probe.missing_patterns(scan) == ["loc_loader", "box_dtor/box_dtor_old"]
    assert probe.missing_message(2) == "有 2 项没有识别，请把游戏目录里的 hoi4.exe 也发给开发者"


def test_new_report_name_never_reuses_existing(tmp_path):
    now = datetime(2026, 12, 23, 10, 30, 0)
    first = probe.new_report_name(tmp_path, now)
    assert first == "report-20261223-103000"
    (tmp_path / (first + ".zip")).write_bytes(b"old")
    second = probe.new_report_name(tmp_path, now)
    assert second == "report-20261223-103000-2"


def test_ask_mode_reprompts_until_1_or_2():
    answers = iter(["x", "2"])
    assert probe.ask_mode(ask=lambda _: next(answers)) == "multi"
    assert probe.ask_mode(ask=lambda _: "1") == "single"


def make_game(tmp_path, exe_name="hoi4.exe", with_icons=True):
    game = tmp_path / "game"
    game.mkdir(exist_ok=True)
    if with_icons:
        write_gfx(game / "interface",
                  'spriteType = { name = "GFX_supply_texticon" texturefile = "gfx/texticons/s.dds" }\n'
                  'spriteType = { name = "GFX_manpower_texticon" texturefile = "gfx/texticons/m.dds" }')
    (game / exe_name).write_bytes(b"MZ")
    return game


ALL_PATTERNS = ["loc_loader", "localize", "tag_parse", "country_by_id", "tag_name", "writer_ctor", "mem_file",
                "box_insert", "box_set", "box_dtor", "box_dtor_old"]


def full_scan(bad=None):
    scan = {}
    for i, name in enumerate(ALL_PATTERNS):
        scan[name] = {"rva": 4096 + i, "count": 1}
    scan["box_dtor_old"] = {"rva": None, "count": 0}
    scan.update(bad or {})
    return scan


def fake_game(game, *, modules_text=True, encoding_seq=None, questions=(), players=("GER",),
              status_failures=0, bad_scan=None):
    state = {"questions": list(questions), "players": list(players), "enc": list(encoding_seq or []),
             "status_fail": status_failures, "log": []}

    def status(_):
        if state["status_fail"]:
            state["status_fail"] -= 1
            return "ERR\x1fnot ready"
        return "OK\x1f" + json.dumps({
            "version": None, "plugin": "0.1.0", "exe": str(game / "hoi4.exe"), "pid": 7, "language": None,
            "modules": {"text": modules_text, "box": modules_text, "data": True}, "present": True,
            "scan": full_scan(bad_scan),
            "frame_thread": 2, "hwnd": 3,
        })

    def loc_hex(fields):
        key = fields[1].decode("utf-8")
        if key == probe.ENCODING_KEY:
            if state["enc"]:
                return "OK\x1f" + state["enc"].pop(0)
            return "OK\x1f" + hexof("补给测试")
        if key == probe.MARKERS_KEY:
            return "OK\x1f" + hexof("A£B§C\\nD")
        return "OK\x1f" + hexof(key)

    def player(_):
        return "OK\x1f" + (state["players"].pop(0) if len(state["players"]) > 1 else state["players"][0])

    def loc_set(fields):
        state["log"].append(fields[2])
        return "OK\x1f"

    def poll(_):
        return "OK\x1f" + state["questions"].pop(0) if state["questions"] else "ERR\x1fempty"

    def world(fields):
        return "OK\x1f" + json.dumps({"class": ".?AVCGameState@@", "attempted": True, "ok": True, "ms": 1.0,
                                      "size": 10, "partial_size": 0, "tail": "", "error": None, "slots": []})

    responses = {
        "status": status, "loc.hex": loc_hex, "player": player, "loc.set": loc_set,
        "submit.poll": poll, "country": lambda f: "OK\x1f12.500\x1f\tGER={\n\tgold=1\n\t}",
        "world": world,
    }
    return FakeTransport(responses), state


def write_log(tmp_path, text):
    path = tmp_path / "game.log"
    path.write_text(text, encoding="utf-8")
    return path


def test_session_full_flow_single_player(tmp_path):
    game = make_game(tmp_path)
    transport, state = fake_game(game, questions=["为什么打不动？"])
    game_log = write_log(tmp_path, "Launching SINGLEPLAYER-game\n")
    session = probe.run(pipe_client.Client(transport), tmp_path / "rep", tmp_path / "rep.zip", game_log,
                        "single", sleep=no_sleep, notify=quiet, max_polls=3)
    assert session.ready and session.error is None
    assert (tmp_path / "rep.zip").is_file()
    assert "gold=1" not in (tmp_path / "rep" / "summary.txt").read_text(encoding="utf-8")
    assert json.loads((tmp_path / "rep" / "world.json").read_text(encoding="utf-8"))["attempted"] is True
    assert (tmp_path / "rep" / "country.txt").read_text(encoding="utf-8").startswith("\tGER")
    last = state["log"][-1].decode("utf-8")
    assert last.startswith("为什么打不动？\\n")
    assert b"\xc2\xa3supply_texticon " in state["log"][-1]
    assert "@GER 本国国旗测试".encode("utf-8") in state["log"][0]
    assert b"\xc2\xa3" in state["log"][-1]
    icons_json = json.loads((tmp_path / "rep" / "icons.json").read_text(encoding="utf-8"))
    assert icons_json["count"] == 2
    assert "GFX_supply_texticon" in icons_json["available"]
    assert icons_json["picked"]["supply"] == "GFX_supply_texticon"
    assert (tmp_path / "rep" / "markers.json").is_file()


def test_session_skips_world_when_multiplayer_chosen_or_logged(tmp_path):
    game = make_game(tmp_path)
    transport, _ = fake_game(game, questions=["提问"])
    session = probe.run(pipe_client.Client(transport), tmp_path / "rep", tmp_path / "rep.zip",
                        write_log(tmp_path, "Launching SINGLEPLAYER-game\n"), "multi",
                        sleep=no_sleep, notify=quiet, max_polls=2)
    assert transport.calls("world") == []
    assert "多人" in session.events[0]["world"]["skipped"]

    transport2, _ = fake_game(game, questions=["提问"])
    session2 = probe.run(pipe_client.Client(transport2), tmp_path / "rep2", tmp_path / "rep2.zip",
                         write_log(tmp_path, "Launching MULTIPLAYER-game\n"), "single",
                         sleep=no_sleep, notify=quiet, max_polls=2)
    assert transport2.calls("world") == []
    assert "游戏日志" in session2.events[0]["world"]["skipped"]


def test_session_rereads_player_on_every_question(tmp_path):
    game = make_game(tmp_path)
    transport, _ = fake_game(game, questions=["一", "二"], players=["GER", "GER", "FRA"])
    probe.run(pipe_client.Client(transport), tmp_path / "rep", tmp_path / "rep.zip",
              write_log(tmp_path, ""), "single", sleep=no_sleep, notify=quiet, max_polls=4)
    countries = [c[1] for c in transport.calls("country")]
    assert countries == ["GER", "FRA"]


def test_session_waits_for_encoding_and_reports_progress(tmp_path):
    game = make_game(tmp_path)
    transport, _ = fake_game(game, encoding_seq=[probe.ENCODING_KEY.encode().hex(),
                                                 probe.ENCODING_KEY.encode().hex()])
    messages = []
    session = probe.run(pipe_client.Client(transport), tmp_path / "rep", tmp_path / "rep.zip",
                        write_log(tmp_path, ""), "single", sleep=no_sleep, notify=messages.append, max_polls=1)
    assert session.ready
    assert any("正在等待插件读到游戏文字" in m for m in messages)
    assert len(transport.calls("loc.hex")) >= 3


def test_session_waits_for_plugin_with_messages(tmp_path):
    game = make_game(tmp_path)
    transport, _ = fake_game(game, status_failures=3)
    messages = []
    session = probe.run(pipe_client.Client(transport), tmp_path / "rep", tmp_path / "rep.zip",
                        write_log(tmp_path, ""), "single", sleep=no_sleep, notify=messages.append, max_polls=1)
    assert session.ready
    assert any("等待插件响应" in m for m in messages)


def test_text_unavailable_writes_report_immediately_with_missing_patterns(tmp_path):
    game = make_game(tmp_path)
    transport, _ = fake_game(game, modules_text=False, bad_scan={"localize": {"rva": None, "count": 0}})
    session = probe.run(pipe_client.Client(transport), tmp_path / "rep", tmp_path / "rep.zip",
                        write_log(tmp_path, ""), "single", sleep=no_sleep, notify=quiet)
    assert not session.ready
    assert transport.calls("loc.hex") == []
    summary = (tmp_path / "rep" / "summary.txt").read_text(encoding="utf-8")
    assert "文字模块不可用" in summary
    assert "有 1 项没有识别" in summary
    assert "localize" in summary
    assert (tmp_path / "rep.zip").is_file()


def test_quit_key_stops_the_loop(tmp_path):
    game = make_game(tmp_path)
    transport, _ = fake_game(game, questions=[])
    calls = {"n": 0}

    def quit_after_three():
        calls["n"] += 1
        return calls["n"] > 3

    session = probe.run(pipe_client.Client(transport), tmp_path / "rep", tmp_path / "rep.zip",
                        write_log(tmp_path, ""), "single", sleep=no_sleep, quit_check=quit_after_three,
                        notify=quiet)
    assert session.ready
    assert (tmp_path / "rep.zip").is_file()


def test_zip_is_rebuilt_after_each_question(tmp_path, monkeypatch):
    game = make_game(tmp_path)
    transport, _ = fake_game(game, questions=["甲", "乙"])
    zips = []
    original = Report.zip_to

    def spy(self, zip_path):
        zips.append(str(zip_path))
        return original(self, zip_path)

    monkeypatch.setattr(Report, "zip_to", spy)
    probe.run(pipe_client.Client(transport), tmp_path / "rep", tmp_path / "rep.zip",
              write_log(tmp_path, ""), "single", sleep=no_sleep, notify=quiet, max_polls=3)
    assert len(zips) >= 3


def test_plugin_log_and_launch_lines_go_into_report(tmp_path):
    game = make_game(tmp_path)
    home = str(tmp_path / "Alice")
    (game / "hoi4_ai_advisor.log").write_text("loaded from " + home + "\\hoi4.exe\n", encoding="utf-8")
    transport, _ = fake_game(game)
    log = write_log(tmp_path, "Launching SINGLEPLAYER-game A\nnoise\nLaunching SINGLEPLAYER-game B\n")
    probe.run(pipe_client.Client(transport), tmp_path / "rep", tmp_path / "rep.zip", log, "single",
              sleep=no_sleep, notify=quiet, max_polls=1, home=home)
    plugin_log = (tmp_path / "rep" / "plugin_log.txt").read_text(encoding="utf-8")
    assert home not in plugin_log and "~" in plugin_log
    launches = (tmp_path / "rep" / "game_log_launch.txt").read_text(encoding="utf-8")
    assert launches.count("Launching") == 2


def test_markers_and_gb_encoding_drive_the_log_bytes(tmp_path):
    game = make_game(tmp_path)
    pound = b"\xa3\xa3"
    markers = b"A" + pound + b"B" + b"C" + b"\\n" + b"D"

    def loc_hex(fields):
        if fields[1].decode("utf-8") == probe.ENCODING_KEY:
            return "OK\x1f" + hexof("补给测试", "gb18030")
        return "OK\x1f" + markers.hex()

    transport, state = fake_game(game)
    transport.replies["loc.hex"] = loc_hex
    probe.run(pipe_client.Client(transport), tmp_path / "rep", tmp_path / "rep.zip",
              write_log(tmp_path, ""), "single", sleep=no_sleep, notify=quiet, max_polls=0)
    welcome = state["log"][0]
    assert "插件已连接".encode("gb18030") in welcome
    assert pound in welcome
    assert "@GER".encode("gb18030") in welcome
    saved = json.loads((tmp_path / "rep" / "markers.json").read_text(encoding="utf-8"))
    assert saved["pound_hex"] == pound.hex()
    assert saved["text_encoding"] == "gb18030"


def test_wait_for_status_gives_up_after_timeout_with_message():
    class Dead:
        def exchange(self, data):
            return b"ERR\x1fdead"

    with pytest.raises(pipe_client.ProbeError, match="插件没有响应"):
        probe.wait_for_status(pipe_client.Client(Dead()), sleep=no_sleep, notify=quiet, timeout=3)


def installer_setup(tmp_path, monkeypatch, foreign_mod):
    base = tmp_path / "base"
    src = base / "payload" / "mod" / "ai_advisor"
    (src / "interface").mkdir(parents=True)
    (src / "descriptor.mod").write_text('name="随军参谋（第 0 步测试包）"\nversion="0.1.0"\n', encoding="utf-8")
    (base / "payload" / modinstall.PLUGIN_DLL).write_bytes(b"MZ" + modinstall.MARKER.encode("utf-16-le"))
    game = tmp_path / "game"
    game.mkdir()
    docs = tmp_path / "docs"
    user = docs / "Paradox Interactive" / "Hearts of Iron IV"
    (user / "mod").mkdir(parents=True)
    if foreign_mod:
        (user / "mod" / "ai_advisor.mod").write_text('name="someone"\n', encoding="utf-8")
    monkeypatch.setattr(modinstall, "game_running", lambda *a, **k: False)
    monkeypatch.setattr(modinstall, "_resolve_game_dir", lambda: game)
    monkeypatch.setattr(modinstall, "documents_dir", lambda: docs)
    return base, game


def test_refused_mod_leaves_plugin_untouched(tmp_path, monkeypatch, capsys):
    base, game = installer_setup(tmp_path, monkeypatch, foreign_mod=True)
    assert modinstall.main(["modinstall.py", "install"], base=base) == 5
    assert not (game / modinstall.PLUGIN_DLL).exists()
    assert "未做任何修改" in capsys.readouterr().out


def test_permission_error_asks_for_administrator(tmp_path, monkeypatch, capsys):
    base, game = installer_setup(tmp_path, monkeypatch, foreign_mod=False)

    def denied(*a, **k):
        raise PermissionError(13, "denied")

    monkeypatch.setattr(modinstall, "install_plugin", denied)
    assert modinstall.main(["modinstall.py", "install"], base=base) == 6
    out = capsys.readouterr().out
    assert "以管理员身份运行" in out and "关闭钢铁雄心4" in out


OTHER_PLUGINS = ["version.dll", "winhttp.dll", "winmm.dll"]


def test_other_plugins_stay_byte_identical_through_install_and_uninstall(tmp_path, monkeypatch, capsys):
    base, game = installer_setup(tmp_path, monkeypatch, foreign_mod=False)
    originals = {}
    for index, name in enumerate(OTHER_PLUGINS):
        data = bytes(range(256)) * (4 + index) + name.encode()
        (game / name).write_bytes(data)
        originals[name] = data
    assert modinstall.main(["modinstall.py", "install"], base=base) == 0
    assert (game / modinstall.PLUGIN_DLL).is_file()
    for name, data in originals.items():
        assert (game / name).read_bytes() == data, name
    assert modinstall.main(["modinstall.py", "uninstall"], base=base) == 0
    assert not (game / modinstall.PLUGIN_DLL).exists()
    for name, data in originals.items():
        assert (game / name).read_bytes() == data, name


def test_foreign_xinput1_3_is_refused_and_untouched(tmp_path, monkeypatch, capsys):
    base, game = installer_setup(tmp_path, monkeypatch, foreign_mod=False)
    foreign = b"someone else's xinput"
    (game / modinstall.PLUGIN_DLL).write_bytes(foreign)
    assert modinstall.main(["modinstall.py", "install"], base=base) == 5
    assert (game / modinstall.PLUGIN_DLL).read_bytes() == foreign
