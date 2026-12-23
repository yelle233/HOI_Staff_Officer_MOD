"""Fixed public pages for mechanics hints. Only curated sentences reach the player, never page text or URLs."""

import http.client
import queue
import re
import threading
import time
from dataclasses import dataclass
from html.parser import HTMLParser

VERSION = "1.20.2.1"
UNCONFIRMED = "版本未确认"
DEADLINE = 3.0
POSITIVE, NEGATIVE = 3600, 60
MAX_PAGE = 1 << 20
MAX_HEADING = 300
MAX_PARAGRAPHS = 2000
BLOCK = frozenset({"p", "div", "li", "br", "tr", "ul", "ol", "table", "section", "article", "h1", "h2", "h3", "h4",
                   "title"})
CHALLENGES = ("just a moment", "client challenge", "verify you are human", "access denied", "captcha")
VERSION_CLAIM = re.compile(r"(?<![\d.])\d+(?:\.\d+)+(?!\d|\.\d)")
_DOUBTFUL = re.compile(r"\?|n['’]t\b|\b(?:no(?! alternative\b)|not|none|never|neither|nor|cannot|without|false|untrue|myth|"
                        r"wrong|incorrect|misleading|debunked|opposite|contrary|instead|however|but|outdated|removed)\b")
SOURCES = {
    "wiki-focus": ("Wiki国策", "https://hoi4.paradoxwikis.com/National_focus"),
    "wiki-land": ("Wiki陆战", "https://hoi4.paradoxwikis.com/Land_battle"),
    "wiki-logistics": ("Wiki后勤", "https://hoi4.paradoxwikis.com/Logistics"),
    "wiki-production": ("Wiki生产", "https://hoi4.paradoxwikis.com/Production"),
    "wiki-division": ("Wiki编制", "https://hoi4.paradoxwikis.com/Division"),
    "wiki-ideas": ("Wiki内政", "https://hoi4.paradoxwikis.com/Ideas"),
    "wiki-commander": ("Wiki将领", "https://hoi4.paradoxwikis.com/Commander"),
    "steam-supply": ("Steam玩家", "https://steamcommunity.com/sharedfiles/filedetails/?id=2714213712&l=english"),
    "steam-river": ("Steam玩家", "https://steamcommunity.com/sharedfiles/filedetails/?id=1247063630&l=english"),
    "patch": ("官方公告", "https://store.steampowered.com/news/app/394360/view/719049969795862563"),
}
# topic -> (fixed source, affirmative relationship in one passage, curated paraphrase).
# These are recognition patterns, not quotations or claims that the live pages contain them.
RULES = {
    "focus": (("wiki-focus", r"only a single focus can be taken at a time", "同一时间只能进行一项国策"),),
    "battle": (("wiki-land", r"river crossing:? penalty(?: of [-\d%]+(?: or [-\d%]+)?)? for (?:the )?"
                r"attacker(?: attack)? and breakthrough", "渡河会削弱进攻和突破"),
               ("steam-river", r"careful if you are crossing rivers", "经验：优先尝试不渡河的方向")),
    "terrain": (("wiki-land", r"attacker in rough terrain (?:suffers|takes|receives) a penalty", "复杂地形会削弱进攻"),
                ("steam-river", r"mountains are bad for pushing(?: \([-\d%]+ penalty\))?,? so avoid them",
                 "经验：尽量避免强攻山地")),
    "supply": (("wiki-logistics", r"supply (?:moves|flows|is transported) (?:along|by|via|over) (?:the )?railways?",
                "补给：先核对铁路与补给连通"),
               ("steam-supply", r"have enough trucks and trains", "经验：检查卡车和火车储备")),
    "patch": (("patch", r"fixed (?:players being|a bug where legit clients would get) kicked from mp games",
               "本补丁修正了联机误踢问题"),),
    "production": (("wiki-production", r"production efficiency (?:directly )?(?:affects|increases|determines|modifies)"
                    r" (?:the )?factory output", "生产效率影响工厂产出"),),
    "division": (("wiki-division", r"division(?: template)?s? (?:can include|consists? of|(?:is|are) composed of) "
                  r"combat battalions and support companies", "师编制可含作战营和支援连"),
                 ("steam-supply", r"logistics compan(?:y|ies) reduces? supply consumption", "经验：后勤连可降低补给消耗")),
    "politics": (("wiki-ideas", r"changing (?:a law|laws) (?:costs|requires) political power",
                  "更换法案需要政治点数"),),
    "command": (("wiki-commander", r"generals? (?:can )?commands? (?:an army|armies)", "将军可指挥集团军"),),
    "front": (("wiki-land", r"encircled divisions (?:suffer|receive|take) a combat penalty", "被包围的师会受到战斗惩罚"),
              ("steam-supply", r"have enough trucks and trains for (?:the|your) front ?lines?", "经验：为前线备足卡车和火车")),
}
ALLOWED = {url for _, url in SOURCES.values()}


def extra_topic(question: str) -> str | None:
    for pattern, code in ((r"生产|军工|效率","production"),(r"编制|支援连","division"),
                          (r"法案|顾问|国家精神|决议","politics"),(r"将领|指挥","command"),
                          (r"战线|合围|包围","front")):
        if re.search(pattern, question):
            return code
    return None


@dataclass(frozen=True)
class Reference:
    code: str
    label: str
    version: str
    hint: str
    url: str


@dataclass(frozen=True)
class _Doc:
    heading: str
    paragraphs: tuple
    description: str = ""


class _Parser(HTMLParser):
    """Bounded: keeps only the heading and block text, ignores script and style."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.buf, self.paragraphs, self.heading = [], [], []
        self.skip, self.in_heading, self.h1_seen = 0, False, False
        self.description = ""

    def _flush(self):
        text = " ".join("".join(self.buf).split()).lower()
        self.buf = []
        if text and len(self.paragraphs) < MAX_PARAGRAPHS:
            self.paragraphs.append(text)

    def handle_starttag(self, tag, attrs):
        if tag == "meta" and not self.skip:
            fields = dict(attrs)
            if (fields.get("name") or "").lower() == "description" and not self.description:
                self.description = " ".join((fields.get("content") or "")[:4096].split()).lower()
            return
        if tag in ("script", "style"):
            self.skip += 1
            return
        if tag == "title" or (tag == "h1" and not self.h1_seen):
            self.h1_seen = self.h1_seen or tag == "h1"
            self.in_heading = True
        if tag in BLOCK:
            self._flush()

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        if tag in ("title", "h1") and self.in_heading:
            self.in_heading = False
            self.heading.append(" ")
        if tag in BLOCK:
            self._flush()

    def handle_data(self, data):
        if self.skip:
            return
        if self.in_heading:
            self.heading.append(data)
        else:
            self.buf.append(data)


def _parse(raw):
    parser = _Parser()
    try:
        parser.feed(raw)
        parser.close()
    except Exception:
        return None
    parser._flush()
    heading = " ".join("".join(parser.heading).split()).lower()
    if len(heading) > MAX_HEADING:
        return None
    texts = (heading, parser.description, *parser.paragraphs)
    if any(marker in text for text in texts for marker in CHALLENGES):
        return None
    return _Doc(heading, tuple(parser.paragraphs), parser.description)


def _heading_ok(heading, source, version, topic):
    """A title may name only the requested version; the patch title must name it exactly."""
    if not _usable(heading, version):
        return False
    if source == "patch":
        return (version in VERSION_CLAIM.findall(heading) and "patch" in heading
                and ("hearts of iron iv" in heading or "hoi iv" in heading))
    if not heading:
        return topic in ("focus", "battle", "terrain", "supply")
    if source.startswith("wiki-"):
        title = SOURCES[source][1].rsplit("/", 1)[1].lower().replace("_", " ")
        return bool(re.match(re.escape(title) + r"\b", heading))
    return source.startswith("steam-") and bool(re.search(r"\bguide\b", heading))


def catalog():
    return [{"code": code, "label": label, "url": url} for code, (label, url) in SOURCES.items()]


def _usable(paragraph, version):
    """Reject negated or qualified claims, DLC scope and other versions."""
    if "dlc" in paragraph or "expansion" in paragraph or _DOUBTFUL.search(paragraph):
        return False
    return all(claim == version for claim in VERSION_CLAIM.findall(paragraph))


def _fetch(url, timeout):
    if url not in ALLOWED:
        return None
    host, _, path = url.removeprefix("https://").partition("/")
    client = http.client.HTTPSConnection(host, timeout=timeout)
    try:
        client.request("GET", "/" + path, headers={"Accept": "text/html", "User-Agent": "HOI4StaffOfficer"})
        response = client.getresponse()
        if response.status != 200:
            return None
        body = response.read(MAX_PAGE + 1)
        return None if len(body) > MAX_PAGE else body.decode("utf-8", "replace")
    except (OSError, http.client.HTTPException, ValueError):
        return None
    finally:
        client.close()


class Library:
    def __init__(self, fetch=None, clock=time.monotonic):
        self.fetch, self.clock, self.cache = fetch or _fetch, clock, {}

    def _pages(self, codes):
        results = queue.Queue()
        for code in codes:
            url = SOURCES[code][1]
            threading.Thread(target=lambda u=url: results.put((u, self._safe(u))), daemon=True).start()
        pages, pending = {}, len(codes)
        deadline = time.monotonic() + DEADLINE
        while pending and (left := deadline - time.monotonic()) > 0:
            try:
                url, doc = results.get(timeout=left)
            except queue.Empty:
                break
            pending -= 1
            code = next(c for c in codes if SOURCES[c][1] == url)
            pages[code] = doc
        return pages

    def _safe(self, url):
        """Fetch and parse in the worker, so the deadline also covers parsing."""
        try:
            raw = self.fetch(url, DEADLINE)
            return _parse(raw) if isinstance(raw, str) else None
        except Exception:
            return None

    def lookup(self, topic, version, dlcs=()):
        rules = RULES.get(topic)
        if (not rules or not isinstance(version, str) or version != VERSION
                or not all(isinstance(d, str) for d in dlcs)):
            return ()
        key = (topic, version, tuple(sorted(dlcs)))
        now = self.clock()
        if key in self.cache and self.cache[key][0] > now:
            return self.cache[key][1]
        pages = self._pages({source for source, *_ in rules})
        found = []
        for source, relation, hint in rules:
            doc = pages.get(source)
            if doc is None or not _heading_ok(doc.heading, source, version, topic):
                continue
            passages = doc.paragraphs
            if source == "patch":
                # Steam flattens neighboring release notes in the description. A negative
                # in the next bug report must not qualify the preceding complete fix.
                passages += tuple(re.split(r"(?<=kicked from mp games on accident) (?=fixed a bug where )", doc.description))
            evidence = re.compile(r"\b" + relation + r"\b")
            # Do not cherry-pick one occurrence if another explicitly disputes the same claim.
            matches = [p for p in passages if evidence.search(p)]
            if matches and all(_usable(p, version) for p in matches):
                label, url = SOURCES[source]
                found.append(Reference(source, label, VERSION if source == "patch" else UNCONFIRMED, hint, url))
        result = tuple(found)
        self.cache[key] = (now + (POSITIVE if result else NEGATIVE), result)
        return result
