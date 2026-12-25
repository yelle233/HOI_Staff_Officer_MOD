import base64
import hashlib
import json
import os
from contextlib import contextmanager
from dataclasses import asdict, replace
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from unittest.mock import Mock
from urllib.parse import urlsplit

import pytest

from advisor import settings, transport
from advisor.capture import _png
from advisor.settings import Store, configure, make_server, read_percent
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
    old_reads = [settings._target(REMOTE)] if endpoint != REMOTE.endpoint else []
    assert store.vault.reads == old_reads + [settings._target(edited)]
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


def vision_store(store, endpoint, model="vl"):
    profile = Profile(endpoint, "main")
    store.save(profile, "")
    store.save(profile, "", vision_model=model, approved_endpoint=profile.endpoint)
    return profile


def card(width=20, height=10):
    return _png(bytes([0, 0, 0, 255] * (width * height)), width, height, mono=True)


def test_explicit_consent(store):
    store.save(REMOTE, KEY)
    assert store.vision() is None
    store.save(REMOTE, "", vision_model="vl", approved_endpoint=REMOTE.endpoint)
    assert Store(store.path, store.vault).vision() == Profile(REMOTE.endpoint, "vl")
    store.save(replace(REMOTE, endpoint="https://other.invalid"), "other")
    assert store.vision() is None


def test_consent_and_web_are_off_by_default_and_web_is_independent(store):
    store.save(REMOTE, KEY)
    assert store.vision() is None and not store.web_enabled()
    store.save(REMOTE, "", vision_model="vl", approved_endpoint=REMOTE.endpoint, web=True)
    reopened = Store(store.path, store.vault)
    assert reopened.vision() == Profile(REMOTE.endpoint, "vl") and reopened.web_enabled()
    store.save(REMOTE, "")
    assert store.vision() is None and not store.web_enabled()


@pytest.mark.parametrize("options", [{"vision_model": "vl"}, {"approved_endpoint": REMOTE.endpoint}])
def test_consent_requires_model_and_endpoint_together(store, options):
    store.save(REMOTE, KEY)
    with pytest.raises(ModelError):
        store.save(REMOTE, "", **options)
    assert store.vision() is None


def test_old_destination_is_rejected_even_with_a_new_endpoint(store):
    store.save(REMOTE, KEY)
    new = replace(REMOTE, endpoint="https://other.invalid/v1")
    with pytest.raises(ModelError):
        store.save(new, "other", vision_model="vl", approved_endpoint=REMOTE.endpoint)
    assert store.load() == REMOTE and store.vision() is None


def test_malformed_or_stale_vision_records_and_web_flags_are_ignored(store):
    store.save(REMOTE, KEY)
    store.save(REMOTE, "", vision_model="vl", approved_endpoint=REMOTE.endpoint, web=True)
    data = json.loads(store.path.read_text(encoding="utf-8"))
    for vision in ({"endpoint": "https://other.invalid/v1", "model": "vl"}, "bad",
                   {"endpoint": REMOTE.endpoint, "model": ""}, {"endpoint": REMOTE.endpoint},
                   {"endpoint": 123, "model": "vl"}):
        store.path.write_text(json.dumps(data | {"vision": vision}), encoding="utf-8")
        assert store.vision() is None
    store.path.write_text(json.dumps(data | {"web": "yes"}), encoding="utf-8")
    assert not store.web_enabled() and store.load() == REMOTE


def test_web_flag_must_be_a_real_boolean(store):
    with pytest.raises(ModelError):
        store.save(REMOTE, KEY, web="yes")


def test_read_percent_sends_one_small_png_and_only_the_fixed_instruction(provider, store):
    profile = vision_store(store, provider.base)
    png = card()
    provider.reply = {"choices": [{"message": {"content": "-30%"}}]}
    assert read_percent(store, png, lambda: True) == "-30%"
    (path, headers, body), = provider.calls
    assert set(body) == {"model", "messages"} and body["model"] == "vl"
    (message,) = body["messages"]
    text, image = message["content"]
    assert text == {"type": "text", "text": settings.VISION_INSTRUCTION}
    assert image["type"] == "image_url"
    assert base64.b64decode(image["image_url"]["url"].split(",", 1)[1]) == png
    assert "Authorization" not in headers and profile.endpoint.endswith("/v1")


def test_read_percent_stops_when_consent_is_revoked_or_the_destination_changes_during_valid(provider, store):
    vision_store(store, provider.base)

    def revoke():
        store.save(Profile(provider.base, "main"), "", vision_model="", approved_endpoint="")
        return True

    def change():
        store.save(Profile("http://127.0.0.1:1/v1", "main"), "")
        return True

    assert read_percent(store, card(), revoke) == ""
    assert provider.calls == []
    vision_store(store, provider.base)
    assert read_percent(store, card(), change) == ""
    assert provider.calls == []


def test_read_percent_does_not_swallow_a_session_disconnect(provider, store):
    vision_store(store, provider.base)

    def disconnected():
        raise ConnectionError("session gone")

    with pytest.raises(ConnectionError):
        read_percent(store, card(), disconnected)
    assert provider.calls == []


@pytest.mark.parametrize("status, reply", [
    (200, {"choices": [{"message": {"content": "?"}}]}),
    (200, {"choices": [{"message": {"content": "-30.555%"}}]}),
    (200, {"choices": [{"message": {"content": "-120%"}}]}),
    (200, {"choices": [{"message": {"content": "30%"}}]}),
    (200, {"choices": [{"message": {"content": "-30% 请核对"}}]}),
    (500, {"error": "provider detail"}),
])
def test_read_percent_returns_nothing_for_refusals_errors_and_invalid_output(provider, store, status, reply):
    vision_store(store, provider.base)
    provider.status, provider.reply = status, reply
    assert read_percent(store, card(), lambda: True) == ""
    assert len(provider.calls) == 1


@pytest.mark.parametrize("png", [b"not a png", card(200, 100), card(20, 10) + b"\0" * 24577])
def test_read_percent_checks_the_image_before_any_send(provider, store, png):
    vision_store(store, provider.base)
    assert read_percent(store, png, lambda: True) == ""
    assert provider.calls == []


def test_test_connection_stays_text_only_even_with_vision_configured(store, capsys):
    calls = []

    def send(profile, key, messages):
        calls.append(messages)
        return "OK"

    store.save(REMOTE, KEY)
    store.save(REMOTE, "", vision_model="vl", approved_endpoint=REMOTE.endpoint, web=True)
    with running(make_server(store, send)) as server:
        assert setup_request(server.url, "test", asdict(REMOTE))[0] == 200
        assert calls == [[{"role": "user", "content": "Reply OK."}]]
    assert not any(capsys.readouterr())


def test_save_rejects_an_old_destination_over_http_and_changes_nothing(store):
    store.save(REMOTE, KEY)
    new = asdict(replace(REMOTE, endpoint="https://other.invalid/v1")) | {"key": "other"}
    with running(make_server(store)) as server:
        status, _ = setup_request(server.url, "save", new | {"vision_model": "vl",
                                                             "approved_endpoint": REMOTE.endpoint})
        assert status == 400
        assert not server.done.is_set()
    assert store.load() == REMOTE and store.vision() is None


def test_load_reports_option_state_and_the_public_catalog(store):
    store.save(REMOTE, KEY)
    store.save(REMOTE, "", vision_model="vl", approved_endpoint=REMOTE.endpoint, web=True)
    with running(make_server(store)) as server:
        status, text = setup_request(server.url, "load")
    info = json.loads(text)
    assert status == 200 and info["profile"] == asdict(REMOTE)
    assert info["vision"] == {"endpoint": REMOTE.endpoint, "model": "vl"} and info["web"] is True
    assert {entry["code"] for entry in info["catalog"]} and all(set(e) == {"code", "label", "url"}
                                                                for e in info["catalog"])


def test_setup_page_renders_user_text_and_links_without_html_strings():
    page = (settings.Path(settings.__file__).with_name("setup.html")).read_text(encoding="utf-8")
    assert "innerHTML" not in page and "insertAdjacentHTML" not in page
    assert "textContent" in page and "createElement" in page
    assert "entry.label + ' · ' + entry.code" in page or 'entry.label + " · " + entry.code' in page
    assert "按 Alt+C 会尝试在本机识别游戏窗口。仅在本场战斗数字看不清时，才发送裁剪后的黑白数字图，可能计费。关闭发送不影响本机识别和文字问答。" in page


def test_read_percent_refuses_another_authorised_endpoint_saved_during_valid(store):
    first = Profile("http://127.0.0.1:1/v1", "main")
    second = Profile("http://127.0.0.1:2/v1", "main")
    store.save(first, "")
    store.save(first, "", vision_model="vl", approved_endpoint=first.endpoint)
    send = Mock(return_value="-30%")

    def switch():
        store.save(second, "")
        store.save(second, "", vision_model="vl2", approved_endpoint=second.endpoint)
        return True

    assert read_percent(store, card(), switch, send) == ""
    send.assert_not_called()


@pytest.mark.parametrize("rewrite", ["revoke", "change"])
def test_read_percent_refuses_a_change_made_during_the_key_lookup(store, monkeypatch, rewrite):
    profile = Profile("http://127.0.0.1:1/v1", "main")
    store.save(profile, "")
    store.save(profile, "", vision_model="vl", approved_endpoint=profile.endpoint)
    real_key = store.key

    def key_and_rewrite(looked_up):
        data = json.loads(store.path.read_text(encoding="utf-8"))
        if rewrite == "revoke":
            data.pop("vision")
        else:
            data["vision"]["endpoint"] = "http://127.0.0.1:2/v1"
        store.path.write_text(json.dumps(data), encoding="utf-8")
        return real_key(looked_up)

    monkeypatch.setattr(store, "key", key_and_rewrite)
    send = Mock(return_value="-30%")
    assert read_percent(store, card(), lambda: True, send) == ""
    send.assert_not_called()


DEEPSEEK = Profile("https://api.deepseek.com/v1", "deepseek-flash", provider="deepseek")


def test_selecting_and_testing_an_inactive_profile_does_not_activate_it(store):
    first = Profile("https://api.deepseek.com/v1", "deepseek-flash", provider="deepseek")
    second = replace(first, provider="custom")
    store.save(first, KEY, vision_model="vl", approved_endpoint=first.endpoint, web=True)
    with pytest.raises(ModelError):
        store.save(second, "")
    store.save(second, "other")
    ping = Mock(return_value="OK")
    store.test_connection(first, "", send=ping)
    ping.assert_called_once_with(first, KEY, [{"role": "user", "content": "Reply OK."}])
    assert store.load() == second and store.key(first) == ""
    assert not store.vision() and not store.web_enabled()
    store.save(first, "", web=True)
    assert store.load() == first and store.key(first) == KEY
    store.remove("deepseek")
    assert store.load() is None and store.saved("custom") == second
    store.clear()
    assert not store.vault.data


def test_legacy_saved_key_is_consumed_without_copying_the_secret(tmp_path):
    vault = FakeVault()
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"endpoint": DEEPSEEK.endpoint, "model": "deepseek-flash", "credential": True}),
                    encoding="utf-8")
    vault.write("HOI4StaffOfficer:" + hashlib.sha256(DEEPSEEK.endpoint.encode()).hexdigest(), KEY)
    store = Store(path, vault)
    loaded = store.load()
    assert loaded == DEEPSEEK and store.key(loaded) == KEY
    assert list(vault.data) == ["HOI4StaffOfficer:" + hashlib.sha256(DEEPSEEK.endpoint.encode()).hexdigest()]


def test_unknown_provider_is_rejected_before_storing_or_loading(store, tmp_path):
    with pytest.raises(ModelError):
        store.save(replace(REMOTE, provider="nope"), KEY)
    assert store.load() is None and not store.vault.data
    store.path.write_text(json.dumps({"endpoint": REMOTE.endpoint, "model": "main", "provider": "nope"}),
                          encoding="utf-8")
    assert store.load() is None


def test_same_provider_address_change_replaces_only_its_own_secret(store):
    store.save(DEEPSEEK, KEY)
    moved = replace(DEEPSEEK, endpoint="https://api.deepseek.com/v2")
    with pytest.raises(ModelError):
        store.save(moved, "")
    store.save(moved, "replacement")
    assert store.load() == moved and store.key(moved) == "replacement"
    assert settings._target(DEEPSEEK) not in store.vault.data


def test_two_providers_on_one_address_never_share_or_borrow_credentials(store):
    first = DEEPSEEK
    second = replace(first, provider="custom")
    store.save(first, KEY)
    store.save(second, "other")
    assert store.saved("deepseek") == first and store.saved("custom") == second
    assert len(store.vault.data) == 2
    ping = Mock(return_value="OK")
    store.test_connection(first, "", send=ping)
    ping.assert_called_once_with(first, KEY, [{"role": "user", "content": "Reply OK."}])
    with pytest.raises(ModelError):
        store.save(replace(first, provider="openai"), "")
    assert store.load() == second and store.key(second) == "other"


def test_failed_save_of_an_inactive_provider_leaves_the_active_profile_untouched(store, monkeypatch):
    store.save(REMOTE, KEY)
    store.save(DEEPSEEK, "ds-key")
    saved = store.path.read_bytes()
    previous = store.vault.data.copy()

    def deny_replace(source, destination):
        raise PermissionError("settings file unavailable")

    monkeypatch.setattr(os, "replace", deny_replace)
    with pytest.raises(ModelError):
        store.save(REMOTE, "replacement")
    assert store.path.read_bytes() == saved and store.load() == DEEPSEEK
    assert store.vault.data == previous


def test_web_and_vision_flags_are_independent_per_provider(store):
    store.save(REMOTE, KEY, vision_model="vl", approved_endpoint=REMOTE.endpoint, web=False)
    store.save(replace(LOCAL, provider="lmstudio"), "")
    assert store.options("custom") == {"credential": True, "vision_model": "vl", "web": False}
    store.save(REMOTE, "", web=True)
    assert store.web_enabled() and not store.vision()
    assert store.options("custom") == {"credential": True, "vision_model": "", "web": True}


def _flaky(store, failing):
    vault = FlakyVault(failing)
    vault.data = store.vault.data.copy()
    return vault


class FlakyVault(FakeVault):
    """Fails deletes of the listed targets, as Windows Credential Manager can when a target is busy."""

    def __init__(self, failing=()):
        super().__init__()
        self.failing = set(failing)

    def delete(self, target):
        if target in self.failing:
            raise ModelError("config")
        super().delete(target)


@pytest.mark.parametrize("bad", [
    {"endpoint": "https://stale.invalid/v1", "model": "old"},
    {"endpoint": REMOTE.endpoint, "extra": "bad"},
])
def test_inactive_invalid_consent_is_not_restored(store, bad):
    store.save(REMOTE, KEY)
    store.path.write_text(json.dumps(json.loads(store.path.read_text()) | {"vision": bad}))
    assert store.options("custom")["vision_model"] == ""
    store.save(DEEPSEEK, "other")
    assert store.options("custom")["vision_model"] == ""
    assert "vision" not in json.loads(store.path.read_text())["others"]["custom"]


def _action(store, path, data, send=None):
    from advisor.settings import _Handler

    calls = []
    fake = Mock()
    fake.path = path
    fake.server.store = store
    fake.server.send = send or (lambda *args: calls.append(args))
    return _Handler._action(fake, data), calls


def test_web_fallback_binds_to_the_active_provider_and_never_uses_an_inactive_key(store):
    store.save(DEEPSEEK, KEY)
    store.save(REMOTE, "other")
    saved = store.path.read_bytes()
    with pytest.raises(ModelError):
        _action(store, "/test", {"endpoint": DEEPSEEK.endpoint, "model": "deepseek-flash", "key": ""})
    with pytest.raises(ModelError):
        _action(store, "/save", {"endpoint": DEEPSEEK.endpoint, "model": "deepseek-flash", "key": ""})
    assert store.path.read_bytes() == saved and store.load() == REMOTE
    assert store.key(REMOTE) == "other"


def test_web_fallback_test_and_save_use_the_active_same_address_key(store):
    store.save(REMOTE, KEY)
    result, calls = _action(store, "/test", {"endpoint": REMOTE.endpoint, "model": "main", "backup": "backup", "key": ""})
    assert calls == [(REMOTE, KEY, [{"role": "user", "content": "Reply OK."}])] and result == {}
    _action(store, "/save", {"endpoint": REMOTE.endpoint, "model": "renamed", "backup": "backup", "key": ""})
    assert store.load() == replace(REMOTE, model="renamed") and store.key(REMOTE) == KEY


def test_failed_changed_address_save_keeps_the_old_profile_and_secret(store):
    store.save(REMOTE, KEY)
    store.vault = _flaky(store, {settings._target(REMOTE)})
    saved = store.path.read_bytes()
    moved = replace(REMOTE, endpoint="https://provider.invalid/API/v2")
    with pytest.raises(ModelError):
        store.save(moved, "replacement")
    assert store.path.read_bytes() == saved and store.load() == REMOTE
    assert store.key(REMOTE) == KEY and store.vault.data[settings._target(REMOTE)] == KEY
    assert settings._target(moved) not in store.vault.data


def test_clear_failing_at_the_second_target_restores_both_credentials(store):
    store.save(DEEPSEEK, KEY)
    store.save(REMOTE, "other")
    store.vault = _flaky(store, {settings._target(DEEPSEEK)})
    before = store.vault.data.copy()
    saved = store.path.read_bytes()
    with pytest.raises(ModelError):
        store.clear()
    assert store.vault.data == before and store.path.read_bytes() == saved
    assert store.load() == REMOTE and store.key(REMOTE) == "other"
    assert store.saved("deepseek") == DEEPSEEK


def test_local_only_store_removes_and_clears_without_any_vault(tmp_path):
    store = Store(tmp_path / "settings.json")
    store.save(LOCAL, "")
    store.remove("custom")
    store.clear()
    assert store.load() is None and not (tmp_path / "settings.json").exists()


def test_web_settings_reports_a_browser_failure_not_a_model_error(store, monkeypatch):
    monkeypatch.setattr(settings.webbrowser, "open", lambda url: False)
    with pytest.raises(ModelError, match="浏览器") as err:
        configure(store)
    assert err.value.code == "browser"


def test_browser_page_clear_wording_matches_the_all_provider_action():
    page = settings.Path(settings.__file__).with_name("setup.html").read_text(encoding="utf-8")
    assert "清除全部厂商的模型设置和密钥" in page and "清除本机保存的模型设置和密钥吗" not in page


def test_full_intel_defaults_on_and_persists_across_saves_and_http(store):
    assert store.full_intel_enabled() is True
    store.set_full_intel(False)
    assert store.full_intel_enabled() is False
    reopened = Store(store.path, store.vault)
    assert reopened.full_intel_enabled() is False
    # Saving without explicit full_intel preserves the user's False choice.
    reopened.save(LOCAL, "")
    assert Store(store.path, store.vault).full_intel_enabled() is False
    # Explicit validation rejects non-booleans.
    with pytest.raises(ModelError):
        reopened.set_full_intel("yes")
    with pytest.raises(ModelError):
        reopened.save(LOCAL, "", full_intel=1)
    # HTTP /load reports full_intel, /save updates it, /clear resets to default True.
    with running(make_server(reopened)) as server:
        status, text = setup_request(server.url, "load")
        assert status == 200 and json.loads(text)["full_intel"] is False
        assert setup_request(server.url, "save", asdict(LOCAL) | {"full_intel": True})[0] == 200
        assert server.done.wait(1)
    assert Store(store.path, store.vault).full_intel_enabled() is True
    store.set_full_intel(False)
    store.clear()
    assert store.full_intel_enabled() is True
    assert not store.path.exists()
    page = settings.Path(settings.__file__).with_name("setup.html").read_text(encoding="utf-8")
    assert 'id="full-intel-on"' in page and "checked" in page

