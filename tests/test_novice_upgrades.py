"""Comprehensive unit & integration tests for the 5 beginner-experience upgrades."""

import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
MOD_SRC = (
    ROOT / "payload" / "mod" / "ai_advisor"
    if (ROOT / "payload" / "mod" / "ai_advisor").is_dir()
    else ROOT / "mod" / "ai_advisor"
)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "probe") not in sys.path:
    sys.path.insert(0, str(ROOT / "probe"))

import modinstall
from advisor import aar, answer, capture, combat_diag, designer, desktop, facts, health, novice, observation, opener, providers, settings, win32, world
from advisor.copilot.clausewitz import parse


class FakeVault:
    def __init__(self):
        self.data = {}

    def read(self, target):
        return self.data.get(target, "")

    def write(self, target, value):
        self.data[target] = value

    def delete(self, target):
        self.data.pop(target, None)


class FakeControls:
    def __init__(self):
        self.texts = {}
        self.checks = {}
        self.combos = {}
        self.combo_idx = {}
        self.shown = {}
        self.enabled = {}
        self.invalidated = []
        self.asks = []
        self.infos = []
        self.ask_reply = False
        self.opened_folders = []
        self.ended = False

    def set_text(self, item, text):
        self.texts[item] = text

    def get_text(self, item):
        return self.texts.get(item, "")

    def set_check(self, item, value):
        self.checks[item] = bool(value)

    def is_checked(self, item):
        return bool(self.checks.get(item, False))

    def show(self, item, value):
        self.shown[item] = bool(value)

    def enable(self, item, value):
        self.enabled[item] = bool(value)

    def combo_reset(self, item):
        self.combos[item] = []

    def combo_add(self, item, text):
        self.combos.setdefault(item, []).append(text)

    def combo_select(self, item, index):
        self.combo_idx[item] = index

    def combo_index(self, item):
        return self.combo_idx.get(item, -1)

    def ask(self, text, default_no=True):
        self.asks.append(text)
        return self.ask_reply

    def info(self, text):
        self.infos.append(text)

    def invalidate(self, item):
        self.invalidated.append(item)

    def open_folder(self, path):
        self.opened_folders.append(path)

    def browse(self):
        return None

    def end(self):
        self.ended = True


class TestProvidersAndSettings(unittest.TestCase):
    def test_provider_guides_populated(self):
        for pid, preset in providers.PRESETS.items():
            text = providers.guide_text(pid)
            self.assertIn(preset.label, text)
            self.assertTrue(preset.guide_steps)
            if pid != "custom":
                self.assertTrue(preset.console_url.startswith("https://"))

    def test_settings_novice_mode_and_panel_size_persist(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = settings.Store(Path(tmp) / "settings.json", vault=FakeVault())
            self.assertTrue(store.novice_mode_enabled())
            self.assertEqual(store.panel_size(), "standard")
            store.set_novice_mode(False)
            store.set_panel_size("large")
            self.assertFalse(store.novice_mode_enabled())
            self.assertEqual(store.panel_size(), "large")
            store.clear()
            self.assertTrue(store.novice_mode_enabled())
            self.assertEqual(store.panel_size(), "standard")

    def test_answer_compact_panel_cells(self):
        self.assertEqual(answer.cells_for_panel("compact"), 38)
        self.assertEqual(answer.cells_for_panel("standard"), 44)
        self.assertEqual(answer.cells_for_panel("large"), 58)
        long_text = "测试" * 28
        wrapped_small = answer.compact([("army", long_text)], max_cells=answer.cells_for_panel("compact"))
        wrapped_large = answer.compact([("army", long_text)], max_cells=answer.cells_for_panel("large"))
        self.assertGreater(len(wrapped_small), len(wrapped_large))

    def test_capture_input_click_bounds_per_panel_size(self):
        for size, (min_h, x0, x1, y0_off, y1_off) in capture.PANEL_INPUT_BOUNDS.items():
            cap = capture.Capture(1, r"C:\HOI4\hoi4.exe", panel_size=size)
            cap.frame = capture.Frame(b"", 10, 10, cap, 1, 999.0, client_height=1080)
            class _FakeBackend:
                def cursor(self, hwnd):
                    return (x0 + 5, 1080 - y0_off + 2)
            cap.backend = _FakeBackend()
            self.assertTrue(cap._input_click(1), f"panel size {size} should accept input click")


class TestModinstallPanelSize(unittest.TestCase):
    def test_render_panel_gui_tiers(self):
        src = (MOD_SRC / "interface" / "ai_advisor.gui").read_bytes()
        self.assertEqual(modinstall.render_panel_gui(src, "standard"), src)
        compact_txt = modinstall.render_panel_gui(src, "compact").decode("utf-8")
        large_txt = modinstall.render_panel_gui(src, "large").decode("utf-8")
        self.assertIn("size = { width = 380 height = 456 }", compact_txt)
        self.assertIn("size = { width = 540 height = 640 }", large_txt)
        self.assertIn('name = "ai_advisor_input"', compact_txt)
        self.assertIn('name = "ai_advisor_input"', large_txt)

    def test_apply_panel_size_and_inspect(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            base = t / "base"
            shutil.copytree(MOD_SRC, base / "payload" / "mod" / "ai_advisor")
            user = t / "user"
            game = t / "game"
            user.mkdir()
            game.mkdir()
            (game / modinstall.GAME_EXE).write_bytes(b"fake")
            res = modinstall.perform("mod-only", base, user, game, _checked=True, panel_size="standard")
            self.assertEqual(res.code, 0)
            upd = modinstall.apply_panel_size(base, user, "large", _checked=True)
            self.assertEqual(upd.code, 0)
            gui_now = (user / "mod" / "ai_advisor" / "interface" / "ai_advisor.gui").read_text(encoding="utf-8")
            self.assertIn("size = { width = 540 height = 640 }", gui_now)
            # Re-applying same size is a no-op
            same = modinstall.apply_panel_size(base, user, "large", _checked=True)
            self.assertEqual(same.code, 0)
            self.assertIn("已是最新", same.lines[0])


class TestNoviceMode(unittest.TestCase):
    def test_toggle_and_glossary_and_nav(self):
        self.assertTrue(novice.toggle_novice_command("开启新手模式"))
        self.assertFalse(novice.toggle_novice_command("关闭新手模式"))
        self.assertFalse(novice.toggle_novice_command("老手模式"))
        self.assertIsNone(novice.toggle_novice_command("为什么打不动"))
        reply = novice.answer_novice("组织度是什么")
        self.assertIsNotNone(reply)
        self.assertIn("组织度", reply[0][0][1])
        nav = novice.answer_novice("界面导航")
        self.assertIsNotNone(nav)
        self.assertIn("F4", nav[0][-1][1])
        hints = novice.ui_hints_for("补给不够", {"idle_research": 1})
        self.assertTrue(any("F4" in h for h in hints))
        self.assertTrue(any("W" in h for h in hints))

    def test_messages_injects_novice_system(self):
        msgs_on = facts.messages("怎么办", {"tag": "GER"}, [], novice_mode=True)
        msgs_off = facts.messages("怎么办", {"tag": "GER"}, [], novice_mode=False)
        self.assertIn("新手白话模式已开启", msgs_on[0]["content"])
        self.assertNotIn("新手白话模式已开启", msgs_off[0]["content"])


class TestDesignerBlueprints(unittest.TestCase):
    def test_extract_techs_and_templates(self):
        block = parse("""
            owner=GER
            technology={
                owner=GER
                technologies={
                    basic_small_airframe=1
                    improved_small_airframe=1
                    aa_hmg=1
                    engines_3=1
                    survivability_studies=1
                    basic_medium_tank_chassis=1
                    artillery1=1
                    radio=1
                    tech_engineers=1
                    interwar_artillery=1
                    interwar_antiair=1
                    basic_ship_hull_submarine=1
                    basic_submarine_snorkel=1
                    basic_ship_hull_light=1
                    sonar=1
                    basic_depth_charges=1
                }
            }
        """)
        techs = designer.extract_researched_techs(block, "GER")
        self.assertIn("improved_small_airframe", techs)
        self.assertIn("aa_hmg", techs)
        self.assertIn("basic_medium_tank_chassis", techs)

        for topic, expected in (
            ("fighter", "4×重机枪"),
            ("cas", "对地支援"),
            ("tank", "中型榴弹炮"),
            ("division", "9步(18宽)"),
            ("submarine", "通气管"),
            ("destroyer", "声呐"),
        ):
            lines, sources = designer.recommend_template(topic, techs, {"game_year": 1940})
            joined = " ".join(t for _, t in lines)
            self.assertIn(expected, joined, f"topic={topic} missing {expected}")
            self.assertTrue(sources)

        # Fallback without live techs
        fb_lines, _ = designer.recommend_template("fighter", set(), {"game_year": 1936})
        self.assertTrue(any("基准" in t for _, t in fb_lines))
        self.assertIsNone(designer.designer_topic("第三师的编制呢"))
        self.assertEqual(designer.designer_topic("中坦怎么设计"), "tank")


class TestRedBubbleCombat(unittest.TestCase):
    def test_observation_expanded_and_multi(self):
        for key in ("敌方空中优势", "堑壕", "未能击穿", "缺少补给", "超宽"):
            self.assertIn(key, observation.ACTIONS)
        rows = [
            [observation.Word("敌方空中优势", (0, 0, 50, 12)), observation.Word("-25%", (55, 0, 30, 12))],
            [observation.Word("渡河", (0, 20, 30, 12)), observation.Word("-30%", (35, 20, 30, 12))],
        ]
        found = observation.observe_combat_multi(rows)
        self.assertEqual(found, [("敌方空中优势", -25.0), ("渡河", -30.0)])

    def test_parse_player_combats_and_triage(self):
        class _Atlas:
            def country_name(self, tag):
                return {"SOV": "苏联", "POL": "波兰"}.get(tag, tag)

        raw = """
            combat={
                land_combat={
                    attacker={ country=GER }
                    defender=SOV
                    progress=0.22
                    province=1234
                    river=yes
                    fort=2
                }
                land_combat={
                    attacker=GER
                    defender=POL
                    progress=0.80
                }
            }
        """
        info = world.parse_player_combats(raw, "GER", _Atlas())
        self.assertEqual(info["own"], 2)
        self.assertEqual(info["red_count"], 1)
        self.assertTrue(any("渡河" in d and "要塞2级" in d for d in info["details"]))

        lines, _ = combat_diag.diagnose_red_bubble(
            "红泡诊断",
            {"supply_min_pct": 40, "org_min": 8, "equipment_deficit": 2500, "fuel_pct": 12,
             "army_composition": ["步×9: 20师"]},
            combat_details=info["details"],
        )
        joined = " ".join(t for _, t in lines)
        self.assertIn("红泡主因", joined)
        self.assertIn("F4", joined)
        self.assertIn("停攻", joined)


class TestOpenerAndHealth(unittest.TestCase):
    def test_opener_evaluation(self):
        ev = opener.evaluate_opener("GER", {
            "game_year": 1936, "current": "GER_rhineland", "idle_research": 1,
            "construction_queue": ["民用工厂: 15厂"], "active_mil": 28,
            "resource_shortage": {}, "political_power": 50,
        })
        self.assertEqual(ev["total"], 6)
        self.assertEqual(ev["done"], 5)
        nudge = opener.opener_nudge("GER", {"game_year": 1936, "idle_research": 2, "completed_focus_count": 0})
        self.assertIsNotNone(nudge)
        self.assertIn("W", nudge[1])

    def test_health_playset_sqlite_and_ironman(self):
        with tempfile.TemporaryDirectory() as tmp:
            u = Path(tmp)
            # dlc_load.json enabled + ironman=0
            (u / "dlc_load.json").write_text(json.dumps({"enabled_mods": ["mod/ai_advisor.mod"]}), encoding="utf-8")
            (u / "gameplaysettings.txt").write_text("gameplaysettings={\n\tironman=0\n}\n", encoding="utf-8")
            self.assertEqual(health.check_playset(u).level, "green")
            self.assertEqual(health.check_ironman(u).level, "green")

            # sqlite active playset WITHOUT advisor and NO dlc_load
            u2 = Path(tmp) / "u2"
            u2.mkdir()
            db = u2 / "launcher-v2.sqlite"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE playsets (id TEXT, name TEXT, isActive INTEGER)")
            con.execute("CREATE TABLE mods (id TEXT, gameRegistryId TEXT, dirPath TEXT, displayName TEXT)")
            con.execute("CREATE TABLE playsets_mods (playsetId TEXT, modId TEXT, enabled INTEGER)")
            con.execute("INSERT INTO playsets VALUES ('p1', '新手播放集', 1)")
            con.execute("INSERT INTO mods VALUES ('m1', 'mod/ai_advisor.mod', '', '随军参谋')")
            con.execute("INSERT INTO playsets_mods VALUES ('p1', 'm1', 0)")
            con.commit()
            con.close()
            (u2 / "gameplaysettings.txt").write_text("gameplaysettings={\n\tironman=1\n}\n", encoding="utf-8")
            self.assertEqual(health.check_playset(u2).level, "red")
            self.assertEqual(health.check_ironman(u2).level, "red")

            report = health.run_health_check(
                ROOT, u2, None, desktop.Installation("start", "已是最新版本"),
                None, False,
            )
            self.assertEqual(report["counts"]["red"], 2)
            self.assertIn("红灯", health.format_cli_report(report))


class TestAARExport(unittest.TestCase):
    def test_recorder_sanitizes_and_exports(self):
        rec = aar.CampaignRecorder()
        rec.observe("GER", "德国", {"game_date": "1936.01.01", "divisions": 30, "active_mil": 28, "fuel_pct": 80})
        rec.observe("GER", "德国", {"game_date": "1939.09.01", "at_war": True, "divisions": 90, "active_mil": 65, "fuel_pct": 45},
                    alerts=[("fuel", "燃料紧张")])
        rec.record_round("秘密 sk-1234567890abcdef", ["§Y结论：§!一切正常", "泄露 sk-secretvalue123"], secret_key="sk-secretvalue123")
        md = rec.render_markdown(leaks=["检查补给"], checklist=["[已完成]36开局"], opener_summary="进度6/6")
        self.assertIn("德国 (GER)", md)
        self.assertIn("+60", md)
        self.assertNotIn("sk-1234567890abcdef", md)
        self.assertNotIn("sk-secretvalue123", md)
        with tempfile.TemporaryDirectory() as tmp:
            dest = aar.export_markdown(md, tag="GER", out_dir=Path(tmp))
            self.assertTrue(dest.is_file())
            self.assertTrue(dest.name.startswith("AAR_GER_"))
            self.assertIn("随军参谋战后复盘报告", dest.read_text(encoding="utf-8"))


class TestDashboardIntegration(unittest.TestCase):
    def test_dashboard_controls_health_guide_and_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = settings.Store(Path(tmp) / "settings.json", vault=FakeVault())
            c = FakeControls()
            dash = win32.Dashboard(c, store, ROOT, spawn=lambda fn: fn())
            dash.init()
            # Toggle novice mode
            c.set_check(win32.IDS["NOVICE_MODE"], False)
            dash.on_command(win32.IDS["NOVICE_MODE"], win32.BN_CLICKED)
            self.assertFalse(store.novice_mode_enabled())
            # Change panel size
            dash.user = None
            c.combo_select(win32.IDS["PANEL_SIZE"], 2)
            dash.on_command(win32.IDS["PANEL_SIZE"], win32.CBN_SELCHANGE)
            self.assertEqual(store.panel_size(), "large")
            # Health refresh populates traffic-light colors
            dash.installation = desktop.Installation("start", "已是最新版本")
            dash.refresh_health()
            self.assertIn(win32.IDS["HEALTH_SUMMARY"], dash.health_colors)
            self.assertTrue(c.get_text(win32.IDS["HEALTH_SUMMARY"]).startswith("开局体检："))
            # API guide dialog
            dash.show("models")
            with mock.patch("advisor.win32.webbrowser.open") as wb:
                c.ask_reply = True
                dash.on_command(win32.IDS["M_API_GUIDE"], win32.BN_CLICKED)
                self.assertTrue(c.asks)
                wb.assert_called_once()
            # Export AAR from chat tab
            dash.show("chat")
            dash.chat_text = "你：1936开局\r\n结论：先选国策"
            with tempfile.TemporaryDirectory() as out_tmp, mock.patch(
                "advisor.aar.default_export_dir", return_value=Path(out_tmp)
            ):
                dash.on_command(win32.IDS["CHAT_EXPORT"], win32.BN_CLICKED)
                self.assertIn("已导出：", c.get_text(win32.IDS["CHAT_INFO"]))
                self.assertTrue(list(Path(out_tmp).glob("*.md")))


class TestRuntimeSessionIntegration(unittest.TestCase):
    def test_session_novice_designer_red_bubble_opener_and_aar(self):
        from advisor import runtime
        from advisor.coach import Coach

        class _FakeClient:
            def __init__(self, country_text):
                self.country_text = country_text
                self.loc = {}

            def call(self, cmd, *args):
                if cmd == "status":
                    return json.dumps({
                        "plugin": runtime.PLUGIN_VERSION, "supported": True, "pid": 1234,
                        "exe": r"C:\HOI4\hoi4.exe", "present": True, "present_count": 10,
                        "modules": {"text": True, "box": True},
                    })
                if cmd == "player":
                    return "GER"
                if cmd == "country":
                    return "ok\x1f" + self.country_text
                if cmd == "loc.hex":
                    if args[0] == runtime.KEY_ENCODING:
                        return "补给测试".encode("utf-8").hex()
                    return "A£B§C\\nD".encode("utf-8").hex()
                if cmd == "loc.set":
                    self.loc[args[0]] = args[1]
                    return "ok"
                if cmd == "event.get":
                    return ""
                return ""

        country_txt = """
            owner=GER
            tag=GER
            date=1936.01.01
            political_power=50
            technology={
                owner=GER
                technologies={
                    basic_small_airframe=1
                    aa_hmg=1
                    engines_2=1
                    basic_medium_tank_chassis=1
                    artillery1=1
                    tech_engineers=1
                }
                slots={
                    owner=GER
                    empty={ owner=GER }
                }
            }
            units={
                owner=GER
                division={ owner=GER organisation=9 army_current_supply_ratio=0.4 max_supply=1.0 }
            }
            production={
                owner=GER
                military_lines={ owner=GER active_factories=10 requested_factories=12 }
            }
        """
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            glog = t / "logs" / "game.log"
            glog.parent.mkdir(parents=True)
            glog.write_bytes(b"Launching SINGLEPLAYER-game\n")
            store = settings.Store(t / "settings.json", vault=FakeVault())
            coach = Coach(store)
            client = _FakeClient(country_txt)
            aar_events = []
            sess = runtime.Session(client, coach, None, glog, on_aar=aar_events.append)
            self.assertTrue(sess.connect(json.loads(client.call("status"))))

            for q, must_contain in (
                ("关闭新手模式", "老手精简模式"),
                ("开启新手模式", "新手白话模式"),
                ("组织度是什么", "绿条"),
                ("战斗机怎么设计", "重机枪"),
                ("红泡诊断", "红泡主因"),
                ("1936开局", "1936开局陪跑"),
            ):
                sess._handle(q)
                latest = sess.history[0][1]
                joined = " ".join(latest)
                self.assertIn(must_contain, joined, f"q={q} got={joined}")

            with tempfile.TemporaryDirectory() as out_tmp, mock.patch(
                "advisor.aar.default_export_dir", return_value=Path(out_tmp)
            ):
                sess._handle("导出复盘")
                joined = " ".join(sess.history[0][1])
                self.assertIn("已导出", joined)
                exported = list(Path(out_tmp).glob("AAR_GER_*.md"))
                self.assertEqual(len(exported), 1)
                report_md = exported[0].read_text(encoding="utf-8")
                self.assertIn("随军参谋战后复盘报告 · GER", report_md)
                self.assertNotIn("[已隐藏路径或凭据]", report_md)
                self.assertIn("分散工业", report_md)
            self.assertTrue(any("随军参谋战后复盘报告" in ev for ev in aar_events))


if __name__ == "__main__":
    unittest.main()
