import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MOD = ROOT / "mod" / "ai_advisor"
GUI = MOD / "interface" / "ai_advisor.gui"
SCRIPTED = MOD / "common" / "scripted_guis" / "ai_advisor.txt"
SCRIPTED_LOC = MOD / "common" / "scripted_localisation" / "ai_advisor.txt"
LOC = {
    "simp_chinese": MOD / "localisation" / "simp_chinese" / "ai_advisor_l_simp_chinese.yml",
    "english": MOD / "localisation" / "english" / "ai_advisor_l_english.yml",
}
DESCRIPTOR = MOD / "descriptor.mod"
REF = re.compile(r"\bAI_ADVISOR_[A-Z_]+\b")


def strip_comments(text):
    lines = []
    for line in text.splitlines():
        in_string = False
        kept = []
        for ch in line:
            if ch == '"':
                in_string = not in_string
            if ch == "#" and not in_string:
                break
            kept.append(ch)
        lines.append("".join(kept))
    return "\n".join(lines)


def braces_balanced(text):
    depth = 0
    for ch in strip_comments(text):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def loc_keys(path):
    text = path.read_bytes().decode("utf-8")
    assert text.startswith("\ufeff"), f"{path.name} has no UTF-8 BOM"
    lines = text[1:].splitlines()
    return lines[0], {
        m.group(1) for line in lines[1:] for m in [re.match(r'^ ([A-Za-z0-9_]+):\d+ ".*"$', line)] if m
    }


def block(text, marker):
    i = text.index(marker)
    start = text.rfind("{", 0, i)
    depth = 0
    for j in range(start, len(text)):
        if text[j] == "{":
            depth += 1
        elif text[j] == "}":
            depth -= 1
            if depth == 0:
                return text[start:j + 1]
    raise ValueError(marker)


def gui_names():
    text = GUI.read_text(encoding="utf-8")
    return set(re.findall(r'containerWindowType\s*=\s*\{\s*name\s*=\s*"([^"]+)"', text)) | set(
        re.findall(r'(?:buttonType|instantTextBoxType|editBoxType)\s*=\s*\{\s*name\s*=\s*"?([A-Za-z0-9_]+)"?', text)
    )


def test_gui_and_scripted_gui_braces_balanced():
    assert braces_balanced(GUI.read_text(encoding="utf-8"))
    assert braces_balanced(SCRIPTED.read_text(encoding="utf-8"))
    assert braces_balanced(SCRIPTED_LOC.read_text(encoding="utf-8"))


def test_loc_files_have_bom_and_language_header():
    for lang, path in LOC.items():
        header, _ = loc_keys(path)
        assert header == f"l_{lang}:"


def test_loc_keys_identical_across_languages():
    _, zh = loc_keys(LOC["simp_chinese"])
    _, en = loc_keys(LOC["english"])
    assert zh == en
    assert "AI_ADVISOR_LOG" in zh and "AI_ADVISOR_ENCODING" in zh


def test_every_gui_reference_is_defined_in_both_languages():
    refs = set(REF.findall(GUI.read_text(encoding="utf-8")))
    for lang, path in LOC.items():
        _, keys = loc_keys(path)
        missing = refs - keys
        assert not missing, f"{lang} lacks {sorted(missing)}"


def test_scripted_gui_windows_exist_in_gui():
    names = gui_names()
    windows = re.findall(r'window_name\s*=\s*"([^"]+)"', SCRIPTED.read_text(encoding="utf-8"))
    assert windows, "no window_name in scripted GUI"
    for window in windows:
        assert window in names, f"{window} not defined in the .gui"


def test_scripted_guis_use_player_context_and_no_ai_or_dirty():
    text = SCRIPTED.read_text(encoding="utf-8")
    assert text.count("context_type = player_context") == 2
    assert text.count("ai_enabled = { always = no }") == 2
    assert "dirty" not in text


def test_panel_visible_needs_flag_and_not_ironman():
    text = SCRIPTED.read_text(encoding="utf-8")
    panel = text[text.index("ai_advisor_panel_gui"):]
    visible = panel[panel.index("visible = {"):panel.index("effects")]
    assert "has_country_flag = ai_advisor_open" in visible
    assert "is_ironman = no" in visible


def test_alt_c_toggle_hidden_in_ironman_and_no_preset_questions():
    text = GUI.read_text(encoding="utf-8")
    assert 'shortcut = "ALT+C"' in block(text, 'name = "ai_advisor_toggle"')
    buttons = [re.search(r'\bname\s*=\s*"?(\w+)', b).group(1) for _, b in blocks_of(text, "buttonType")]
    assert buttons == [
        "ai_advisor_toggle", "ai_advisor_close",
        "ai_advisor_quick_1", "ai_advisor_quick_2", "ai_advisor_quick_3", "ai_advisor_quick_4",
    ]

    scripted = SCRIPTED.read_text(encoding="utf-8")
    for content in (text, scripted, *(path.read_text(encoding="utf-8") for path in LOC.values())):
        assert "ai_advisor_ironman" not in content
        assert "AI_ADVISOR_IRONMAN_TIP" not in content

    for name in ("ai_advisor_toggle_gui", "ai_advisor_panel_gui"):
        [(_, gui)] = blocks_of(strip_comments(scripted), name)
        [(_, visible)] = blocks_of(gui, r"\bvisible")
        prefix = gui[:gui.index(visible)]
        assert prefix.count("{") - prefix.count("}") == 1, f"{name} visibility must be top-level"
        assert "is_ironman = no" in visible


def test_input_box_and_log_box_settings():
    text = GUI.read_text(encoding="utf-8")
    box = block(text, 'name = "ai_advisor_input"')
    assert "ignore_enter = yes" in box
    assert 'font = "hoi_18"' in box
    log = block(text, 'name = "ai_advisor_log"')
    assert ("maxWidth = 370" in log and "maxHeight = 336" in log
            and 'scrollbartype = "standardtext_slider"' in log and 'text = "AI_ADVISOR_LOG_VIEW"' in log)
    assert "size = { width = 420" in block(text, 'name = "ai_advisor_window"')


@pytest.mark.parametrize("path", [DESCRIPTOR])
def test_descriptor_fields(path):
    text = path.read_text(encoding="utf-8")
    assert 'supported_version="1.20.*"' in text
    assert re.search(r'^name="[^"]+"', text, re.M)
    assert re.search(r'^version="[^"]+"', text, re.M)
    assert "path" not in text


def blocks_of(text, keyword):
    found = []
    for m in re.finditer(keyword + r"\s*=\s*\{", text):
        start = m.end() - 1
        depth = 0
        for j in range(start, len(text)):
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
                if depth == 0:
                    found.append((m.group(0), text[m.start():j + 1]))
                    break
    return found


def rect(container, screen_w=1280, screen_h=720):
    nested = [container.find(k, 1) for k in ("buttonType", "instantTextBoxType", "containerWindowType", "editBoxType")]
    nested = [i for i in nested if i > 0]
    header = container[: min(nested)] if nested else container
    x, y = map(int, re.search(r"position\s*=\s*\{\s*x\s*=\s*(-?\d+)\s*y\s*=\s*(-?\d+)", header).groups())
    w, h = map(int, re.search(r"size\s*=\s*\{\s*width\s*=\s*(\d+)\s*height\s*=\s*(\d+)", header).groups())
    orientation = re.search(r"orientation\s*=\s*(\w+)", header).group(1).upper()
    if orientation == "LOWER_LEFT":
        return x, screen_h + y, x + w, screen_h + y + h
    if orientation == "UPPER_RIGHT":
        return screen_w + x, y, screen_w + x + w, y + h
    raise AssertionError("unhandled orientation " + orientation)


def test_every_scroll_container_has_a_background():
    text = GUI.read_text(encoding="utf-8")
    scrolling = [b for _, b in blocks_of(text, "containerWindowType") if "verticalScrollbar" in b or "scrollbartype" in b]
    assert scrolling
    for block in scrolling:
        assert "background = {" in block


@pytest.mark.parametrize("name", ["ai_advisor_toggle_window", "ai_advisor_window"])
def test_window_rectangles_are_on_screen_at_1280x720(name):
    text = GUI.read_text(encoding="utf-8")
    container = block(text, 'name = "%s"' % name)
    left, top, right, bottom = rect(container)
    assert 0 <= left and right <= 1280
    assert 0 <= top and bottom <= 720


def test_panel_sits_above_toggle_and_does_not_overlap():
    text = GUI.read_text(encoding="utf-8")
    panel = rect(block(text, 'name = "ai_advisor_window"'))
    toggle = rect(block(text, 'name = "ai_advisor_toggle_window"'))
    assert panel[3] <= toggle[1]


def test_rect_measures_from_the_anchor_corner_with_y_down():
    assert rect("containerWindowType = {\n orientation = LOWER_LEFT\n position = { x = 10 y = -80 }\n size = { width = 94 height = 31 }\n}") == (10, 640, 104, 671)
    assert rect("containerWindowType = {\n orientation = UPPER_RIGHT\n position = { x = -110 y = 10 }\n size = { width = 94 height = 31 }\n}") == (1170, 10, 1264, 41)


# Vanilla HOI4 core.gfx corneredTileSpriteType borderSize values (min rendered size is 2*border).
VANILLA_TILE_BORDERS = {
    "GFX_tiled_window_2b_border": (64, 64),
    "GFX_tiled_window_1b_border": (64, 64),
    "GFX_tiled_window_thin_border": (64, 64),
    "GFX_tiled_window_thin_border2": (64, 64),
    "GFX_tiled_window_transparent": (1, 1),
    "console_background": (8, 8),
    "GFX_mini_bg": (12, 12),
    "GFX_tiled_generic_bg_1": (14, 14),
}


def test_tiled_backgrounds_fit_within_their_containers():
    text = GUI.read_text(encoding="utf-8")
    for _, container in blocks_of(text, "containerWindowType"):
        nested = [container.find(k, 1) for k in ("buttonType", "instantTextBoxType", "containerWindowType", "editBoxType")]
        nested = [i for i in nested if i > 0]
        header = container[: min(nested)] if nested else container
        size = re.search(r"size\s*=\s*\{\s*width\s*=\s*(\d+)\s*height\s*=\s*(\d+)", header)
        bg = re.search(r"background\s*=\s*\{[^}]*(?:quadTextureSprite|spriteType)\s*=\s*\"([^\"]+)\"", header, re.S)
        if not (size and bg):
            continue
        w, h = map(int, size.groups())
        sprite = bg.group(1)
        assert sprite in VANILLA_TILE_BORDERS, f"unknown tiled sprite {sprite}"
        bx, by = VANILLA_TILE_BORDERS[sprite]
        assert w >= 2 * bx and h >= 2 * by, f"{sprite} needs at least {2 * bx}x{2 * by}, container is {w}x{h}"


def test_log_text_does_not_overlap_right_scrollbar():
    text = GUI.read_text(encoding="utf-8")
    container = block(text, 'name = "ai_advisor_log_container"')
    w = int(re.search(r"size\s*=\s*\{\s*width\s*=\s*(\d+)", container).group(1))
    log = block(text, 'name = "ai_advisor_log"')
    max_w = int(re.search(r"maxWidth\s*=\s*(\d+)", log).group(1))
    # right_vertical_slider in vanilla core.gui is width 18 at x = -5 (origo upper_right) -> 23px from right edge.
    assert max_w <= w - 23


def test_dynamic_view_keys_bind_to_scripted_localisation():
    gui = GUI.read_text(encoding="utf-8")
    sloc = SCRIPTED_LOC.read_text(encoding="utf-8")
    mapping = {
        "AI_ADVISOR_TITLE_VIEW": ("GetAiAdvisorTitle", "AI_ADVISOR_TITLE"),
        "AI_ADVISOR_LOG_VIEW": ("GetAiAdvisorLog", "AI_ADVISOR_LOG"),
        "AI_ADVISOR_STATUS_VIEW": ("GetAiAdvisorStatus", "AI_ADVISOR_STATUS"),
    }
    for view_key, (fn_name, target_key) in mapping.items():
        assert f'"{view_key}"' in gui
        defn = block(sloc, f"name = {fn_name}")
        assert f"localization_key = {target_key}" in defn
        for path in LOC.values():
            text = path.read_text(encoding="utf-8-sig")
            assert f'{view_key}:0 "[{fn_name}]"' in text
