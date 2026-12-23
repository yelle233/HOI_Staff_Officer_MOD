ENCODING_SAMPLE = "补给测试"
POUND = "£"
LINE_BREAK = "\\n"


def from_hex(text):
    try:
        return bytes.fromhex(text.strip())
    except ValueError:
        return None


def detect_encoding(hex_text):
    data = from_hex(hex_text)
    if data is None:
        return None
    if data == ENCODING_SAMPLE.encode("utf-8"):
        return "utf-8"
    if data == ENCODING_SAMPLE.encode("gb18030"):
        return "gb18030"
    return None


def parse_markers(data):
    a = data.find(b"A")
    b = data.find(b"B", a + 1) if a >= 0 else -1
    c = data.find(b"C", b + 1) if b >= 0 else -1
    d = data.find(b"D", c + 1) if c >= 0 else -1
    if min(a, b, c, d) < 0:
        return None
    return {
        "pound": data[a + 1:b],
        "section": data[b + 1:c],
        "linebreak": data[c + 1:d],
    }


def to_game_bytes(text, encoding, pound, newline=LINE_BREAK.encode("ascii")):
    parts = text.split(POUND)
    body = pound.join(part.encode(encoding, "replace") for part in parts)
    return body.replace(LINE_BREAK.encode("ascii"), newline)
