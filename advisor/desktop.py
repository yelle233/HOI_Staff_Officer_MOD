"""Desktop dashboard state and controller. Pure Python: Win32 controls live in win32.py and only call this module."""

import queue
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from advisor.providers import PRESETS
from advisor.transport import ModelError, Profile, chat

ERROR_TEXT = "设置没有完成，请重试。"
RUNTIME_ERROR = "运行时异常，已停止，请查看对话记录。"
UNREADABLE_TEXT = "已保存的设置无法读取，请检查后重新保存。"
PROBE = Path(__file__).resolve().parent.parent / "probe"


def _modinstall():
    if str(PROBE) not in sys.path:
        sys.path.insert(0, str(PROBE))
    import modinstall
    return modinstall


@dataclass(frozen=True)
class Installation:
    action: str
    detail: str


def locate(selected):
    """A folder the player picked always wins; Steam discovery is only the fallback."""
    mi = _modinstall()
    user = mi.user_dir(mi.documents_dir())
    game = selected or mi.find_game_dir(mi.steam_root())
    return user, game


def inspect_install(base, user, game, *, panel_size="standard"):
    state, detail = _modinstall().inspect(base, user, game, panel_size=panel_size)
    return Installation("start" if state == "ready" else state, detail)


def manage(action, base, user, game, *, panel_size="standard"):
    mi = _modinstall()
    if action in ("install", "update") and (game is None or not (Path(game) / mi.GAME_EXE).is_file()):
        return mi.Status(4, ("没有找到游戏目录，已停止安装。",))
    return mi.perform(action, base, user, game, panel_size=panel_size)


def apply_panel_size(base, user, panel_size):
    return _modinstall().apply_panel_size(base, user, panel_size)


def health_check(base, user, game, installation, active, unreadable,
                 *, store=None, running=False, panel_size="standard"):
    from advisor import health
    return health.run_health_check(
        base, user, game, installation, active, unreadable,
        store=store, running=running, panel_size=panel_size,
    )


def export_aar(aar_markdown, chat_text, *, tag=None, out_dir=None):
    from advisor import aar
    content = aar_markdown or aar.fallback_markdown_from_chat(chat_text)
    return aar.export_markdown(content, tag=tag, out_dir=out_dir)


def main_action(action, running):
    return "停止参谋" if running else {
        "install": "安装参谋", "update": "更新参谋", "start": "启动参谋",
        "choose": "选择游戏目录", "blocked": "重新检测",
    }[action]


def game_running():
    return _modinstall().game_running()


def draft(store, provider):
    preset = PRESETS[provider]
    profile = store.saved(provider) or Profile(preset.endpoint, next(iter(preset.models), ""), provider=provider)
    return profile, store.options(provider)


def active_profile(store):
    try:
        return store.load()
    except ModelError:
        return None


class Runner:
    """One background runtime at a time. The UI thread drains events and never touches the worker's state."""

    def __init__(self):
        self.events = queue.Queue()
        self._thread = None
        self._stop = None
        self._lock = threading.Lock()

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self, target):
        with self._lock:
            if self.running:
                return False
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._main, args=(target, self._stop), daemon=True)
            self._thread.start()
            return True

    def stop(self):
        with self._lock:
            if self._stop is not None:
                self._stop.set()

    def drain(self):
        items = []
        while True:
            try:
                items.append(self.events.get_nowait())
            except queue.Empty:
                return items

    def _main(self, target, stop):
        try:
            report = lambda text: self.events.put(("message", text))
            history = lambda text: self.events.put(("history", text))
            aar_cb = lambda text: self.events.put(("aar", text))
            try:
                target(stop, report, history, aar_cb)
            except TypeError:
                try:
                    target(stop, report, history)
                except TypeError:
                    target(stop, report)
        except Exception:
            self.events.put(("error", RUNTIME_ERROR))
        finally:
            self.events.put(("finished", None))


class ModelPage:
    """One edit session. Typing stays here until a save succeeds; the live service only sees saved settings."""

    def __init__(self, store, provider=None):
        self.store = store
        self.status = ""
        self.succeeded = None
        if provider is None:
            active = active_profile(store)
            provider = active.provider if active else "deepseek"
        self.choose(provider)

    @property
    def saved(self):
        return self.store.saved(self.provider)

    def choose(self, provider):
        self.provider = provider
        self.status = ""
        self.succeeded = None
        try:
            profile, options = draft(self.store, provider)
            self.full_intel = self.store.full_intel_enabled()
        except ModelError:
            profile = Profile(PRESETS[provider].endpoint, next(iter(PRESETS[provider].models), ""), provider=provider)
            options = {"credential": False, "vision_model": "", "web": False}
            self.full_intel = True
            self.status = UNREADABLE_TEXT
        self.endpoint = profile.endpoint
        self.model = profile.model
        self.backup = profile.backup
        self.vision_model = options["vision_model"]
        self.vision_consent = bool(self.vision_model)
        self.key = ""
        self.credential = options["credential"]
        self.web = options["web"]
        return profile

    def edit_endpoint(self, endpoint):
        if endpoint != self.endpoint:
            self.endpoint = endpoint
            self.key = ""
            self.vision_consent = False
            self.credential = False

    def edit_model(self, model):
        self.model = model

    def set_key(self, text):
        self.key = text

    def profile(self):
        return Profile(self.endpoint.strip(), self.model.strip(), self.backup.strip(), self.provider)

    def save(self):
        """Structured result: True only when the settings were written. A failure keeps the draft."""
        vision = self.vision_consent
        if vision and not self.vision_model.strip():
            self.status = "请填写图片识别模型，或取消勾选图片识别。"
            self.succeeded = False
            return False
        try:
            self.store.save(self.profile(), self.key, vision_model=self.vision_model.strip() if vision else "",
                            approved_endpoint=self.endpoint.strip() if vision else "", web=self.web,
                            full_intel=self.full_intel)
            self.key = ""
            self.status = "已保存，并已设为当前模型。"
            self.succeeded = True
        except ModelError as exc:
            self.status = str(exc)
            self.succeeded = False
        except Exception:
            self.status = ERROR_TEXT
            self.succeeded = False
        return self.succeeded

    def test(self, send=chat):
        """Sends one Reply OK. Never saves, never clears the draft; success is not yet a saved setting."""
        try:
            self.store.test_connection(self.profile(), self.key, send=send)
            self.status = "连接正常。点击“保存并启用”后才会生效。"
            self.succeeded = True
        except ModelError as exc:
            self.status = str(exc)
            self.succeeded = False
        except Exception:
            self.status = ERROR_TEXT
            self.succeeded = False
        return self.succeeded

    def delete(self):
        label = PRESETS[self.provider].label
        try:
            self.store.remove(self.provider)
            self.status = "已删除 %s 的保存设置。" % label
            self.succeeded = True
        except ModelError as exc:
            self.status = str(exc)
            self.succeeded = False
        return self.succeeded


def open_window(*, settings):
    if sys.platform != "win32":
        print("随军参谋只能在 Windows 上运行。")
        return 1
    from advisor import win32
    return win32.run_dashboard(settings=settings)
