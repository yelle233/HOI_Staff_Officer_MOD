import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from advisor import desktop, win32
from advisor.desktop import ModelPage, Runner, draft, main_action
from advisor.providers import PRESETS
from advisor.settings import Store
from advisor.transport import Profile


KEY = "sk-desktop-test-value"
ROOT = Path(__file__).resolve().parents[1]
DEEPSEEK = Profile("https://api.deepseek.com/v1", "deepseek-flash", provider="deepseek")
REMOTE = Profile("https://provider.invalid/API/v1", "main", "backup", "custom")
CBN_SELCHANGE = 1
BN_CLICKED = 0


class FakeVault:
    def __init__(self):
        self.data = {}

    def read(self, target):
        return self.data.get(target, "")

    def write(self, target, value):
        self.data[target] = value

    def delete(self, target):
        self.data.pop(target, None)


class FakeControls:
    """Portable stand-in for the Win32 controls. Records everything the dashboard asks of them."""

    def __init__(self):
        self.text, self.checks, self.visible, self.enabled = {}, {}, {}, {}
        self.combos, self.selected, self.answers, self.messages = {}, {}, [], []
        self.browse_result, self.ended, self.enable_log = None, 0, []

    def set_text(self, item, text):
        self.text[item] = text

    def get_text(self, item):
        return self.text.get(item, "")

    def set_check(self, item, value):
        self.checks[item] = bool(value)

    def is_checked(self, item):
        return self.checks.get(item, False)

    def show(self, item, value):
        self.visible[item] = bool(value)

    def enable(self, item, value):
        self.enable_log.append((item, bool(value)))
        self.enabled[item] = bool(value)

    def combo_reset(self, item):
        self.combos[item] = []

    def combo_add(self, item, text):
        self.combos.setdefault(item, []).append(text)

    def combo_select(self, item, index):
        self.selected[item] = index

    def combo_index(self, item):
        return self.selected.get(item, -1)

    def ask(self, text, default_no=True):
        self.messages.append(("ask", text, default_no))
        return self.answers.pop(0)

    def info(self, text):
        self.messages.append(("info", text))

    def browse(self):
        return self.browse_result

    def end(self):
        self.ended += 1


class Harness:
    """Real Dashboard with real Store and Runner. One-shot background work is queued, not run, until pumped."""

    def __init__(self, tmp_path, monkeypatch, *, models=False, send=None):
        self.controls = FakeControls()
        self.store = Store(tmp_path / "settings.json", FakeVault())
        self.spawned = []
        self.send = send or Mock(return_value="OK")
        self.dash = win32.Dashboard(self.controls, self.store, tmp_path / "package",
                                    spawn=self.spawned.append, send=self.send,
                                    runtime_target=lambda stop, report: stop.wait(5))
        self.dash.init(models=models)

    def pump(self):
        while self.spawned:
            self.spawned.pop(0)()
        self.dash.tick()


@pytest.fixture
def harness(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "locate", lambda selected: (tmp_path / "user", selected))
    return Harness(tmp_path, monkeypatch)


def fill(h, endpoint, model, *, key="", backup="", vision="", consent=False, web=False):
    h.controls.text.update({1106: endpoint, 1101: model, 1102: key, 1114: backup, 1115: vision})
    h.controls.checks.update({1107: consent, 1108: web})


def test_main_action_labels_are_exact_and_running_always_stops():
    assert main_action("install", False) == "安装参谋"
    assert main_action("update", False) == "更新参谋"
    assert main_action("start", False) == "启动参谋"
    assert main_action("choose", False) == "选择游戏目录"
    assert main_action("blocked", False) == "重新检测"
    assert main_action("update", True) == "停止参谋"


def test_draft_uses_the_saved_profile_or_the_preset_defaults():
    store = Store(Path("/nonexistent/x.json"), FakeVault())
    profile, options = draft(store, "deepseek")
    assert profile == Profile(PRESETS["deepseek"].endpoint, "deepseek-flash", provider="deepseek")
    assert options == {"credential": False, "vision_model": "", "web": False}


def test_first_ever_page_defaults_to_deepseek_and_an_upgraded_active_stays_on_its_provider(tmp_path):
    assert ModelPage(Store(tmp_path / "a.json", FakeVault())).provider == "deepseek"
    store = Store(tmp_path / "b.json", FakeVault())
    store.save(DEEPSEEK, KEY)
    assert ModelPage(store).provider == "deepseek"


def test_selected_folder_is_not_overwritten_by_steam(harness):
    chosen = Path("C:/Games/HOI")
    harness.dash.game = chosen
    harness.dash.detect()
    harness.pump()
    assert harness.dash.game == chosen


def test_primary_choose_opens_the_picker_and_redetects_the_picked_folder(harness, tmp_path):
    game = tmp_path / "HOI"
    game.mkdir()
    (game / "hoi4.exe").write_bytes(b"x")
    harness.dash.installation = desktop.Installation("choose", "需要选择游戏目录")
    harness.controls.browse_result = str(game)
    harness.dash.primary()
    harness.pump()
    assert harness.dash.game == game


def test_cancelled_picker_changes_nothing(harness):
    harness.dash.installation = desktop.Installation("choose", "需要选择游戏目录")
    harness.controls.browse_result = None
    harness.dash.primary()
    assert harness.spawned == [] and harness.dash.game is None


def test_detection_error_keeps_manual_selection_possible(harness, tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "locate", Mock(side_effect=OSError("steam unavailable")))
    harness.dash.detect()
    harness.pump()
    assert harness.dash.installation.action == "blocked" and harness.dash.busy is None
    game = tmp_path / "HOI"
    game.mkdir()
    (game / "hoi4.exe").write_bytes(b"x")
    harness.controls.browse_result = str(game)
    harness.dash.choose_folder()
    assert harness.dash.game == game


def test_active_label_comes_from_the_store_not_the_selected_draft(harness):
    harness.store.save(REMOTE, KEY)
    harness.dash.active = harness.store.load()
    harness.dash.page.choose("deepseek")
    harness.dash.refresh_home()
    shown = harness.controls.text[1012]
    assert "main" in shown and "deepseek-flash" not in shown


def test_unreadable_settings_do_not_disable_the_desktop(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "locate", lambda selected: (tmp_path / "user", selected))
    (tmp_path / "settings.json").write_bytes(b"\xff\xfe not utf-8 \x80")
    h = Harness(tmp_path, monkeypatch)
    assert h.dash.page.provider == "deepseek"
    assert "无法读取" in h.controls.text[1012]
    assert "无法读取" in h.controls.text[1113]


def test_busy_prevents_a_second_background_launch(harness):
    harness.dash.detect()
    harness.dash.detect()
    assert len(harness.spawned) == 1


def test_stop_finishes_clears_busy_and_closing_waits_for_cleanup(harness):
    harness.dash.start_runtime()
    assert harness.dash.runner.running
    harness.controls.answers = [True]
    harness.dash.request_close()
    assert harness.dash.busy == "stop" and harness.dash.closing
    for _ in range(200):
        harness.dash.tick()
        if not harness.dash.runner.running:
            break
        time.sleep(0.01)
    assert harness.dash.busy is None and harness.controls.ended == 1


def test_closing_a_running_advisor_defaults_to_no(harness):
    harness.dash.start_runtime()
    harness.controls.answers = [False]
    harness.dash.request_close()
    assert harness.controls.messages[-1][0] == "ask" and harness.controls.messages[-1][2] is True
    assert not harness.dash.closing and harness.dash.runner.running
    harness.dash.runner.stop()


def test_closing_is_refused_while_a_one_shot_action_is_running(harness):
    harness.dash.show("models")
    harness.dash.busy = "save"
    harness.dash.request_close()
    assert harness.controls.messages[-1] == ("info", "正在执行，请稍候再关闭。")
    assert not harness.dash.closing


def test_settings_entry_opens_the_models_page_with_the_status_row_hidden(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "locate", lambda selected: (tmp_path / "user", selected))
    h = Harness(tmp_path, monkeypatch, models=True)
    assert h.dash.view == "models"
    assert h.controls.visible[1030] is False
    assert h.controls.visible[1101] is True and h.controls.visible[1113] is True


def test_home_status_row_is_shown_on_home_and_hidden_on_models(harness):
    assert harness.controls.visible[1030] is True
    harness.dash.show("models")
    assert harness.controls.visible[1030] is False
    harness.dash.show("home")
    assert harness.controls.visible[1030] is True


def test_advanced_controls_hidden_until_expanded_then_all_shown(harness):
    harness.dash.show("models")
    harness.dash.page.choose("deepseek")
    harness.dash.fill_model()
    assert harness.controls.visible[1106] is False and harness.controls.visible[1114] is False
    harness.dash.page.choose("custom")
    harness.dash.fill_model()
    assert harness.controls.visible[1044] and harness.controls.visible[1106]
    assert harness.controls.visible[1114] is False and harness.controls.visible[1107] is False
    harness.controls.checks[1105] = True
    harness.dash.on_command(1105, BN_CLICKED)
    for item in (1044, 1106, 1045, 1114, 1046, 1115, 1107, 1108):
        assert harness.controls.visible[item] is True, item
    harness.controls.checks[1105] = False
    harness.dash.on_command(1105, BN_CLICKED)
    assert harness.controls.visible[1114] is False and harness.controls.visible[1107] is False


def test_model_hint_warns_about_cost_and_the_address_has_no_duplicate_prefix(harness):
    harness.dash.show("models")
    harness.dash.page.choose("deepseek")
    harness.dash.fill_model()
    assert PRESETS["deepseek"].hint in harness.controls.text[1104]
    assert "可能计费" in harness.controls.text[1104]
    assert not harness.controls.text[1103].startswith("发送地址")


def test_credential_hint_follows_save_then_delete_and_clear(harness):
    harness.dash.show("models")
    harness.dash.page.choose("deepseek")
    fill(harness, DEEPSEEK.endpoint, "deepseek-flash", key=KEY)
    harness.dash.on_command(1110, BN_CLICKED)
    harness.pump()
    assert harness.controls.text[1116] == "密钥已保存，留空沿用。"
    harness.controls.checks[1105] = True
    harness.dash.on_command(1105, BN_CLICKED)
    harness.controls.answers = [True]
    harness.dash.on_command(1111, BN_CLICKED)
    harness.pump()
    assert harness.controls.text[1116] == "尚未保存密钥，请填写后保存。"
    assert harness.store.load() is None


def test_endpoint_edit_drops_the_saved_credential_claim(harness):
    harness.store.save(DEEPSEEK, KEY)
    harness.dash.page.choose("deepseek")
    harness.dash.on_endpoint_changed("https://api.deepseek.com/v2")
    assert harness.controls.text[1116] == "尚未保存密钥，请填写后保存。"


@pytest.mark.parametrize("endpoint, local", [
    ("http://127.0.0.1:1234/v1", True), ("https://127.0.0.1.invalid/v1", False),
    ("http://localhost:11434/v1", False), ("http://[", False), ("http://", False),
])
def test_local_key_hint_uses_the_exact_loopback_host(harness, endpoint, local):
    harness.dash.show("models")
    harness.dash.on_endpoint_changed(endpoint)
    assert ("本机模型可留空密钥。" in harness.controls.text[1116]) is local


def test_changing_provider_clears_stale_status(harness):
    harness.dash.show("models")
    harness.dash.page.status = "已保存，并已设为当前模型。"
    harness.controls.selected[1100] = list(PRESETS).index("openai")
    harness.dash.on_command(1100, CBN_SELCHANGE)
    assert harness.dash.page.status == "" and harness.controls.text[1113] == "正在编辑，尚未切换。"


def test_provider_and_model_combos_come_from_the_catalogue(harness):
    assert harness.controls.combos[1100] == [preset.label for preset in PRESETS.values()]
    harness.dash.show("models")
    harness.dash.page.choose("deepseek")
    harness.dash.fill_model()
    assert harness.controls.combos[1101] == list(PRESETS["deepseek"].models)


def test_hidden_page_controls_never_dispatch(harness):
    harness.dash.on_command(1110, BN_CLICKED)
    assert harness.spawned == [] and harness.dash.busy is None
    harness.dash.show("models")
    harness.dash.installation = desktop.Installation("install", "需要写入")
    harness.dash.user = Path("C:/user")
    harness.dash.on_command(1014, BN_CLICKED)
    assert harness.spawned == []


def test_primary_and_management_stay_disabled_during_a_save(harness):
    harness.dash.show("models")
    fill(harness, DEEPSEEK.endpoint, "deepseek-flash", key=KEY)
    harness.dash.on_command(1110, BN_CLICKED)
    assert harness.dash.busy == "save"
    assert harness.controls.enabled[1014] is False
    assert harness.controls.text[1113] == "正在保存……"
    harness.pump()
    assert harness.controls.enabled[1014] is True


def test_primary_does_not_start_or_stop_while_a_one_shot_action_runs(harness):
    harness.dash.busy = "save"
    harness.dash.primary()
    assert harness.spawned == [] and not harness.dash.runner.running


def test_idle_ticks_do_not_repaint_or_toggle_controls(harness):
    before = len(harness.controls.enable_log)
    for _ in range(5):
        harness.dash.tick()
    assert len(harness.controls.enable_log) == before


def test_install_failure_reason_survives_the_redetect(harness, monkeypatch):
    harness.dash.user = harness.dash.user or Path("C:/user")
    monkeypatch.setattr(desktop, "manage",
                        lambda *a: SimpleNamespace(code=3, lines=("请先关闭游戏",)))
    harness.dash.manage("mod-only")
    harness.pump()
    harness.pump()
    assert "请先关闭游戏" in harness.controls.text[1030]


def test_uninstall_without_a_game_says_it_removes_only_mod_files(harness):
    harness.dash.game = None
    harness.controls.answers = [False]
    harness.dash.confirm_uninstall()
    assert "只删除随军参谋的模组文件" in harness.controls.messages[-1][1]


def test_test_connection_result_stays_in_the_model_status_not_the_home_row(harness):
    harness.dash.show("models")
    fill(harness, DEEPSEEK.endpoint, "deepseek-flash", key=KEY)
    harness.dash.on_command(1109, BN_CLICKED)
    assert harness.controls.text[1113] == "正在测试连接……"
    harness.pump()
    assert "连接正常" in harness.controls.text[1113]
    assert harness.controls.text[1102] == KEY


def test_save_after_a_test_keeps_the_typed_key_backup_and_vision_fields(harness):
    harness.dash.show("models")
    harness.dash.page.choose("custom")
    fill(harness, "https://provider.invalid/v1", "main", key=KEY, backup="backup", vision="vl", consent=True)
    harness.dash.on_command(1109, BN_CLICKED)
    harness.pump()
    assert harness.controls.text[1102] == KEY and harness.controls.checks[1107] is True
    harness.dash.on_command(1110, BN_CLICKED)
    harness.pump()
    saved = harness.store.load()
    assert saved.backup == "backup" and harness.store.key(saved) == KEY
    assert harness.store.options("custom")["vision_model"] == "vl"


def test_failed_save_keeps_the_draft_and_reports_the_error(harness):
    harness.dash.show("models")
    harness.dash.page.choose("custom")
    fill(harness, "http://provider.invalid", "main", key=KEY)
    harness.dash.on_command(1110, BN_CLICKED)
    harness.pump()
    assert harness.controls.text[1102] == KEY and harness.dash.page.succeeded is False
    assert harness.store.load() is None


def test_vision_consent_without_a_model_is_refused_with_an_actionable_message(harness):
    harness.dash.show("models")
    harness.dash.page.choose("custom")
    fill(harness, "https://provider.invalid/v1", "main", consent=True, vision="")
    harness.dash.on_command(1110, BN_CLICKED)
    harness.pump()
    assert "图片识别模型" in harness.controls.text[1113]
    assert harness.store.load() is None


def test_endpoint_edit_clears_the_typed_key_and_consent_immediately(harness):
    harness.dash.page.choose("deepseek")
    fill(harness, DEEPSEEK.endpoint, "deepseek-flash", key=KEY, consent=True, vision="vl")
    harness.dash.on_endpoint_changed("https://api.deepseek.com/v2")
    assert harness.controls.text[1102] == "" and harness.controls.checks[1107] is False
    assert harness.dash.page.key == ""


def test_enter_and_escape_never_run_a_destructive_command(harness):
    harness.dash.on_command(1, 0)
    harness.dash.on_command(1111, 0)
    assert harness.spawned == [] and harness.controls.messages == []


def test_delete_confirmation_names_the_provider_and_defaults_to_no(harness):
    harness.store.save(REMOTE, KEY)
    harness.dash.active = harness.store.load()
    harness.dash.show("models")
    harness.dash.page.choose("custom")
    harness.controls.answers = [False]
    harness.dash.confirm_delete()
    question = harness.controls.messages[-1][1]
    assert PRESETS["custom"].label in question and harness.controls.messages[-1][2] is True
    assert harness.store.load() == REMOTE


def test_switching_destinations_restores_and_clears_pending_secrets(harness):
    store = harness.store
    store.save(DEEPSEEK, KEY, vision_model="vl", approved_endpoint=DEEPSEEK.endpoint)
    page = harness.dash.page
    page.choose("deepseek")
    assert page.endpoint == DEEPSEEK.endpoint and page.model == "deepseek-flash" and page.vision_model == "vl"
    page.set_key("typed-but-unsaved")
    page.choose("openai")
    assert page.key == "" and page.vision_consent is False


def test_runner_refuses_a_second_start_until_the_first_has_finished():
    release = threading.Event()

    def target(stop, report):
        report("准备中")
        stop.wait(5)
        release.set()

    runner = Runner()
    assert runner.start(target) is True and runner.start(target) is False
    runner.stop()
    assert release.wait(5)
    for _ in range(100):
        if not runner.running:
            break
        time.sleep(0.02)
    kinds = [kind for kind, _ in runner.drain()]
    assert "message" in kinds and kinds[-1] == "finished"


def test_runner_reports_an_exception_without_a_traceback():
    def boom(stop, report):
        raise RuntimeError("secret path C:\\Users\\alice")

    runner = Runner()
    runner.start(boom)
    for _ in range(100):
        if not runner.running:
            break
        time.sleep(0.02)
    events = runner.drain()
    assert events[0] == ("error", "运行时异常，已停止，请查看对话记录。")
    assert all("alice" not in (text or "") for _, text in events)


def test_open_window_is_windows_only_and_never_opens_a_browser(monkeypatch, capsys):
    import webbrowser

    monkeypatch.setattr(desktop.sys, "platform", "linux")
    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: pytest.fail("browser opened"))
    assert desktop.open_window(settings=True) == 1
    assert "只能在 Windows 上运行" in capsys.readouterr().out


def test_win32_layer_imports_on_any_host_and_uses_the_limit_message_for_the_model_box():
    assert win32.IDD == 101 and callable(win32.run_dashboard)
    assert win32.CB_LIMITTEXT == 0x0141 and 1101 not in win32.LIMITS


LITERAL_ENDPOINTS = {
    "deepseek": "https://api.deepseek.com/v1",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "kimi": "https://api.moonshot.cn/v1",
    "ark": "https://ark.cn-beijing.volces.com/api/v3",
    "glm": "https://open.bigmodel.cn/api/paas/v4",
    "hunyuan": "https://tokenhub.tencentmaas.com/v1",
    "siliconflow": "https://api.siliconflow.cn/v1",
    "openai": "https://api.openai.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "openrouter": "https://openrouter.ai/api/v1",
    "ollama": "http://127.0.0.1:11434/v1",
    "lmstudio": "http://127.0.0.1:1234/v1",
    "custom": "",
}


def test_management_is_collapsed_until_toggled_and_secondary_actions_follow_it(harness):
    assert all(harness.controls.visible.get(item) is False for item in (1015, 1016, 1017, 1018))
    harness.controls.checks[1019] = True
    harness.dash.on_command(1019, BN_CLICKED)
    assert all(harness.controls.visible[item] is True for item in (1015, 1016, 1017, 1018))
    harness.dash.show("models")
    assert harness.controls.visible[1019] is False and harness.controls.visible[1017] is False
    harness.dash.show("home")
    assert harness.controls.visible[1017] is True
    harness.controls.checks[1019] = False
    harness.dash.on_command(1019, BN_CLICKED)
    assert harness.controls.visible[1017] is False


def test_reinstall_needs_a_valid_folder_and_management_is_unavailable_while_busy(harness, tmp_path):
    harness.dash.user = tmp_path
    harness.dash.game = None
    harness.dash.refresh_home()
    assert harness.controls.enabled[1018] is False and harness.controls.enabled[1017] is True
    game = tmp_path / "HOI"
    game.mkdir()
    (game / "hoi4.exe").write_bytes(b"x")
    harness.dash.game = game
    harness.dash.refresh_home()
    assert harness.controls.enabled[1018] is True
    harness.dash.busy = "install"
    harness.dash._lock()
    assert harness.controls.enabled[1019] is False and harness.controls.enabled[1018] is False


def test_model_page_shows_one_endpoint_form_and_a_collapsed_privacy_note(harness):
    harness.dash.show("models")
    harness.dash.page.choose("deepseek")
    harness.dash.fill_model()
    assert harness.controls.visible[1043] and harness.controls.visible[1103]
    assert harness.controls.visible[1044] is False and harness.controls.visible[1106] is False
    assert harness.controls.visible[1117] is True and harness.controls.visible[1114] is False
    harness.dash.page.choose("custom")
    harness.dash.fill_model()
    assert harness.controls.visible[1044] and harness.controls.visible[1106]
    assert harness.controls.visible[1043] is False and harness.controls.visible[1103] is False
    harness.controls.checks[1105] = True
    harness.dash.on_command(1105, BN_CLICKED)
    assert harness.controls.visible[1117] is False and harness.controls.visible[1111] is True
    assert harness.controls.visible[1114] is True and harness.controls.visible[1112] is True


def test_active_indication_comes_from_the_saved_profile_on_the_models_page(harness):
    harness.store.save(REMOTE, KEY)
    harness.dash.active = harness.store.load()
    harness.dash.page.choose("deepseek")
    harness.dash.show("models")
    harness.dash.refresh_home()
    assert harness.controls.text[1023] == "已启用：" + PRESETS["custom"].label
    assert harness.controls.visible[1023] is True
    harness.dash.show("home")
    assert harness.controls.visible[1023] is False


def test_status_shows_progress_for_uninstall_and_config_delete(harness, tmp_path):
    harness.dash.user = tmp_path
    harness.dash.manage("uninstall")
    assert harness.controls.text[1030] == "正在卸载……"
    harness.pump()
    harness.pump()
    harness.dash.show("models")
    harness.store.save(REMOTE, KEY)
    harness.dash.page.choose("custom")
    harness.controls.checks[1105] = True
    harness.dash.on_command(1105, BN_CLICKED)
    harness.controls.answers = [True]
    harness.dash.on_command(1111, BN_CLICKED)
    assert harness.controls.text[1113] == "正在删除配置……"
    harness.pump()


def test_uninstall_without_a_game_never_claims_the_plugin_was_removed(harness, tmp_path, monkeypatch):
    harness.dash.user = tmp_path
    monkeypatch.setattr(desktop, "manage",
                        lambda *a: SimpleNamespace(code=0, lines=("没有找到游戏目录，跳过插件卸载。",
                                                                  "已删除：C:/user/mod/ai_advisor")))
    harness.dash.manage("uninstall")
    harness.pump()
    harness.pump()
    assert "未找到游戏目录，未卸载插件" in harness.controls.text[1030]
    assert "已卸载随军参谋" not in harness.controls.text[1030]


def test_running_start_status_is_cleared_by_the_first_runtime_message(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "locate", lambda selected: (tmp_path / "user", selected))
    h = Harness(tmp_path, monkeypatch)
    h.dash.runtime_target = lambda stop, report: (report("等待游戏启动……"), stop.wait(5))
    h.dash.start_runtime()
    assert h.controls.text[1030] == "正在启动参谋……"
    deadline = time.time() + 5
    while time.time() < deadline and h.controls.text[1030] == "正在启动参谋……":
        h.dash.tick()
        time.sleep(0.02)
    h.dash.runner.stop()
    assert h.controls.text[1030] != "正在启动参谋……"


def test_editing_after_a_save_marks_the_draft_unsaved_and_keeps_the_stored_profile(harness):
    harness.dash.show("models")
    fill(harness, DEEPSEEK.endpoint, "deepseek-flash", key=KEY)
    harness.dash.on_command(1110, BN_CLICKED)
    harness.pump()
    assert "已保存" in harness.controls.text[1113]
    harness.controls.text[1101] = "other-model"
    harness.dash.on_command(1101, 5)
    assert "尚未保存" in harness.controls.text[1113]
    assert harness.store.load().model == "deepseek-flash"


def test_provider_switch_says_it_is_only_editing_unless_the_provider_is_active(harness):
    harness.store.save(REMOTE, KEY)
    harness.dash.active = harness.store.load()
    harness.dash.show("models")
    harness.controls.selected[1100] = list(PRESETS).index("deepseek")
    harness.dash.on_command(1100, CBN_SELCHANGE)
    assert harness.controls.text[1113] == "正在编辑，尚未切换。"
    harness.controls.selected[1100] = list(PRESETS).index("custom")
    harness.dash.on_command(1100, CBN_SELCHANGE)
    assert harness.controls.text[1113] == ""


def test_failed_connection_test_keeps_the_active_profile_key_and_never_echoes_it(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "locate", lambda selected: (tmp_path / "user", selected))
    send = Mock(side_effect=RuntimeError("bad token " + KEY))
    h = Harness(tmp_path, monkeypatch, send=send)
    h.store.save(REMOTE, KEY)
    h.dash.active = h.store.load()
    h.dash.show("models")
    h.dash.page.choose("custom")
    fill(h, REMOTE.endpoint, "main", key="typed-" + KEY)
    h.dash.on_command(1109, BN_CLICKED)
    h.pump()
    assert KEY not in h.controls.text[1113] and "typed-" not in h.controls.text[1113]
    assert h.store.load() == REMOTE and h.store.key(REMOTE) == KEY
    assert h.controls.text[1102] == "typed-" + KEY


def test_provider_catalogue_offers_every_preset_with_its_destination_and_no_requests(harness):
    harness.dash.show("models")
    ids = list(LITERAL_ENDPOINTS)
    assert harness.controls.combos[1100] == [PRESETS[name].label for name in ids]
    for index, name in enumerate(ids):
        harness.controls.selected[1100] = index
        harness.dash.on_command(1100, CBN_SELCHANGE)
        assert harness.dash.page.provider == name
        assert harness.dash.page.endpoint == LITERAL_ENDPOINTS[name]
        assert harness.controls.combos[1101] == list(PRESETS[name].models)
    assert harness.send.call_count == 0 and harness.spawned == []


def test_dialog_status_is_zero_only_for_a_normal_end():
    assert win32.exit_status(0) == 0
    assert win32.exit_status(1) == 1 and win32.exit_status(-1) == 1


def test_launcher_resource_fits_its_documented_grid():
    rc = (ROOT / "plugin/launcher.rc").read_text(encoding="utf-8")
    assert "IDD_DASHBOARD DIALOGEX 0, 0, 360, 266" in rc
    for line in rc.splitlines():
        match = re.search(r",\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)(?:,|\s*$)", line)
        if match and "IDC_" in line:
            x, y, w, h = map(int, match.groups())
            assert x + w <= 360 and y + h <= 266, line.strip()
    assert "在 Paradox 启动器里启用“随军参谋”，再手动启动游戏。" in rc
    assert "进入非铁人对局后按 Alt+C 提问。参谋窗口可以最小化。" in rc


def test_full_intel_toggle_defaults_on_and_saves_in_advanced_section(harness):
    harness.dash.show("models")
    assert harness.controls.checks[1118] is True
    assert harness.controls.visible[1118] is False
    harness.controls.checks[1105] = True
    harness.dash.on_command(1105, BN_CLICKED)
    assert harness.controls.visible[1118] is True
    fill(harness, DEEPSEEK.endpoint, "deepseek-flash", key=KEY)
    harness.controls.checks[1118] = False
    harness.dash.on_command(1118, BN_CLICKED)
    harness.dash.on_command(1110, BN_CLICKED)
    harness.pump()
    assert harness.store.full_intel_enabled() is False
    assert harness.controls.checks[1118] is False


def test_chat_tab_sync_copy_and_clear(harness):
    copied = []
    harness.controls.copy_text = lambda text: (copied.append(text), True)[1]
    harness.dash.on_command(win32.IDS["NAV_CHAT"], BN_CLICKED)
    assert harness.dash.view == "chat"
    assert harness.controls.visible[win32.IDS["CHAT_LOG"]] is True
    assert harness.controls.visible[win32.IDS["PRIMARY"]] is False
    harness.dash.runner.events.put(("history", "你：局势如何\r\n结论：稳步推进"))
    harness.dash.tick()
    assert "稳步推进" in harness.controls.text[win32.IDS["CHAT_LOG"]]
    harness.dash.on_command(win32.IDS["CHAT_COPY"], BN_CLICKED)
    assert copied == ["你：局势如何\r\n结论：稳步推进"]
    harness.dash.on_command(win32.IDS["CHAT_CLEAR"], BN_CLICKED)
    assert harness.dash.chat_text == ""


def test_auto_follow_tray_and_hotkey_preferences(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "locate", lambda selected: (tmp_path / "user", selected))
    controls = FakeControls()
    store = Store(tmp_path / "settings.json", FakeVault())
    now = [0.0]
    game_on = [False]
    dash = win32.Dashboard(
        controls, store, tmp_path / "package",
        spawn=lambda fn: fn(),
        runtime_target=lambda stop, report: stop.wait(5),
        is_game_running=lambda: game_on[0],
        clock=lambda: now[0],
    )
    dash.init()
    dash.installation = desktop.Installation("start", "已就绪")
    assert controls.checks[win32.IDS["AUTO_FOLLOW"]] is True
    assert controls.checks[win32.IDS["TRAY_MIN"]] is True
    dash.tick()
    assert not dash.runner.running
    game_on[0] = True
    now[0] = 3.0
    dash.tick()
    assert dash.runner.running
    dash.stop_runtime()
    dash.runner.stop()
    for _ in range(50):
        dash.tick()
        if not dash.runner.running:
            break
        time.sleep(0.01)
    assert dash.manual_stopped is True
    now[0] = 10.0
    dash.tick()
    assert not dash.runner.running
    # Changing hotkey & tray persists in Store.
    controls.selected[win32.IDS["HOTKEY"]] = 1
    dash.on_command(win32.IDS["HOTKEY"], CBN_SELCHANGE)
    assert store.hotkey() == "ALT+Q"
    controls.checks[win32.IDS["TRAY_MIN"]] = False
    dash.on_command(win32.IDS["TRAY_MIN"], BN_CLICKED)
    assert store.minimize_to_tray_enabled() is False

