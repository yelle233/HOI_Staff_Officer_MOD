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
    "敌方空中优势": "敌方红空压制：按F3派战斗机夺制空，或师编支援防空",
    "空中优势": "制空权劣势：按F3调战斗机护航并配支援防空",
    "制空": "制空权受罚：按F3查看空域颜色并补充战斗机",
    "堑壕": "敌军挖壕厚：用装甲/炮兵/CAS先砸松再推",
    "工事": "敌方工事减伤：多方向围攻或换绕行路线",
    "装甲": "装甲受限：核对穿甲值或补充反坦/坦克",
    "穿甲": "穿甲不足：加支援反坦/升级主炮，别硬啃重甲",
    "未能击穿": "未击穿敌方装甲：加反坦或绕开敌军坦克师",
    "补给": "补给受罚：按F4补给地图给中心切双卡车或升铁路",
    "缺少补给": "缺补给严重：先修铁路港口、停攻避免白掉装备",
    "缺少燃料": "缺燃料惩罚：暂停非必要演习，优先保障前线装甲/空军",
    "燃料不足": "燃料不足导致机动/装甲受罚：先补油或停攻",
    "装备不足": "部队缺装：按I查后勤缺口，优先增产短缺装备",
    "人力不足": "缺人力：按Q政治检查征兵法案",
    "超宽": "作战宽度超宽受罚：抽走多余师或统一改18/30宽模板",
    "堆叠": "堆叠惩罚：不要把过多师同时挤进同一格进攻",
    "作战宽度": "作战宽度不利：调整编制宽度贴合地形",
    "两栖": "两栖登陆惩罚：换陆战师+岸轰+制空再登",
    "海峡": "海峡强渡受罚：改走其他陆路或先夺控制权",
    "登陆": "登陆受罚：确认港口补给和制空权后再抢滩",
    "丛林": "丛林惩罚重：避免装甲硬推，改用步兵/特种",
    "沼泽": "沼泽惩罚重：绕开沼泽地带推进",
    "沙漠": "沙漠损耗高：注意补给与后勤连",
    "森林": "森林削弱装甲：优先步炮协同或绕道",
    "丘陵": "丘陵受罚：换山地/步兵推进",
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


def observe_combat_multi(rows, limit: int = 3) -> list[tuple[str, float]]:
    """Extract up to `limit` negative friendly combat modifiers from OCR rows."""
    if not rows:
        return []
    texts = _row_texts(rows)
    if any(PRIVATE.search(text) for text in texts):
        return []
    found = []
    seen = set()
    # Sort longer keys first so '敌方空中优势' matches before '空中优势'/'制空'
    sorted_keys = sorted(ACTIONS.keys(), key=len, reverse=True)
    for i, text in enumerate(texts):
        matched_key = next((k for k in sorted_keys if k in text), None)
        if not matched_key or matched_key in seen:
            continue
        # Reject opposing-side rows except explicit self-penalty labels like "敌方空中优势".
        if matched_key != "敌方空中优势" and OPPOSING.search(text):
            continue
        pct_match = PERCENT.search(text)
        if not pct_match and i + 1 < len(texts):
            pct_match = PERCENT.search(texts[i + 1])
        if not pct_match:
            continue
        val = float(pct_match.group(0)[:-1])
        if -100 <= val < 0:
            found.append((matched_key, val))
            seen.add(matched_key)
            if len(found) >= limit:
                break
    return found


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
