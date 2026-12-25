"""Local setup and endpoint-bound credentials for the Staff Officer launcher."""

import base64
import ctypes
import hashlib
import json
import os
import re
import secrets
import threading
import webbrowser
from ctypes import wintypes as wt
from dataclasses import asdict, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from .observation import crop_fits
from .providers import PRESETS, provider_for
from .references import catalog
from .transport import ModelError, Profile, chat, check_key, loopback, normalize

VISION_INSTRUCTION = "只读图中带符号百分比。只输出如 -12.5% 的原值，看不清则输出 ?。"
VISION_TEXT = re.compile(r"-[0-9]{1,3}(?:\.[0-9]{1,2})?%")
MAX_PNG = 24576
HOTKEY_OPTIONS = (
    "ALT+C", "ALT+Q", "ALT+A", "ALT+X", "ALT+V", "ALT+Z",
    "F8", "F9", "F10", "F11", "CTRL+ALT+C", "SHIFT+F9",
)
PANEL_SIZE_OPTIONS = ("compact", "standard", "large")
PANEL_SIZE_LABELS = {
    "compact": "紧凑 (380×456 · 小屏)",
    "standard": "标准 (420×506 · 默认)",
    "large": "宽大 (540×640 · 2K/4K)",
}


def _normalize_panel_size(value) -> str:
    if isinstance(value, str):
        low = value.strip().lower()
        if low in PANEL_SIZE_OPTIONS:
            return low
    return "standard"
_HOTKEY_VK = {
    "C": 0x43, "Q": 0x51, "A": 0x41, "X": 0x58, "V": 0x56, "Z": 0x5A,
    "F8": 0x77, "F9": 0x78, "F10": 0x79, "F11": 0x7A,
}


def parse_hotkey(spec) -> tuple[int, int]:
    """Parse a hotkey option into (vk, mods_bitmask) where 1=ALT, 2=CTRL, 4=SHIFT."""
    if not isinstance(spec, str):
        return 0x43, 1
    parts = [p.strip().upper() for p in spec.split("+") if p.strip()]
    if not parts:
        return 0x43, 1
    mods = 0
    key_name = parts[-1]
    for mod in parts[:-1]:
        if mod == "ALT":
            mods |= 1
        elif mod == "CTRL":
            mods |= 2
        elif mod == "SHIFT":
            mods |= 4
    vk = _HOTKEY_VK.get(key_name)
    if vk is None:
        return 0x43, 1
    return vk, mods


def _normalize_hotkey(value) -> str:
    if isinstance(value, str):
        up = value.strip().upper()
        if up in HOTKEY_OPTIONS:
            return up
    return "ALT+C"


class _Credential(ctypes.Structure):
    # WinCred CREDENTIALW. The blob and attributes are pointers, not strings.
    _fields_ = [
        ("Flags", wt.DWORD), ("Type", wt.DWORD), ("TargetName", wt.LPWSTR),
        ("Comment", wt.LPWSTR), ("LastWritten", wt.FILETIME),
        ("CredentialBlobSize", wt.DWORD), ("CredentialBlob", ctypes.c_void_p),
        ("Persist", wt.DWORD), ("AttributeCount", wt.DWORD),
        ("Attributes", ctypes.c_void_p), ("TargetAlias", wt.LPWSTR), ("UserName", wt.LPWSTR),
    ]


class _VaultError(ModelError):
    _messages = {"config": "无法访问 Windows 凭据管理器。"}


class _WindowsVault:
    GENERIC = 1
    LOCAL_MACHINE = 2  # Persist for the current user, without roaming.
    NOT_FOUND = 1168

    def __init__(self):
        if os.name != "nt":
            raise _VaultError("config")
        try:
            api = ctypes.WinDLL("advapi32", use_last_error=True)
            pointer = ctypes.POINTER(_Credential)
            self._read = api.CredReadW
            self._read.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.POINTER(pointer)]
            self._read.restype = wt.BOOL
            self._write = api.CredWriteW
            self._write.argtypes = [pointer, wt.DWORD]
            self._write.restype = wt.BOOL
            self._delete = api.CredDeleteW
            self._delete.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD]
            self._delete.restype = wt.BOOL
            self._free = api.CredFree
            self._free.argtypes = [ctypes.c_void_p]
            self._free.restype = None
        except (AttributeError, OSError):
            raise _VaultError("config") from None

    def read(self, target):
        ptr = ctypes.POINTER(_Credential)()
        if not self._read(target, self.GENERIC, 0, ctypes.byref(ptr)):
            if ctypes.get_last_error() == self.NOT_FOUND:
                return ""
            raise _VaultError("config")
        try:
            item = ptr.contents
            raw = ctypes.string_at(item.CredentialBlob, item.CredentialBlobSize)
            return raw.decode("utf-16-le")
        except UnicodeError:
            raise _VaultError("config") from None
        finally:
            self._free(ptr)

    def write(self, target, value):
        raw = value.encode("utf-16-le")
        blob = ctypes.create_string_buffer(raw)
        item = _Credential(Type=self.GENERIC, TargetName=target, UserName="HOI4StaffOfficer",
                           CredentialBlob=ctypes.addressof(blob), CredentialBlobSize=len(raw),
                           Persist=self.LOCAL_MACHINE)
        if not self._write(ctypes.byref(item), 0):
            raise _VaultError("config")

    def delete(self, target):
        if not self._delete(target, self.GENERIC, 0) and ctypes.get_last_error() != self.NOT_FOUND:
            raise _VaultError("config")


def _target(profile):
    # WinCred target names are case-insensitive, but the endpoint's path isn't.
    # The canonical owner of an address keeps the legacy target, so upgrades copy nothing.
    identity = profile.endpoint
    if profile.provider != provider_for(profile.endpoint):
        identity = profile.provider + "\0" + profile.endpoint
    return "HOI4StaffOfficer:" + hashlib.sha256(identity.encode()).hexdigest()


def _resolve(store, profile, key, *, remembered=False):
    check_key(key)
    key = key or (store._credential(profile) if remembered else store.key(profile))
    if not key and not loopback(urlsplit(profile.endpoint).hostname):
        raise ModelError("auth")
    return key


def _approval(profile, model, approved):
    """Image consent is bound to the exact normalized primary endpoint, never a changed one."""
    model = normalize(Profile(profile.endpoint, model)).model
    if normalize(Profile(approved, model)).endpoint != profile.endpoint:
        raise ModelError("config")
    return {"endpoint": profile.endpoint, "model": model}


def _png_size(png):
    if not isinstance(png, bytes) or len(png) > MAX_PNG or png[:8] != b"\x89PNG\r\n\x1a\n" or png[12:16] != b"IHDR":
        return None
    return int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")


def read_percent(store, png, valid, send=chat):
    """One local crop to a vision endpoint already authorised for this exact primary destination."""
    size = _png_size(png)
    if size is None or not crop_fits(*size):
        return ""
    profile = store.vision()
    if profile is None:
        return ""
    messages = [{"role": "user", "content": [
        {"type": "text", "text": VISION_INSTRUCTION},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode("ascii")}},
    ]}]
    try:
        key = _resolve(store, profile, "")
        if not valid() or store.vision() != profile:
            return ""
        text = send(profile, key, messages)
    except ModelError:
        return ""
    return text if isinstance(text, str) and VISION_TEXT.fullmatch(text) and -100 <= float(text[:-1]) < 0 else ""


def _full_intel(data):
    """Default ON: absent or non-boolean values evaluate to True; only explicit False disables it."""
    return False if isinstance(data, dict) and data.get("full_intel") is False else True


def _bool_default_on(data, key):
    return False if isinstance(data, dict) and data.get(key) is False else True


def _prefs(data):
    if not isinstance(data, dict):
        return {
            "full_intel": True, "hotkey": "ALT+C", "auto_follow": True,
            "minimize_to_tray": True, "novice_mode": True, "panel_size": "standard",
        }
    return {
        "full_intel": _full_intel(data),
        "hotkey": _normalize_hotkey(data.get("hotkey")),
        "auto_follow": _bool_default_on(data, "auto_follow"),
        "minimize_to_tray": _bool_default_on(data, "minimize_to_tray"),
        "novice_mode": _bool_default_on(data, "novice_mode"),
        "panel_size": _normalize_panel_size(data.get("panel_size")),
    }


class Store:
    # One lock for every instance: a reader never sees a credential whose settings commit is pending.
    _LOCK = threading.RLock()

    def __init__(self, path=None, vault=None):
        if path is None:
            local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
            path = local / "HOI4StaffOfficer" / "settings.json"
        self.path = Path(path)
        self.vault = vault

    def _vault(self):
        if self.vault is None:
            self.vault = _WindowsVault()
        return self.vault

    def _text(self):
        try:
            return self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except (OSError, UnicodeError):
            raise ModelError("config") from None

    def _entry(self, data):
        """(profile, credential, web, vision) from one saved record, or None. Only an absent provider is inferred."""
        try:
            base = normalize(Profile(data["endpoint"], data["model"], data.get("backup", "")))
            profile = normalize(replace(base, provider=data.get("provider", provider_for(base.endpoint))))
        except (KeyError, TypeError, ModelError, RecursionError):
            return None
        vision = None
        option = data.get("vision")
        if isinstance(option, dict):
            try:
                vision = _approval(profile, option["model"], option["endpoint"])
            except (KeyError, TypeError, ModelError):
                pass
        return profile, data.get("credential") is True, data.get("web") is True, vision

    def _read_all_prefs(self):
        """(active, others, prefs): prefs contains full_intel, hotkey, auto_follow, minimize_to_tray."""
        text = self._text()
        try:
            data = json.loads(text or "{}")
        except (ValueError, RecursionError):
            return None, {}, _prefs({})
        if not isinstance(data, dict):
            return None, {}, _prefs({})
        active = self._entry(data) if "endpoint" in data else None
        others = {}
        found = data.get("others")
        for name, record in (found.items() if isinstance(found, dict) else ()):
            entry = self._entry(record) if isinstance(record, dict) else None
            if name in PRESETS and entry and entry[0].provider == name:
                others[name] = entry
        return active, others, _prefs(data)

    def _read_all(self):
        """(active, others, full_intel): active is an entry or None; others maps provider id to its public entry."""
        active, others, prefs = self._read_all_prefs()
        return active, others, prefs["full_intel"]

    def _state(self):
        """(active, others): active is an entry or None; others maps provider id to its public entry."""
        active, others, _ = self._read_all_prefs()
        return active, others

    def _record(self, entry):
        profile, credential, web, vision = entry
        return asdict(profile) | {"credential": credential, "web": web} | ({"vision": vision} if vision else {})

    def _commit(self, active, others, full_intel=None, *, hotkey=None, auto_follow=None,
                minimize_to_tray=None, novice_mode=None, panel_size=None):
        """Atomically replace the settings file. Credentials are never written here."""
        cur = self._read_all_prefs()[2]
        fi = cur["full_intel"] if full_intel is None else bool(full_intel)
        hk = cur["hotkey"] if hotkey is None else _normalize_hotkey(hotkey)
        af = cur["auto_follow"] if auto_follow is None else bool(auto_follow)
        mt = cur["minimize_to_tray"] if minimize_to_tray is None else bool(minimize_to_tray)
        nm = cur["novice_mode"] if novice_mode is None else bool(novice_mode)
        ps = cur["panel_size"] if panel_size is None else _normalize_panel_size(panel_size)
        data = self._record(active) if active else {}
        if others:
            data["others"] = {name: self._record(entry) for name, entry in others.items()}
        has_custom_prefs = (not fi) or (hk != "ALT+C") or (not af) or (not mt) or (not nm) or (ps != "standard")
        if data:
            data["full_intel"] = fi
            if hk != "ALT+C":
                data["hotkey"] = hk
            if not af:
                data["auto_follow"] = False
            if not mt:
                data["minimize_to_tray"] = False
            if not nm:
                data["novice_mode"] = False
            if ps != "standard":
                data["panel_size"] = ps
        elif has_custom_prefs:
            if not fi:
                data["full_intel"] = False
            if hk != "ALT+C":
                data["hotkey"] = hk
            if not af:
                data["auto_follow"] = False
            if not mt:
                data["minimize_to_tray"] = False
            if not nm:
                data["novice_mode"] = False
            if ps != "standard":
                data["panel_size"] = ps
        if not data:
            self.path.unlink(missing_ok=True)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # A running advisor must never see a half-written settings file.
        with NamedTemporaryFile("w", dir=self.path.parent, encoding="utf-8", delete_on_close=False) as temp:
            json.dump(data, temp, ensure_ascii=False)
            temp.close()
            os.replace(temp.name, self.path)

    def _transact(self, operations, commit):
        """Vault writes and deletes first, then the settings commit. Any failure restores every touched target."""
        vault = self._vault() if operations else None
        undo = []
        try:
            with self._LOCK:
                for target, value in operations:
                    undo.append((target, vault.read(target)))
                    if value is None:
                        vault.delete(target)
                    else:
                        vault.write(target, value)
                commit()
        except (OSError, ModelError):
            for target, original in reversed(undo):
                try:
                    vault.write(target, original) if original else vault.delete(target)
                except (OSError, ModelError):
                    pass
            raise ModelError("config") from None

    def load(self) -> Profile | None:
        active = self._state()[0]
        return active[0] if active else None

    def saved(self, provider) -> Profile | None:
        active, others = self._state()
        entry = active if active and active[0].provider == provider else others.get(provider)
        return entry[0] if entry else None

    def options(self, provider) -> dict:
        active, others = self._state()
        entry = active if active and active[0].provider == provider else others.get(provider)
        if entry is None:
            return {"credential": False, "vision_model": "", "web": False}
        return {"credential": entry[1], "vision_model": entry[3]["model"] if entry[3] else "", "web": entry[2]}

    def vision(self) -> Profile | None:
        active = self._state()[0]
        if active is None or active[3] is None:
            return None
        return normalize(Profile(active[0].endpoint, active[3]["model"], "", active[0].provider))

    def web_enabled(self) -> bool:
        active = self._state()[0]
        return active is not None and active[2]

    def full_intel_enabled(self) -> bool:
        return self._read_all_prefs()[2]["full_intel"]

    def set_full_intel(self, enabled: bool) -> None:
        if type(enabled) is not bool:
            raise ModelError("config")
        with self._LOCK:
            active, others, _ = self._read_all_prefs()
            self._commit(active, others, full_intel=enabled)

    def hotkey(self) -> str:
        return self._read_all_prefs()[2]["hotkey"]

    def set_hotkey(self, spec: str) -> None:
        if not isinstance(spec, str) or spec.strip().upper() not in HOTKEY_OPTIONS:
            raise ModelError("config")
        with self._LOCK:
            active, others, _ = self._read_all_prefs()
            self._commit(active, others, hotkey=spec.strip().upper())

    def auto_follow_enabled(self) -> bool:
        return self._read_all_prefs()[2]["auto_follow"]

    def set_auto_follow(self, enabled: bool) -> None:
        if type(enabled) is not bool:
            raise ModelError("config")
        with self._LOCK:
            active, others, _ = self._read_all_prefs()
            self._commit(active, others, auto_follow=enabled)

    def minimize_to_tray_enabled(self) -> bool:
        return self._read_all_prefs()[2]["minimize_to_tray"]

    def set_minimize_to_tray(self, enabled: bool) -> None:
        if type(enabled) is not bool:
            raise ModelError("config")
        with self._LOCK:
            active, others, _ = self._read_all_prefs()
            self._commit(active, others, minimize_to_tray=enabled)

    def novice_mode_enabled(self) -> bool:
        return self._read_all_prefs()[2]["novice_mode"]

    def set_novice_mode(self, enabled: bool) -> None:
        if type(enabled) is not bool:
            raise ModelError("config")
        with self._LOCK:
            active, others, _ = self._read_all_prefs()
            self._commit(active, others, novice_mode=enabled)

    def panel_size(self) -> str:
        return self._read_all_prefs()[2]["panel_size"]

    def set_panel_size(self, size: str) -> None:
        if not isinstance(size, str) or size.strip().lower() not in PANEL_SIZE_OPTIONS:
            raise ModelError("config")
        with self._LOCK:
            active, others, _ = self._read_all_prefs()
            self._commit(active, others, panel_size=size.strip().lower())

    def key(self, profile: Profile) -> str:
        """The public lookup is active-only: an inactive provider's secret is never returned."""
        active = self._state()[0]
        target = normalize(profile)
        if active is None or not active[1] or (active[0].endpoint, active[0].provider) != (
                target.endpoint, target.provider):
            return ""
        with self._LOCK:
            key = self._vault().read(_target(active[0])) or ""
        check_key(key)
        return key

    def _credential(self, profile: Profile) -> str:
        """Private lookup for saving, testing and activation: the same provider at the exact same address."""
        target = normalize(profile)
        active, others = self._state()
        for entry in [active] + list(others.values()):
            if entry and entry[1] and entry[0].endpoint == target.endpoint and entry[0].provider == target.provider:
                with self._LOCK:
                    key = self._vault().read(_target(entry[0])) or ""
                check_key(key)
                return key
        return ""

    def test_connection(self, profile, key, send=chat):
        # Tests the chosen provider without activating it, and never returns model text.
        profile = normalize(profile)
        send(profile, _resolve(self, profile, key, remembered=True), [{"role": "user", "content": "Reply OK."}])

    def save(self, profile: Profile, key: str, *, vision_model="", approved_endpoint="", web=False,
             full_intel=None, hotkey=None, auto_follow=None, minimize_to_tray=None,
             novice_mode=None, panel_size=None) -> None:
        profile = normalize(profile)
        with self._LOCK:
            resolved = _resolve(self, profile, key, remembered=True)
            if (type(web) is not bool or bool(vision_model) != bool(approved_endpoint)
                    or (full_intel is not None and type(full_intel) is not bool)
                    or (auto_follow is not None and type(auto_follow) is not bool)
                    or (minimize_to_tray is not None and type(minimize_to_tray) is not bool)
                    or (novice_mode is not None and type(novice_mode) is not bool)
                    or (panel_size is not None and (not isinstance(panel_size, str) or panel_size.strip().lower() not in PANEL_SIZE_OPTIONS))
                    or (hotkey is not None and (not isinstance(hotkey, str) or hotkey.strip().upper() not in HOTKEY_OPTIONS))):
                raise ModelError("config")
            vision = _approval(profile, vision_model, approved_endpoint) if vision_model else None
            active, others = self._state()
            others = dict(others)
            if active and active[0].provider != profile.provider:
                others[active[0].provider] = active
            replaced = active if active and active[0].provider == profile.provider else others.pop(profile.provider, None)
            operations = []
            if replaced and replaced[1] and replaced[0].endpoint != profile.endpoint:
                operations.append((_target(replaced[0]), None))
            if key:
                operations.append((_target(profile), key))
            entry = (profile, bool(resolved), web, vision)
            self._transact(operations, lambda: self._commit(
                entry, others, full_intel=full_intel, hotkey=hotkey,
                auto_follow=auto_follow, minimize_to_tray=minimize_to_tray,
                novice_mode=novice_mode, panel_size=panel_size))

    def remove(self, provider) -> None:
        with self._LOCK:
            active, others = self._state()
            others = dict(others)
            removed = active if active and active[0].provider == provider else others.pop(provider, None)
            if removed is None:
                return
            kept = None if removed is active else active
            operations = [(_target(removed[0]), None)] if removed[1] else []
            self._transact(operations, lambda: self._commit(kept, others))

    def clear(self) -> None:
        with self._LOCK:
            active, others = self._state()
            entries = ([active] if active else []) + list(others.values())
            operations = [(_target(entry[0]), None) for entry in entries if entry[1]]
            self._transact(operations, lambda: self._commit(
                None, {}, full_intel=True, hotkey="ALT+C", auto_follow=True,
                minimize_to_tray=True, novice_mode=True, panel_size="standard"))


class _SetupServer(ThreadingHTTPServer):
    daemon_threads = False

    def handle_error(self, request, client_address):
        # In particular, don't print tracebacks on a disconnected browser.
        pass


class _Handler(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        self._reply(code, {})

    def _reply(self, status, value):
        is_page = isinstance(value, bytes)
        body = value if is_page else json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8" if is_page else "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                         "connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get_all("Host") != [self.server.authority]:
            return self._reply(403, {})
        if self.path != "/":
            return self._reply(404, {})
        self._reply(200, self.server.page)

    def do_POST(self):
        tokens = self.headers.get_all("X-Setup-Token", [])
        if (self.headers.get_all("Host") != [self.server.authority]
                or self.headers.get_all("Origin") != ["http://" + self.server.authority]
                or len(tokens) != 1 or not tokens[0].isascii()
                or not secrets.compare_digest(tokens[0], self.server.token)):
            return self._reply(403, {})
        if self.headers.get_all("Content-Type") != ["application/json"]:
            return self._reply(415, {})
        sizes = self.headers.get_all("Content-Length", [])
        if ("Transfer-Encoding" in self.headers or len(sizes) != 1 or not sizes[0].isdecimal()
                or len(sizes[0]) > 5 or int(sizes[0]) > 16384):
            return self._reply(413, {})
        try:
            data = json.loads(self.rfile.read(int(sizes[0])).decode("utf-8"))
            if not isinstance(data, dict):
                return self._reply(400, {})
        except (ValueError, RecursionError):
            return self._reply(400, {})
        with self.server.lock:
            if self.server.done.is_set():
                return self._reply(410, {})
            try:
                result = self._action(data)
            except ModelError as exc:
                return self._reply(400, {"error": str(exc)})
            except Exception:
                return self._reply(500, {"error": str(ModelError("provider"))})
            if self.path in ("/save", "/clear"):
                self.server.done.set()
            self._reply(200, result)

    def _action(self, data):
        store = self.server.store
        if self.path == "/load":
            current, vision = store.load(), store.vision()
            prefs = store._read_all_prefs()[2]
            provider_guides = {
                pid: {
                    "label": p.label,
                    "endpoint": p.endpoint,
                    "console_url": p.console_url,
                    "guide_steps": p.guide_steps,
                }
                for pid, p in PRESETS.items()
            }
            return {"profile": asdict(current) if current else None,
                    "vision": {"endpoint": vision.endpoint, "model": vision.model} if vision else None,
                    "web": store.web_enabled(), "full_intel": prefs["full_intel"],
                    "hotkey": prefs["hotkey"], "auto_follow": prefs["auto_follow"],
                    "minimize_to_tray": prefs["minimize_to_tray"],
                    "novice_mode": prefs["novice_mode"], "panel_size": prefs["panel_size"],
                    "panel_sizes": [{"id": k, "label": PANEL_SIZE_LABELS[k]} for k in PANEL_SIZE_OPTIONS],
                    "provider_guides": provider_guides,
                    "hotkeys": list(HOTKEY_OPTIONS), "catalog": catalog()}
        if self.path == "/clear":
            store.clear()
            return {}
        # The page never names a provider. Its own address binds to the active provider, and a blank key only
        # reuses that active credential, never another provider's secret for a different address.
        base = normalize(Profile(data.get("endpoint"), data.get("model"), data.get("backup", "")))
        active = store.load()
        same = active is not None and active.endpoint == base.endpoint
        profile = normalize(replace(base, provider=active.provider if same else provider_for(base.endpoint)))
        key = data.get("key", "")
        if not key and not same and not loopback(urlsplit(profile.endpoint).hostname):
            raise ModelError("auth")
        if self.path == "/test":
            # Never forward page-supplied messages or return model text to the browser.
            self.server.send(profile, _resolve(store, profile, key),
                             [{"role": "user", "content": "Reply OK."}])
        elif self.path == "/save":
            full_intel = data["full_intel"] if "full_intel" in data else None
            hotkey = data["hotkey"] if "hotkey" in data else None
            auto_follow = data["auto_follow"] if "auto_follow" in data else None
            minimize_to_tray = data["minimize_to_tray"] if "minimize_to_tray" in data else None
            novice_mode = data["novice_mode"] if "novice_mode" in data else None
            panel_size = data["panel_size"] if "panel_size" in data else None
            store.save(profile, key, vision_model=data.get("vision_model", ""),
                       approved_endpoint=data.get("approved_endpoint", ""), web=data.get("web", False),
                       full_intel=full_intel, hotkey=hotkey, auto_follow=auto_follow,
                       minimize_to_tray=minimize_to_tray, novice_mode=novice_mode,
                       panel_size=panel_size)
        else:
            raise ModelError("config")
        return {}


def make_server(store, send=chat):
    page = Path(__file__).with_name("setup.html").read_bytes()
    server = _SetupServer(("127.0.0.1", 0), _Handler)
    server.store, server.send, server.page = store, send, page
    server.done, server.lock = threading.Event(), threading.Lock()
    server.authority = f"127.0.0.1:{server.server_port}"
    server.token = secrets.token_urlsafe(32)
    server.url = f"http://{server.authority}/#{server.token}"
    return server


def configure(store):
    with make_server(store) as server:
        worker = threading.Thread(target=server.serve_forever, args=(0.1,))
        worker.start()
        try:
            if not webbrowser.open(server.url):
                raise ModelError("browser")
            server.done.wait(600)
        finally:
            server.done.set()
            server.shutdown()
            worker.join()
