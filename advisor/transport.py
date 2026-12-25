"""One Chat Completions request. No redirects, environment proxies or retries."""

import json
import re
import select
import ssl
import threading
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException, HTTPSConnection, IncompleteRead, RemoteDisconnected
from ipaddress import ip_address
from urllib.parse import urlsplit

from .providers import PRESETS


TIMEOUT = 20
MAX_RESPONSE = 1 << 20
CHAT_PATH = "/chat/completions"

_POOL_LOCK = threading.Lock()
_SSL_CONTEXT = None
_CONN_POOL: dict[tuple[str, str], HTTPConnection] = {}


def _ssl_context():
    global _SSL_CONTEXT
    if _SSL_CONTEXT is None:
        with _POOL_LOCK:
            if _SSL_CONTEXT is None:
                _SSL_CONTEXT = ssl.create_default_context()
    return _SSL_CONTEXT


def _socket_alive(client) -> bool:
    sock = getattr(client, "sock", None)
    if sock is None:
        return False
    try:
        readable, _, _ = select.select([sock], [], [], 0.0)
        return not readable
    except (OSError, ValueError):
        return False


def _checkout(scheme: str, netloc: str, timeout: float) -> tuple[HTTPConnection, bool]:
    key = (scheme, netloc)
    with _POOL_LOCK:
        client = _CONN_POOL.pop(key, None)
    if client is not None:
        if _socket_alive(client):
            client.timeout = timeout
            if client.sock is not None:
                client.sock.settimeout(timeout)
            return client, True
        try:
            client.close()
        except OSError:
            pass
    if scheme == "https":
        return HTTPSConnection(netloc, timeout=timeout, context=_ssl_context()), False
    return HTTPConnection(netloc, timeout=timeout), False


def _checkin(scheme: str, netloc: str, client: HTTPConnection):
    key = (scheme, netloc)
    with _POOL_LOCK:
        old = _CONN_POOL.get(key)
        _CONN_POOL[key] = client
    if old is not None and old is not client:
        try:
            old.close()
        except OSError:
            pass


def warmup_tls():
    """Preload system CA certificates once so the first HTTPS chat avoids a Windows store scan."""
    _ssl_context()


@dataclass(frozen=True)
class Profile:
    endpoint: str
    model: str
    backup: str = ""
    provider: str = "custom"


class ModelError(Exception):
    """The only messages safe to display; never include provider error details."""

    _messages = {
        "refusal": "模型拒答，请换个问法或模型。",
        "auth": "请在设置中填写或检查 API 密钥。",
        "rate": "请求太频繁，请稍后重试。",
        "billing": "服务商余额或额度不足。",
        "context": "对话太长，请缩短问题。",
        "network": "无法连接模型，请检查网络。",
        "timeout": "模型响应超时，请重试。",
        "malformed": "模型返回的格式不正确。",
        "config": "请检查接口地址、模型和密钥设置。",
        "browser": "未能打开浏览器，请改用随军参谋.exe 中的模型设置。",
        "provider": "模型服务异常，请稍后重试。",
    }

    def __init__(self, code):
        self.code = code if code in self._messages else "provider"
        super().__init__(self._messages[self.code])


def loopback(host):
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def normalize(profile: Profile) -> Profile:
    """Canonicalize once for both the wire destination and the credential scope."""
    if not all(isinstance(v, str) and v.isprintable()
               for v in (profile.endpoint, profile.model, profile.backup)):
        raise ModelError("config")
    if not isinstance(profile.provider, str) or profile.provider not in PRESETS:
        raise ModelError("config")
    url, model = profile.endpoint.strip(), profile.model.strip()
    if not model or not re.fullmatch(r"[!-~]+", url) or any(c in url for c in "\\?#"):
        raise ModelError("config")
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise ModelError("config") from None
    if not host or port == 0 or parts.scheme not in ("http", "https"):
        raise ModelError("config")
    if parts.scheme == "http" and not loopback(host):
        raise ModelError("config")
    # Compare the whole authority to exclude userinfo and junk after IPv6 brackets.
    authority = f"[{host}]" if ":" in host else host
    if port is not None:
        authority += f":{port}"
    if parts.netloc.lower() != authority or not re.fullmatch(r"[a-z0-9.:\-_]+", host):
        raise ModelError("config")
    path = parts.path.rstrip("/")
    while path.endswith(CHAT_PATH):
        path = path.removesuffix(CHAT_PATH).rstrip("/")
    return Profile(f"{parts.scheme}://{authority}{path}", model, profile.backup.strip(), profile.provider)


def check_key(key: str):
    # Bearer tokens are ASCII. A generic Windows credential holds 2560 bytes.
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{0,1280}", key):
        raise ModelError("config")


def _provider_error(status, detail):
    text = detail.lower().replace("_", " ").replace("-", " ")
    if any(s in text for s in ("content exists risk", "data inspection failed", "content filter")):
        return ModelError("refusal")
    if any(s in text for s in ("context length", "context window", "context too long")):
        return ModelError("context")
    if status == 402 or any(s in text for s in ("insufficient quota", "insufficient balance",
                                               "billing hard limit", "余额不足")):
        return ModelError("billing")
    return ModelError({401: "auth", 403: "auth", 429: "rate", 408: "timeout",
                       504: "timeout", 413: "context"}.get(status, "provider"))


def _answer(body: bytes) -> str:
    try:
        data = json.loads(body.decode("utf-8"))
        if not isinstance(data, dict):
            raise ModelError("malformed")
        if data.get("error") or ("code" in data and "choices" not in data):
            raise _provider_error(200, str(data))
        choice = data["choices"][0]
        if choice.get("finish_reason") == "content_filter":
            raise ModelError("refusal")
        message = choice["message"]
        if message.get("refusal"):
            raise ModelError("refusal")
        content = message["content"]
        if not isinstance(content, str) or not content.strip():
            raise ModelError("malformed")
        content.encode("utf-8")  # Reject unpaired surrogates in JSON escape sequences.
        return content.strip()
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError):
        raise ModelError("malformed") from None


def chat(profile: Profile, key: str, messages: list[dict]) -> str:
    profile = normalize(profile)
    check_key(key)
    url = urlsplit(profile.endpoint)
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    try:
        payload = json.dumps({"model": profile.model, "messages": messages}).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        raise ModelError("config") from None
    # Keep the IPv6 brackets: without them http.client treats ::1 as host ":" port 1.
    client, from_pool = _checkout(url.scheme, url.netloc, TIMEOUT)
    reusable = False
    try:
        try:
            client.request("POST", url.path + CHAT_PATH, payload, headers)
            response = client.getresponse()
        except (RemoteDisconnected, ConnectionResetError, BrokenPipeError):
            if not from_pool:
                raise
            try:
                client.close()
            except OSError:
                pass
            if url.scheme == "https":
                client = HTTPSConnection(url.netloc, timeout=TIMEOUT, context=_ssl_context())
            else:
                client = HTTPConnection(url.netloc, timeout=TIMEOUT)
            from_pool = False
            client.request("POST", url.path + CHAT_PATH, payload, headers)
            response = client.getresponse()
        with response:
            if 300 <= response.status < 400:
                raise ModelError("provider")
            expected = response.length
            if expected is not None and expected > MAX_RESPONSE:
                raise ModelError("malformed")
            body = response.read(MAX_RESPONSE + 1)
            if len(body) > MAX_RESPONSE or (expected is not None and len(body) != expected):
                raise ModelError("malformed")
            if not 200 <= response.status < 300:
                detail = response.reason + " " + body.decode("utf-8", "replace")
                raise _provider_error(response.status, detail)
            reusable = response.version == 11 and not response.will_close
            return _answer(body)
    except TimeoutError:
        raise ModelError("timeout") from None
    except IncompleteRead:
        raise ModelError("malformed") from None
    except (HTTPException, OSError):
        raise ModelError("network") from None
    finally:
        if reusable:
            _checkin(url.scheme, url.netloc, client)
        else:
            try:
                client.close()
            except OSError:
                pass


def _parse_sse_chunk(raw_line: bytes):
    """Parse one SSE line. Returns (delta_text, done, error_code_or_None)."""
    try:
        text = raw_line.decode("utf-8", "replace").strip()
    except Exception:
        return "", False, None
    if not text.startswith("data:"):
        return "", False, None
    data_str = text[5:].strip()
    if data_str == "[DONE]":
        return "", True, None
    if not data_str:
        return "", False, None
    try:
        data = json.loads(data_str)
    except (ValueError, RecursionError):
        return "", False, None
    if not isinstance(data, dict):
        return "", False, None
    if data.get("error") or ("code" in data and "choices" not in data):
        return "", True, _provider_error(200, str(data)).code
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return "", False, None
    choice = choices[0]
    if not isinstance(choice, dict):
        return "", False, None
    if choice.get("finish_reason") == "content_filter":
        return "", True, "refusal"
    delta = choice.get("delta")
    if isinstance(delta, dict):
        if delta.get("refusal"):
            return "", True, "refusal"
        content = delta.get("content")
        if isinstance(content, str) and content:
            return content, False, None
    return "", False, None


def chat_stream(profile: Profile, key: str, messages: list[dict], on_chunk=None) -> str:
    """Streaming Chat Completions request (SSE with graceful JSON fallback)."""
    profile = normalize(profile)
    check_key(key)
    url = urlsplit(profile.endpoint)
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream, application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    try:
        payload = json.dumps({"model": profile.model, "messages": messages, "stream": True}).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        raise ModelError("config") from None
    client, from_pool = _checkout(url.scheme, url.netloc, TIMEOUT)
    reusable = False
    try:
        try:
            client.request("POST", url.path + CHAT_PATH, payload, headers)
            response = client.getresponse()
        except (RemoteDisconnected, ConnectionResetError, BrokenPipeError):
            if not from_pool:
                raise
            try:
                client.close()
            except OSError:
                pass
            if url.scheme == "https":
                client = HTTPSConnection(url.netloc, timeout=TIMEOUT, context=_ssl_context())
            else:
                client = HTTPConnection(url.netloc, timeout=TIMEOUT)
            from_pool = False
            client.request("POST", url.path + CHAT_PATH, payload, headers)
            response = client.getresponse()
        with response:
            if 300 <= response.status < 400:
                raise ModelError("provider")
            if not 200 <= response.status < 300:
                body = response.read(MAX_RESPONSE + 1)
                detail = response.reason + " " + body.decode("utf-8", "replace")
                raise _provider_error(response.status, detail)
            ctype = (response.getheader("Content-Type") or "").lower()
            if "text/event-stream" not in ctype:
                expected = response.length
                if expected is not None and expected > MAX_RESPONSE:
                    raise ModelError("malformed")
                body = response.read(MAX_RESPONSE + 1)
                if len(body) > MAX_RESPONSE or (expected is not None and len(body) != expected):
                    raise ModelError("malformed")
                reusable = response.version == 11 and not response.will_close
                return _answer(body)
            parts = []
            total = 0
            while True:
                line = response.readline(65536)
                if not line:
                    break
                total += len(line)
                if total > MAX_RESPONSE:
                    raise ModelError("malformed")
                delta, done, err_code = _parse_sse_chunk(line)
                if err_code:
                    raise ModelError(err_code)
                if delta:
                    parts.append(delta)
                    if callable(on_chunk):
                        try:
                            on_chunk("".join(parts))
                        except Exception:
                            pass
                if done:
                    break
            full = "".join(parts).strip()
            if not full:
                raise ModelError("malformed")
            try:
                full.encode("utf-8")
            except UnicodeError:
                raise ModelError("malformed") from None
            return full
    except TimeoutError:
        raise ModelError("timeout") from None
    except IncompleteRead:
        raise ModelError("malformed") from None
    except (HTTPException, OSError):
        raise ModelError("network") from None
    finally:
        if reusable:
            _checkin(url.scheme, url.netloc, client)
        else:
            try:
                client.close()
            except OSError:
                pass
