"""Local rules only: the trees, conditions and translations here are invented."""

import pytest

from advisor.facts import snapshot
from advisor.focus import FocusIndex


def rules(game, script, names=""):
    focuses = game / "common/national_focus"
    chinese = game / "localisation/simp_chinese"
    focuses.mkdir(parents=True)
    chinese.mkdir(parents=True)
    (focuses / "test.txt").write_text(script, encoding="utf-8-sig")
    (chinese / "test.yml").write_text("l_simp_chinese:\n" + names, encoding="utf-8-sig")


def reply(index, question, **facts):
    lines = index.answer(question, {"tag": "GER", "completed": [], **facts})
    assert 1 <= len(lines) <= 4
    for icon, text in lines:
        assert icon in {"focus", "army", "political_power"}
        assert 0 < len(text) <= 22
        assert not set(text) & set('$[]§£@"\\\n\r')
    return "\n".join(text for _, text in lines)


def test_conversation_or_and_base_days_and_progress(tmp_path):
    index = FocusIndex(tmp_path)  # Must not read the game before a question.
    rules(tmp_path, """
        @short = 3
        focus_tree = {
            focus = { id = GER_slow cost = 5 }
            focus = { id = GER_fast cost = @short }
            focus = { id = GER_extra cost = 2 }
            focus = { id = GER_anschluss cost = 10
                prerequisite = { focus = GER_slow focus = GER_fast }
                prerequisite = { focus = GER_extra }
            }
        }
    """, """
        GER_fast:0 "捷径"
        GER_slow: "长路"
        GER_extra:0 "准备"
        GER_anschluss: "德奥合并" # trailing comment
    """)
    assert index.answer("为什么打不动？", {"tag": "GER"}) == []
    assert index.answer("准备进攻，补给够吗？", {"tag": "GER"}) == []
    text = reply(index, "我想走德奥合并")
    assert "3项" in text and "105天" in text and "基础" in text
    assert "捷径" in text or "准备" in text
    assert "长路" not in text
    (tmp_path / "common/national_focus/test.txt").unlink()  # Cached, not the answer.
    text = reply(index, "GER_anschluss", completed=["GER_extra"], current="GER_slow", progress=19)
    assert "长路" in text and "2项" in text and "86天" in text
    text = reply(index, "德奥合并", completed=["GER_slow", "GER_extra"])
    assert "德奥合并" in text and "1项" in text and "70天" in text
    assert "已完成" in reply(index, "德奥合并", completed=["GER_anschluss"])
    assert "捷径" in reply(index, "现在什么国策？", current="GER_fast")
    assert "没有进行中" in reply(index, "现在什么国策？", current=None)
    assert index.answer("德国开局国策怎么走", {"tag": "GER", "completed": []}) == []


def test_shared_focus_cross_file_and_non_greedy_shortcut(tmp_path):
    rules(tmp_path, """
        focus_tree = {
            country = { base = 0 modifier = { add = 10 original_tag = GER } }
            shared_focus = shared_root
            focus = { id = separate cost = 4 }
            focus = { id = end_point cost = 1
                prerequisite = { focus = separate focus = shared_left }
                prerequisite = { focus = shared_right }
            }
        }
    """, """
        shared_root:0 "共同起点"
        shared_left:0 "左路"
        shared_right: "右路"
        end_point: "终点"
    """)
    (tmp_path / "common/national_focus/shared.txt").write_text("""
        shared_focus = { id = shared_root cost = 5 }
        shared_focus = { id = shared_left cost = 1 prerequisite = { focus = shared_root } }
        shared_focus = { id = shared_right cost = 2 prerequisite = { focus = shared_root } }
    """)
    index = FocusIndex(tmp_path)
    # Left costs more than separate in isolation, but root is already needed on the right.
    text = reply(index, "终点")
    assert "共同起点" in text and "4项" in text and "63天" in text
    assert "42天" in reply(index, "左路")
    assert "28天" in reply(index, "终点", completed=["shared_root"])


def test_exclusions_both_directions_and_across_routes(tmp_path):
    rules(tmp_path, """
        focus_tree = {
            focus = { id = GER_old cost = 1 mutually_exclusive = { focus = GER_cheap } }
            focus = { id = GER_cheap cost = 1 }
            focus = { id = GER_other cost = 3 }
            focus = { id = GER_final cost = 1
                prerequisite = { focus = GER_cheap focus = GER_other }
                prerequisite = { focus = GER_old }
            }
            focus = { id = GER_dead cost = 1
                prerequisite = { focus = GER_cheap }
                prerequisite = { focus = GER_old }
            }
        }
    """, ' GER_other: "备选路线"\n')
    index = FocusIndex(tmp_path)
    assert "35天" in reply(index, "GER_final")
    text = reply(index, "GER_final", completed=["GER_old"])
    assert "备选路线" in text and "28天" in text
    for target, done in [("GER_dead", []), ("GER_old", ["GER_cheap"]), ("GER_cheap", ["GER_old"])]:
        text = reply(index, target, completed=done)
        assert "互斥" in text and "天" not in text


def test_availability_comparisons_and_unknowns(tmp_path):
    rules(tmp_path, """
        focus_tree = {
            focus = { id = GER_start cost = 1 available = { has_political_power > 100 } }
            focus = { id = GER_end cost = 1 prerequisite = { focus = GER_start }
                available = { OR = { always = yes has_war = no } }
            }
            focus = { id = GER_locked cost = 1 available = { always = no } }
            focus = { id = GER_alt cost = 1
                prerequisite = { focus = GER_locked focus = GER_end }
            }
            focus = { id = GER_gate cost = 1 available = { has_completed_focus = GER_start } }
            focus = { id = GER_army cost = 1 available = { num_divisions >= 10 has_manpower < 500 } }
            focus = { id = GER_base cost = 1 available = { has_war_support > 0.5 has_stability > 0.3 } }
        }
    """, ' GER_start:0 "起点"\n')
    index = FocusIndex(tmp_path)
    text = reply(index, "GER_end", political_power=100)
    assert "政治" in text and ">100" in text and "未满足" in text
    assert "未知" in text and "可选" not in text and "14天" in text
    assert "未满足" not in reply(index, "GER_start", political_power=101)
    assert "未知" in reply(index, "GER_start")
    assert "未满足" in reply(index, "GER_locked")
    assert "21天" in reply(index, "GER_alt", political_power=101)
    assert "起点" in reply(index, "GER_gate")
    assert "未满足" not in reply(index, "GER_gate", completed=["GER_start"])
    assert "人力" in reply(index, "GER_army", divisions=10, manpower=500)
    assert "师" in reply(index, "GER_army", divisions=9, manpower=499)
    # Base percentages are not the current, modified values.
    assert "未知" in reply(index, "GER_base", war_support_pct=70, stability_pct=80)
    text = reply(index, "GER_gate", completed=None)
    assert "未知" in text and "可选" not in text and "未满足" not in text
    assert any("未知" in text for _, text in index.answer("GER_start", {"tag": "GER"}))


def test_localisation_ambiguity_and_foreign_or_unknown_tree(tmp_path):
    rules(tmp_path, """
        focus_tree = { focus = { id = ENG_start cost = 9 } }
        focus_tree = {
            focus = { id = GER_start cost = 1 }
            focus = { id = GER_a cost = 3 }
            focus = { id = GER_b cost = 4 }
        }
        focus_tree = { focus = { id = unassigned cost = 9 } }
        focus_tree = { country = { modifier = { tag = ENG } } focus = { id = outsider cost = 9 } }
    """, """
        ENG_start: "同名国策"
        GER_start: "同名国策"
        GER_a: "重复名称"
        GER_b: "重复名称"
        unassigned: "归属不明"
        outsider: "他国国策"
    """)
    index = FocusIndex(tmp_path)
    assert "7天" in reply(index, "同名国策")
    assert "63天" in reply(index, "同名国策", tag="ENG")
    for target in ["ENG_start", "他国国策", "归属不明", "重复名称"]:
        assert "天" not in reply(index, target)
    assert index.answer("GER_start_extra", {"tag": "GER", "completed": []}) == []
    assert index.answer("军用工厂和船坞现在产什么好", {"tag": "GER", "completed": []}) == []


def test_foreign_four_char_focus_title_never_hijacks_general_question(tmp_path):
    rules(tmp_path, 'focus_tree = { focus = { id = FRA_military_factories cost = 10 } }',
          'FRA_military_factories:0 "军用工厂"\n')
    index = FocusIndex(tmp_path)
    assert index.answer("军用工厂和船坞现在产什么好", {"tag": "GER", "completed": []}) == []
    assert index.navigate("军用工厂和船坞现在产什么好", {"tag": "GER", "completed": []}) == []


@pytest.mark.parametrize("bad", [
    "cost = 3 prerequisite = { focus = GER_missing }",
    "cost = 3 prerequisite = { focus = GER_loop }",
    "cost = @undefined",
])
def test_incomplete_or_cyclic_route_never_guesses(tmp_path, bad):
    rules(tmp_path, f"""
        focus_tree = {{
            focus = {{ id = GER_target {bad} }}
            focus = {{ id = GER_loop cost = 1 prerequisite = {{ focus = GER_target }} }}
        }}
    """)
    assert "天" not in reply(FocusIndex(tmp_path), "GER_target")


def test_candidate_overflow_aborts_instead_of_guessing(tmp_path):
    leaves, groups = [], []
    for i in range(18):
        leaves.append(f"focus = {{ id = GER_a{i} cost = 1 }} focus = {{ id = GER_b{i} cost = 2 }}")
        groups.append(f"prerequisite = {{ focus = GER_a{i} focus = GER_b{i} }}")
    rules(tmp_path, "focus_tree = {" + " ".join(leaves) +
          " focus = { id = GER_end cost = 1 " + " ".join(groups) + " } }")
    assert "天" not in reply(FocusIndex(tmp_path), "GER_end")


def test_never_echo_free_text_or_unsafe_translation(tmp_path):
    rules(tmp_path, "focus_tree = { focus = { id = GER_start cost = 1 } }",
          ' GER_start: "§R[ROOT.GetName]$key$"\n')
    index = FocusIndex(tmp_path)
    assert "未收录的内容" not in reply(index, "现在什么国策", current="未收录的内容")
    assert "无关输入" not in reply(index, "无关输入 GER_start")


def test_prefer_national_title_to_shared_and_respect_id_boundaries(tmp_path):
    rules(tmp_path, """
        shared_focus = { id = together cost = 4 }
        focus_tree = { id = GER_tree shared_focus = together
            focus = { id = GER_own cost = 2 }
        }
    """, ' together: "共同建设"\n GER_own: "共同建设"\n')
    index = FocusIndex(tmp_path)
    assert "14天" in reply(index, "共同建设")
    assert "28天" in reply(index, "together")
    assert index.answer("123GER_own", {"tag": "GER"}) == []


def test_unknown_progress_does_not_hide_failed_gate_or_unknown_script(tmp_path):
    rules(tmp_path, """
        focus_tree = { focus = { id = GER_start cost = 5
            available = { has_army_size = { size > 10 } has_war = no }
        } }
    """)
    text = reply(FocusIndex(tmp_path), "GER_start", current="GER_start", divisions=10)
    assert "进度未知" in text and "条件未知" in text and "未满足" in text and "师" in text


def test_target_hint_uses_only_unconditional_available_requirements(tmp_path):
    rules(tmp_path, """
        focus_tree = {
            focus = { id = GER_prep cost = 2 available = { has_army_manpower = { size > 4321 } } }
            focus = { id = GER_treaty cost = 1 prerequisite = { focus = GER_prep }
                available = {
                    has_war = no is_subject = no
                    IF = { limit = { has_dlc = "Example" } has_army_manpower = { size > 6789 } }
                    ELSE = { has_army_manpower = { size > 9988 } }
                }
            }
            focus = { id = GER_council cost = 1 available = {
                is_subject = no OR = { has_war = no has_army_manpower = { size > 9876 } }
                NOT = { has_war = yes }
            } }
        }
    """, ' GER_prep: "前期筹备"\n')
    index = FocusIndex(tmp_path)
    text = reply(index, "GER_treaty")
    first, days, hint, note = text.splitlines()
    assert "前期筹备" in first and "21天" in days
    assert hint == "需核对：和平且非附属国" and "条件未知" in note
    assert "未满足" not in text and "人力" not in text
    text = reply(index, "GER_council")
    assert text.splitlines()[2] == "需核对：非附属国"
    assert "和平" not in text and "人力" not in text and "未满足" not in text


def test_deployed_army_hint_never_uses_free_manpower_or_displaces_failures(tmp_path):
    rules(tmp_path, """
        focus_tree = {
            focus = { id = GER_prep cost = 1 available = { has_political_power > 10 } }
            focus = { id = GER_muster cost = 1 prerequisite = { focus = GER_prep }
                available = { is_subject = no has_army_manpower = { size > 724999 } }
            }
            focus = { id = GER_hidden cost = 1 available = {
                NOT = { has_army_manpower = { size > 8888 } is_subject = no }
                has_army_manpower = { size > @threshold }
            } }
            focus = { id = GER_locked cost = 1 available = { always = no is_subject = no } }
        }
    """)
    index = FocusIndex(tmp_path)
    for free in (0, 900000):
        text = reply(index, "GER_muster", manpower=free, political_power=11)
        assert text.splitlines()[2] == "需核对：陆军人力>724999"
        assert "条件未知" in text.splitlines()[3] and "未满足" not in text
    text = reply(index, "GER_muster", political_power=10)
    assert "未满足：政治点数>10" in text and "条件未知" in text and "需核对：" not in text
    for key in ("GER_hidden", "GER_locked"):
        assert "需核对：" not in reply(index, key)


def test_resume(tmp_path):
    rules(tmp_path, """focus_tree={ focus={id=GER_z cost=1}
        focus={id=GER_a cost=1 prerequisite={focus=GER_z}
        available={has_army_experience>=10}} }""")
    index = FocusIndex(tmp_path)
    f = {"tag":"GER", "completed":[], "army_experience":9}
    assert "GER_z" in str(index.navigate("GER_a", f))
    assert "陆军经验" in str(index.navigate("具体怎么做", f))
    assert "GER_z" not in str(index.navigate("完整路线", f | {"completed":["GER_z"]}))
    index.reset()
    assert not index.navigate("继续", f)


def test_dependency_order_is_real_not_lexical_or_set_order(tmp_path):
    chain = "".join(f"focus={{id=GER_{c} cost=1 prerequisite={{focus=GER_{nxt}}}}} "
                    for c, nxt in zip("fedcb", "edcba"))
    rules(tmp_path, "focus_tree={ focus={id=GER_a cost=1} " + chain + "}",
          "\n".join(f'GER_{c}:0 "{n}"' for c, n in zip("abcdef", "甲乙丙丁戊己")))
    index = FocusIndex(tmp_path)
    f = {"tag": "GER", "completed": []}
    index.navigate("GER_f", f)
    page1 = " ".join(text for _, text in index.navigate("完整路线", f))
    page2 = " ".join(text for _, text in index.navigate("继续", f))
    names = page1 + " " + page2
    assert names.index("甲") < names.index("乙") < names.index("丙") < names.index("丁") < names.index("戊") < names.index("己")
    assert "路线已列完" in " ".join(text for _, text in index.navigate("继续", f))


def test_progress_change_keeps_the_page_cursor(tmp_path):
    rules(tmp_path, "focus_tree={ focus={id=GER_a cost=4} focus={id=GER_b cost=4 prerequisite={focus=GER_a}} "
                    "focus={id=GER_c cost=4 prerequisite={focus=GER_b}} "
                    "focus={id=GER_d cost=4 prerequisite={focus=GER_c}} }")
    index = FocusIndex(tmp_path)
    f = {"tag": "GER", "completed": [], "current": "GER_a", "progress": 1}
    index.navigate("GER_d", f)
    index.navigate("完整路线", f)
    more = " ".join(text for _, text in index.navigate("继续", f | {"progress": 3}))
    assert "GER_d" in more and "路线已列完" not in more


def test_strict_thresholds_and_exact_xp_gap(tmp_path):
    rules(tmp_path, "focus_tree={ focus={id=GER_a cost=1 available={has_army_experience>10}} "
                    "focus={id=GER_b cost=1 available={has_army_experience>=10}} }")
    index = FocusIndex(tmp_path)
    at = " ".join(text for _, text in index.answer("GER_a", {"tag": "GER", "completed": [], "army_experience": 10}))
    above = " ".join(text for _, text in index.answer("GER_a", {"tag": "GER", "completed": [], "army_experience": 10.001}))
    assert "未满足" in at and "未满足" not in above
    near = {"tag": "GER", "completed": [], "army_experience": 9.999}
    index.navigate("GER_b", near)
    assert "还差0.001" in " ".join(text for _, text in index.navigate("具体怎么做", near))


def test_duplicate_titles_never_resolve_to_a_target(tmp_path):
    rules(tmp_path, "focus_tree={ focus={id=GER_a cost=1} focus={id=GER_b cost=1} }",
          'GER_a:0 "同名"\nGER_b:0 "同名"\n')
    index = FocusIndex(tmp_path)
    assert index.resolve_title("同名") is None
    assert index.target is None


def test_tag_change_and_unrelated_questions_never_hijack_navigation(tmp_path):
    rules(tmp_path, "focus_tree={ focus={id=GER_z cost=1} focus={id=GER_a cost=1 prerequisite={focus=GER_z}} }")
    index = FocusIndex(tmp_path)
    f = {"tag": "GER", "completed": []}
    index.navigate("GER_a", f)
    assert index.target == "GER_a"
    assert index.navigate("燃料用得太快该怎么办", f) == []
    assert index.navigate("继续", f | {"tag": "FRA"}) == []
    assert index.target is None


def test_ambiguous_or_conflicting_visible_id_asks_and_invalidates(tmp_path):
    rules(tmp_path, "focus_tree={ focus={id=GER_z cost=1} focus={id=GER_a cost=1} }",
          'GER_z:0 "甲"\nGER_a:0 "乙"\n')
    index = FocusIndex(tmp_path)
    f = {"tag": "GER", "completed": []}
    index.navigate("GER_a", f)
    rows = index.navigate("继续", f, visible="GER_z")
    assert "指定" in " ".join(text for _, text in rows)
    assert index.target is None


def test_impossible_route_shows_reason_without_steps(tmp_path):
    rules(tmp_path, "focus_tree={ focus={id=GER_x cost=1} focus={id=GER_a cost=1 mutually_exclusive={focus=GER_x}} }")
    index = FocusIndex(tmp_path)
    index.navigate("GER_a", {"tag": "GER", "completed": ["GER_x"]})
    text = " ".join(text for _, text in index.navigate("完整路线", {"tag": "GER", "completed": ["GER_x"]}))
    assert "互斥" in text and "GER_a" not in text


def test_completed_goal_and_missing_completed_list_are_reported_on_follow_up(tmp_path):
    rules(tmp_path, "focus_tree={ focus={id=GER_a cost=1} }", 'GER_a:0 "目标"\n')
    index = FocusIndex(tmp_path)
    index.navigate("GER_a", {"tag": "GER", "completed": []})
    assert "未知" in " ".join(t for _, t in index.navigate("继续", {"tag": "GER"}))
    index.navigate("GER_a", {"tag": "GER", "completed": []})
    assert "已完成" in " ".join(t for _, t in index.navigate("继续", {"tag": "GER", "completed": ["GER_a"]}))


def test_visible_title_conflicting_with_explicit_goal_is_refused_even_from_blank(tmp_path):
    rules(tmp_path, "focus_tree={ focus={id=GER_z cost=1} focus={id=GER_a cost=1} }",
          'GER_z:0 "甲"\nGER_a:0 "乙"\n')
    index = FocusIndex(tmp_path)
    rows = index.navigate("GER_a", {"tag": "GER", "completed": []}, visible="GER_z")
    assert "指定" in " ".join(t for _, t in rows) and index.target is None


def test_unrelated_phrases_never_continue_or_hijack_navigation(tmp_path):
    rules(tmp_path, "focus_tree={ focus={id=GER_z cost=1} focus={id=GER_a cost=1 prerequisite={focus=GER_z}} }")
    index = FocusIndex(tmp_path)
    f = {"tag": "GER", "completed": []}
    index.navigate("GER_a", f)
    assert index.navigate("怎么做生产计划", f) == [] and index.target is None
    index.navigate("GER_a", f)
    assert index.navigate("具体怎么修补给", f) == [] and index.target is None


def test_strict_upper_bound_never_recommends_a_gap(tmp_path):
    rules(tmp_path, "focus_tree={ focus={id=GER_a cost=1 available={has_army_experience>10}} }", 'GER_a:0 "目标"\n')
    index = FocusIndex(tmp_path)
    f = {"tag": "GER", "completed": [], "army_experience": 10}
    index.navigate("GER_a", f)
    text = " ".join(t for _, t in index.navigate("具体怎么做", f))
    assert "还差" not in text and "未满足" in " ".join(t for _, t in index.answer("GER_a", f))


def test_reordered_page_reserves_the_continuation_slot(tmp_path):
    rules(tmp_path, "focus_tree={ focus={id=GER_a cost=1} focus={id=GER_b cost=1} focus={id=GER_c cost=1} "
                    "focus={id=GER_d cost=1} focus={id=GER_e cost=1 prerequisite={focus=GER_a}} "
                    "focus={id=GER_t cost=1 prerequisite={focus=GER_e} prerequisite={focus=GER_b} "
                    "prerequisite={focus=GER_c} prerequisite={focus=GER_d}} }",
          "\n".join(f'GER_{c}:0 "{c}"' for c in "abcdet"))
    index = FocusIndex(tmp_path)
    base = {"tag": "GER", "completed": []}
    index.navigate("GER_t", base | {"current": None})
    index.navigate("完整路线", base | {"current": None})
    rows = index.navigate("继续", base | {"current": "GER_d"})
    texts = [t for _, t in rows]
    assert texts[0] == "进度变化，路线已重排" and len(rows) <= 4
    assert "输入“继续”查看后续" in texts


def test_bare_because_follow_up_keeps_the_current_target(tmp_path):
    rules(tmp_path, "focus_tree={ focus={id=GER_z cost=1} focus={id=GER_a cost=1 prerequisite={focus=GER_z}} }",
          'GER_z:0 "甲"\nGER_a:0 "乙"\n')
    index = FocusIndex(tmp_path)
    f = {"tag": "GER", "completed": []}
    index.navigate("GER_a", f)
    assert "甲" in str(index.navigate("为啥点不了", f))


@pytest.mark.parametrize("gate, field", [("has_command_power>=10", "command_power"),
                                         ("has_political_power>=10", "political_power")])
def test_a_near_miss_keeps_its_exact_gap_and_an_actionable_guidance_row(tmp_path, gate, field):
    rules(tmp_path, "focus_tree={ focus={id=GER_a cost=1 available={" + gate + "}} }", 'GER_a:0 "甲"\n')
    index = FocusIndex(tmp_path)
    near = snapshot("GER", "focus={progress=0} command_power=9.999 political_power=9.999")
    text = " ".join(t for _, t in index.answer("甲", near))
    assert "未满足" in text and "还差0.001" in text
    met = snapshot("GER", "focus={progress=0} command_power=10 political_power=10")
    assert "未满足" not in " ".join(t for _, t in index.answer("甲", met))
