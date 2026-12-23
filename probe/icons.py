import re
from pathlib import Path

SPRITE = re.compile(r"spriteType\s*=\s*\{([^{}]*)\}", re.S | re.I)
NAME = re.compile(r'\bname\s*=\s*"?([^"\s}]+)"?', re.I)
TEXTURE = re.compile(r'texturefile\s*=\s*"?([^"\s}]+)"?', re.I)
SAMPLE_CONCEPTS = ["supply", "manpower", "stability", "fuel"]
PRIORITY = [
    ("political_power", "GFX_pol_power"),
    ("command_power", "GFX_command_power"),
    ("army", "GFX_army_experience"),
    ("manpower", "GFX_manpower_texticon"),
    ("stability", "GFX_stability_texticon"),
    ("war_support", "GFX_war_support_icon"),
    ("civ_factory", "GFX_civ_factory"),
    ("mil_factory", "GFX_mil_factory"),
    ("fuel", "GFX_fuel_texticon"),
    ("supply", "GFX_supply_texticon"),
    ("organisation", "GFX_organization_texticon"),
]
KEYWORDS = {
    "supply": "supply",
    "organisation": "organi",
    "manpower": "manpower",
    "stability": "stabil",
    "war_support": "war_support",
    "political_power": "political_power",
    "civ_factory": "civ",
    "mil_factory": "mil",
    "fuel": "fuel",
    "army": "army",
}


def _strip_comments(text):
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


def _interface_dirs(game_dir):
    game = Path(game_dir)
    dirs = [game / "interface"]
    for pattern in ("dlc/*/interface", "integrated_dlc/*/interface"):
        dirs.extend(sorted(game.glob(pattern)))
    return [d for d in dirs if d.is_dir()]


def _is_texticon(name, texture):
    path = texture.replace("\\", "/").lower()
    if name == "GFX_war_support_icon" and path == "gfx/interface/war_support_icon.dds":
        return True
    return path.startswith("gfx/texticons/") or "texticon" in name.lower() or "text_icon" in name.lower()


def collect(game_dir):
    found = {}
    for directory in _interface_dirs(game_dir):
        for gfx in sorted(directory.glob("*.gfx")):
            text = _strip_comments(gfx.read_text(encoding="utf-8", errors="replace"))
            for block in SPRITE.findall(text):
                name = NAME.search(block)
                texture = TEXTURE.search(block)
                if not name or not texture:
                    continue
                path = re.sub(r"[\\/]+", "/", texture.group(1))
                if _is_texticon(name.group(1), path):
                    found[name.group(1)] = path
    return found


def pick(available):
    lower = {name.lower(): name for name in available}
    chosen = {}
    used = set()
    for concept, name in PRIORITY:
        real = lower.get(name.lower())
        if real and concept not in chosen:
            chosen[concept] = real
            used.add(real)
    for concept, word in KEYWORDS.items():
        if concept in chosen:
            continue
        hits = sorted((n for n in available if word in n.lower() and n not in used), key=lambda n: (len(n), n))
        if hits:
            chosen[concept] = hits[0]
            used.add(hits[0])
    pool = sorted(available, key=lambda n: (len(n), n))
    for concept in SAMPLE_CONCEPTS:
        if concept in chosen or not pool:
            continue
        rest = [n for n in pool if n not in used] or pool
        chosen[concept] = rest[0]
        used.add(rest[0])
    return chosen


def reference(name):
    return name[4:] if name.upper().startswith("GFX_") else name
