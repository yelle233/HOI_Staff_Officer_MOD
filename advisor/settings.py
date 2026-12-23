"""Local setup and endpoint-bound credentials for the Staff Officer launcher."""

import ctypes
import hashlib
import json
import os
import secrets
import threading
import webbrowser
from ctypes import wintypes as wt
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from .transport import ModelError, Profile, chat, check_key, loopback, normalize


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
    return "HOI4StaffOfficer:" + hashlib.sha256(profile.endpoint.encode()).hexdigest()


def _resolve(store, profile, key):
    check_key(key)
    key = key or store.key(profile)
    if not key and not loopback(urlsplit(profile.endpoint).hostname):
        raise ModelError("auth")
    return key


class Store:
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

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            profile = Profile(data["endpoint"], data["model"], data.get("backup", ""))
            return normalize(profile), data.get("credential") is True
        except (FileNotFoundError, ValueError, KeyError, TypeError, ModelError, RecursionError):
            return None, False
        except OSError:
            raise ModelError("config") from None

    def load(self) -> Profile | None:
        return self._read()[0]

    def key(self, profile: Profile) -> str:
        current, has_key = self._read()
        if not has_key or current.endpoint != normalize(profile).endpoint:
            return ""
        key = self._vault().read(_target(current)) or ""
        check_key(key)
        return key

    def save(self, profile: Profile, key: str) -> None:
        profile = normalize(profile)
        resolved = _resolve(self, profile, key)
        old, had_key = self._read()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # A running advisor must never see a half-written settings file.
            with NamedTemporaryFile("w", dir=self.path.parent, encoding="utf-8",
                                    delete_on_close=False) as temp:
                json.dump(asdict(profile) | {"credential": bool(resolved)}, temp, ensure_ascii=False)
                temp.close()
                if key:
                    vault, target = self._vault(), _target(profile)
                    previous = vault.read(target)
                    vault.write(target, key)
                try:
                    os.replace(temp.name, self.path)
                except OSError:
                    if key:
                        if previous:
                            vault.write(target, previous)
                        else:
                            vault.delete(target)
                    raise
            if had_key and old.endpoint != profile.endpoint:
                self._vault().delete(_target(old))
        except OSError:
            raise ModelError("config") from None

    def clear(self) -> None:
        old, had_key = self._read()
        try:
            if had_key:
                self._vault().delete(_target(old))
            self.path.unlink(missing_ok=True)
        except OSError:
            raise ModelError("config") from None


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
            current = store.load()
            return {"profile": asdict(current) if current else None}
        if self.path == "/clear":
            store.clear()
            return {}
        profile = normalize(Profile(data.get("endpoint"), data.get("model"), data.get("backup", "")))
        key = data.get("key", "")
        if self.path == "/test":
            # Never forward page-supplied messages or return model text to the browser.
            self.server.send(profile, _resolve(store, profile, key),
                             [{"role": "user", "content": "Reply OK."}])
        elif self.path == "/save":
            store.save(profile, key)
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
                raise ModelError("config")
            server.done.wait(600)
        finally:
            server.done.set()
            server.shutdown()
            worker.join()
