"""Turn OCR rows into battle and focus evidence; pure and fail-closed, no network or Windows calls here."""

import re
import unicodedata
from dataclasses import dataclass

ACTIONS = {
    "渡河": "改从不用渡河的方向进攻",
    "跨河": "改从不用渡河的方向进攻",
    "地形": "地形受罚：换到更好地形，或先修整",
    "补给不足": "补给不足：先修补给线，再发起进攻",
    "要塞": "尝试多方向进攻，削弱要塞效果",
    "天气": "天气受罚：等天气好转再进攻",
    "城市战": "城市战受罚：先用支援部队再进城",
    "夜战": "夜战受罚：尽量白天进攻",
    "山地": "山地受罚：换用山地部队再进攻",
}
FRIENDLY = frozenset({"我方进攻修正", "我方部队", "己方进攻", "我方攻击", "我军进攻", "我方战斗修正"})
OPPOSING = re.compile(r"敌方|敌军|对方|对手|enemy", re.I)
ANCHORS = ("前置国策", "需要满足", "完成时间", "国策条件", "需要以下", "互斥")
SPECIFIC = re.compile(r"这里为什么打不动|这场(?:战斗|进攻|战役|仗|防守|攻势|.{0,8}(?:打不动|打不过|怎么打|攻不下|打不赢|推不动|输了))|"
                      r"当前战斗|(?:这(?:个|里|次)|当前|本场)(?:的)?进攻修正|这个战斗|(?:this|current) battle", re.I)
DEFINITION = re.compile(r"是什么意思|什么意思|怎么理解|如何理解|怎么计算|怎么算|机制|定义|含义|科普|"
                        r"(?:修正|加成|惩罚|减益|渡河|地形)是什么")
GENERIC = re.compile(r"打不动")
PERCENT = re.compile(r"-\d{1,3}(?:\.\d{1,2})?%")
AMBIGUOUS = re.compile(r"-[0-9OoIl]{1,3}(?:\.[0-9OoIl]{1,2})?%")
PRIVATE = re.compile(r"密码|密钥|私聊|私信|http|www|@|token|聊天|password|whisper|secret", re.I)
CROP_W, CROP_H, CROP_ASPECT = (8, 128), (6, 48), 8
_GLYPHS = str.maketrans("OoIl", "0011")


@dataclass(frozen=True)
class Word:
    text: str
    box: tuple[int, int, int, int]  # x, y, w, h inside the OCR'd region


@dataclass(frozen=True)
class Observation:
    focus: str | None = None
    modifier: str | None = None
    percent: float | None = None
    via_image: bool = False


def clean(text):
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).replace("\u2212", "-")
    return re.sub(r"(?<=[\u4e00-\u9fff]):(?=-|$)", "", text)


def crop_fits(w, h):
    return CROP_W[0] <= w <= CROP_W[1] and CROP_H[0] <= h <= CROP_H[1] and 1 <= w / h <= CROP_ASPECT


def battle_topic(question):
    if DEFINITION.search(question):
        return None
    if SPECIFIC.search(question):
        return "specific"
    if GENERIC.search(question):
        return "generic"
    return None


def battle_lines(obs):
    if obs.modifier not in ACTIONS or obs.percent is None or not -100 <= obs.percent < 0:
        return []
    prefix = "请核对" if obs.via_image else "本场"
    return [("army", ACTIONS[obs.modifier]), ("army", f"{prefix}{obs.modifier}修正{obs.percent:g}%")]


def _row_texts(rows):
    return ["".join(clean(word.text) for word in row) for row in rows]


def _focus(rows, resolve_title):
    texts = _row_texts(rows)
    found = set()
    for j, text in enumerate(texts):
        if any(anchor in text for anchor in ANCHORS):
            for i in range(max(0, j - 3), j):
                title = resolve_title(texts[i])
                if title:
                    found.add(title)
    return found.pop() if len(found) == 1 else None


def _local(rows):
    """Whole-frame counts: one friendly marker, one modifier, one percent, all in its block."""
    texts = _row_texts(rows)
    for i, row in enumerate(rows):
        for j, sign in enumerate(row[:-1]):
            if sign.text != "一" or "".join(clean(w.text) for w in row[:j]) not in ACTIONS:
                continue
            x, y, w, h = sign.box
            nx, ny, nw, nh = row[j + 1].box
            suffix = "".join(clean(t.text) for t in row[j + 1:])
            if (w >= 2 * h and h * 4 <= nh and 0 <= nx - x - w <= nh // 2 and ny <= y <= ny + nh
                    and re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,2})?%", suffix)):
                texts[i] = "".join(clean(t.text) for t in row[:j]) + "-" + suffix
    if any(PRIVATE.search(text) or OPPOSING.search(text) for text in texts):
        return None
    friendly = [i for i, text in enumerate(texts) if text in FRIENDLY]
    mentions = [(i, name) for i, text in enumerate(texts) for name in ACTIONS if name in text]
    percents = [i for i, text in enumerate(texts) if "%" in text]
    if len(friendly) != 1 or len(mentions) != 1 or len(percents) != 1:
        return None
    marker, (mod_row, modifier), pct_row = friendly[0], mentions[0], percents[0]
    if mod_row != marker + 1 or pct_row not in (mod_row, mod_row + 1):
        return None
    if mod_row == pct_row:
        if not texts[mod_row].startswith(modifier):
            return None
        token = texts[mod_row][len(modifier):]
    else:
        if texts[mod_row] != modifier:
            return None
        token = texts[pct_row]
    if not PERCENT.fullmatch(token):
        return None
    value = float(token[:-1])
    return (modifier, value) if -100 <= value < 0 else None


def _same(known, read):
    return known.translate(_GLYPHS) == read


def _accept_vision(token, answer):
    text = clean(answer) if isinstance(answer, str) else ""
    if not PERCENT.fullmatch(text):
        return None
    known_int, _, known_dec = token[1:-1].partition(".")
    read_int, _, read_dec = text[1:-1].partition(".")
    if not _same(known_int, read_int) or bool(known_dec) != bool(read_dec):
        return None
    if known_dec and not _same(known_dec, read_dec):
        return None
    value = float(text[:-1])
    return value if -100 <= value < 0 else None


def _touch(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def _bounds(row):
    x = min(word.box[0] for word in row)
    y = min(word.box[1] for word in row)
    return x, y, max(word.box[0] + word.box[2] for word in row) - x, max(word.box[1] + word.box[3] for word in row) - y


def _stack(a, b):
    gap = max(a[1], b[1]) - min(a[1] + a[3], b[1] + b[3])
    return gap <= 2 * max(a[3], b[3])


def _across(a, b):
    gap = max(a[0], b[0]) - min(a[0] + a[2], b[0] + b[2])
    return gap <= 4 * max(a[3], b[3])


def _cloud(frame, rows, vision):
    """Exact block: marker, label and one ambiguous token, split by OCR into words, with no other text."""
    words = [word for row in rows for word in row]
    if len(rows) not in (2, 3) or len(words) < 3 or any(not row for row in rows):
        return None
    token_word = words[-1]
    token = clean(token_word.text)
    if not AMBIGUOUS.fullmatch(token) or not any(c in "OoIl" for c in token):
        return None
    if not crop_fits(token_word.box[2], token_word.box[3]):
        return None
    if "".join(clean(w.text) for w in rows[0]) not in FRIENDLY:
        return None
    if len(rows) == 3:
        if len(rows[2]) != 1 or rows[2][0] is not token_word:
            return None
        label_words = rows[1]
    else:
        if rows[1][-1] is not token_word:
            return None
        label_words = rows[1][:-1]
    if not label_words or "".join(clean(w.text) for w in label_words) not in ACTIONS:
        return None
    if any(other is not token_word and _touch(token_word.box, other.box) for other in words):
        return None
    for row in rows:
        if not all(_across(a.box, b.box) and _stack(a.box, b.box) for a, b in zip(row, row[1:])):
            return None
    boxes = [_bounds(row) for row in rows]
    if not all(a[1] < b[1] and _stack(a, b) and _across(a, b) for a, b in zip(boxes, boxes[1:])):
        return None
    modifier = "".join(clean(w.text) for w in label_words)
    png = frame.crop(token_word.box)
    if png is None or not frame.valid():
        return None
    try:
        answer = vision(png)
    except Exception:
        return None
    value = _accept_vision(token, answer)
    return None if value is None or not frame.valid() else (modifier, value)


def observe(frame, question, resolve_title, vision=None):
    if not frame.valid():
        return Observation()
    rows = frame.read()
    if not frame.valid() or not rows:
        return Observation()
    focus = _focus(rows, resolve_title)
    topic = battle_topic(question)
    found, via_image = None, False
    if topic:
        found = _local(rows)
        if found is None and topic == "specific" and vision is not None:
            found = _cloud(frame, rows, vision)
            via_image = found is not None
            if not frame.valid():
                return Observation()
    modifier, percent = found or (None, None)
    return Observation(focus=focus, modifier=modifier, percent=percent, via_image=via_image)
