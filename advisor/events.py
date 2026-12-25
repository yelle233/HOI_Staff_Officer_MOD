"""Match one visible event popup to static game rules. OCR text is only evidence here and never leaves this module."""

import math
import re
from collections import Counter

from .answer import private_text
from .copilot.clausewitz import Block, parse
from .copilot.errors import CopilotError
from .council import game_texts
from .observation import PRIVATE, clean

_EVENT_QUESTION = re.compile(
    r"(?:这(?:个|次|条|一)?|当前|眼前|弹出(?:来)?的)(?:国家|新闻)?事件|(?:这个|当前)弹窗|"
    r"事件(?:弹窗)?(?:该|应该|要)?(?:怎么选|选哪个|选哪项)")
_CHOICE_QUESTION = re.compile(r"(?:这个|这里|我)?(?:该|应该|要)?(?:怎么选|选哪个|选哪项)[？?。!！ ]*")
_EVENT_KINDS = ("country_event", "news_event")
_EFFECTS = {
    "add_political_power": ("政治点", 1, ""),
    "add_stability": ("稳定度", 100, "个百分点"),
    "add_war_support": ("战争支持度", 100, "个百分点"),
    "add_manpower": ("人力", 1, ""),
    "army_experience": ("陆军经验", 1, ""),
    "navy_experience": ("海军经验", 1, ""),
    "air_experience": ("空军经验", 1, ""),
}
_IGNORED = frozenset(("name", "ai_chance"))
_LOC = re.compile(r'^\s*([\w.\-]+):\d*\s*"([^"\r\n]{1,4096})"\s*(?:#.*)?$', re.M)
_TOKEN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-]{0,127}")
_DYNAMIC = re.compile(r"[$\[\]]")
_COLOR = re.compile(r"§[A-Za-z!]")
_TRIM = "。.!！?？:：;；,，"
MAX_OPTIONS = 8
MAX_EFFECTS = 4
TITLE_LIMIT = 80
LABEL_LIMIT = 96
DESC_LIMIT = 400


def event_question(question):
    return bool(_EVENT_QUESTION.search(question) or _CHOICE_QUESTION.fullmatch(question))


def _norm(text):
    return clean(_COLOR.sub("", text)).strip(_TRIM)


def _static(text):
    if not isinstance(text, str):
        return ""
    text = text.replace("\\n", " ")
    if _DYNAMIC.search(text) or PRIVATE.search(text) or private_text(text):
        return ""
    return _norm(text)


def _valid_key(value):
    return isinstance(value, str) and _TOKEN.fullmatch(value) is not None


def _direct(block, key):
    entries = [e for e in block.entries() if e.key == key]
    return entries[0].value if len(entries) == 1 and entries[0].operator == "=" else None


def _effect(key, value):
    label, scale, unit = _EFFECTS[key]
    if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 1e9:
        return None
    if scale == 100 and abs(value) > 1:
        return None
    return f"{label}{value * scale:+g}{unit}"


def _option(block):
    """Direct unconditional effects only. Conditions and nested scripts make the option partial."""
    name = _direct(block, "name")
    effects, seen, partial, conditional = [], set(), False, False
    for entry in block.entries():
        if entry.key in _IGNORED:
            continue
        if entry.key == "trigger":
            conditional = True
        elif (entry.key in _EFFECTS and entry.key not in seen and entry.operator == "="
              and not isinstance(entry.value, Block)):
            seen.add(entry.key)
            text = _effect(entry.key, entry.value)
            if text is None:
                partial = True
            else:
                effects.append(text)
        else:
            partial = True
    if conditional:
        return name, [], True
    if len(effects) > MAX_EFFECTS:
        effects, partial = effects[:MAX_EFFECTS], True
    return name, effects, partial


def _record(block):
    """Unusable records are kept, so a second definition with the same title still makes that title ambiguous."""
    title, desc = _direct(block, "title"), _direct(block, "desc")
    if not _valid_key(title):
        return None
    options, valid = [], True
    for entry in block.entries():
        if entry.key == "option" and entry.operator == "=" and isinstance(entry.value, Block):
            name, effects, partial = _option(entry.value)
            valid = valid and _valid_key(name)
            options.append((name, effects, partial))
    valid = valid and 1 <= len(options) <= MAX_OPTIONS
    return {"title": title, "desc": desc if _valid_key(desc) else "", "options": options, "valid": valid}


def _localisation(game, needed):
    found, conflict = {}, set()
    for text in game_texts(game, "localisation/simp_chinese", "yml"):
        for match in _LOC.finditer(text):
            key, value = match.group(1), match.group(2)
            if key not in needed:
                continue
            if key in found and found[key] != value:
                conflict.add(key)
            found.setdefault(key, value)
    resolved = {key: _static(value) for key, value in found.items() if key not in conflict}
    return {key: value for key, value in resolved.items() if value}


def _adjacent(a, b):
    """Two OCR rows that continue one label: same column, next line, similar height."""
    if not a or not b:
        return False
    x0, y0, _, h0 = a[0].box
    x1, y1, _, h1 = b[0].box
    right0 = max(w.box[0] + w.box[2] for w in a)
    right1 = max(w.box[0] + w.box[2] for w in b)
    return (0 < y1 - y0 <= 2 * max(h0, h1) and max(h0, h1) <= 2 * min(h0, h1)
            and min(right0, right1) > max(x0, x1)
            and (abs(x0 - x1) <= 2 * max(h0, h1) or abs(x0 + right0 - x1 - right1) <= 4 * max(h0, h1)))


def _spans(rows, texts, titles, labels):
    """Exact known titles or labels, from one row or from up to three adjacent rows, in row order."""
    spans = []
    for i, text in enumerate(texts):
        if not text:
            continue
        if text in titles or text in labels:
            spans.append((i, i, text))
        joined = text
        for j in range(i + 1, min(i + 3, len(rows))):
            if not _adjacent(rows[j - 1], rows[j]):
                break
            if not texts[j]:
                continue
            joined += texts[j]
            if joined in titles or joined in labels:
                spans.append((i, j, joined))
    return spans


def _index(records, loc):
    """Return (titles, labels). A title used by any other record is ambiguous; labels cover every resolved option."""
    titles_count = Counter(loc.get(record["title"]) for record in records)
    titles, labels = {}, set()
    for record in records:
        title = loc.get(record["title"])
        resolved = [loc.get(name) if _valid_key(name) else None for name, _, _ in record["options"]]
        labels.update(label for label in resolved if label)
        if (not title or titles_count[title] != 1 or not record["valid"] or len(title) > TITLE_LIMIT
                or any(not label or len(label) > LABEL_LIMIT for label in resolved)):
            continue
        texts = list(resolved)
        if len(set(texts)) != len(texts):
            continue
        desc = loc.get(record["desc"], "") if record["desc"] else ""
        if len(desc) > DESC_LIMIT:
            desc = desc[:DESC_LIMIT - 1] + "…"
        options = [(label, effects, partial) for label, (_, effects, partial) in zip(resolved, record["options"])]
        titles.setdefault(title, []).append({"title": title, "description": desc, "options": options})
    return titles, frozenset(labels)


def _build(game):
    records, needed = [], set()
    for text in game_texts(game, "events", "txt"):
        try:
            root = parse(text.rstrip("\0"))
            for entry in root.entries():
                if entry.key in _EVENT_KINDS and entry.operator == "=" and isinstance(entry.value, Block):
                    record = _record(entry.value)
                    if record:
                        records.append(record)
        except (CopilotError, ValueError, OverflowError, RecursionError):
            continue
    for record in records:
        needed.update(key for key in (record["title"], record["desc"]) if key)
        needed.update(name for name, _, _ in record["options"] if _valid_key(name))
    return _index(records, _localisation(game, needed))


class EventIndex:
    """Static event rules read once per session. Saves, OCR text and other countries are never stored."""

    def __init__(self, game):
        self.game = game
        self._index = None

    def _load(self):
        if self._index is None:
            self._index = _build(self.game) if self.game is not None else ({}, frozenset())
        return self._index

    def match(self, rows):
        """One unique title, then its visible labels in the static order, or None. A single option needs one visible label."""
        titles, labels = self._load()
        if not titles or not rows:
            return None
        raw = ["".join(word.text for word in row) for row in rows]
        if PRIVATE.search("".join(raw)) or private_text("".join(raw)) or any(private_text(text) for text in raw):
            return None
        texts = [_norm(text) for text in raw]
        spans = _spans(rows, texts, titles, labels)
        if any(b[0] <= a[1] for a, b in zip(spans, spans[1:])):
            return None
        heads = [span for span in spans if span[2] in titles]
        if len(heads) != 1 or len(titles[heads[0][2]]) != 1:
            return None
        start, end, title = heads[0]
        event = titles[title][0]
        own = {label for label, _, _ in event["options"]}
        if any(span[2] in labels and span[2] not in own for span in spans):
            return None
        if any(span[2] in own and span[0] <= end for span in spans):
            return None
        seen = [span[2] for span in spans if span[2] in own]
        if len(seen) != len(set(seen)) or seen != [label for label, _, _ in event["options"] if label in seen]:
            return None
        chosen = [option for option in event["options"] if option[0] in seen]
        defined = len(event["options"])
        if (defined == 1 and len(chosen) != 1) or (defined > 1 and len(chosen) < 2):
            return None
        return {"title": event["title"], "description": event["description"],
                "options": [{"text": label, "effects": effects, "partial": partial}
                            for label, effects, partial in chosen]}

    def match_text(self, title: str, options: list[str]):
        """Match live plugin widget text (title + options) against unique static event rules."""
        titles, labels = self._load()
        if not titles or not isinstance(title, str) or not isinstance(options, list):
            return None
        if PRIVATE.search(title) or private_text(title):
            return None
        norm_title = _norm(title)
        if not norm_title or norm_title not in titles or len(titles[norm_title]) != 1:
            return None
        event = titles[norm_title][0]
        own = {label for label, _, _ in event["options"]}
        seen = []
        for raw_opt in options:
            if not isinstance(raw_opt, str) or PRIVATE.search(raw_opt) or private_text(raw_opt):
                return None
            norm_opt = _norm(raw_opt)
            if not norm_opt:
                continue
            if norm_opt in labels and norm_opt not in own:
                return None
            if norm_opt in own:
                seen.append(norm_opt)
        if len(seen) != len(set(seen)) or seen != [label for label, _, _ in event["options"] if label in seen]:
            return None
        chosen = [option for option in event["options"] if option[0] in seen]
        defined = len(event["options"])
        if (defined == 1 and len(chosen) != 1) or (defined > 1 and len(chosen) < 2):
            return None
        return {"title": event["title"], "description": event["description"],
                "options": [{"text": label, "effects": effects, "partial": partial}
                            for label, effects, partial in chosen]}
