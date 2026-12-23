import re
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import check_patterns as cp  # noqa: E402

TEXT_RVA = 0x1000
TEXT_RAW = 0x400


def make_pe(text: bytes, outside: bytes = b"") -> bytes:
    raw_size = (len(text) + 0x1FF) & ~0x1FF
    data_rva = TEXT_RVA + raw_size
    data_raw = TEXT_RAW + raw_size
    img = bytearray(data_raw + len(outside) + 0x200)
    img[0:2] = b"MZ"
    struct.pack_into("<I", img, 0x3C, 0x40)
    img[0x40:0x44] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", img, 0x44, 0x8664, 2, 0, 0, 0, 0xF0, 0x22)
    struct.pack_into("<H", img, 0x44 + 20, 0x20B)
    sec = 0x44 + 20 + 0xF0
    img[sec:sec + 8] = b".text\0\0\0"
    struct.pack_into("<IIII", img, sec + 8, len(text), TEXT_RVA, raw_size, TEXT_RAW)
    img[TEXT_RAW:TEXT_RAW + len(text)] = text
    sec2 = sec + 40
    img[sec2:sec2 + 8] = b".data\0\0\0"
    struct.pack_into("<IIII", img, sec2 + 8, len(outside), data_rva, len(outside), data_raw)
    img[data_raw:data_raw + len(outside)] = outside
    return bytes(img)


def test_unique_match_gives_rva():
    exe = make_pe(b"\x90" * 16 + b"\x48\x8B\x05\x11\x22\x33\x44\xC3")
    found = cp.scan(exe, {"p": "48 8B 05 ?? ?? ?? ?? C3"})
    assert found == {"p": [TEXT_RVA + 16]}


def test_wildcards_match_any_byte_including_newline_value():
    exe = make_pe(b"\x0a\x0a\xE8\x0a\x0a\x0a\x0a\x90")
    found = cp.scan(exe, {"p": "E8 ?? ?? ?? ?? 90"})
    assert found["p"] == [TEXT_RVA + 2]


def test_multiple_matches_are_all_reported_including_overlaps():
    exe = make_pe(b"\xAA\xAA\xAA\xAA")
    found = cp.scan(exe, {"p": "AA AA"})
    assert found["p"] == [TEXT_RVA, TEXT_RVA + 1, TEXT_RVA + 2]


def test_no_match_is_empty_list():
    exe = make_pe(b"\x00\x01\x02")
    assert cp.scan(exe, {"p": "CC CC"}) == {"p": []}


def test_bytes_outside_text_are_not_matched():
    exe = make_pe(b"\x00" * 8, outside=b"\xDE\xAD\xBE\xEF")
    assert cp.scan(exe, {"p": "DE AD BE EF"}) == {"p": []}


def test_load_patterns_reads_real_table():
    pats = cp.load_patterns(cp.PATTERNS_FILE)
    assert list(pats) == [
        "loc_loader", "localize", "tag_parse", "country_by_id", "tag_name",
        "writer_ctor", "mem_file", "box_insert", "box_set", "box_dtor", "box_dtor_old",
        "itb_set_text", "itb_dtor", "itb_del_dtor",
    ]
    assert pats["tag_parse"] == "48 8B 13 48 83 C2 20 48 8D 4D ?? E8 ?? ?? ?? ?? 8B 08 E9"


def _fill(pattern: str) -> bytes:
    return bytes(0 if t in ("?", "??") else int(t, 16) for t in pattern.split())


def _body(pats, skip=()):
    return b"".join(_fill(pat) + b"\xCC" * 8 for name, pat in pats.items() if name not in skip)


def _image_with_all_patterns(skip=()):
    pats = cp.load_patterns(cp.PATTERNS_FILE)
    return make_pe(_body(pats, skip)), pats


def test_check_all_unique_exit_0(tmp_path, capsys):
    exe, pats = _image_with_all_patterns(skip=("box_dtor_old",))
    path = tmp_path / "hoi4.exe"
    path.write_bytes(exe)
    assert cp.main(["check_patterns.py", str(path)]) == 0
    out = capsys.readouterr().out
    assert "tag_parse" in out and "唯一" in out
    assert "box_dtor_old" in out and "缺失" in out


def test_check_missing_required_exit_1(tmp_path, capsys):
    exe, _ = _image_with_all_patterns(skip=("localize",))
    path = tmp_path / "hoi4.exe"
    path.write_bytes(exe)
    assert cp.main(["check_patterns.py", str(path)]) == 1
    assert re.search(r"localize\s+缺失", capsys.readouterr().out)


def test_check_neither_box_dtor_exit_1(tmp_path):
    exe, _ = _image_with_all_patterns(skip=("box_dtor", "box_dtor_old"))
    path = tmp_path / "hoi4.exe"
    path.write_bytes(exe)
    assert cp.main(["check_patterns.py", str(path)]) == 1


def test_check_duplicate_is_reported(tmp_path, capsys):
    exe, pats = _image_with_all_patterns()
    extra = _fill(pats["box_set"]) + b"\xCC" * 8
    exe = make_pe(_body(pats) + extra)
    path = tmp_path / "hoi4.exe"
    path.write_bytes(exe)
    assert cp.main(["check_patterns.py", str(path)]) == 1
    assert re.search(r"box_set\s+多处\(2\)", capsys.readouterr().out)


REAL_EXE = ROOT / ".cache" / "hoi4.exe"


@pytest.mark.skipif(not REAL_EXE.is_file(), reason="needs .cache/hoi4.exe (HOI4 1.20.2.1, not in git)")
def test_real_hoi4_1_20_2_1_matches_every_required_pattern(capsys):
    assert cp.main(["check_patterns.py", str(REAL_EXE)]) == 0
    out = capsys.readouterr().out
    assert "tag_parse     唯一        0x25aaec" in out
