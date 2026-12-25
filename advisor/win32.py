"""Native dashboard dialog. Dashboard holds all behaviour and is tested with fake controls; Win32 is only the backend."""

import contextlib
import copy
import ctypes
import os
import queue
import threading
import time
import webbrowser
from ctypes import wintypes as wt
from pathlib import Path
from urllib.parse import urlsplit

from advisor import desktop
from advisor.providers import PRESETS, guide_text
from advisor.settings import HOTKEY_OPTIONS, PANEL_SIZE_LABELS, PANEL_SIZE_OPTIONS
from advisor.transport import ModelError, chat, loopback

IDD = 101
IDS = {
    "HEADER": 1000, "BRASS": 1001, "HOME_INSTALL": 1010, "HOME_CONN": 1011, "HOME_MODEL": 1012, "HOME_DIR": 1013,
    "PRIMARY": 1014, "CHOOSE": 1015, "UNINSTALL": 1016, "MODONLY": 1017, "REINSTALL": 1018, "HOME_HELP": 1022,
    "NAV_HOME": 1020, "NAV_MODELS": 1021, "NAV_CHAT": 1024,
    "AUTO_FOLLOW": 1025, "TRAY_MIN": 1026, "LABEL_HOTKEY": 1027, "HOTKEY": 1028,
    "NOVICE_MODE": 1031, "LABEL_PANEL_SIZE": 1032, "PANEL_SIZE": 1033, "HEALTH_RECHECK": 1034,
    "HEALTH_SUMMARY": 1035, "HEALTH_INSTALL": 1036, "HEALTH_PLAYSET": 1037, "HEALTH_IRONMAN": 1038,
    "HEALTH_MODEL": 1039,
    "STATUS": 1030, "CHAT_LOG": 1200, "CHAT_COPY": 1201, "CHAT_CLEAR": 1202, "CHAT_INFO": 1203,
    "CHAT_EXPORT": 1204,
    "M_PROVIDER": 1100, "M_MODEL": 1101, "M_KEY": 1102,
    "M_ADDR": 1103, "M_HINT": 1104, "M_ADV": 1105, "M_ENDPOINT": 1106, "M_VISION": 1107, "M_WEB": 1108,
    "M_TEST": 1109, "M_SAVE": 1110, "M_DELETE": 1111, "M_CLEAR": 1112, "M_STATUS": 1113, "M_BACKUP": 1114,
    "M_VISION_MODEL": 1115, "M_CREDENTIAL": 1116, "M_API_GUIDE": 1119, "LABEL_PROVIDER": 1040, "LABEL_MODEL": 1041, "LABEL_KEY": 1042,
    "LABEL_ADDR": 1043, "LABEL_ENDPOINT": 1044, "LABEL_BACKUP": 1045, "LABEL_VISION": 1046,
    "MANAGE": 1019, "ACTIVE": 1023, "PRIVACY": 1117, "M_FULL_INTEL": 1118,
}
SECONDARY_IDS = (1015, 1016, 1017, 1018)
HEALTH_IDS = (1035, 1036, 1037, 1038, 1039)
HOME_IDS = (1010, 1011, 1012, 1013, 1014, 1019, *SECONDARY_IDS, 1022, 1025, 1026, 1027, 1028,
            1031, 1032, 1033, 1034, *HEALTH_IDS, 1030)
CHAT_IDS = (1200, 1201, 1202, 1203, 1204)
STATIC_ENDPOINT_IDS = (1043, 1103)
EDIT_ENDPOINT_IDS = (1044, 1106)
ADVANCED_IDS = (1045, 1114, 1046, 1115, 1107, 1108, 1118, 1111, 1112)
MODEL_IDS = (1040, 1041, 1042, 1100, 1101, 1102, 1104, 1105, 1109, 1110, 1113, 1116, 1119, 1023, 1117,
             *STATIC_ENDPOINT_IDS, *EDIT_ENDPOINT_IDS, *ADVANCED_IDS)
EDIT_TEXT_IDS = (1102, 1114, 1115)
INPUT_IDS = (1100, 1101, 1102, 1105, 1106, 1107, 1108, 1118, 1109, 1110, 1111, 1112, 1114, 1115, 1119)
NO_GAME_UNINSTALL = "已处理模组文件，未找到游戏目录，未卸载插件。"
UNSAVED = "设置已修改，尚未保存。"
SWITCH_PENDING = "正在编辑，尚未切换。"
LIMITS = {1102: 1280, 1106: 2048, 1114: 256, 1115: 256}
COMBO_LIMIT = 256
READ_BUFFER = 2049
BN_CLICKED, CBN_SELCHANGE, CBN_EDITCHANGE, EN_CHANGE = 0, 1, 5, 0x0300
IDOK, IDCANCEL = 1, 2
TICK_MS = 250
MB_YESNO, MB_OK, MB_ICONWARNING, MB_DEFBUTTON2, MB_ICONERROR = 0x4, 0x0, 0x30, 0x100, 0x10
IDYES = 6
ERROR_ALREADY_EXISTS = 183
MUTEX = "Local\\HOI4StaffOfficer.Dashboard"
# COLORREF values: 0x00BBGGRR
PAPER, FOREST, BRASS, INK = 0xECF4F7, 0x313826, 0x618FB4, 0x2C3523
LAMP_GREEN, LAMP_YELLOW, LAMP_RED = 0x00386B1E, 0x00006BB3, 0x001823B4
LAMP_COLORS = {"green": LAMP_GREEN, "yellow": LAMP_YELLOW, "red": LAMP_RED}
LAMP_BADGES = {"green": "●", "yellow": "▲", "red": "✖"}
WM_INITDIALOG, WM_COMMAND, WM_TIMER, WM_CLOSE, WM_SIZE = 0x0110, 0x0111, 0x0113, 0x0010, 0x0005
WM_TRAY = 0x8001
WM_LBUTTONUP, WM_LBUTTONDBLCLK, WM_RBUTTONUP = 0x0202, 0x0203, 0x0205
SIZE_MINIMIZED = 1
NIM_ADD, NIM_DELETE = 0, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
WM_CTLCOLORDLG, WM_CTLCOLORSTATIC, WM_SETFONT, WM_GETFONT = 0x0136, 0x0138, 0x0030, 0x0031
WS_CHILD, WS_VISIBLE, WS_TABSTOP, WS_VSCROLL = 0x40000000, 0x10000000, 0x00010000, 0x00200000
BS_AUTOCHECKBOX, CBS_DROPDOWNLIST, CBS_HASSTRINGS = 0x0003, 0x0003, 0x0200
SWP_NOMOVE, SWP_NOZORDER = 0x0002, 0x0004
CB_RESETCONTENT, CB_ADDSTRING, CB_SETCURSEL, CB_GETCURSEL = 0x014B, 0x0143, 0x014E, 0x0147
CB_LIMITTEXT = 0x0141
BM_GETCHECK, BM_SETCHECK, EM_SETLIMITTEXT = 0x00F0, 0x00F1, 0x00C5
SW_HIDE, SW_SHOW, SW_RESTORE = 0, 5, 9
AUTO_FOLLOW_INTERVAL = 2.0
ERROR_STATUS = "设置没有完成，请重试。"
PAGE_UNAVAILABLE = "请先在模型设置页填写服务地址。"
DEFAULT_CREDENTIAL_NEW = "尚未保存密钥，请填写后保存。"
DEFAULT_CREDENTIAL_SAVED = "密钥已保存，留空沿用。"
DEFAULT_CREDENTIAL_LOCAL = "本机模型可留空密钥。"
COST_NOTE = "测试连接仅发送 Reply OK，可能计费。"
ACTION_OK = "插件和模组已安装。请在 Paradox 启动器的“模组”页启用“随军参谋（Staff Officer）”。"
MOD_ONLY_OK = "模组已安装。请在 Paradox 启动器的“模组”页启用“随军参谋（Staff Officer）”。"
FOREIGN_KEPT = "其他同名插件已保留。"


def _drain(source):
    items = []
    while True:
        try:
            items.append(source.get_nowait())
        except queue.Empty:
            return items


def _thread(task):
    threading.Thread(target=task, daemon=True).start()


def _runtime_target(stop, report, on_history=None, on_aar=None):
    from advisor import runtime
    return runtime.run(stop=stop, report=report, on_history=on_history, on_aar=on_aar, auto_follow=True)


def _is_local(endpoint):
    try:
        return loopback(urlsplit(endpoint).hostname or "")
    except ValueError:
        return False


def exit_status(result):
    return 0 if result == 0 else 1


def _install_message(action, status):
    if status.code != 0:
        return status.lines[0] if status.lines else ERROR_STATUS
    if any(line.startswith("没有找到游戏目录") for line in status.lines):
        return NO_GAME_UNINSTALL
    if action == "uninstall":
        text = "已卸载随军参谋。"
    elif action == "mod-only":
        text = MOD_ONLY_OK
    else:
        text = ACTION_OK
    if any(line.startswith("未删除") for line in status.lines):
        text += FOREIGN_KEPT
    return text


def _save_task(page):
    ok = page.save()
    return page, ok, page.status


def _test_task(page, send):
    ok = page.test(send=send)
    return page, ok, page.status


def _delete_task(page):
    ok = page.delete()
    return page, ok, page.status


def _clear_task(store, provider):
    store.clear()
    return desktop.ModelPage(store, provider), True, "已清除全部模型设置。"


class Dashboard:
    """All dashboard behaviour. Controls, background spawning and the runtime are injected, so tests drive it directly."""

    def __init__(self, controls, store, base, *, spawn=None, send=chat, runtime_target=None,
                 is_game_running=None, clock=time.monotonic):
        self.c = controls
        self.store = store
        self.base = Path(base)
        self.spawn = spawn or _thread
        self.send = send
        self.runtime_target = runtime_target or _runtime_target
        self.is_game_running = is_game_running
        self.clock = clock
        self.runner = desktop.Runner()
        self.inbox = queue.Queue()
        self.busy = None
        self.closing = False
        self.closed = False
        self.user = None
        self.game = None
        self.pending = None
        self.installation = desktop.Installation("blocked", "正在检测游戏目录……")
        self.view = "home"
        self.shown = {}
        self.enabled = {}
        self.last_hint = ""
        self.error = ""
        self.chat_text = ""
        self.aar_markdown = ""
        self.health_colors = {}
        self.manual_stopped = False
        self._last_follow_poll = None
        self.active = None
        self.unreadable = False
        self.filling = 0
        self.auto_follow = self._read_pref("auto_follow_enabled", True)
        self.minimize_to_tray = self._read_pref("minimize_to_tray_enabled", True)
        self.hotkey = self._read_pref("hotkey", "ALT+C")
        self.novice_mode = self._read_pref("novice_mode_enabled", True)
        self.panel_size = self._read_panel_size()
        self._load_active()
        self.page = desktop.ModelPage(store)

    def _read_panel_size(self):
        fn = getattr(self.store, "panel_size", None)
        if callable(fn):
            try:
                val = fn()
                if isinstance(val, str) and val in PANEL_SIZE_OPTIONS:
                    return val
            except Exception:
                pass
        return "standard"

    def _read_pref(self, name, default):
        fn = getattr(self.store, name, None)
        if callable(fn):
            try:
                val = fn()
                if isinstance(default, bool):
                    return val if isinstance(val, bool) else default
                if isinstance(val, str) and val in HOTKEY_OPTIONS:
                    return val
            except Exception:
                pass
        return default

    # ---- setup and rendering

    def init(self, models=False):
        for name in PRESETS:
            self.c.combo_add(IDS["M_PROVIDER"], PRESETS[name].label)
        for hk in HOTKEY_OPTIONS:
            self.c.combo_add(IDS["HOTKEY"], hk)
        for ps in PANEL_SIZE_OPTIONS:
            self.c.combo_add(IDS["PANEL_SIZE"], PANEL_SIZE_LABELS[ps])
        with self._quiet():
            self.c.set_check(IDS["AUTO_FOLLOW"], self.auto_follow)
            self.c.set_check(IDS["TRAY_MIN"], self.minimize_to_tray)
            self.c.set_check(IDS["NOVICE_MODE"], self.novice_mode)
            self.c.combo_select(IDS["HOTKEY"], list(HOTKEY_OPTIONS).index(self.hotkey) if self.hotkey in HOTKEY_OPTIONS else 0)
            self.c.combo_select(IDS["PANEL_SIZE"], list(PANEL_SIZE_OPTIONS).index(self.panel_size) if self.panel_size in PANEL_SIZE_OPTIONS else 1)
            self.c.set_text(IDS["CHAT_LOG"], self.chat_text or "暂无对话记录。启动参谋并在游戏内提问后，这里会实时同步完整回复。")
            self.c.set_text(IDS["HEALTH_SUMMARY"], "开局体检：检测中……")
        self.show("models" if models else "home")
        self.fill_model()
        if self.page.status:
            self.c.set_text(IDS["M_STATUS"], self.page.status)
        self.refresh_home()

    def show(self, view):
        self.view = view
        for item in HOME_IDS:
            self.c.show(item, view == "home")
        for item in CHAT_IDS:
            self.c.show(item, view == "chat")
        for item in MODEL_IDS:
            self.c.show(item, view == "models")
        self._layout()
        self._lock()

    def _layout(self):
        home, models = self.view == "home", self.view == "models"
        managing = self.c.is_checked(IDS["MANAGE"])
        expanded = self.c.is_checked(IDS["M_ADV"])
        editable = self.page.provider == "custom" or expanded
        for item in SECONDARY_IDS:
            self.c.show(item, home and managing)
        for item in STATIC_ENDPOINT_IDS:
            self.c.show(item, models and not editable)
        for item in EDIT_ENDPOINT_IDS:
            self.c.show(item, models and editable)
        for item in ADVANCED_IDS:
            self.c.show(item, models and expanded)
        self.c.show(IDS["PRIVACY"], models and not expanded)
        self.c.show(IDS["ACTIVE"], models)

    def _set(self, item, text):
        if self.shown.get(item) != text:
            self.c.set_text(item, text)
            self.shown[item] = text

    def _load_active(self):
        try:
            self.active = self.store.load()
            self.unreadable = False
        except ModelError:
            self.active = None
            self.unreadable = True

    def refresh_home(self):
        if self.unreadable:
            label, active = "设置无法读取，已离线", "当前：设置无法读取"
        elif self.active is None:
            label, active = "离线 · 仅本机规则", "当前：离线"
        else:
            label = "%s · %s" % (PRESETS[self.active.provider].label, self.active.model)
            active = "已启用：" + PRESETS[self.active.provider].label
        running = self.runner.running
        self._set(IDS["PRIMARY"], desktop.main_action(self.installation.action, running))
        self._set(IDS["HOME_INSTALL"], "安装：" + self.installation.detail)
        self._set(IDS["HOME_CONN"], ("连接：" + (self.last_hint or "正在连接……")) if running else "连接：未运行")
        self._set(IDS["HOME_MODEL"], "当前模型：" + label)
        self._set(IDS["HOME_DIR"], "游戏目录：" + (str(self.game) if self.game else "未确认"))
        self._set(IDS["ACTIVE"], active)
        self._lock()

    @contextlib.contextmanager
    def _quiet(self):
        """Programmatic writes never count as user edits."""
        self.filling += 1
        try:
            yield
        finally:
            self.filling -= 1

    def _modified(self):
        if self.filling or self.busy is not None:
            return
        self.c.set_text(IDS["M_STATUS"], UNSAVED)

    def _game_ready(self):
        return self.game is not None and (Path(self.game) / "hoi4.exe").is_file()

    def set_status(self, text):
        self._set(IDS["STATUS"], text)

    def fill_model(self):
        page = self.page
        preset = PRESETS[page.provider]
        with self._quiet():
            self.c.combo_select(IDS["M_PROVIDER"], list(PRESETS).index(page.provider))
            self.c.combo_reset(IDS["M_MODEL"])
            for model in preset.models:
                self.c.combo_add(IDS["M_MODEL"], model)
            self.c.set_text(IDS["M_MODEL"], page.model)
            self.c.set_text(IDS["M_KEY"], "")
            self.c.set_text(IDS["M_ENDPOINT"], page.endpoint)
            self.c.set_text(IDS["M_BACKUP"], page.backup)
            self.c.set_text(IDS["M_VISION_MODEL"], page.vision_model)
            self.c.set_check(IDS["M_VISION"], page.vision_consent)
            self.c.set_check(IDS["M_WEB"], page.web)
            self.c.set_check(IDS["M_FULL_INTEL"], page.full_intel)
            self.c.set_text(IDS["M_ADDR"], page.endpoint or PAGE_UNAVAILABLE)
            self.c.set_text(IDS["M_HINT"], preset.hint + "\r\n" + COST_NOTE)
            self.c.set_text(IDS["M_CREDENTIAL"], self._credential_hint())
        self._layout()
        self._lock()

    def _credential_hint(self):
        if self.page.credential:
            return DEFAULT_CREDENTIAL_SAVED
        if _is_local(self.page.endpoint):
            return DEFAULT_CREDENTIAL_LOCAL
        return DEFAULT_CREDENTIAL_NEW

    def _lock(self):
        idle = self.busy is None and not self.closing
        running = self.runner.running
        manage = idle and not running and self.user is not None
        desired = {
            IDS["PRIMARY"]: idle,
            IDS["MANAGE"]: idle and not running,
            IDS["CHOOSE"]: idle and not running,
            IDS["UNINSTALL"]: manage,
            IDS["MODONLY"]: manage,
            IDS["REINSTALL"]: manage and self._game_ready(),
            IDS["NAV_HOME"]: idle and self.view != "home",
            IDS["NAV_CHAT"]: idle and self.view != "chat",
            IDS["NAV_MODELS"]: idle and self.view != "models",
            IDS["AUTO_FOLLOW"]: idle,
            IDS["TRAY_MIN"]: idle,
            IDS["HOTKEY"]: idle,
            IDS["NOVICE_MODE"]: idle,
            IDS["PANEL_SIZE"]: idle,
            IDS["HEALTH_RECHECK"]: idle,
            IDS["CHAT_EXPORT"]: idle,
        }
        desired.update({item: idle for item in INPUT_IDS})
        for item, value in desired.items():
            if self.enabled.get(item) != value:
                self.c.enable(item, value)
                self.enabled[item] = value

    def _run(self, label, task, text=None):
        if self.busy is not None or self.closing:
            return False
        self.busy = label
        self._progress(label, text or self._busy_text(label))
        self._lock()

        def main():
            try:
                self.inbox.put((label, True, task()))
            except Exception:
                self.inbox.put((label, False, desktop.ERROR_TEXT))
        self.spawn(main)
        return True

    def _progress(self, label, text):
        if label in ("test", "save"):
            self.c.set_text(IDS["M_STATUS"], text)
        else:
            self.set_status(text)

    @staticmethod
    def _busy_text(label):
        return {"detect": "正在检测游戏目录……", "install": "正在写入文件……", "save": "正在保存……",
                "test": "正在测试连接……"}.get(label, "请稍候……")

    def tick(self):
        for label, ok, value in _drain(self.inbox):
            self._finish(label, ok, value)
        for kind, text in _drain(self.runner.events):
            if kind == "message":
                self.last_hint = text
                if self.busy is None and self.shown.get(IDS["STATUS"]) == "正在启动参谋……":
                    self.set_status("")
            elif kind == "history":
                self.chat_text = text or ""
                self.c.set_text(IDS["CHAT_LOG"], self.chat_text or "暂无对话记录。启动参谋并在游戏内提问后，这里会实时同步完整回复。")
            elif kind == "aar":
                self.aar_markdown = text or ""
            elif kind == "error":
                self.error = text
                self.set_status(text)
            elif kind == "finished":
                if self.busy == "stop":
                    self.busy = None
                if not self.error:
                    self.set_status("参谋已停止。")
        self._poll_auto_follow()
        self.refresh_home()
        if self.closing and self.busy is None and not self.runner.running and not self.closed:
            self.closed = True
            self.c.end()

    def _poll_auto_follow(self):
        if (not self.auto_follow or self.is_game_running is None or self.runner.running
                or self.busy is not None or self.closing or self.installation.action != "start"):
            return
        now = self.clock()
        if self._last_follow_poll is not None and now - self._last_follow_poll < AUTO_FOLLOW_INTERVAL:
            return
        self._last_follow_poll = now
        try:
            running = bool(self.is_game_running())
        except Exception:
            return
        if not running:
            self.manual_stopped = False
            return
        if not self.manual_stopped:
            self.start_runtime()

    def _finish(self, label, ok, value):
        self.busy = None
        if label == "detect":
            if ok:
                self.user, self.game, self.installation, message = value
                self.set_status(message or "")
            else:
                self.installation = desktop.Installation("blocked", value)
                self.set_status(value)
            self.refresh_health()
        elif label == "install":
            action, self.pending = self.pending, None
            self.detect(result_message=_install_message(action, value) if ok else desktop.ERROR_TEXT)
        else:
            if not ok:
                self.c.set_text(IDS["M_STATUS"], value)
            else:
                page, succeeded, status = value
                self.c.set_text(IDS["M_STATUS"], status)
                if label == "test" or not succeeded:
                    self.page = page
                else:
                    self.page = desktop.ModelPage(self.store, page.provider)
                    self._load_active()
                    self.fill_model()
                    self.refresh_health()
        self._lock()

    # ---- controls and commands

    def on_command(self, item, code):
        try:
            self._command(item, code)
        except Exception:
            self.set_status(desktop.ERROR_TEXT)

    def _command(self, item, code):
        if item == IDOK:
            return
        if item == IDCANCEL:
            return self.request_close()
        if item == IDS["NAV_HOME"]:
            return self.show("home")
        if item == IDS["NAV_CHAT"]:
            return self.show("chat")
        if item == IDS["NAV_MODELS"]:
            return self.show("models")
        if self.view == "home" and item in (MODEL_IDS + CHAT_IDS):
            return
        if self.view == "chat" and item in (HOME_IDS + MODEL_IDS):
            return
        if self.view == "models" and item in (HOME_IDS + CHAT_IDS):
            return
        if item == IDS["AUTO_FOLLOW"] and code == BN_CLICKED:
            return self._toggle_auto_follow()
        if item == IDS["TRAY_MIN"] and code == BN_CLICKED:
            return self._toggle_tray()
        if item == IDS["NOVICE_MODE"] and code == BN_CLICKED:
            return self._toggle_novice_mode()
        if item == IDS["HOTKEY"] and code == CBN_SELCHANGE:
            return self._change_hotkey(self.c.combo_index(IDS["HOTKEY"]))
        if item == IDS["PANEL_SIZE"] and code == CBN_SELCHANGE:
            return self._change_panel_size(self.c.combo_index(IDS["PANEL_SIZE"]))
        if item == IDS["HEALTH_RECHECK"] and code == BN_CLICKED:
            return self.detect()
        if item == IDS["CHAT_COPY"] and code == BN_CLICKED:
            return self.copy_chat()
        if item == IDS["CHAT_EXPORT"] and code == BN_CLICKED:
            return self.export_aar()
        if item == IDS["CHAT_CLEAR"] and code == BN_CLICKED:
            return self.clear_chat()
        if self.view == "home" and item in SECONDARY_IDS and not self.c.is_checked(IDS["MANAGE"]):
            return
        if self.view == "models" and item in ADVANCED_IDS and not self.c.is_checked(IDS["M_ADV"]):
            return
        if item in (IDS["MANAGE"], IDS["M_ADV"]) and code == BN_CLICKED:
            return self._layout()
        if item == IDS["M_PROVIDER"] and code == CBN_SELCHANGE:
            return self.on_provider_changed(self.c.combo_index(IDS["M_PROVIDER"]))
        if item == IDS["M_ENDPOINT"] and code == EN_CHANGE:
            return self.on_endpoint_changed(self.c.get_text(IDS["M_ENDPOINT"]))
        if (item in EDIT_TEXT_IDS and code == EN_CHANGE) or (
                item == IDS["M_MODEL"] and code in (CBN_SELCHANGE, CBN_EDITCHANGE)):
            return self._modified()
        if item in (IDS["M_VISION"], IDS["M_WEB"], IDS["M_FULL_INTEL"]) and code == BN_CLICKED:
            return self._modified()
        if code != BN_CLICKED:
            return
        handlers = {
            IDS["PRIMARY"]: self.primary, IDS["CHOOSE"]: self.choose_folder,
            IDS["UNINSTALL"]: self.confirm_uninstall, IDS["MODONLY"]: self.mod_only,
            IDS["REINSTALL"]: self.reinstall, IDS["M_TEST"]: self.test_model,
            IDS["M_SAVE"]: self.save_model, IDS["M_DELETE"]: self.confirm_delete,
            IDS["M_CLEAR"]: self.confirm_clear, IDS["M_API_GUIDE"]: self.open_api_guide,
        }
        if item in handlers:
            handlers[item]()

    def on_provider_changed(self, index):
        if self.busy is not None or index < 0:
            return
        self.read_model()
        self.page.choose(list(PRESETS)[index])
        self.fill_model()
        active = self.active is not None and self.active.provider == self.page.provider
        self.c.set_text(IDS["M_STATUS"], "" if active else SWITCH_PENDING)

    def on_endpoint_changed(self, text):
        if self.busy is not None or self.filling or text == self.page.endpoint:
            return
        self.page.edit_endpoint(text)
        with self._quiet():
            self.c.set_text(IDS["M_KEY"], "")
            self.c.set_check(IDS["M_VISION"], False)
            self.c.set_text(IDS["M_ADDR"], text or PAGE_UNAVAILABLE)
            self.c.set_text(IDS["M_CREDENTIAL"], self._credential_hint())
        self._modified()

    def read_model(self):
        page = self.page
        page.edit_model(self.c.get_text(IDS["M_MODEL"]))
        page.endpoint = self.c.get_text(IDS["M_ENDPOINT"])
        page.backup = self.c.get_text(IDS["M_BACKUP"])
        page.vision_model = self.c.get_text(IDS["M_VISION_MODEL"])
        page.set_key(self.c.get_text(IDS["M_KEY"]))
        page.vision_consent = bool(self.c.is_checked(IDS["M_VISION"]))
        page.web = bool(self.c.is_checked(IDS["M_WEB"]))
        page.full_intel = bool(self.c.is_checked(IDS["M_FULL_INTEL"]))

    def primary(self):
        if self.busy is not None or self.closing:
            return
        if self.runner.running:
            return self.stop_runtime()
        action = self.installation.action
        if action == "choose":
            return self.choose_folder()
        if action == "blocked":
            return self.detect()
        if action in ("install", "update"):
            return self.manage(action)
        if action == "start":
            return self.start_runtime()

    def detect(self, result_message=None):
        selected = self.game
        panel_size = self.panel_size

        def task():
            user, game = desktop.locate(selected)
            return user, game, desktop.inspect_install(self.base, user, game, panel_size=panel_size), result_message
        return self._run("detect", task)

    def manage(self, action):
        if self.runner.running or self.user is None or self.busy is not None:
            return False
        self.pending = action
        base, user, game, panel_size = self.base, self.user, self.game, self.panel_size
        text = "正在卸载……" if action == "uninstall" else "正在写入文件……"
        return self._run("install", lambda: desktop.manage(action, base, user, game, panel_size=panel_size), text)

    def choose_folder(self):
        if self.busy is not None or self.closing or self.runner.running:
            return
        picked = self.c.browse()
        if not picked:
            return
        if not (Path(picked) / "hoi4.exe").is_file():
            self.c.info("这个目录里没有 hoi4.exe，请重新选择。")
            return
        self.game = Path(picked)
        self.detect()

    def mod_only(self):
        self.manage("mod-only")

    def reinstall(self):
        if self.game is None or not (Path(self.game) / "hoi4.exe").is_file():
            self.set_status("请先选择游戏目录，再重新安装。")
            return
        self.manage("install")

    def confirm_uninstall(self):
        if self.runner.running or self.busy is not None or self.closing:
            return
        if self.game is None:
            question = "没有找到游戏目录。确定只删除随军参谋的模组文件吗？游戏插件不会被处理。"
        else:
            question = "确定卸载随军参谋（插件和模组文件）吗？"
        if self.c.ask(question, default_no=True):
            self.manage("uninstall")

    def _toggle_auto_follow(self):
        self.auto_follow = bool(self.c.is_checked(IDS["AUTO_FOLLOW"]))
        fn = getattr(self.store, "set_auto_follow", None)
        if callable(fn):
            try:
                fn(self.auto_follow)
            except Exception:
                self.set_status(ERROR_STATUS)
                return
        self.set_status("已开启跟随游戏自动启动。" if self.auto_follow else "已关闭跟随游戏自动启动。")

    def _toggle_tray(self):
        self.minimize_to_tray = bool(self.c.is_checked(IDS["TRAY_MIN"]))
        fn = getattr(self.store, "set_minimize_to_tray", None)
        if callable(fn):
            try:
                fn(self.minimize_to_tray)
            except Exception:
                self.set_status(ERROR_STATUS)
                return
        self.set_status("最小化时将隐藏到系统托盘。" if self.minimize_to_tray else "最小化时保留在任务栏。")

    def _change_hotkey(self, index):
        if index < 0 or index >= len(HOTKEY_OPTIONS):
            return
        spec = HOTKEY_OPTIONS[index]
        self.hotkey = spec
        fn = getattr(self.store, "set_hotkey", None)
        if callable(fn):
            try:
                fn(spec)
            except Exception:
                self.set_status(ERROR_STATUS)
                return
        self.set_status(f"呼出快捷键已设为 {spec}（重启参谋生效）。")

    def _toggle_novice_mode(self):
        self.novice_mode = bool(self.c.is_checked(IDS["NOVICE_MODE"]))
        fn = getattr(self.store, "set_novice_mode", None)
        if callable(fn):
            try:
                fn(self.novice_mode)
            except Exception:
                self.set_status(ERROR_STATUS)
                return
        self.set_status(
            "已开启新手白话模式（白话解释术语+界面导航）。"
            if self.novice_mode
            else "已切换为老手精简模式。"
        )

    def _change_panel_size(self, index):
        if index < 0 or index >= len(PANEL_SIZE_OPTIONS):
            return
        spec = PANEL_SIZE_OPTIONS[index]
        self.panel_size = spec
        fn = getattr(self.store, "set_panel_size", None)
        if callable(fn):
            try:
                fn(spec)
            except Exception:
                self.set_status(ERROR_STATUS)
                return
        if self.user is not None:
            try:
                status = desktop.apply_panel_size(self.base, self.user, spec)
                msg = status.lines[0] if status.lines else f"面板尺寸已设为 {PANEL_SIZE_LABELS[spec]}。"
                self.set_status(msg)
                return
            except Exception:
                pass
        self.set_status(f"面板尺寸已设为 {PANEL_SIZE_LABELS[spec]}（安装/更新模组后生效）。")

    def refresh_health(self):
        report = desktop.health_check(
            self.base, self.user, self.game, self.installation,
            self.active, self.unreadable, store=self.store,
            running=self.runner.running, panel_size=self.panel_size,
        )
        mapping = {
            "install": IDS["HEALTH_INSTALL"],
            "playset": IDS["HEALTH_PLAYSET"],
            "ironman": IDS["HEALTH_IRONMAN"],
            "model": IDS["HEALTH_MODEL"],
        }
        overall = "red" if report["counts"]["red"] else ("yellow" if report["counts"]["yellow"] else "green")
        self.health_colors = {IDS["HEALTH_SUMMARY"]: overall}
        self._set(IDS["HEALTH_SUMMARY"], report["summary"])
        for item in report["items"]:
            cid = mapping.get(item.key)
            if cid is None:
                continue
            self.health_colors[cid] = item.level
            badge = LAMP_BADGES.get(item.level, "·")
            line = f"{badge} {item.label}：{item.detail}"
            self._set(cid, line)
        repainter = getattr(self.c, "invalidate", None)
        if callable(repainter):
            for cid in HEALTH_IDS:
                repainter(cid)

    def open_api_guide(self):
        provider = self.page.provider
        preset = PRESETS.get(provider) or PRESETS["custom"]
        msg = guide_text(provider)
        if preset.console_url:
            if self.c.ask(msg + "\n\n是否用默认浏览器打开官方页面？", default_no=True):
                try:
                    webbrowser.open(preset.console_url)
                except Exception:
                    pass
        else:
            self.c.info(msg)

    def export_aar(self):
        if not self.aar_markdown and not self.chat_text:
            self.c.set_text(IDS["CHAT_INFO"], "当前暂无可导出的对话或对局记录。")
            return
        try:
            dest = desktop.export_aar(self.aar_markdown, self.chat_text)
        except Exception:
            self.c.set_text(IDS["CHAT_INFO"], "导出复盘失败，请检查文档目录写入权限。")
            return
        self.c.set_text(IDS["CHAT_INFO"], f"已导出：{dest.name}（位于 文档\\HOI4StaffOfficer_Reports）")
        opener_fn = getattr(self.c, "open_folder", None)
        if callable(opener_fn):
            opener_fn(dest.parent)

    def copy_chat(self):
        if not self.chat_text:
            self.c.set_text(IDS["CHAT_INFO"], "当前没有可复制的对话。")
            return
        copier = getattr(self.c, "copy_text", None)
        if callable(copier) and copier(self.chat_text):
            self.c.set_text(IDS["CHAT_INFO"], "已复制全部对话到剪贴板。")
        else:
            self.c.set_text(IDS["CHAT_INFO"], "复制失败，请手动选中复制。")

    def clear_chat(self):
        self.chat_text = ""
        self.c.set_text(IDS["CHAT_LOG"], "已清空显示。下次游戏内提问会自动同步。")
        self.c.set_text(IDS["CHAT_INFO"], "已清空桌面同步显示（不影响游戏内记录）。")

    def start_runtime(self):
        if self.busy is not None or self.runner.running:
            return
        self.manual_stopped = False
        self.last_hint = ""
        self.error = ""
        self.runner.start(self.runtime_target)
        self.set_status("正在启动参谋……")
        self._lock()

    def stop_runtime(self):
        self.manual_stopped = True
        self.runner.stop()
        self.busy = "stop"
        self.set_status("正在停止参谋……")
        self._lock()

    def request_close(self):
        if self.busy is not None and self.busy != "stop":
            self.c.info("正在执行，请稍候再关闭。")
            return
        if self.runner.running:
            if not self.c.ask("参谋仍在运行。确定停止并关闭吗？", default_no=True):
                return
            self.stop_runtime()
        self.closing = True
        self._lock()

    def test_model(self):
        if self.busy is not None:
            return
        self.read_model()
        page, send = copy.copy(self.page), self.send
        self._run("test", lambda: _test_task(page, send))

    def save_model(self):
        if self.busy is not None:
            return
        self.read_model()
        page = copy.copy(self.page)
        self._run("save", lambda: _save_task(page))

    def confirm_delete(self):
        if self.busy is not None:
            return
        if self.page.saved is None:
            self.c.set_text(IDS["M_STATUS"], "这个厂商还没有保存的设置。")
            return
        label = PRESETS[self.page.provider].label
        if self.c.ask("确定删除 %s 的保存设置吗？其他厂商的设置不会受影响。" % label, default_no=True):
            page = copy.copy(self.page)
            self._run("save", lambda: _delete_task(page), "正在删除配置……")

    def confirm_clear(self):
        if self.busy is not None:
            return
        if self.c.ask("确定清除全部厂商的模型设置和密钥吗？此操作无法撤销。", default_no=True):
            store, provider = self.store, self.page.provider
            self._run("save", lambda: _clear_task(store, provider))


class _Win32Controls:
    """Thin Win32 backend for the Dashboard controls. Only the UI thread calls these."""

    def __init__(self, api, hwnd):
        self.api, self.hwnd = api, hwnd

    def set_text(self, item, text):
        self.api.SetDlgItemTextW(self.hwnd, item, text)

    def get_text(self, item):
        buffer = ctypes.create_unicode_buffer(READ_BUFFER)
        self.api.GetDlgItemTextW(self.hwnd, item, buffer, READ_BUFFER)
        return buffer.value

    def set_check(self, item, value):
        self.api.SendDlgItemMessageW(self.hwnd, item, BM_SETCHECK, 1 if value else 0, 0)

    def is_checked(self, item):
        return self.api.SendDlgItemMessageW(self.hwnd, item, BM_GETCHECK, 0, 0) == 1

    def show(self, item, value):
        self.api.ShowWindow(self.api.GetDlgItem(self.hwnd, item), SW_SHOW if value else SW_HIDE)

    def enable(self, item, value):
        self.api.EnableWindow(self.api.GetDlgItem(self.hwnd, item), 1 if value else 0)

    def combo_reset(self, item):
        self.api.SendDlgItemMessageW(self.hwnd, item, CB_RESETCONTENT, 0, 0)

    def combo_add(self, item, text):
        buffer = ctypes.create_unicode_buffer(text)
        self.api.SendDlgItemMessageW(self.hwnd, item, CB_ADDSTRING, 0, ctypes.addressof(buffer))

    def combo_select(self, item, index):
        self.api.SendDlgItemMessageW(self.hwnd, item, CB_SETCURSEL, index, 0)

    def combo_index(self, item):
        return self.api.SendDlgItemMessageW(self.hwnd, item, CB_GETCURSEL, 0, 0)

    def ask(self, text, default_no=True):
        flags = MB_YESNO | MB_ICONWARNING | (MB_DEFBUTTON2 if default_no else 0)
        return self.api.MessageBoxW(self.hwnd, text, "随军参谋", flags) == IDYES

    def info(self, text):
        self.api.MessageBoxW(self.hwnd, text, "随军参谋", MB_OK | MB_ICONWARNING)

    def browse(self):
        return browse_folder(self.api, self.hwnd)

    def end(self):
        self.api.EndDialog(self.hwnd, 0)

    def invalidate(self, item):
        hwnd = self.api.GetDlgItem(self.hwnd, item)
        if hwnd:
            self.api.InvalidateRect(hwnd, None, True)

    def open_folder(self, path):
        try:
            if os.name == "nt":
                os.startfile(str(path))
        except Exception:
            pass

    def copy_text(self, text):
        try:
            u = self.api.user32
            k = self.api.kernel32
            raw = (text + "\0").encode("utf-16-le")
            if not u.OpenClipboard(self.hwnd):
                return False
            try:
                u.EmptyClipboard()
                hmem = k.GlobalAlloc(0x0042, len(raw))  # GHND
                if not hmem:
                    return False
                ptr = k.GlobalLock(hmem)
                if not ptr:
                    k.GlobalFree(hmem)
                    return False
                ctypes.memmove(ptr, raw, len(raw))
                k.GlobalUnlock(hmem)
                if not u.SetClipboardData(13, hmem):  # CF_UNICODETEXT
                    k.GlobalFree(hmem)
                    return False
                return True
            finally:
                u.CloseClipboard()
        except Exception:
            return False


def browse_folder(api, hwnd):
    class BROWSEINFOW(ctypes.Structure):
        _fields_ = [("hwndOwner", wt.HWND), ("pidlRoot", ctypes.c_void_p), ("pszDisplayName", wt.LPWSTR),
                    ("lpszTitle", wt.LPCWSTR), ("ulFlags", wt.UINT), ("lpfn", ctypes.c_void_p),
                    ("lParam", wt.LPARAM), ("iImage", ctypes.c_int)]

    name = ctypes.create_unicode_buffer(260)
    info = BROWSEINFOW(hwnd, None, name, "选择钢铁雄心 IV 游戏目录", 0x0001, None, 0, 0)
    pidl = api.shell32.SHBrowseForFolderW(ctypes.byref(info))
    if not pidl:
        return None
    try:
        path = ctypes.create_unicode_buffer(260)
        return path.value if api.shell32.SHGetPathFromIDListW(pidl, path) else None
    finally:
        api.ole32.CoTaskMemFree(pidl)


class _Api:
    """Explicit argtypes and restypes for every Win32 call. Built lazily so importing this module stays portable."""

    def __init__(self):
        self.DLGPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        self.shell32 = ctypes.WinDLL("shell32")
        self.ole32 = ctypes.WinDLL("ole32")
        self.user32 = user32
        self.kernel32 = kernel32

        def bind(lib, name, restype, *argtypes):
            fn = getattr(lib, name)
            fn.argtypes, fn.restype = list(argtypes), restype
            return fn

        self.LoadLibraryExW = bind(kernel32, "LoadLibraryExW", wt.HMODULE, wt.LPCWSTR, wt.HANDLE, wt.DWORD)
        self.FreeLibrary = bind(kernel32, "FreeLibrary", wt.BOOL, wt.HMODULE)
        self.CreateMutexW = bind(kernel32, "CreateMutexW", wt.HANDLE, wt.LPVOID, wt.BOOL, wt.LPCWSTR)
        self.CloseHandle = bind(kernel32, "CloseHandle", wt.BOOL, wt.HANDLE)
        self.DialogBoxParamW = bind(user32, "DialogBoxParamW", ctypes.c_ssize_t, wt.HINSTANCE, ctypes.c_void_p,
                                    wt.HWND, self.DLGPROC, wt.LPARAM)
        self.EndDialog = bind(user32, "EndDialog", wt.BOOL, wt.HWND, ctypes.c_ssize_t)
        self.GetDlgItem = bind(user32, "GetDlgItem", wt.HWND, wt.HWND, ctypes.c_int)
        self.SetDlgItemTextW = bind(user32, "SetDlgItemTextW", wt.BOOL, wt.HWND, ctypes.c_int, wt.LPCWSTR)
        self.GetDlgItemTextW = bind(user32, "GetDlgItemTextW", wt.UINT, wt.HWND, ctypes.c_int, wt.LPWSTR, ctypes.c_int)
        self.SendDlgItemMessageW = bind(user32, "SendDlgItemMessageW", ctypes.c_ssize_t, wt.HWND, ctypes.c_int,
                                        wt.UINT, wt.WPARAM, wt.LPARAM)
        self.ShowWindow = bind(user32, "ShowWindow", wt.BOOL, wt.HWND, ctypes.c_int)
        self.EnableWindow = bind(user32, "EnableWindow", wt.BOOL, wt.HWND, wt.BOOL)
        self.InvalidateRect = bind(user32, "InvalidateRect", wt.BOOL, wt.HWND, ctypes.c_void_p, wt.BOOL)
        self.CreateWindowExW = bind(
            user32, "CreateWindowExW", wt.HWND, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, ctypes.c_void_p
        )
        self.MapDialogRect = bind(user32, "MapDialogRect", wt.BOOL, wt.HWND, ctypes.POINTER(wt.RECT))
        self.SetWindowPos = bind(user32, "SetWindowPos", wt.BOOL, wt.HWND, wt.HWND,
                                 ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT)
        self.MoveWindow = bind(user32, "MoveWindow", wt.BOOL, wt.HWND,
                               ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.BOOL)
        self.GetWindowRect = bind(user32, "GetWindowRect", wt.BOOL, wt.HWND, ctypes.POINTER(wt.RECT))
        self.GetClientRect = bind(user32, "GetClientRect", wt.BOOL, wt.HWND, ctypes.POINTER(wt.RECT))
        self.SendMessageW = bind(user32, "SendMessageW", ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
        self.SetTimer = bind(user32, "SetTimer", ctypes.c_size_t, wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p)
        self.KillTimer = bind(user32, "KillTimer", wt.BOOL, wt.HWND, ctypes.c_size_t)
        self.MessageBoxW = bind(user32, "MessageBoxW", ctypes.c_int, wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT)
        self.GetDlgCtrlID = bind(user32, "GetDlgCtrlID", ctypes.c_int, wt.HWND)
        self.CreateSolidBrush = bind(gdi32, "CreateSolidBrush", wt.HBRUSH, wt.COLORREF)
        self.SetTextColor = bind(gdi32, "SetTextColor", wt.COLORREF, wt.HDC, wt.COLORREF)
        self.SetBkColor = bind(gdi32, "SetBkColor", wt.COLORREF, wt.HDC, wt.COLORREF)
        self.DeleteObject = bind(gdi32, "DeleteObject", wt.BOOL, wt.HGDIOBJ)
        self.CreateFontW = bind(gdi32, "CreateFontW", wt.HFONT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD,
                                wt.DWORD, wt.DWORD, wt.DWORD, wt.LPCWSTR)
        self.shell32.SHBrowseForFolderW.argtypes = [ctypes.c_void_p]
        self.shell32.SHBrowseForFolderW.restype = ctypes.c_void_p
        self.shell32.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p, wt.LPWSTR]
        self.shell32.SHGetPathFromIDListW.restype = wt.BOOL
        self.ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        self.ole32.CoTaskMemFree.restype = None
        self.LoadIconW = bind(user32, "LoadIconW", wt.HANDLE, wt.HINSTANCE, ctypes.c_void_p)
        self.SetForegroundWindow = bind(user32, "SetForegroundWindow", wt.BOOL, wt.HWND)
        self.GetCursorPos = bind(user32, "GetCursorPos", wt.BOOL, ctypes.POINTER(wt.POINT))
        self.CreatePopupMenu = bind(user32, "CreatePopupMenu", wt.HANDLE)
        self.AppendMenuW = bind(user32, "AppendMenuW", wt.BOOL, wt.HANDLE, wt.UINT, ctypes.c_size_t, wt.LPCWSTR)
        self.TrackPopupMenu = bind(user32, "TrackPopupMenu", wt.BOOL, wt.HANDLE, wt.UINT, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wt.HWND, ctypes.c_void_p)
        self.DestroyMenu = bind(user32, "DestroyMenu", wt.BOOL, wt.HANDLE)
        self.OpenClipboard = bind(user32, "OpenClipboard", wt.BOOL, wt.HWND)
        self.CloseClipboard = bind(user32, "CloseClipboard", wt.BOOL)
        self.EmptyClipboard = bind(user32, "EmptyClipboard", wt.BOOL)
        self.SetClipboardData = bind(user32, "SetClipboardData", wt.HANDLE, wt.UINT, wt.HANDLE)
        self.GlobalAlloc = bind(kernel32, "GlobalAlloc", wt.HANDLE, wt.UINT, ctypes.c_size_t)
        self.GlobalLock = bind(kernel32, "GlobalLock", ctypes.c_void_p, wt.HANDLE)
        self.GlobalUnlock = bind(kernel32, "GlobalUnlock", wt.BOOL, wt.HANDLE)
        self.GlobalFree = bind(kernel32, "GlobalFree", wt.HANDLE, wt.HANDLE)
        self.shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.c_void_p]
        self.shell32.Shell_NotifyIconW.restype = wt.BOOL


_state = None


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT),
        ("uFlags", wt.UINT), ("uCallbackMessage", wt.UINT), ("hIcon", wt.HANDLE),
        ("szTip", wt.WCHAR * 128),
    ]


class _Session:
    """Resources owned by one dialog run. close() releases every brush and font exactly once."""

    def __init__(self, api, settings):
        self.api = api
        self.settings = settings
        self.brushes = {}
        self.font = None
        self.dashboard = None
        self.controls = None
        self.base = None
        self.store = None
        self.hwnd = None
        self.tray_added = False
        self.failed = False

    def add_tray(self):
        if not self.hwnd or self.tray_added:
            return
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self.api.LoadIconW(None, ctypes.c_void_p(32512))  # IDI_APPLICATION
        nid.szTip = "随军参谋（点击恢复窗口）"
        if self.api.shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
            self.tray_added = True

    def remove_tray(self):
        if not self.hwnd or not self.tray_added:
            return
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        self.api.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        self.tray_added = False

    def restore_from_tray(self):
        self.remove_tray()
        if self.hwnd:
            self.api.ShowWindow(self.hwnd, SW_SHOW)
            self.api.ShowWindow(self.hwnd, SW_RESTORE)
            self.api.SetForegroundWindow(self.hwnd)

    def brush(self, color):
        if color not in self.brushes:
            self.brushes[color] = self.api.CreateSolidBrush(color)
        return self.brushes[color]

    def close(self):
        self.remove_tray()
        for brush in self.brushes.values():
            self.api.DeleteObject(brush)
        self.brushes.clear()
        if self.font:
            self.api.DeleteObject(self.font)
            self.font = None


def _show_tray_menu(session, hwnd):
    api = session.api
    menu = api.CreatePopupMenu()
    if not menu:
        return
    try:
        api.AppendMenuW(menu, 0, 1, "显示窗口")
        label = "停止参谋" if session.dashboard.runner.running else "启动参谋"
        api.AppendMenuW(menu, 0, 2, label)
        api.AppendMenuW(menu, 0x800, 0, None)  # MF_SEPARATOR
        api.AppendMenuW(menu, 0, 3, "退出")
        pt = wt.POINT()
        api.GetCursorPos(ctypes.byref(pt))
        api.SetForegroundWindow(hwnd)
        cmd = api.TrackPopupMenu(menu, 0x0100 | 0x0002, pt.x, pt.y, 0, hwnd, None)
        if cmd == 1:
            session.restore_from_tray()
        elif cmd == 2:
            if session.dashboard.runner.running:
                session.dashboard.stop_runtime()
            else:
                session.dashboard.start_runtime()
        elif cmd == 3:
            session.restore_from_tray()
            session.dashboard.request_close()
    finally:
        api.DestroyMenu(menu)


def _dlgproc(hwnd, msg, wp, lp):
    session = _state
    if session is not None and session.failed:
        return 0
    try:
        if msg == WM_INITDIALOG:
            return _init(session, hwnd)
        if msg == WM_COMMAND:
            session.dashboard.on_command(wp & 0xFFFF, (wp >> 16) & 0xFFFF)
            return 1
        if msg == WM_TIMER:
            session.dashboard.tick()
            return 1
        if msg == WM_SIZE and wp == SIZE_MINIMIZED:
            if session.dashboard is not None and session.dashboard.minimize_to_tray:
                session.add_tray()
                session.api.ShowWindow(hwnd, SW_HIDE)
                return 1
            return 0
        if msg == WM_TRAY:
            if lp in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                session.restore_from_tray()
                return 1
            if lp == WM_RBUTTONUP:
                _show_tray_menu(session, hwnd)
                return 1
            return 0
        if msg == WM_CLOSE:
            session.dashboard.request_close()
            return 1
        if msg == WM_CTLCOLORDLG:
            session.api.SetBkColor(wp, PAPER)
            return session.brush(PAPER) or 0
        if msg == WM_CTLCOLORSTATIC:
            item = session.api.GetDlgCtrlID(lp)
            if item == IDS["HEADER"]:
                session.api.SetTextColor(wp, PAPER)
                session.api.SetBkColor(wp, FOREST)
                return session.brush(FOREST) or 0
            if item == IDS["BRASS"]:
                session.api.SetBkColor(wp, BRASS)
                return session.brush(BRASS) or 0
            if session.dashboard is not None and item in HEALTH_IDS:
                level = session.dashboard.health_colors.get(item)
                color = LAMP_COLORS.get(level, INK)
                session.api.SetTextColor(wp, color)
                session.api.SetBkColor(wp, PAPER)
                return session.brush(PAPER) or 0
            session.api.SetTextColor(wp, INK)
            session.api.SetBkColor(wp, PAPER)
            return session.brush(PAPER) or 0
        return 0
    except Exception:
        # The callback boundary: one sanitized message, then the dialog ends instead of looping on errors.
        if session is not None and not session.failed:
            session.failed = True
            if session.controls is not None:
                session.controls.info(desktop.ERROR_TEXT)
            else:
                session.api.MessageBoxW(None, desktop.ERROR_TEXT, "随军参谋", MB_OK | MB_ICONERROR)
            session.api.EndDialog(hwnd, 1)
        return 1


def _dlu_rect(api, hwnd, x, y, w, h):
    rect = wt.RECT(x, y, x + w, y + h)
    api.MapDialogRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


def _move_dlu(api, hwnd, item, x, y, w, h):
    ctrl = api.GetDlgItem(hwnd, item)
    if ctrl:
        px, py, pw, ph = _dlu_rect(api, hwnd, x, y, w, h)
        api.MoveWindow(ctrl, px, py, pw, ph, True)


def _create_extra_controls(api, hwnd, hfont):
    """Expand the dialog vertically and create controls for the 5 beginner upgrades."""
    wrect, crect = wt.RECT(), wt.RECT()
    api.GetWindowRect(hwnd, ctypes.byref(wrect))
    api.GetClientRect(hwnd, ctypes.byref(crect))
    border_w = (wrect.right - wrect.left) - crect.right
    border_h = (wrect.bottom - wrect.top) - crect.bottom
    _, _, target_cw, target_ch = _dlu_rect(api, hwnd, 0, 0, 360, 348)
    api.SetWindowPos(hwnd, None, 0, 0, target_cw + border_w, target_ch + border_h, SWP_NOMOVE | SWP_NOZORDER)

    # Reflow existing controls to make clean room for health lamps & buttons.
    _move_dlu(api, hwnd, IDS["STATUS"], 16, 312, 328, 28)
    _move_dlu(api, hwnd, IDS["CHAT_LOG"], 16, 55, 328, 232)
    _move_dlu(api, hwnd, IDS["CHAT_COPY"], 16, 294, 64, 18)
    _move_dlu(api, hwnd, IDS["CHAT_CLEAR"], 164, 294, 64, 18)
    _move_dlu(api, hwnd, IDS["CHAT_INFO"], 16, 316, 328, 22)
    _move_dlu(api, hwnd, IDS["M_SAVE"], 16, 159, 86, 18)
    _move_dlu(api, hwnd, IDS["M_TEST"], 108, 159, 68, 18)
    _move_dlu(api, hwnd, IDS["M_ADV"], 268, 163, 76, 12)

    specs = (
        ("Button", "新手白话模式", WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_AUTOCHECKBOX, 16, 226, 98, 11, IDS["NOVICE_MODE"]),
        ("Static", "面板尺寸", WS_CHILD | WS_VISIBLE, 120, 227, 44, 11, IDS["LABEL_PANEL_SIZE"]),
        ("ComboBox", "", WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_VSCROLL | CBS_DROPDOWNLIST | CBS_HASSTRINGS, 166, 224, 108, 64, IDS["PANEL_SIZE"]),
        ("Button", "重新体检", WS_CHILD | WS_VISIBLE | WS_TABSTOP, 280, 223, 64, 15, IDS["HEALTH_RECHECK"]),
        ("Static", "开局体检：检测中……", WS_CHILD | WS_VISIBLE, 16, 244, 328, 12, IDS["HEALTH_SUMMARY"]),
        ("Static", "· 插件模组：检测中……", WS_CHILD | WS_VISIBLE, 16, 258, 328, 12, IDS["HEALTH_INSTALL"]),
        ("Static", "· 播放集：检测中……", WS_CHILD | WS_VISIBLE, 16, 271, 328, 12, IDS["HEALTH_PLAYSET"]),
        ("Static", "· 铁人模式：检测中……", WS_CHILD | WS_VISIBLE, 16, 284, 328, 12, IDS["HEALTH_IRONMAN"]),
        ("Static", "· AI 模型：检测中……", WS_CHILD | WS_VISIBLE, 16, 297, 328, 12, IDS["HEALTH_MODEL"]),
        ("Button", "导出复盘", WS_CHILD | WS_VISIBLE | WS_TABSTOP, 86, 294, 72, 18, IDS["CHAT_EXPORT"]),
        ("Button", "获取密钥引导", WS_CHILD | WS_VISIBLE | WS_TABSTOP, 182, 159, 78, 18, IDS["M_API_GUIDE"]),
    )
    for cls, title, style, x, y, w, h, cid in specs:
        px, py, pw, ph = _dlu_rect(api, hwnd, x, y, w, h)
        child = api.CreateWindowExW(0, cls, title, style, px, py, pw, ph, hwnd, ctypes.c_void_p(cid), None, None)
        if child and hfont:
            api.SendMessageW(child, WM_SETFONT, hfont, 1)


def _init(session, hwnd):
    api = session.api
    session.hwnd = hwnd
    session.controls = _Win32Controls(api, hwnd)
    dlg_font = api.SendMessageW(hwnd, WM_GETFONT, 0, 0)
    _create_extra_controls(api, hwnd, dlg_font)
    session.font = api.CreateFontW(-22, 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 5, 0, "Microsoft YaHei UI")
    api.SendDlgItemMessageW(hwnd, IDS["HEADER"], WM_SETFONT, session.font, 1)
    for item, limit in LIMITS.items():
        api.SendDlgItemMessageW(hwnd, item, EM_SETLIMITTEXT, limit, 0)
    api.SendDlgItemMessageW(hwnd, IDS["M_MODEL"], CB_LIMITTEXT, COMBO_LIMIT, 0)
    if not api.SetTimer(hwnd, 1, TICK_MS, None):
        session.failed = True
        session.controls.info(desktop.ERROR_TEXT)
        api.EndDialog(hwnd, 1)
        return 0
    session.dashboard = Dashboard(session.controls, session.store, session.base, send=chat,
                                  is_game_running=desktop.game_running)
    session.dashboard.init(models=session.settings)
    session.dashboard.detect()
    return 1


def run_dashboard(*, settings):
    global _state
    base = Path(__file__).resolve().parent.parent
    api = _Api()
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        pass
    mutex = api.CreateMutexW(None, False, MUTEX)
    if not mutex or ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        api.MessageBoxW(None, "随军参谋已经打开。", "随军参谋", MB_OK | MB_ICONWARNING)
        if mutex:
            api.CloseHandle(mutex)
        return 0
    session = _Session(api, settings)
    module = None
    try:
        from advisor import settings as store_module
        resource = _resource(base)
        if resource is None:
            api.MessageBoxW(None, "找不到随军参谋的界面资源，请完整解压发行包。", "随军参谋", MB_OK | MB_ICONERROR)
            return 1
        module = api.LoadLibraryExW(str(resource), None, 0x2 | 0x20)
        if not module:
            api.MessageBoxW(None, "无法读取随军参谋的界面资源。", "随军参谋", MB_OK | MB_ICONERROR)
            return 1
        session.base = base
        session.store = store_module.Store()
        _state = session
        callback = api.DLGPROC(_dlgproc)
        result = api.DialogBoxParamW(module, ctypes.c_void_p(IDD), None, callback, 0)
        return exit_status(result)
    finally:
        session.close()
        _state = None
        if module:
            api.FreeLibrary(module)
        api.CloseHandle(mutex)


def _resource(base):
    for candidate in (base / "随军参谋.exe", base / "plugin" / "build" / "staff_officer.exe"):
        if candidate.is_file():
            return candidate
    return None
