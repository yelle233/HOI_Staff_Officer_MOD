"""A campaign-scoped conversation. No game I/O, persistence or provider logging."""

import json
import re
from dataclasses import replace
from urllib.parse import urlsplit

from .answer import MAX_LINES, clean, compact, private_text, scope_unknown, validate
from .facts import brief, messages
from .transport import ModelError, chat, loopback, normalize


PRIVATE_REPLY = ("army", "请移除路径或密钥后再提问")
_SCOPE = ("army", "仅有全国数据，具体战况、地形和制空未知")
_FOLLOW_UP = re.compile(
    r"(?:那|那么|请|再|具体|接下来)*(?:为什么|为啥|然后|还有|继续|说说|说详细点|详细说说|展开说说|"
    r"(?:怎么|如何)(?:办|修|做|解决|改善|处理|调整|操作|改|弄)?)"
    r"(?:呢|啊|吗)?[?。! ]*"
)
_FILTERED = re.compile(r"content_filter|content exists risk|data_inspection_failed", re.I)
_REFUSAL = re.compile(
    r"\bi(?: can(?:not|['’]t| not)|(?: am|['’]m) unable to) "
    r"(?:answer|help|assist|comply|provide|respond|fulfill)|"
    r"(?:无法|不能|没法|不便|不可以|拒绝).{0,12}(?:回答|帮助|协助|提供|满足|回应|讨论|解答|请求)",
    re.I,
)


SUGGEST_SYSTEM = "仅输出最合适的建议编号，从1开始。全国数据不能证明本场原因。"


def _diagnostic(local_lines, message):
    return compact(local_lines)[:MAX_LINES - 1] + compact([("army", message)])[:1]


class Coach:
    def __init__(self, store, send=chat):
        self.store = store
        self.send = send
        self.reset()

    def reset(self):
        self._scope = None
        self._history = []

    def remember_reading(self, question: str, facts: dict):
        self.reset()
        try:
            profile = self.store.load()
        except Exception:
            return
        if profile:
            self._scope = (profile, facts.get("tag"))
            self._history = [(clean(question), "已在本机核对该指标，追问时以新摘要为准。")]

    def contains_key(self, raw):
        try:
            profile = self.store.load()
            key = self.store.key(profile) if profile else ""
        except Exception:
            return False
        return bool(key and (key in raw or key in clean(raw)))

    def suggest(self, question, facts, options, valid):
        """Pick one curated local row. Any doubt returns None and the caller keeps its own first row."""
        if not 2 <= len(options) <= 9 or private_text(question):
            return None
        try:
            profile = self.store.load()
            if profile is None:
                return None
            key = self.store.key(profile)
            if key and (key in question or key in clean(question)):
                return None
            if not key and not loopback(urlsplit(normalize(profile).endpoint).hostname):
                return None
            payload = [{"role": "system", "content": SUGGEST_SYSTEM},
                       {"role": "user", "content": json.dumps({
                           "问题": clean(question), "本国背景": brief(question, facts),
                           "可选建议": [text for _, text in options]}, ensure_ascii=False)}]
        except Exception:
            return None
        if not valid():
            return None
        try:
            if self.store.load() != profile:
                return None
            choice = self.send(profile, key, payload)
        except Exception:
            return None
        choice = choice.strip() if isinstance(choice, str) else ""
        if len(choice) == 1 and choice in "123456789"[:len(options)]:
            return options[int(choice) - 1]
        return None

    def _topic(self, question):
        if _FOLLOW_UP.fullmatch(question):
            for previous, _ in reversed(self._history):
                if not _FOLLOW_UP.fullmatch(previous):
                    return previous
        return question

    def ask(self, question: str, facts: dict, local_lines: list[tuple[str, str]]) -> list[tuple[str, str]]:
        if private_text(question):
            return [PRIVATE_REPLY]
        raw = question
        question = clean(raw)
        if not question:
            return [("army", "请输入问题")]
        if question == "清空对话":
            self.reset()
            return [("army", "对话已清空")]

        try:
            profile = self.store.load()
            key = self.store.key(profile) if profile else ""
            if not profile or (not key and not loopback(urlsplit(normalize(profile).endpoint).hostname)):
                self.reset()
                return _diagnostic(local_lines, "请打开设置，填写模型和密钥")
        except Exception:
            self.reset()
            return _diagnostic(local_lines, str(ModelError("config")))

        scope = (profile, facts.get("tag"))
        if self._scope != scope:
            self.reset()
            self._scope = scope
        if key and (key in raw or key in question):
            return [PRIVATE_REPLY]
        selected = brief(self._topic(question), facts)
        retried = backup = refused = repair = False
        while True:
            payload = messages(question, selected, self._history, repair=repair)
            try:
                content = self.send(profile, key, payload)
                plain = not content.lstrip().startswith(("{", "[", "```"))
                if _FILTERED.search(content) or (plain and _REFUSAL.search(content)):
                    raise ModelError("refusal")
            except ModelError as exc:
                if exc.code in ("refusal", "context"):
                    self._history.clear()
                    refused |= exc.code == "refusal"
                    if not retried:
                        retried = True
                        continue
                    if exc.code == "refusal" and profile.backup and not backup:
                        profile = replace(profile, model=profile.backup)
                        backup = True
                        continue
                return _diagnostic(local_lines, str(exc))
            except Exception:
                return _diagnostic(local_lines, str(ModelError("provider")))

            lines, needs_rewrite = validate(content, selected, facts, key)
            if needs_rewrite and not repair:
                repair = True
                continue
            if not lines:
                return compact(local_lines) or [("army", "这个问题没查到可靠数据")]
            if not facts.keys() - {"tag"}:
                missing = next((row for row in local_lines
                                if row[1].startswith("未读取对局") and scope_unknown(row[1])),
                               ("army", "未读取对局，仅供参考"))
                lines = compact([missing] + lines)
            if _SCOPE in local_lines and not any(scope_unknown(text) for _, text in lines):
                lines = lines[:MAX_LINES - 1] + [_SCOPE]
            if not refused:
                self._history.append((question, clean(" ".join(text for _, text in lines))))
                self._history = self._history[-10:]
            return lines
