from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from advisor.copilot.clausewitz import parse
from advisor.world import (
    WorldAtlas,
    WorldIntel,
    build_war_comparison,
    evaluate_straits,
    parse_adjacency_rules,
    parse_global_air,
    parse_global_equipments,
    parse_global_templates,
    parse_own_relations,
    parse_provinces,
    parse_states,
    parse_world_meta,
    summarize_foreign_country,
)

ADJ_RULES = """
adjacency_rule = {
    name = "SUEZ_CANAL"
    contested = { army = no navy = no submarine = no trade = no }
    enemy = { army = no navy = no submarine = no trade = no }
    friend = { army = yes navy = yes submarine = yes trade = yes }
    neutral = { army = yes navy = yes submarine = yes trade = yes }
    required_provinces = { 12049 1155 4073 9947 }
    is_disabled = { OR = { has_global_flag = SUEZ_CANAL_BLOCKED } }
}
adjacency_rule = {
    name = "GIBRALTAR_STRAIT"
    contested = { army = no navy = no submarine = yes trade = no }
    enemy = { army = no navy = no submarine = yes trade = no }
    friend = { army = yes navy = yes submarine = yes trade = yes }
    neutral = { army = yes navy = yes submarine = yes trade = yes }
    required_provinces = { 4135 9945 }
}
adjacency_rule = {
    name = "DANISH_BELTS_STRAIT"
    contested = { army = no navy = no submarine = yes trade = False }
    enemy = { army = no navy = no submarine = no trade = no }
    friend = { army = yes navy = yes submarine = yes trade = yes }
    neutral = { army = yes navy = yes submarine = yes trade = yes }
    required_provinces = { 6287 6364 }
}
"""


def _make_game(tmp_path):
    game = tmp_path / "game"
    loc = game / "localisation" / "simp_chinese"
    loc.mkdir(parents=True)
    (game / "map").mkdir(parents=True)
    (loc / "countries_l_simp_chinese.yml").write_text(
        '\ufeffl_simp_chinese:\n'
        ' GER:0 "德意志国"\n'
        ' ENG:0 "联合王国"\n'
        ' HOL:0 "荷兰"\n'
        ' MAL:0 "英属马来亚"\n'
        ' INS:0 "荷属东印度"\n'
        ' TUR:0 "土耳其"\n'
        ' DEN:0 "丹麦"\n',
        encoding="utf-8",
    )
    (loc / "state_names_l_simp_chinese.yml").write_text(
        '\ufeffl_simp_chinese:\n'
        ' STATE_336:0 "新加坡"\n'
        ' STATE_118:0 "直布罗陀"\n'
        ' STATE_64:0 "勃兰登堡"\n',
        encoding="utf-8",
    )
    (loc / "strategic_region_names_l_simp_chinese.yml").write_text(
        '\ufeffl_simp_chinese:\n'
        ' STRATEGICREGION_18:0 "英吉利海峡"\n',
        encoding="utf-8",
    )
    (game / "map" / "adjacency_rules.txt").write_text(ADJ_RULES, encoding="utf-8")
    return game


def test_strait_rules_and_blockade_detection(tmp_path):
    game = _make_game(tmp_path)
    atlas = WorldAtlas(game)
    rules = parse_adjacency_rules(ADJ_RULES)
    assert len(rules) == 3
    provs = parse_provinces("""
    provinces = {
        4135 = { controller = ENG }
        9945 = { controller = ENG }
        12049 = { controller = ENG }
        1155 = { controller = ENG }
        6287 = { controller = DEN }
        6364 = { controller = DEN }
    }
    """)
    own = parse("diplomacy = { active_relations = { ENG = { war = yes } } }")
    rel = parse_own_relations(own, "GER")
    evaluated = evaluate_straits(rules, provs, {"SUEZ_CANAL_BLOCKED"}, "GER", rel, atlas)
    by_name = {item["name"]: item for item in evaluated}
    # Suez disabled by global flag blocks everything
    assert by_name["SUEZ_CANAL"]["status"] == "disabled"
    assert by_name["SUEZ_CANAL"]["perms"]["trade"] is False
    assert "已封锁" in by_name["SUEZ_CANAL"]["summary"]
    # Gibraltar held by war enemy ENG blocks trade & surface navy but allows submarines
    assert by_name["GIBRALTAR_STRAIT"]["status"] == "enemy"
    assert by_name["GIBRALTAR_STRAIT"]["perms"]["trade"] is False
    assert by_name["GIBRALTAR_STRAIT"]["perms"]["navy"] is False
    assert by_name["GIBRALTAR_STRAIT"]["perms"]["submarine"] is True
    assert "直布罗陀海峡" in by_name["GIBRALTAR_STRAIT"]["summary"]
    assert "禁贸易" in by_name["GIBRALTAR_STRAIT"]["summary"]
    assert "ENG" in by_name["GIBRALTAR_STRAIT"]["summary"]
    # Danish Belts neutral allows trade
    assert by_name["DANISH_BELTS_STRAIT"]["status"] == "neutral"
    assert by_name["DANISH_BELTS_STRAIT"]["perms"]["trade"] is True
    # Blocked straits are ordered before open ones
    assert evaluated[0]["blocked"] is True and evaluated[-1]["blocked"] is False


def test_contested_strait_blocks_trade(tmp_path):
    game = _make_game(tmp_path)
    atlas = WorldAtlas(game)
    provs = parse_provinces("provinces = { 4135 = { controller = GER } 9945 = { controller = ENG } }")
    rel = {"wars": {"ENG"}, "allies": set()}
    evaluated = evaluate_straits(atlas.strait_rules(), provs, set(), "GER", rel, atlas)
    gib = next(item for item in evaluated if item["name"] == "GIBRALTAR_STRAIT")
    assert gib["status"] == "contested"
    assert gib["perms"]["trade"] is False


def test_atlas_aliases_and_state_resolution(tmp_path):
    game = _make_game(tmp_path)
    atlas = WorldAtlas(game)
    assert atlas.country_name("ENG") == "联合王国"
    assert atlas.resolve_mentioned_tags("现在应该早战荷兰吗，英国会不会介入") == ["HOL", "ENG"]
    assert atlas.resolve_mentioned_tags("德三和马来亚对比") == ["GER", "MAL"]
    assert atlas.resolve_mentioned_tags("看看ENG", known_tags={"ENG", "GER"}) == ["ENG"]
    assert atlas.resolve_mentioned_states("新加坡现在谁控制") == [336]


def test_world_meta_states_and_foreign_summary(tmp_path):
    game = _make_game(tmp_path)
    atlas = WorldAtlas(game)
    meta = parse_world_meta("""
        date = "1940.5.12.1"
        speed = 3
        difficulty = 2
        threat = { threat = 0.72 }
        flags = { SUEZ_CANAL_BLOCKED = 1 }
        factions = { faction = { name = "Allies" leader = ENG members = { ENG FRA } } }
        country_tags = { GER ENG FRA MAL }
    """)
    assert meta["game_date"] == "1940.05.12"
    assert meta["game_year"] == 1940
    assert meta["threat_pct"] == 72.0
    assert "SUEZ_CANAL_BLOCKED" in meta["global_flags"]
    assert meta["factions"][0]["members"] == ["ENG", "FRA"]

    states, agg = parse_states("""
    states = {
        336 = { owner = MAL controller = MAL resources = { rubber = 300 } buildings = { industrial_complex = { level = 2 } } }
        64 = { owner = GER controller = GER buildings = { arms_factory = { level = 12 } industrial_complex = { level = 8 } } }
        118 = { owner = ENG controller = ENG buildings = { dockyard = { level = 5 } } }
    }
    """)
    assert states[336]["resources"] == {"rubber": 300}
    assert agg["GER"]["mil"] == 12 and agg["GER"]["civ"] == 8
    assert agg["MAL"]["resources"]["rubber"] == 300

    rel = {"wars": {"ENG"}, "allies": set(), "embargoes": {"ENG"}, "wargoals": set(), "puppets": set(), "trades": {}}
    line = summarize_foreign_country(
        "ENG",
        """
        politics = { ruling_party = democratic political_power = 120 ideas = { war_economy } }
        units = { division = { name = "secret_div" } division = {} }
        num_ships = 180 convoys = 900 manpower = 450000 stability = 0.8 war_support = 0.65
        fuel_status = { fuel = 40 max_fuel = 100 }
        at_war = yes focus = { current = ENG_test }
        """,
        atlas,
        agg,
        rel,
        focus_names={"ENG_test": "皇家海军扩建"},
    )
    assert "联合王国(ENG)" in line
    assert "敌对" in line and "禁运" in line
    assert "2师" in line and "舰180" in line and "运900" in line
    assert "secret_div" not in line
    assert "皇家海军扩建" in line


def test_world_intel_collect_cache_and_reset(tmp_path):
    game = _make_game(tmp_path)
    atlas = WorldAtlas(game)
    calls = []
    now = [0.0]

    def probe(cmd, *args):
        calls.append((cmd,) + args)
        if cmd == "world.meta":
            return (
                '1.0\x1fdate="1940.6.1.1" threat={threat=0.8} flags={SUEZ_CANAL_BLOCKED=1} '
                'country_tags={GER ENG MAL INS}'
            )
        if cmd == "provinces":
            return "1.0\x1fprovinces={ 4135={controller=ENG} 9945={controller=ENG} 12049={controller=ENG} }"
        if cmd == "states":
            return (
                "1.0\x1fstates={ 336={owner=MAL controller=MAL resources={rubber=240} "
                "buildings={industrial_complex={level=1}}} "
                "64={owner=GER controller=GER buildings={arms_factory={level=20}}} }"
            )
        if cmd == "country.any":
            return "1.0\x1fpolitics={ruling_party=democratic political_power=50} units={division={}} num_ships=150 convoys=800 at_war=yes"
        if cmd == "world.section":
            if args[0] == "combat":
                return "1.0\x1fcombat={ combat={ attacker=GER defender=ENG } }"
            return f"1.0\x1f{args[0]}={{}}"
        return ""

    intel = WorldIntel(probe, atlas, clock=lambda: now[0])
    own = parse("diplomacy={ active_relations={ ENG={ war=yes } } }")
    data = intel.collect("为什么我买不到橡胶，战斗怎么样", "GER", own, {"tag": "GER", "convoys": 120})
    assert data["game_date"] == "1940.06.01"
    assert data["game_year"] == 1940
    assert any("直布罗陀海峡" in s and "禁贸易" in s for s in data["strait_status"])
    assert any("苏伊士运河" in s and "已封锁" in s for s in data["strait_status"])
    assert any("联合王国(ENG)" in s for s in data["foreign_countries"])
    assert any("橡胶主产控制" in s and "MAL" in s for s in data["region_intel"])
    assert any("全局进行中战斗" in s for s in data["world_mechanics"])

    # Within TTL, repeated collect reuses cache.
    first_count = len(calls)
    now[0] = 2.0
    intel.collect("为什么我买不到橡胶", "GER", own, {"tag": "GER", "convoys": 120})
    assert len(calls) == first_count

    # Reset clears cache and re-fetches.
    intel.reset()
    intel.collect("为什么我买不到橡胶", "GER", own, {"tag": "GER", "convoys": 120})
    assert len(calls) > first_count


def test_parse_120_equipments_templates_and_air_bases(tmp_path):
    game = _make_game(tmp_path)
    atlas = WorldAtlas(game)
    eq_map = parse_global_equipments(
        'equipments = { convoy_1 = { id = { id = 1 type = 70 } creator = "GER" } '
        'infantry_equipment_0 = { id = { id = 3 type = 70 } creator = "GER" } }'
    )
    assert eq_map[(70, 1)] == "convoy_1"
    assert eq_map[(70, 3)] == "infantry_equipment_0"

    tpl_map = parse_global_templates(
        'division_templates = { '
        'division_template = { id = { id = 444 type = 52 } name = "Inf" country = "GER" '
        'regiments = { infantry = { x = 0 y = 0 } infantry = { x = 0 y = 1 } } '
        'support = { engineer = { x = 0 y = 0 } } } '
        'division_template = { id = { id = 1 type = 52 } name = "Enemy" country = "ENG" '
        'regiments = { infantry = { x = 0 y = 0 } } } }',
        "GER",
    )
    assert (52, 444) in tpl_map
    assert (52, 1) not in tpl_map
    regs, sup, _ = tpl_map[(52, 444)]
    assert regs["infantry"] == 2 and sup["engineer"] == 1

    air_lines = parse_global_air(
        'strategic_air = { air_base = { state = 64 capacity = 200 countries = { country = "GER" } level = 1 } }',
        atlas, player="GER",
    )
    assert any("1处(容量200)" in line for line in air_lines)


def test_war_comparison_and_proactive_monitor_alerts(tmp_path):
    game = _make_game(tmp_path)
    atlas = WorldAtlas(game)
    own_text = (
        'at_war = no convoys = 100 num_ships = 30 '
        'diplomacy = { active_relations = { HOL = { embargo = yes } } } '
        'incoming_diplomatic_action = { act = { from = "ENG" type = "justify_wargoal" } } '
        'occupation_status = { occupation = { POL = { resistance = 62 } } }'
    )
    own_block = parse(own_text)
    eng_text = 'units = { division = { } division = { } } num_ships = 80 convoys = 300'
    hol_text = 'units = { division = { } } num_ships = 12 convoys = 50'

    def fake_probe(cmd, *args):
        if cmd == "world.meta":
            return '0.5\x1fdate="1938.03.01" country_tags={ GER HOL ENG } factions={ faction={ name="同盟国" leader="ENG" members={ ENG HOL } } }'
        if cmd == "provinces":
            return '0.5\x1fprovinces={ 4135={ controller=ENG } 9945={ controller=ENG } }'
        if cmd == "states":
            return (
                '0.5\x1fstates={ '
                '64={ owner=GER controller=GER buildings={ industrial_complex={ level=20 } arms_factory={ level=25 } dockyard={ level=10 } } } '
                '118={ owner=ENG controller=ENG buildings={ industrial_complex={ level=30 } arms_factory={ level=20 } dockyard={ level=30 } } } '
                '336={ owner=HOL controller=HOL buildings={ industrial_complex={ level=5 } arms_factory={ level=3 } dockyard={ level=2 } } } '
                '}'
            )
        if cmd == "country.any":
            return "0.5\x1f" + (eng_text if args[0] == "ENG" else hol_text)
        return ""

    t = [0.0]
    intel = WorldIntel(fake_probe, atlas, clock=lambda: t[0])
    own_facts = {"divisions": 40, "active_mil": 15, "active_docks": 5, "convoys": 100, "num_ships": 30,
                 "equipment_deficit": 500, "fuel_pct": 25, "resource_shortage": {"rubber": 4}}
    data = intel.collect("现在能打荷兰吗", "GER", own_block, own_facts)
    cmp_lines = data.get("war_comparison", [])
    assert any("师数对比" in s and "荷兰" in s for s in cmp_lines)
    assert any("同盟国" in s for s in cmp_lines)
    assert any("燃料仅25%" in s for s in cmp_lines)

    alerts = intel.monitor_alerts("GER", own_block, own_facts)
    bodies = [body for _, body in alerts]
    assert any("禁运" in b for b in bodies)
    assert any("邻国异动" in b for b in bodies)
    assert any("闲置产能" in b for b in bodies)
    assert any("高抵抗" in b for b in bodies)

    # Second tick with sharp convoy plunge and deficit jump
    t[0] = 5.0
    own_facts2 = dict(own_facts, convoys=50, equipment_deficit=3000)
    alerts2 = intel.monitor_alerts("GER", own_block, own_facts2)
    bodies2 = [body for _, body in alerts2]
    assert any("运输船骤降" in b for b in bodies2)
    assert any("装备缺口骤增" in b for b in bodies2)
