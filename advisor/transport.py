"""One Chat Completions request. No redirects, environment proxies or retries."""

import json
import re
from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException, HTTPSConnection, IncompleteRead
from ipaddress import ip_address
from urllib.parse import urlsplit


TIMEOUT = 20
MAX_RESPONSE = 1 << 20
CHAT_PATH = "/chat/completions"


@dataclass(frozen=True)
class Profile:
    endpoint: str
    model: str
    backup: str = ""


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
    return Profile(f"{parts.scheme}://{authority}{path}", model, profile.backup.strip())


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
    connection = HTTPSConnection if url.scheme == "https" else HTTPConnection
    try:
        # Keep the IPv6 brackets: without them http.client treats ::1 as host ":" port 1.
        with closing(connection(url.netloc, timeout=TIMEOUT)) as client:
            client.request("POST", url.path + CHAT_PATH, payload, headers)
            with client.getresponse() as response:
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
                return _answer(body)
    except TimeoutError:
        raise ModelError("timeout") from None
    except IncompleteRead:
        raise ModelError("malformed") from None
    except (HTTPException, OSError):
        raise ModelError("network") from None
