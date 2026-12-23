import subprocess
import zlib
from pathlib import Path
from unittest.mock import Mock

import pytest

from advisor.capture import Capture, Frame, _png, ocr_lines, parse_ocr
from advisor.observation import Observation, Word, battle_lines, battle_topic, observe

RESOLVE = {"德奥合并": "GER_anschluss"}.get
ROOT = Path(__file__).resolve().parent.parent
GAME = r"C:\Games\Hearts of Iron IV\hoi4.exe"


def lines(*texts):
    return [[Word(text, (10, 30 * i, 200, 20))] for i, text in enumerate(texts)]


def token_frame(token, box=(10, 60, 60, 20), extra=()):
    return FakeFrame([[Word("我方进攻修正", (10, 0, 200, 20))], [Word("渡河", (10, 30, 200, 20))],
                      [Word(token, box)], *extra])


class FakeFrame:
    def __init__(self, rows, valid=True, on_read=None):
        self.rows, self._valid, self.on_read = rows, valid, on_read
        self.reads, self.crops = 0, []

    def valid(self):
        return self._valid

    def read(self):
        self.reads += 1
        if self.on_read:
            self.on_read(self)
        return self.rows if self._valid else []

    def crop(self, box):
        self.crops.append(box)
        return b"\x89PNG-fake"


def test_specific_battle_is_not_a_country_aggregate():
    a = battle_lines(Observation(modifier="渡河", percent=-30))
    b = battle_lines(Observation(modifier="地形", percent=-15))
    assert "渡河" in str(a) and "地形" in str(b) and a != b
    assert not battle_lines(Observation())


def test_battle_actions_are_actionable_and_name_the_modifier():
    assert ("army", "改从不用渡河的方向进攻") in battle_lines(Observation(modifier="渡河", percent=-30))
    assert ("army", "尝试多方向进攻，削弱要塞效果") in battle_lines(Observation(modifier="要塞", percent=-20))


def test_local_read_needs_one_friendly_marker_an_exact_modifier_and_a_negative_percent():
    assert observe(FakeFrame(lines("我方进攻修正", "渡河", "-30%")), "这场为什么打不动", RESOLVE) == Observation(
        modifier="渡河", percent=-30.0)
    assert observe(FakeFrame(lines("我方进攻修正", "渡河-30%")), "这场为什么打不动", RESOLVE).percent == -30.0


def test_colon_and_unicode_minus_are_read_locally():
    assert observe(FakeFrame(lines("我方进攻修正：", "渡河：-30%")), "这场为什么打不动", RESOLVE).percent == -30.0
    assert observe(FakeFrame(lines("我方进攻修正", "渡河−30%")), "这场为什么打不动", RESOLVE).percent == -30.0


def test_two_words_on_one_row_are_a_valid_local_reading():
    rows = [[Word("我方进攻修正", (10, 0, 200, 20))], [Word("渡河", (10, 30, 60, 20)), Word("-30%", (80, 30, 60, 20))]]
    assert observe(FakeFrame(rows), "这场为什么打不动", RESOLVE).percent == -30.0


def test_unrelated_lines_outside_the_friendly_block_do_not_block_a_local_read():
    assert observe(FakeFrame(lines("地图提示", "我方进攻修正", "渡河", "-30%")), "这场为什么打不动", RESOLVE).percent == -30.0


def test_missing_side_or_marker_gives_no_battle_claim():
    assert observe(FakeFrame(lines("敌方进攻修正", "渡河", "-30%")), "这场为什么打不动", RESOLVE) == Observation()
    assert observe(FakeFrame(lines("渡河", "-30%")), "这场为什么打不动", RESOLVE) == Observation()


@pytest.mark.parametrize("rows", [
    ["我方进攻修正", "渡河", "+30%"],
    ["我方进攻修正", "渡河", "-10~-20%"],
    ["我方进攻修正", "渡河", "-30%", "渡河", "-10%"],
    ["我方进攻修正", "渡河", "地形", "-30%"],
    ["我方进攻修正", "渡河", "-30%", "-40%"],
    ["我方进攻修正", "我方部队", "渡河", "-30%"],
    ["我方进攻修正", "渡河", "-30%", "敌方进攻修正"],
])
def test_positive_ranges_duplicates_and_conflicts_are_rejected_without_vision(rows):
    vision = Mock(return_value="-30%")
    assert observe(FakeFrame(lines(*rows)), "这场为什么打不动", RESOLVE, vision) == Observation()
    vision.assert_not_called()


def test_credentials_or_chat_near_the_number_refuse_the_battle():
    rows = lines("我方进攻修正", "渡河", "-30%", "密码：abc")
    assert observe(FakeFrame(rows), "这场为什么打不动", RESOLVE) == Observation()


def test_expired_or_consumed_frame_is_never_read():
    frame = FakeFrame(lines("我方进攻修正", "渡河", "-30%"), valid=False)
    assert observe(frame, "这场为什么打不动", RESOLVE) == Observation()
    assert frame.reads == 0


def test_frame_that_goes_stale_during_ocr_gives_nothing():
    frame = FakeFrame(lines("我方进攻修正", "渡河", "-30%"), on_read=lambda f: setattr(f, "_valid", False))
    assert observe(frame, "这场为什么打不动", RESOLVE) == Observation()


def test_local_success_makes_no_model_request():
    vision = Mock(return_value="-40%")
    assert observe(FakeFrame(lines("我方进攻修正", "渡河", "-30%")), "这场为什么打不动", RESOLVE, vision).percent == -30.0
    vision.assert_not_called()


def test_ambiguous_digits_use_one_exact_token_crop_and_return_only_a_confirmed_candidate():
    frame = token_frame("-3O%")
    vision = Mock(return_value="-30%")
    found = observe(frame, "这场为什么打不动", RESOLVE, vision)
    assert found == Observation(modifier="渡河", percent=-30.0, via_image=True)
    assert "请核对" in str(battle_lines(found))
    assert vision.call_count == 1 and frame.crops == [(10, 60, 60, 20)]


def test_two_words_on_one_row_can_also_be_refined_by_one_crop():
    rows = [[Word("我方进攻修正", (10, 0, 200, 20))], [Word("渡河", (10, 30, 60, 20)), Word("-3O%", (10, 60, 60, 20))]]
    frame = FakeFrame(rows)
    vision = Mock(return_value="-30%")
    assert observe(frame, "这场为什么打不动", RESOLVE, vision).percent == -30.0
    assert frame.crops == [(10, 60, 60, 20)] and vision.call_count == 1


@pytest.mark.parametrize("frame", [
    token_frame("-3O%", box=(10, 60, 200, 20)),            # aspect 10:1
    token_frame("-3O%", box=(10, 60, 6, 4)),                # too small
    token_frame("-3O%", box=(10, 60, 129, 20)),             # wider than 128
    token_frame("-3O%", box=(10, 400, 60, 20)),             # distant from the modifier
    token_frame("-3O%", extra=[[Word("密码", (40, 62, 60, 20))]]),  # private word overlapping the token
    token_frame("-3O%", extra=[[Word("-3O%", (10, 60, 60, 20))]]),  # duplicate token
    FakeFrame([[Word("我方进攻修正", (10, 0, 200, 20))], [Word("我方部队", (10, 30, 200, 20))],
               [Word("渡河", (10, 60, 60, 20))], [Word("-3O%", (10, 90, 60, 20))]]),  # multiple markers
    token_frame("-3O%", extra=[[Word("地图", (10, 90, 60, 20))]]),  # unrelated line anywhere in the frame
])
def test_cloud_refuses_unsafe_geometry_and_context_before_any_model_call(frame):
    vision = Mock(return_value="-30%")
    assert observe(frame, "这场为什么打不动", RESOLVE, vision) == Observation()
    vision.assert_not_called()


@pytest.mark.parametrize("answer", ["-40%", "", "-30.5%", "-30", "sure"])
def test_vision_answer_must_match_known_digits_and_refusals_are_silent_after_a_real_call(answer):
    vision = Mock(return_value=answer)
    assert observe(token_frame("-3O%"), "这场为什么打不动", RESOLVE, vision) == Observation()
    assert vision.call_count == 1


def test_vision_timeout_is_a_silent_refusal_after_a_real_call():
    vision = Mock(side_effect=TimeoutError("slow"))
    assert observe(token_frame("-3O%"), "这场为什么打不动", RESOLVE, vision) == Observation()
    assert vision.call_count == 1


def test_vision_exception_is_a_silent_refusal_after_a_real_call():
    vision = Mock(side_effect=RuntimeError("x"))
    assert observe(token_frame("-3O%"), "这场为什么打不动", RESOLVE, vision) == Observation()
    assert vision.call_count == 1


def test_frame_that_goes_stale_after_vision_gives_nothing():
    frame = token_frame("-3O%")
    assert observe(frame, "这场为什么打不动", RESOLVE, lambda png: (setattr(frame, "_valid", False), "-30%")[1]) == Observation()


def test_uncertain_context_never_reaches_vision():
    frame = FakeFrame(lines("我方进攻修正", "渡河", "-3O%", "地形"))
    vision = Mock(return_value="-30%")
    assert observe(frame, "这场为什么打不动", RESOLVE, vision) == Observation()
    vision.assert_not_called()


def test_generic_question_never_uses_vision_but_can_read_a_visible_local_modifier():
    vision = Mock(return_value="-30%")
    assert observe(token_frame("-3O%"), "为什么打不动", RESOLVE, vision) == Observation()
    vision.assert_not_called()
    assert observe(FakeFrame(lines("我方进攻修正", "渡河", "-30%")), "为什么打不动", RESOLVE).percent == -30.0


def test_exact_focus_title_only_counts_inside_a_tooltip_with_a_near_anchor():
    assert observe(FakeFrame(lines("德奥合并", "前置国策")), "国策怎么走", RESOLVE).focus == "GER_anschluss"
    assert observe(FakeFrame(lines("德奥合并", "a", "b", "前置国策")), "国策怎么走", RESOLVE).focus == "GER_anschluss"
    assert observe(FakeFrame(lines("德奥合并", "a", "b", "c", "前置国策")), "国策怎么走", RESOLVE).focus is None
    assert observe(FakeFrame(lines("德奥合并")), "国策怎么走", RESOLVE).focus is None


@pytest.mark.parametrize("question,topic", [
    ("这里为什么打不动", "specific"), ("当前战斗怎么样", "specific"), ("为什么打不动", "generic"),
    ("我要进攻", None), ("国策怎么走", None),
])
def test_battle_topic_is_explicit(question, topic):
    assert battle_topic(question) == topic


def test_frame_crop_limits_are_enforced_in_the_frame_itself():
    frame = Frame(bytes(200 * 100 * 4), 200, 100, owner=None, hwnd=1, expires=0)
    assert frame.crop((0, 0, 129, 10)) is None
    assert frame.crop((0, 0, 7, 10)) is None
    assert frame.crop((0, 0, 10, 20)) is None
    assert frame.crop((0, 0, 8, 6)) is not None
    assert frame.crop((0, 0, 128, 48)) is not None
    assert frame.crop((190, 90, 20, 20)) is None


def test_frame_crop_refuses_the_full_frame_and_returns_only_the_box():
    frame = Frame(bytes(40 * 30 * 4), 40, 30, owner=None, hwnd=1, expires=0)
    assert frame.crop((0, 0, 40, 30)) is None
    width, height, _ = _decode(frame.crop((0, 0, 20, 10)))
    assert (width, height) == (20, 10)


def test_frame_crop_is_monochrome():
    colour = bytes([10, 200, 30, 0] * (40 * 30))
    _, _, data = _decode(Frame(colour, 40, 30, owner=None, hwnd=1, expires=0).crop((0, 0, 20, 10)))
    assert set(data) <= {0, 255}


def _decode(png):
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
    data = zlib.decompress(png[33 + 8: 33 + 8 + int.from_bytes(png[33:37], "big")])
    return width, height, data


def test_png_is_well_formed_and_monochrome_crops_are_pure_black_or_white():
    pixels = bytes([0, 0, 0, 255, 255, 255, 255, 255, 0, 0, 255, 0] * 2)  # BGRX: black, white, blue, green
    width, height, data = _decode(_png(pixels, 3, 2, mono=True))
    assert (width, height) == (3, 2)
    values = {data[i] for i in range(len(data)) if i % 10}  # skip filter bytes
    assert values <= {0, 255}


def test_png_full_colour_round_trips_pixels_in_rgb_order():
    pixels = bytes([10, 20, 30, 255])  # BGRX
    _, _, data = _decode(_png(pixels, 1, 1))
    assert data == bytes([0, 30, 20, 10])


def test_ocr_lines_parse_bounds_and_reject_bad_shapes():
    raw = b'{"words":[{"text":"\xe6\x8b\x9b","x":1,"y":2,"w":3,"h":4}]}\n'
    assert parse_ocr(raw) == [[Word("招", (1, 2, 3, 4))]]
    with pytest.raises(ValueError):
        parse_ocr(b'{"words":[{"text":"x","x":-1,"y":0,"w":1,"h":1}]}\n')
    with pytest.raises(ValueError):
        parse_ocr(b"not json\n")


def test_ocr_calls_system_powershell_with_fixed_script_and_fails_closed(monkeypatch):
    seen = {}

    def run(args, **kwargs):
        seen.update(args=args, **kwargs)
        return subprocess.CompletedProcess(args, 0, stdout=b"")

    monkeypatch.setattr(subprocess, "run", run)
    assert ocr_lines(b"png") == []
    assert seen["args"][0].lower().endswith("powershell.exe") and seen["args"][1:4] == ["-NoProfile", "-NonInteractive", "-File"]
    assert seen["args"][4].endswith("ocr.ps1") and seen["input"] == b"png" and seen["timeout"] == 6

    monkeypatch.setattr(subprocess, "run", Mock(side_effect=subprocess.TimeoutExpired("x", 6)))
    assert ocr_lines(b"png") == []
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: subprocess.CompletedProcess(args, 2, stdout=b""))
    assert ocr_lines(b"png") == []


def test_ocr_script_is_ascii_loads_winrt_explicitly_and_writes_no_images():
    text = (ROOT / "advisor" / "ocr.ps1").read_bytes()
    assert all(byte < 128 for byte in text)
    script = text.decode("ascii")
    for needle in ("DataWriter", "OcrEngine", "zh-Hans", "WindowsRuntimeSystemExtensions", "BitmapDecoder",
                   "SoftwareBitmap", "OcrResult", "::new("):
        assert needle in script
    assert script.index("Add-Type -AssemblyName System.Runtime.WindowsRuntime") < script.index("[void][Windows.")
    assert "ExecutionPolicy" not in script and "TEMP" not in script.upper()


class FakeBackend:
    def __init__(self):
        self.fg, self.exe, self.key_state = (7, 42), GAME, {}
        self.key_reads, self.cursor_fail, self.grab_fail, self.on_grab = 0, False, False, None

    def foreground(self):
        return self.fg

    def exe_path(self, pid):
        return self.exe

    def keys(self):
        self.key_reads += 1
        return {"alt_c": False, "esc": False, "lbutton": False} | self.key_state

    def cursor(self, hwnd):
        return None if self.cursor_fail else (10, 10)

    def grab(self, hwnd):
        if self.on_grab:
            self.on_grab()
        if self.grab_fail:
            return None
        return bytes([255]) * (40 * 30 * 4), 40, 30


def press(capture, backend, key):
    backend.key_state = {key: True}
    capture._step()
    backend.key_state = {}
    capture._step()


def armed(backend=None, now=None):
    backend = backend or FakeBackend()
    capture = Capture(42, GAME, backend=backend, clock=lambda: now[0] if now else 0.0, threaded=False)
    capture.__enter__()
    press(capture, backend, "alt_c")
    return capture, backend


def test_capture_lifecycle_with_fake_backend_covers_cancel_expiry_and_reset():
    backend, now = FakeBackend(), [0.0]
    capture = Capture(42, GAME, backend=backend, clock=lambda: now[0], threaded=False)
    with capture:
        assert capture.take() is None
        press(capture, backend, "alt_c")
        frame = capture.take()
        assert frame is not None and frame.valid()
        assert capture.take() is None and frame.valid()

        press(capture, backend, "alt_c")
        capture.reset()
        assert not capture.take()
        press(capture, backend, "alt_c")
        press(capture, backend, "esc")
        assert capture.take() is None

        press(capture, backend, "alt_c")
        now[0] = 31.0
        assert capture.take() is None

        press(capture, backend, "alt_c")
        press(capture, backend, "lbutton")
        assert capture.take() is None

        press(capture, backend, "alt_c")
        backend.fg = (8, 42)
        assert capture.take() is None
    assert capture.frame is None


def test_second_take_does_not_alter_a_frame_already_held():
    capture, backend = armed()
    frame = capture.take()
    assert capture.take() is None
    assert frame.valid()


@pytest.mark.parametrize("cancel", ["reset", "esc", "lbutton"])
def test_reset_escape_and_clicks_cancel_a_consumed_frame_too(cancel):
    capture, backend = armed()
    frame = capture.take()
    if cancel == "reset":
        capture.reset()
    else:
        press(capture, backend, cancel)
    assert not frame.valid()


def test_focus_loss_after_take_prevents_reuse():
    capture, backend = armed()
    backend.fg = (8, 42)
    assert capture.take() is None


def test_switch_out_and_back_after_consumption_stays_invalid():
    capture, backend = armed()
    frame = capture.take()
    backend.fg = (8, 42)
    capture._step()
    backend.fg = (7, 42)
    capture._step()
    assert not frame.valid()


def test_keys_are_not_read_outside_the_game_foreground():
    capture, backend = armed()
    reads = backend.key_reads
    backend.fg = (8, 99)
    capture._step()
    assert backend.key_reads == reads


def test_control_capture_with_the_game_path_yields_a_frame():
    capture, _ = armed()
    assert capture.take() is not None


def test_take_while_a_grab_is_pending_invalidates_that_grab():
    backend = FakeBackend()
    capture = Capture(42, GAME, backend=backend, threaded=False)
    backend.on_grab = lambda: capture.take()
    with capture:
        press(capture, backend, "alt_c")
        assert capture.take() is None
        backend.on_grab = None
        press(capture, backend, "alt_c")
        assert capture.take() is not None


def test_reset_during_a_pending_grab_discards_the_late_frame():
    backend = FakeBackend()
    capture = Capture(42, GAME, backend=backend, threaded=False)
    backend.on_grab = lambda: capture.reset()
    with capture:
        press(capture, backend, "alt_c")
        assert capture.take() is None
        backend.on_grab = None
        press(capture, backend, "alt_c")
        assert capture.take() is not None


def test_null_grab_or_cursor_gives_no_frame():
    control = FakeBackend()
    with Capture(42, GAME, backend=control, threaded=False) as capture:
        press(capture, control, "alt_c")
        assert capture.take() is not None
    backend = FakeBackend()
    backend.grab_fail = True
    capture = Capture(42, GAME, backend=backend, threaded=False)
    with capture:
        press(capture, backend, "alt_c")
        assert capture.take() is None
    backend = FakeBackend()
    backend.cursor_fail = True
    capture = Capture(42, GAME, backend=backend, threaded=False)
    with capture:
        press(capture, backend, "alt_c")
        assert capture.take() is None


def test_refuses_other_processes_and_other_paths_with_the_same_filename():
    backend = FakeBackend()
    capture = Capture(42, GAME, backend=backend, threaded=False)
    with capture:
        press(capture, backend, "alt_c")
        assert capture.take() is not None
    backend.exe = r"C:\Temp\other.exe"
    with capture:
        press(capture, backend, "alt_c")
        assert capture.take() is None
    backend.exe, backend.fg = r"C:\Temp\hoi4.exe", (7, 42)
    with capture:
        press(capture, backend, "alt_c")
        assert capture.take() is None
    backend.exe, backend.fg = GAME, (7, 99)
    with capture:
        press(capture, backend, "alt_c")
        assert capture.take() is None


def test_exe_is_compared_by_normalised_full_path():
    backend = FakeBackend()
    backend.exe = "c:/games/hearts of iron iv/HOI4.EXE"
    capture = Capture(42, GAME, backend=backend, threaded=False)
    with capture:
        press(capture, backend, "alt_c")
        assert capture.take() is not None


@pytest.mark.parametrize("exe", ["hoi4.exe", r"Games\hoi4.exe", r"C:\Games\other.exe"])
def test_capture_requires_an_absolute_path_to_hoi4(exe):
    with pytest.raises(ValueError):
        Capture(42, exe)


def test_non_windows_capture_has_no_thread_and_no_frames():
    with Capture(42, GAME) as capture:
        assert capture._thread is None and capture.take() is None


def win_word(text, box):
    return Word(text, box)


def windows_card(sign=(128, 185, 11, 3), next_x=143):
    """Frozen word boxes from the real Windows OCR run on the synthetic card."""
    marker = [win_word(c, b) for c, b in zip("我方进攻修正", [(46, 68, 35, 32), (81, 67, 34, 35), (117, 69, 34, 32),
                                                             (152, 68, 34, 32), (187, 69, 34, 33), (221, 70, 35, 30)])]
    return [marker, [win_word("渡", (46, 168, 34, 34)), win_word("河", (82, 169, 34, 33)),
                     win_word("一", sign), win_word("30", (next_x, 170, 38, 27)), win_word("％", (184, 170, 29, 27))],
            [win_word("1", (49, 270, 10, 27)), win_word("23456789", (69, 270, 164, 27))]]


def test_windows_ocr_minus_read_as_yi_is_restored_locally_without_vision():
    vision = Mock(return_value="-30%")
    assert observe(FakeFrame(windows_card()), "这场为什么打不动", RESOLVE, vision) == Observation(
        modifier="渡河", percent=-30.0)
    vision.assert_not_called()


@pytest.mark.parametrize("card", [
    windows_card(sign=(128, 170, 11, 20)),           # tall 一 is not a dash
    windows_card(next_x=200),                         # the percent is far from the sign
    [[win_word(c, b) for c, b in zip("我方进攻修正", [(10, 0, 35, 20)] * 6)],
     [win_word("进", (10, 30, 34, 34)), win_word("攻", (46, 30, 34, 34)), win_word("一", (82, 35, 11, 3)),
      win_word("30", (100, 32, 38, 27)), win_word("％", (140, 32, 29, 27))]],  # label is not an allowed modifier
])
def test_tall_distant_or_unsupported_minus_stays_unknown_and_never_sends(card):
    vision = Mock(return_value="-30%")
    assert observe(FakeFrame(card), "这场为什么打不动", RESOLVE, vision) == Observation()
    vision.assert_not_called()


def test_split_marker_with_a_split_label_and_one_token_sends_exactly_one_crop():
    rows = [[win_word(c, (10 + 35 * k, 0, 35, 20)) for k, c in enumerate("我方进攻修正")],
            [win_word("渡", (10, 30, 34, 34)), win_word("河", (46, 30, 34, 34)), win_word("-3O%", (90, 30, 60, 20))]]
    frame = FakeFrame(rows)
    vision = Mock(return_value="-30%")
    assert observe(frame, "这场为什么打不动", RESOLVE, vision) == Observation(
        modifier="渡河", percent=-30.0, via_image=True)
    assert frame.crops == [(90, 30, 60, 20)] and vision.call_count == 1


def test_split_marker_with_a_separate_three_row_label_and_token_sends_once():
    rows = [[win_word(c, (10 + 35 * k, 0, 35, 20)) for k, c in enumerate("我方进攻修正")],
            [win_word("渡", (10, 30, 34, 28)), win_word("河", (46, 30, 34, 28))],
            [win_word("-3O%", (10, 60, 60, 20))]]
    frame = FakeFrame(rows)
    vision = Mock(return_value="-30%")
    assert observe(frame, "这场为什么打不动", RESOLVE, vision).percent == -30.0
    assert frame.crops == [(10, 60, 60, 20)] and vision.call_count == 1


def test_same_y_but_horizontally_separated_token_never_sends():
    rows = [[win_word(c, (10 + 35 * k, 0, 35, 20)) for k, c in enumerate("我方进攻修正")],
            [win_word("渡", (10, 30, 34, 34)), win_word("河", (46, 30, 34, 34)), win_word("-3O%", (400, 30, 60, 20))]]
    vision = Mock(return_value="-30%")
    assert observe(FakeFrame(rows), "这场为什么打不动", RESOLVE, vision) == Observation()
    vision.assert_not_called()


def test_non_allowlisted_marker_or_extra_row_never_sends():
    split = [win_word(c, (10 + 35 * k, 0, 35, 20)) for k, c in enumerate("我方攻击修正")]
    vision = Mock(return_value="-30%")
    rows = [split, [win_word("渡", (10, 30, 34, 34)), win_word("河", (46, 30, 34, 34)), win_word("-3O%", (90, 30, 60, 20))]]
    assert observe(FakeFrame(rows), "这场为什么打不动", RESOLVE, vision) == Observation()
    vision.assert_not_called()
    rows = [[win_word(c, (10 + 35 * k, 0, 35, 20)) for k, c in enumerate("我方进攻修正")],
            [win_word("渡", (10, 30, 34, 34)), win_word("河", (46, 30, 34, 34)), win_word("-3O%", (90, 30, 60, 20))],
            [win_word("地图", (10, 100, 60, 20))]]
    assert observe(FakeFrame(rows), "这场为什么打不动", RESOLVE, vision) == Observation()
    vision.assert_not_called()


class TallBackend(FakeBackend):
    def __init__(self):
        super().__init__()
        self.point = (400, 300)

    def cursor(self, hwnd):
        return self.point

    def grab(self, hwnd):
        return bytes([255]) * (800 * 600 * 4), 800, 600


def tall_capture():
    backend = TallBackend()
    capture = Capture(42, GAME, backend=backend, threaded=False)
    capture.__enter__()
    press(capture, backend, "alt_c")
    return capture, backend


def click(capture, backend, point):
    backend.point = point
    press(capture, backend, "lbutton")


def test_first_click_in_the_default_input_survives_once_then_cancels_after_consumption():
    capture, backend = tall_capture()
    click(capture, backend, (60, 440))
    frame = capture.take()
    assert frame is not None and frame.valid() and frame.client_height is None
    click(capture, backend, (60, 440))
    assert not frame.valid()
    capture.__exit__(None, None, None)


@pytest.mark.parametrize("point, survives", [
    ((33, 440), False), ((34, 440), True), ((405, 440), True), ((406, 440), False),
    ((100, 431), False), ((100, 432), True), ((100, 453), True), ((100, 454), False),
    ((400, 20), False),
])
def test_only_the_default_edit_box_is_an_input_exception(point, survives):
    capture, backend = tall_capture()
    frame = capture.frame
    click(capture, backend, point)
    assert frame.valid() is survives
    capture.__exit__(None, None, None)


def test_escape_cancels_even_inside_the_edit_box():
    capture, backend = tall_capture()
    frame = capture.frame
    backend.point = (60, 440)
    press(capture, backend, "esc")
    assert not frame.valid()
    capture.__exit__(None, None, None)


def test_unknown_client_height_cancels_the_input_exception():
    capture, backend = tall_capture()
    frame = capture.frame
    frame.client_height = None
    click(capture, backend, (60, 440))
    assert not frame.valid()
    capture.__exit__(None, None, None)


def test_frame_records_the_client_height_only_for_the_exception():
    frame = Frame(bytes(40 * 30 * 4), 40, 30, owner=None, hwnd=1, expires=0, client_height=600)
    assert frame.client_height == 600


def test_a_bill_question_about_this_war_never_triggers_vision():
    vision = Mock(return_value="-30%")
    assert observe(token_frame("-3O%"), "这场战争我能换法案吗", RESOLVE, vision) == Observation()
    vision.assert_not_called()


def test_a_token_far_away_horizontally_never_crops_or_sends():
    vision = Mock(return_value="-30%")
    frame = token_frame("-3O%", box=(620, 60, 60, 20))
    assert observe(frame, "这场为什么打不动", RESOLVE, vision) == Observation()
    assert frame.crops == [] and vision.call_count == 0


@pytest.mark.parametrize("rows", [
    [["我方进攻修正"], ["-30%"], ["渡河"]],
    [["我方进攻修正"], ["敌军"], ["渡河-30%"]],
    [["我方进攻修正"], ["渡河"], ["-3:0%"]],
])
def test_out_of_order_enemy_or_colon_number_rows_never_claim_a_battle(rows):
    frame = FakeFrame([[Word(text, (10, 30 * i, 200, 20)) for text in row] for i, row in enumerate(rows)])
    assert observe(frame, "这场为什么打不动", RESOLVE) == Observation()


def test_chat_and_enemy_markers_block_a_local_read():
    assert observe(FakeFrame(lines("我方进攻修正", "渡河", "-30%", "聊天：你好")), "这场为什么打不动", RESOLVE) == Observation()
    assert observe(FakeFrame(lines("我方进攻修正", "渡河", "-30%", "敌军进攻")), "这场为什么打不动", RESOLVE) == Observation()


def test_the_real_colon_labels_still_read_and_numbers_keep_their_colons():
    assert observe(FakeFrame(lines("我方进攻修正：", "渡河：-30%")), "这场为什么打不动", RESOLVE).percent == -30.0


@pytest.mark.parametrize("question", ["进攻修正是什么意思", "进攻修正什么意思", "进攻修正怎么理解", "进攻修正怎么计算", "进攻修正机制", "进攻修正"])
def test_definition_questions_never_crop_or_send_or_read_a_battle(question):
    vision = Mock(return_value="-30%")
    frame = token_frame("-3O%")
    assert observe(frame, question, RESOLVE, vision) == Observation()
    assert frame.crops == [] and vision.call_count == 0
    assert observe(FakeFrame(lines("我方进攻修正", "渡河", "-30%")), question, RESOLVE) == Observation()


def test_a_specific_attack_modifier_question_still_reads_the_local_battle():
    assert observe(FakeFrame(lines("我方进攻修正", "渡河", "-30%")), "这个进攻修正为什么不对", RESOLVE).percent == -30.0


def test_two_words_in_one_row_with_a_far_away_token_never_send():
    vision = Mock(return_value="-30%")
    rows = [[Word("我方进攻修正", (10, 0, 200, 20))], [Word("渡河", (10, 30, 60, 20)), Word("-3O%", (10, 390, 60, 20))]]
    frame = FakeFrame(rows)
    assert observe(frame, "这场为什么打不动", RESOLVE, vision) == Observation()
    vision.assert_not_called()


def test_a_denied_eligibility_check_stops_the_hotkey_before_any_grab():
    backend = FakeBackend()
    capture = Capture(42, GAME, backend=backend, threaded=False)
    capture.__enter__()
    grabs = []
    backend.on_grab = lambda: grabs.append(1)
    capture.eligible = lambda: False
    press(capture, backend, "alt_c")
    assert grabs == [] and capture.frame is None
    capture.eligible = lambda: True
    press(capture, backend, "alt_c")
    assert grabs == [1] and capture.frame is not None
    capture.__exit__(None, None, None)


@pytest.mark.parametrize("question", ["这个进攻修正是什么意思", "渡河是什么", "地形是什么", "进攻修正是什么", "加成怎么理解"])
def test_definition_questions_are_never_read_even_with_a_clear_local_reading(question):
    vision = Mock(return_value="-30%")
    assert observe(token_frame("-3O%"), question, RESOLVE, vision) == Observation()
    vision.assert_not_called()
    assert observe(FakeFrame(lines("我方进攻修正", "渡河", "-30%")), question, RESOLVE) == Observation()


def test_a_specific_battle_cause_question_still_reads_the_local_battle():
    obs = observe(FakeFrame(lines("我方进攻修正", "渡河", "-30%")), "这场战斗打不动的原因是什么？", RESOLVE)
    assert obs.modifier == "渡河" and obs.percent == -30.0 and not obs.via_image
