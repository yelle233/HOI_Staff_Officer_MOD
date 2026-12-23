"""Synthetic country bodies and tiny local maps; no game installation needed."""

import struct

import pytest

from advisor.answer import ICONS, width
from advisor.copilot.clausewitz import parse


def test_no_objective_map_claim(tmp_path):
    from advisor.front import Front
    reply, sources = Front(tmp_path).answer("这条战线能打包围圈吗", None)
    assert "无法" in str(reply) and not sources


def _bmp(path, rows, bits, top_down=False):
    w, h = len(rows[0]), len(rows)
    palette = bytes(256 * 4) if bits == 8 else b""
    start = 54 + len(palette)
    pixels = bytearray()
    for row in rows if top_down else reversed(rows):
        assert len(row) == w
        for p in row:
            pixels.extend(bytes([p]) if bits == 8 else bytes([p >> 8, 10, p & 255]))
        pixels.extend(b"\xad" * (-len(pixels) % 4))
    header = struct.pack("<2sI4xIIiiHHII16x", b"BM", start + len(pixels), start, 40,
                         w, -h if top_down else h, 1, bits, 0, len(pixels))
    path.write_bytes(header + palette + pixels)


def _map(tmp_path, grid, rivers=None, *, top_down=False, overrides=None):
    root = tmp_path / "map"
    root.mkdir()
    terrains = {2: "mountain", **(overrides or {})}
    (root / "definition.csv").write_text("".join(
        f"{p};{p & 255};10;{p >> 8};land;false;{terrains.get(p, 'plains')};1\n"
        for p in sorted(set().union(*grid)) if p
    ), encoding="utf-8-sig")
    _bmp(root / "provinces.bmp", grid, 24, top_down)
    if rivers:
        _bmp(root / "rivers.bmp", rivers, 8, not top_down)
    return root


def _theatre(ref, provinces, members):
    front = f"id={ref} type=66"
    units = " ".join(f"member={{unit={{id={m} type=51}}}}" for m in members)
    return (f"theatre={{front={{id={{{front}}} provinces={{{' '.join(map(str, provinces))}}}}}"
            f" orders_group={{{units} order_instance={{root_front={{{front}}}}}}}}}")


def _division(ref, pos, fields=""):
    return f"division={{id={{id={ref} type=51}} location={pos} {fields}}}"


def _country(places, fields=()):
    theatre = _theatre(7, places, range(100, 100 + len(places)))
    divs = " ".join(_division(i + 100, p, fields[i] if i < len(fields) else "")
                    for i, p in enumerate(places))
    return parse(f"theatres={{{theatre}}} units={{{divs}}}")


def _text(result):
    rows, sources = result
    assert isinstance(rows, list) and 1 <= len(rows) <= 4
    assert isinstance(sources, list) and len(sources) <= 4
    assert all(icon in ICONS and 0 < width(text) <= 44 for icon, text in rows + sources)
    assert all(text.startswith("依据：") for _, text in sources)
    return " ".join(text for _, text in rows)


@pytest.mark.parametrize("top_down", [True, False])
def test_neck_padding_river_orientation_and_assigned_samples(tmp_path, top_down):
    _map(tmp_path, [[1, 1, 2, 3, 3], [1, 4, 4, 4, 3]],
         [[255, 255, 5, 255, 255], [255] * 5], top_down=top_down)
    country = _country([1, 2, 3], fields=[
        "army_current_supply_ratio=0.4 max_supply=1 organisation=17.25",
        "army_current_supply_ratio=0.4 max_supply=0.8 organization=20",
        "army_current_supply_ratio=0.1 max_supply=0",
    ])
    from advisor.front import Front
    result = Front(tmp_path).answer("哪个突出部有合围机会", country)
    text = _text(result)
    assert all(s in text for s in ("瓶颈", "候选", "省2", "山地", "河流像素", "未确认渡河",
                                    "1/2", "40%", "组织度", "17.25", "控制未知", "非命令"))
    assert all(s in str(result[1]) for s in ("本国", "本机", "河流"))


def test_broad_shape_other_river_and_no_stale_position(tmp_path):
    from advisor.front import Front
    desk = Front(tmp_path)
    assert desk.answer("我的全国补给怎么样？", _country([1, 2, 3])) is None
    assert desk.answer("查一下统一战线国策", _country([1, 2, 3])) is None
    root = _map(tmp_path, [[1, 2, 3], [4, 5, 6], [7, 7, 7]],
                [[255] * 3, [255] * 3, [255, 6, 255]])
    first = _text(desk.answer("检查退路", _country([1, 2, 3])))
    assert "瓶颈候选" in first
    for path in root.iterdir():
        path.unlink()  # Only static geography survives, not the old front or unit readings.
    broad = _text(desk.answer("侧翼", _country([1, 2, 3, 4, 5, 6])))
    assert "候选" not in broad and "未见" in broad and "河流像素" not in broad
    assert "无法" in _text(desk.answer("合围", None))


def test_plan_and_positions_are_not_control_or_issued_orders(tmp_path):
    _map(tmp_path, [[59, 60]])
    country = parse("""theatres={theatre={front={id={id=7 type=66} provinces={59 60}}
        orders_group={member={unit={id=100 type=51}} order_instance={root_front={id=7 type=66}}}}}
        units={division={id={id=100 type=51} location=59 army_current_supply_ratio=0.4 max_supply=1}}""")
    from advisor.front import Front
    text = _text(Front(tmp_path).answer("战线部署", country))
    assert all(s in text for s in ("40%", "1/1", "组织度未知", "控制未知", "平原", "退路"))
    assert "候选" not in text


def test_front_selection_scopes_members_and_ignores_enemy_and_other_country(tmp_path):
    _map(tmp_path, [[1, 2, 3], [4, 5, 6]])
    a = _theatre(7, [1, 2, 3], [1, 2, 3])
    b = _theatre(8, [4, 5, 6], [4, 5, 6])
    divs = "".join(_division(i, i, f"army_current_supply_ratio=0.{i} max_supply=1") for i in range(1, 7))
    unrelated = _division(77, 5, "organisation=987 army_current_supply_ratio=0 max_supply=1")
    country = parse(f"theatres={{{a} {b}}} units={{{divs} {unrelated}}} "
                    f"enemy={{units={{{divs}}}}} country={{theatres={{{b}}}}} "
                    "enemies={division={organisation=1e999}}")
    from advisor.front import Front
    desk = Front(tmp_path)
    for question in ("战线部署", "战线3的侧翼", "战线1和战线2的退路", "哪一条战线有突出部", "第十一条战线的退路"):
        text = _text(desk.answer(question, country))
        assert "2条战线" in text and "战线1" in text and "候选" not in text
    for question in ("战线2", "第2条战线的退路", "第二条战线的侧翼"):
        text = _text(desk.answer(question, country))
        assert "1/3" in text and "40%" in text and "10%" not in text
        assert "987" not in text and "组织度未知" in text


@pytest.mark.parametrize("change", [
    lambda s: s.replace("root_front={id=7 type=66}", "root_front={id=7 type=67}"),
    lambda s: s.replace("unit={id=100 type=51}", "unit={id=100 type=50}"),
    lambda s: s.replace("unit={id=100 type=51}", "unit={id=100}"),
    lambda s: s.replace("unit={id=100 type=51}", "unit={id=100 type=51 type=51}"),
    lambda s: s.replace("units={", "units={" + _division(100, 3)),
    lambda s: s.replace("army_current_supply_ratio=", "max_supply=1 army_current_supply_ratio="),
])
def test_wrong_typed_ids_duplicates_and_unknown_supply(tmp_path, change):
    body = _country([1, 2, 3], fields=["army_current_supply_ratio=0.1 max_supply=1"]).text
    _map(tmp_path, [[1, 2, 3]])
    from advisor.front import Front
    text = _text(Front(tmp_path).answer("突出部", parse(change(body))))
    assert "补给未知" in text and "/" not in text and "10%" not in text


@pytest.mark.parametrize("terrain", ["impassable", "unknown", "ocean"])
def test_no_confident_path_over_unknown_or_impassable_land(tmp_path, terrain):
    _map(tmp_path, [[1, 2, 3]], overrides={2: terrain})
    from advisor.front import Front
    text = _text(Front(tmp_path).answer("退路", _country([1, 2, 3])))
    assert "候选" not in text and "退路" in text and "无法" in text


@pytest.mark.parametrize("damage", ["missing", "short", "width", "depth", "compressed", "offset"])
def test_missing_or_invalid_map_keeps_unit_evidence(tmp_path, damage):
    if damage != "missing":
        path = _map(tmp_path, [[1, 2, 3]]) / "provinces.bmp"
        data = bytearray(path.read_bytes())
        if damage == "short":
            data.pop()
        else:
            offset, value = {"width": (18, 2**30), "depth": (28, 8), "compressed": (30, 1),
                             "offset": (10, 0)}[damage]
            struct.pack_into("<I", data, offset, value)
        path.write_bytes(data)
    country = _country([1, 2, 3], fields=["army_current_supply_ratio=0.6 max_supply=1 organization=0"])
    from advisor.front import Front
    rows, sources = Front(tmp_path).answer("合围", country)
    text = _text((rows, sources))
    assert "无法" in text and "退路" in text and "候选" not in text
    assert "60%" in text and "组织度0" in text and "地图" not in str(sources)


def test_no_corner_adjacency_or_plan_only_bottleneck(tmp_path):
    _map(tmp_path, [[1, 2, 0], [0, 0, 3]])
    from advisor.front import Front
    desk = Front(tmp_path)
    assert "候选" not in _text(desk.answer("合围", _country([1, 2, 3])))
    plan = parse("theatres={" + _theatre(7, [1, 2, 3], [100, 101, 102]) + "}")
    assert "候选" not in _text(desk.answer("侧翼", plan))


def test_adjacent_assigned_markers_change_the_shape_but_plan_only_is_insufficient(tmp_path):
    _map(tmp_path, [[1, 2, 3], [4, 5, 6]])
    from advisor.front import Front
    desk = Front(tmp_path)
    theatre = _theatre(7, [1, 2, 3], range(1, 7))
    body = f"theatres={{{theatre}}} units={{"
    assert "无法" in _text(desk.answer("合围", parse(body + "}")))
    body += _division(1, 1) + _division(3, 3)
    assert "瓶颈候选" in _text(desk.answer("合围", parse(body + "}")))
    body += "".join(_division(i, i) for i in (4, 5, 6))
    assert "未见单点瓶颈" in _text(desk.answer("合围", parse(body + "}")))


def test_long_vertical_chain_and_invalid_optional_river(tmp_path):
    chain = range(1, 2002)
    root = _map(tmp_path, [[p] for p in chain])
    (root / "rivers.bmp").write_bytes(b"BM")
    country = _country(chain)
    from advisor.front import Front
    rows, sources = Front(tmp_path).answer("检查侧翼", country)
    assert "省1001为瓶颈候选" in _text((rows, sources))
    assert "河流" not in str(sources)


def test_non_front_order_and_invalid_province_list(tmp_path):
    _map(tmp_path, [[1, 2, 3]])
    body = _country([1, 2, 3], fields=["army_current_supply_ratio=0.4 max_supply=1"]).text
    from advisor.front import Front
    desk = Front(tmp_path)
    mixed = body.replace("orders_group={", "orders_group={order_instance={} ")
    assert "40%" in _text(desk.answer("战线部署", parse(mixed)))
    malformed = body.replace("provinces={", "provinces={other={99} ")
    assert "候选" not in _text(desk.answer("突出部", parse(malformed)))


def test_distant_river_on_same_line_is_not_near_the_neck(tmp_path):
    _map(tmp_path, [[1, 2, 3, 4, 5]], [[255, 255, 255, 255, 7]])
    from advisor.front import Front
    result = Front(tmp_path).answer("突出部", _country([1, 2, 3, 4, 5]))
    assert "省3为瓶颈候选" in _text(result) and "河流" not in str(result)


def cut_size(edges, start, omit):
    seen, pending = set(), [start]
    while pending:
        p = pending.pop()
        if p != omit and p not in seen:
            seen.add(p)
            pending.extend(edges.get(p, set()) - seen)
    return len(seen)


def test_linear_search_agrees_with_small_cut_oracle():
    from advisor.front import _neck
    # Every connected subset of a 3x3 grid with a marker on each vertex.
    for mask in range(1, 512):
        cells = {i + 1 for i in range(9) if mask & (1 << i)}
        edges = {p: {q for q in cells if abs(p - q) == 3 or
                     (abs(p - q) == 1 and (p - 1) // 3 == (q - 1) // 3)} for p in cells}
        if cut_size(edges, min(cells), None) == len(cells):
            cuts = {p for p in cells if len(cells) > 1 and
                    cut_size(edges, min(cells - {p}), p) < len(cells) - 1}
            connected, neck = _neck(edges, cells)
            assert connected and (neck in cuts if cuts else neck is None)


def _state(tmp_path, script):
    states = tmp_path / "history" / "states"
    states.mkdir(parents=True)
    (states / "1-region.txt").write_text(script, encoding="utf-8-sig")


def test_impassable_state_excludes_bridge_but_not_other_provinces(tmp_path):
    from advisor.front import Front
    _map(tmp_path, [[1, 2, 3], [4, 5, 6]])
    _state(tmp_path, "state={id=1 impassable=yes provinces={2}}")
    desk = Front(tmp_path)
    result = desk.answer("退路", _country([1, 2, 3]))
    assert "候选" not in _text(result) and "不可通行" in str(result)
    assert "省5为瓶颈候选" in _text(desk.answer("合围", _country([4, 5, 6])))


def test_only_direct_impassable_flags_are_evidence(tmp_path):
    from advisor.front import Front
    _map(tmp_path, [[1, 2, 3]])
    _state(tmp_path, "state={impassable=no provinces={2} # impassable=yes\n}")
    (tmp_path / "history/states/other.txt").write_text("unrelated={", encoding="utf-8")
    text = _text(Front(tmp_path).answer("合围", _country([1, 2, 3])))
    assert "省2为瓶颈候选" in text


@pytest.mark.parametrize("script", [
    "state={impassable=yes provinces={2}",
    "state={impassable=yes provinces={bad}}",
    "state={impassable=yes impassable=no provinces={2}}",
    "state={impassable=no} state={impassable=yes provinces={2}}",
    "state={impassable yes provinces={2}}",
    "#" * (1 << 20) + "\nstate={impassable=yes provinces={2}}",
], ids=["truncated", "bad-province", "duplicate-flag", "duplicate-state", "bare-flag", "oversized"])
def test_unsafe_state_data_disables_map_but_keeps_known_samples(tmp_path, script):
    from advisor.front import Front
    _map(tmp_path, [[1, 2, 3]])
    _state(tmp_path, script)
    body = _country([1, 2, 3], fields=["army_current_supply_ratio=0.4 max_supply=1"])
    text = _text(Front(tmp_path).answer("退路", body))
    assert "候选" not in text and "无法" in text and "40%" in text


@pytest.mark.parametrize("flag", ["virtual_order=yes", "virtual_creator={id=4 type=66}"])
def test_virtual_front_order_cannot_assign_group(tmp_path, flag):
    from advisor.front import Front
    _map(tmp_path, [[1, 2, 3]])
    body = _country([1, 2, 3], fields=["army_current_supply_ratio=0.4 max_supply=1"]).text
    desk = Front(tmp_path)
    virtual = body.replace("order_instance={", "order_instance={" + flag + " ")
    text = _text(desk.answer("侧翼", parse(virtual)))
    assert "候选" not in text and "40%" not in text
    mixed = virtual.replace("orders_group={", "orders_group={order_instance={virtual_order=no "
                            "root_front={id=7 type=66}} ")
    assert "40%" in _text(desk.answer("侧翼", parse(mixed)))


@pytest.mark.parametrize("field", ["country", "owner"])
def test_scoped_records_and_typed_refs_must_match_player(tmp_path, field):
    from advisor.front import Front
    _map(tmp_path, [[1, 2, 3]])
    desk = Front(tmp_path)
    body = _country([1, 2, 3], fields=["army_current_supply_ratio=0.4 max_supply=1 organisation=987"]).text
    for prefix in ("", "theatres={", "theatre={", "front={", "front={id={", "orders_group={",
                   "member={", "unit={", "order_instance={", "root_front={", "units={",
                   "division={", "division={id={"):
        scoped = body.replace(prefix, prefix + field + "=FRA ", 1)
        text = _text(desk.answer("侧翼", parse(scoped), tag="GER"))
        assert "候选" not in text and "40%" not in text and "987" not in text, prefix
        own = parse(scoped.replace("=FRA", "=GER"))
        assert "40%" in _text(desk.answer("侧翼", own, tag="GER")), prefix
        assert "40%" not in _text(desk.answer("侧翼", own)), prefix


def test_ambiguous_members_across_groups_excluded_not_repeated_entries(tmp_path):
    from advisor.front import Front
    body = _country([1, 2], fields=["organisation=987", "organisation=998"]).text
    desk = Front(tmp_path)
    member = "member={unit={id=100 type=51}}"
    same = body.replace(member, member + " " + member)
    assert "987" in _text(desk.answer("侧翼", parse(same)))
    other = "orders_group={" + member + " order_instance={root_front={id=8 type=66}}}"
    for extra in (other, "theatre={" + other + "}"):
        key = "theatre={" if extra == other else "theatres={"
        mixed = body.replace(key, key + extra + " ")
        text = _text(desk.answer("侧翼", parse(mixed)))
        assert "987" not in text and "998" in text
