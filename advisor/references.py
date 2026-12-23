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
CHALLENGES = ("just a moment", "client challenge")
VERSION_CLAIM = re.compile(r"(?<![\d.])\d+\.\d+(?:\.\d+){0,2}(?![\d.])")
SOURCES = {
    "wiki-focus": ("Wiki国策", "https://hoi4.paradoxwikis.com/National_focus"),
    "wiki-land": ("Wiki陆战", "https://hoi4.paradoxwikis.com/Land_battle"),
    "wiki-logistics": ("Wiki后勤", "https://hoi4.paradoxwikis.com/Logistics"),
    "steam-supply": ("Steam玩家", "https://steamcommunity.com/sharedfiles/filedetails/?id=2714213712&l=english"),
    "steam-river": ("Steam玩家", "https://steamcommunity.com/sharedfiles/filedetails/?id=1247063630&l=english"),
    "patch": ("官方公告", "https://store.steampowered.com/news/app/394360/view/719049969795862563"),
}
# topic -> (source, every phrase in one passage, curated hint)
RULES = {
    "focus": (("wiki-focus", ("only a single focus can be taken at a time",), "同一时间只能进行一项国策"),),
    "battle": (("wiki-land", ("river crossing", "penalty", "attacker", "breakthrough"), "渡河会削弱进攻和突破"),
               ("steam-river", ("careful if you are crossing rivers",), "经验：优先尝试不渡河的方向")),
    "terrain": (("wiki-land", ("terrain", "attacker", "rough terrain"), "复杂地形会削弱进攻"),
                ("steam-river", ("mountains are bad for pushing", "avoid them"), "经验：尽量避免强攻山地")),
    "supply": (("wiki-logistics", ("supply", "railway"), "补给：先核对铁路与补给连通"),
               ("steam-supply", ("have enough trucks and trains",), "经验：检查卡车和火车储备")),
    "patch": (("patch", ("kicked from mp games",), "本补丁修正了联机误踢问题"),),
}
ALLOWED = {url for _, url in SOURCES.values()}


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
    heading = " ".join("".join(parser.heading).split()).lower()[:MAX_HEADING]
    texts = (heading, parser.description, *parser.paragraphs)
    if any(marker in text for text in texts for marker in CHALLENGES):
        return None
    return _Doc(heading, tuple(parser.paragraphs), parser.description)


def _heading_ok(heading, source, version):
    """A title may name only the requested version; the patch title must name it exactly."""
    claims = VERSION_CLAIM.findall(heading)
    if any(claim != version for claim in claims):
        return False
    return version in claims if source == "patch" else True


def catalog():
    return [{"code": code, "label": label, "url": url} for code, (label, url) in SOURCES.items()]


def _usable(paragraph, version):
    """Reject DLC-specific passages and any explicit version claim other than the one asked about."""
    if "dlc" in paragraph or "expansion" in paragraph:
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
        if not rules or not isinstance(version, str) or not all(isinstance(d, str) for d in dlcs):
            return ()
        key = (topic, version, tuple(sorted(dlcs)))
        now = self.clock()
        if key in self.cache and self.cache[key][0] > now:
            return self.cache[key][1]
        rules = [rule for rule in rules if rule[0] != "patch" or version == VERSION]
        pages = self._pages({source for source, *_ in rules})
        found = []
        for source, phrases, hint in rules:
            doc = pages.get(source)
            if doc is None or not _heading_ok(doc.heading, source, version):
                continue
            passages = doc.paragraphs + ((doc.description,) if source == "patch" else ())
            if any(all(p in paragraph for p in phrases) and _usable(paragraph, version)
                   for paragraph in passages):
                label, url = SOURCES[source]
                found.append(Reference(source, label, VERSION if source == "patch" else UNCONFIRMED, hint, url))
        result = tuple(found)
        self.cache[key] = (now + (POSITIVE if result else NEGATIVE), result)
        return result
