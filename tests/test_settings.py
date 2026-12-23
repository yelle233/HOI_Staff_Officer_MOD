import json
import os
from contextlib import contextmanager
from dataclasses import asdict, replace
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from urllib.parse import urlsplit

import pytest

from advisor import settings, transport
from advisor.settings import Store, configure, make_server
from advisor.transport import ModelError, Profile, chat


KEY = "sk-private-test-value"
REMOTE = Profile("https://provider.invalid/API/v1", "main", "backup")
LOCAL = Profile("http://127.0.0.1:8080/v1", "local")
PING = [{"role": "user", "content": "你好"}]


@contextmanager
def running(server):
    with server:
        assert server.server_address[0] == "127.0.0.1"
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def provider():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            server.calls.append((self.path, self.headers, body))
            if server.status == 0:
                return  # Close without an HTTP response.
            if server.stall:
                server.release.wait(2)
                return
            self.send_response(server.status)
            if 300 <= server.status < 400:
                self.send_header("Location", server.base + "/unexpected")
            if server.length is not None:
                self.send_header("Content-Length", str(server.length))
            self.end_headers()
            reply = server.reply
            self.wfile.write(reply if isinstance(reply, bytes) else json.dumps(reply).encode())

        def do_GET(self):
            server.calls.append((self.path, self.headers, None))
            self.send_error(405)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = False
    server.calls = []
    server.base = f"http://127.0.0.1:{server.server_port}/v1"
    server.reply = {"choices": [{"message": {"content": "收到"}}]}
    server.length = None
    server.status, server.stall, server.release = 200, False, Event()
    with running(server):
        try:
            yield server
        finally:
            server.release.set()


@pytest.mark.parametrize("suffix, key", [("/", ""), ("/chat/completions/", KEY)])
def test_chat_posts_only_model_and_messages(provider, suffix, key):
    assert chat(Profile(provider.base + suffix, "main", "backup"), key, PING) == "收到"
    (path, headers, body), = provider.calls
    assert path == "/v1/chat/completions"
    assert headers.get_content_type() == "application/json"
    assert headers.get("Authorization") == (f"Bearer {key}" if key else None)
    assert body == {"model": "main", "messages": PING}


@pytest.mark.parametrize("status, reply, code", [
    (400, b"Content Exists Risk", "refusal"),
    (400, {"error": {"code": "data_inspection_failed"}}, "refusal"),
    (400, {"error": {"type": "content_filter"}}, "refusal"),
    (200, {"choices": [{"finish_reason": "content_filter"}]}, "refusal"),
    (200, {"choices": [{"message": {"refusal": KEY, "content": None}}]}, "refusal"),
    (401, {"error": {"message": KEY}}, "auth"),
    (403, b"invalid API key", "auth"),
    (429, {"error": {"code": "rate_limit_exceeded"}}, "rate"),
    (402, b"", "billing"),
    (429, {"error": {"code": "insufficient_quota"}}, "billing"),
    (400, {"error": {"message": "maximum context length is 4096 tokens"}}, "context"),
    (400, {"error": {"code": "context_length_exceeded"}}, "context"),
    (500, KEY.encode(), "provider"),
    (200, {"error": {"message": KEY}}, "provider"),
    (200, b"not JSON " + KEY.encode(), "malformed"),
    (200, b"\xff", "malformed"),
    (200, [], "malformed"),
    (200, {"choices": []}, "malformed"),
    (200, {"choices": [{"message": {"content": []}}]}, "malformed"),
    (200, {"choices": [{"message": {"content": " "}}]}, "malformed"),
    (302, b"", "provider"),
    (307, b"", "provider"),
    (0, b"", "network"),
])
def test_chat_classifies_safely_and_never_follows_redirects(provider, status, reply, code, capsys):
    provider.status, provider.reply = status, reply
    with pytest.raises(ModelError) as err:
        chat(Profile(provider.base, "main"), KEY, PING)
    assert len(provider.calls) == 1
    assert err.value.code == code
    assert not str(err.value).isascii()
    assert KEY not in repr(err.value) + str(capsys.readouterr())


def test_chat_rejects_oversized_valid_json_without_content_length(provider):
    provider.reply["choices"][0]["message"]["content"] = "x" * (1 << 20)
    with pytest.raises(ModelError) as err:
        chat(Profile(provider.base, "main"), "", PING)
    assert err.value.code == "malformed"


def test_chat_rejects_truncated_body_even_if_prefix_parses(provider):
    provider.length = 4096
    with pytest.raises(ModelError) as err:
        chat(Profile(provider.base, "main"), "", PING)
    assert err.value.code == "malformed"


def test_ipv6_loopback_without_explicit_port(monkeypatch):
    addresses = []

    def no_connection(client):
        addresses.append((client.host, client.port))
        raise OSError("test only")

    monkeypatch.setattr(HTTPConnection, "connect", no_connection)
    with pytest.raises(ModelError):
        chat(Profile("http://[::1]/v1", "main"), "", PING)
    assert addresses == [("::1", 80)]


def test_chat_timeout(provider, monkeypatch):
    assert transport.TIMEOUT == 20
    monkeypatch.setattr(transport, "TIMEOUT", 0.1)
    provider.stall = True
    with pytest.raises(ModelError) as err:
        chat(Profile(provider.base, "main"), "", PING)
    assert err.value.code == "timeout"


def test_chat_also_validates_direct_calls_before_post(provider):
    for profile, key in ((Profile(provider.base + "?key=bad", "main"), KEY),
                         (Profile(provider.base, " "), KEY),
                         (Profile(provider.base, "main"), KEY + "\r\nX-Bad: header")):
        with pytest.raises(ModelError) as err:
            chat(profile, key, PING)
        assert err.value.code == "config"
    assert not provider.calls


class FakeVault:
    def __init__(self):
        self.data = {}
        self.reads = []

    def read(self, target):
        self.reads.append(target)
        return self.data.get(target, "")

    def write(self, target, value):
        self.data[target] = value

    def delete(self, target):
        self.data.pop(target, None)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "settings.json", FakeVault())


def test_store_default_location_normalization_and_lazy_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    vault = FakeVault()
    store = Store(vault=vault)
    assert store.load() is None
    store.save(replace(REMOTE, endpoint="https://PROVIDER.invalid/API/v1/chat/completions/"), KEY)
    vault.reads.clear()  # Only a save with a new key needs a rollback snapshot.
    on_disk = (tmp_path / "HOI4StaffOfficer" / "settings.json").read_text(encoding="utf-8")
    assert KEY not in on_disk
    reopened = Store(vault=vault)
    assert reopened.load() == REMOTE
    assert not vault.reads
    assert reopened.key(REMOTE) == KEY
    edited = replace(REMOTE, model="new", backup="")
    reopened.save(edited, "")
    assert store.load() == edited and store.key(edited) == KEY
    store.clear()
    assert not vault.data
    assert store.load() is None and store.key(edited) == ""


@pytest.mark.parametrize("endpoint", [
    "https://other.invalid/API/v1", "https://provider.invalid:8443/API/v1",
    "https://provider.invalid/api/v1", "https://provider.invalid/API/v2",
])
def test_changed_target_never_reuses_secret(store, endpoint):
    store.save(REMOTE, KEY)
    changed = replace(REMOTE, endpoint=endpoint)
    assert store.key(changed) == ""
    with pytest.raises(ModelError):
        store.save(changed, "")
    assert store.load() == REMOTE and store.key(REMOTE) == KEY
    store.save(changed, "replacement")
    assert store.key(REMOTE) == "" and store.key(changed) == "replacement"
    store.clear()
    assert not store.vault.data


@pytest.mark.parametrize("endpoint", [REMOTE.endpoint, "https://provider.invalid/API/v2"])
def test_failed_replace_restores_only_the_written_credential(store, monkeypatch, endpoint):
    store.save(REMOTE, KEY)
    store.vault.write("unrelated", "untouched")
    previous = store.vault.data.copy()
    saved = store.path.read_bytes()
    edited = replace(REMOTE, endpoint=endpoint, model="new")
    store.vault.reads.clear()

    def deny_replace(source, destination):
        assert destination == store.path
        assert store.vault.data[settings._target(edited)] == "replacement"
        with open(source, "rb") as file:
            public = file.read()
        assert KEY.encode() not in public and b"replacement" not in public
        raise PermissionError("settings file unavailable")

    monkeypatch.setattr(os, "replace", deny_replace)
    with pytest.raises(ModelError) as err:
        store.save(edited, "replacement")
    assert err.value.code == "config"
    assert store.path.read_bytes() == saved and store.load() == REMOTE
    assert store.vault.data == previous
    assert store.vault.reads == [settings._target(edited)]
    assert store.key(REMOTE) == KEY


def test_edited_public_config_does_not_redirect_saved_key(store):
    store.save(REMOTE, KEY)
    store.path.write_text(store.path.read_text().replace("/API/", "/api/"))
    assert store.key(store.load()) == ""


@pytest.mark.parametrize("endpoint", [
    "http://provider.invalid", "http://localhost:8080", "http://127.0.0.1.invalid",
    "http://192.168.1.2:80", "http://[::]", "ftp://127.0.0.1", "//127.0.0.1",
    "https://user:pw@provider.invalid", "https://@provider.invalid", "https:///v1",
    "https://provider.invalid/v1?", "https://provider.invalid/#", "https://host:99999",
    "https://host:bad", "https://host\\other", "https://host/\npath", "https://[bad",
])
def test_rejects_invalid_endpoints_before_storing(store, endpoint):
    with pytest.raises(ModelError) as err:
        store.save(Profile(endpoint, "main"), KEY)
    assert err.value.code == "config"
    assert not store.vault.data and store.load() is None


@pytest.mark.parametrize("endpoint", [LOCAL.endpoint, "http://[::1]:8080"])
def test_local_model_needs_no_vault(tmp_path, endpoint):
    store = Store(tmp_path / "settings.json")
    profile = Profile(endpoint, "offline")
    store.save(profile, "")
    assert store.load() == profile and store.key(profile) == ""
    store.clear()
    assert store.load() is None


@pytest.mark.skipif(os.name == "nt", reason="Never touch the real Windows vault")
def test_no_plaintext_fallback_without_windows(tmp_path):
    path = tmp_path / "settings.json"
    with pytest.raises(ModelError, match="Windows") as err:
        Store(path).save(REMOTE, KEY)
    assert err.value.code == "config" and not path.exists()


def setup_request(url, action="", data=None, **headers):
    parsed = urlsplit(url)
    assert parsed.hostname == "127.0.0.1" and len(parsed.fragment) >= 32
    client = HTTPConnection(parsed.hostname, parsed.port, timeout=2)
    defaults = {"Origin": f"http://{parsed.netloc}", "Content-Type": "application/json",
                "X-Setup-Token": parsed.fragment}
    try:
        if action:
            client.request("POST", "/" + action, json.dumps(data or {}), defaults | headers)
        else:
            client.request("GET", "/", headers=headers)
        response = client.getresponse()
        text = response.read().decode("utf-8")
        assert "Access-Control-Allow-Origin" not in response.headers
        assert "no-store" in response.headers["Cache-Control"]
        assert KEY not in text and KEY not in str(response.headers)
        return response.status, text
    finally:
        client.close()


def test_setup_authenticates_and_never_auto_tests_or_returns_key(store, capsys):
    calls = []

    def send(profile, key, messages):
        calls.append((profile, key, messages))
        return KEY  # Even a provider that echoes the key can't leak it to the page.

    store.save(REMOTE, KEY)
    store.vault.reads.clear()
    with running(make_server(store, send)) as server:
        status, page = setup_request(server.url)
        assert status == 200 and 'type="password"' in page
        assert all(word in page for word in ("DeepSeek", "Qwen", "Kimi", "自定义", "备用", "Reply OK."))
        for model in ("deepseek-flash", "qwen-plus", "kimi-k3.1-pro"):
            assert f'data-model="{model}"' in page
        assert setup_request(server.url, Host="other.invalid")[0] == 403
        status, info = setup_request(server.url, "load")
        assert status == 200 and json.loads(info)["profile"] == asdict(REMOTE)
        for headers in ({"Origin": "https://other.invalid"}, {"Origin": "null"},
                        {"Host": "other.invalid"}, {"X-Setup-Token": "invalid"},
                        {"Content-Type": "text/plain"}):
            assert setup_request(server.url, "test", asdict(REMOTE), **headers)[0] >= 400
        assert not calls and not store.vault.reads
        different = asdict(REMOTE) | {"endpoint": REMOTE.endpoint + "/X"}
        assert setup_request(server.url, "test", different)[0] >= 400
        assert not calls
        assert setup_request(server.url, "test", asdict(REMOTE))[0] == 200
        assert calls == [(REMOTE, KEY, [{"role": "user", "content": "Reply OK."}])]
        assert not server.done.is_set()
        assert setup_request(server.url, "save", different | {"key": "new-key"})[0] == 200
        assert server.done.wait(1)
        assert len(calls) == 1
        assert store.load() == Profile(**different) and store.key(store.load()) == "new-key"
    assert not any(capsys.readouterr())


def test_setup_sanitizes_errors_and_only_clears_on_explicit_action(store, capsys):
    def send(*args):
        raise RuntimeError(KEY)

    store.save(REMOTE, KEY)
    with running(make_server(store, send)) as server:
        assert setup_request(server.url, "test", asdict(LOCAL) | {"key": KEY})[0] >= 400
        assert setup_request(server.url, "clear", Origin="https://other.invalid")[0] == 403
        assert store.load() == REMOTE
        assert setup_request(server.url, "clear")[0] == 200
        assert server.done.wait(1)
        assert store.load() is None and not store.vault.data
    assert not any(capsys.readouterr())


def test_configure_opens_page_until_explicit_save_then_closes(store, monkeypatch):
    opened = []

    def visit(url):
        opened.append(url)
        assert setup_request(url, "save", asdict(LOCAL))[0] == 200
        return True

    monkeypatch.setattr(settings.webbrowser, "open", visit)
    configure(store)
    assert store.load() == LOCAL
    with pytest.raises(OSError):
        setup_request(opened[0])
