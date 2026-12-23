import re
import struct
import sys
from pathlib import Path

PATTERNS_FILE = Path(__file__).resolve().parent.parent / "plugin" / "src" / "patterns.inc"
PATTERN_LINE = re.compile(r'^PATTERN\((\w+),\s*"([^"]+)"\)\s*$')
EITHER = ("box_dtor", "box_dtor_old")


def load_patterns(path):
    patterns = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("//"):
            continue
        m = PATTERN_LINE.match(line.strip())
        if not m:
            raise ValueError(f"bad line in {path}: {line!r}")
        patterns[m.group(1)] = m.group(2)
    return patterns


def _text_section(exe):
    if exe[:2] != b"MZ":
        raise ValueError("not a PE file")
    (lfanew,) = struct.unpack_from("<I", exe, 0x3C)
    if exe[lfanew:lfanew + 4] != b"PE\0\0":
        raise ValueError("no PE signature")
    count, = struct.unpack_from("<H", exe, lfanew + 6)
    opt_size, = struct.unpack_from("<H", exe, lfanew + 20)
    table = lfanew + 24 + opt_size
    for i in range(count):
        off = table + 40 * i
        name = exe[off:off + 8].rstrip(b"\0")
        vsize, va, raw_size, raw_ptr = struct.unpack_from("<IIII", exe, off + 8)
        if name == b".text":
            return va, exe[raw_ptr:raw_ptr + min(vsize, raw_size)]
    raise ValueError("no .text section")


def _to_regex(pattern):
    parts = []
    for tok in pattern.split():
        if tok in ("?", "??"):
            parts.append(b".")
        else:
            parts.append(re.escape(bytes([int(tok, 16)])))
    return b"".join(parts)


def scan(exe, patterns):
    va, text = _text_section(exe)
    found = {}
    for name, pattern in patterns.items():
        rx = re.compile(b"(?=(" + _to_regex(pattern) + b"))", re.S)
        found[name] = [va + m.start() for m in rx.finditer(text)]
    return found


def main(argv):
    if len(argv) != 2:
        print("usage: python tools/check_patterns.py hoi4.exe")
        return 2
    patterns = load_patterns(PATTERNS_FILE)
    found = scan(Path(argv[1]).read_bytes(), patterns)
    failed = False
    either_ok = any(len(found[n]) == 1 for n in EITHER)
    for name in patterns:
        hits = found[name]
        if len(hits) == 1:
            state = "唯一"
            rva = f"0x{hits[0]:x}"
        elif not hits:
            state = "缺失"
            rva = "-"
        else:
            state = f"多处({len(hits)})"
            rva = "-"
        print(f"{name:<14}{state:<10}{rva}")
        if len(hits) != 1 and name not in EITHER:
            failed = True
    if not either_ok:
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
