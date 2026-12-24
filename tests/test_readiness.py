import pytest

from advisor.answer import compact, width
from advisor.copilot.clausewitz import parse


def desk():
    from advisor.readiness import Readiness
    return Readiness()


def typed(n, kind=51):
    return f"{{id={n} type={kind}}}"


def div(n, name, amount=None, required=None, arch="infantry_equipment", extra="", kind=51):
    fields = []
    if amount is not None and required is not None:
        fields.append(f"equipment={{equipment={{archetype={arch} amount={amount} required={required}}}}}")
    return f'division={{id={typed(n, kind)} name="{name}" {" ".join(fields)} {extra}}}'


def line(n=None, active=2, eff=(10, 30, 90), arch="infantry_equipment", res="resources={resource=steel need=2}",
         variant=None, daily=None, extra=""):
    parts = []
    if n is not None:
        parts.append(f"id={n}")
    if variant is not None:
        parts.append(f"equipment_variant_index={{id={variant[0]} type={variant[1]}}}")
    parts += [f"archetype={arch}", f"active_factories={active}", "requested_factories=3",
              f"factory_efficiencies={{{' '.join(map(str, eff))}}}", res]
    if daily is not None:
        parts.append(f"daily_output={daily}")
    parts.append(extra)
    return "military_lines={" + " ".join(parts) + "}"


def nat(arch="infantry_equipment", amount=None, shortage=None, net=None):
    fields = [f"archetype={arch}"]
    for key, value in (("amount", amount), ("shortage", shortage), ("net_daily", net)):
        if value is not None:
            fields.append(f"{key}={value}")
    return "equipment={" + " ".join(fields) + "}"


def country(divs="", lines="", stock="", templates="", theatres="", tag=None):
    head = f"tag={tag} " if tag else ""
    return parse(f"{head}units={{{divs}}} production={{{lines} equipments={{{stock}}}}} "
                 f"{templates} {theatres}")


def top(rows):
    return str(rows[0])


def texts(rows):
    return " ".join(text for _, text in rows)


def test_local_chain():
    from advisor.readiness import Readiness
    country = parse('''units={division={id={id=19 type=51} name="三师"
      equipment={equipment={archetype=infantry_equipment amount=760 required=1000}}}}
      production={military_lines={id=47 archetype=infantry_equipment active_factories=2
      requested_factories=3 factory_efficiencies={10 30 90} resources={resource=steel need=2}}
      equipments={equipment={archetype=infantry_equipment amount=0}}}''')
    desk = Readiness()
    report = desk.answer("哪个师最缺步兵装备，应该调哪条生产线？", country)
    assert all(s in str(report.rows) for s in ("三师", "240", "钢"))
    assert "三师" not in str(report.comparison) and report.options
    assert "20%" in str(desk.answer("那条线呢", country).rows)


def test_swapped_gaps_with_equal_totals_change_the_answer():
    a = country(div(1, "甲师", 760, 1000) + div(2, "乙师", 900, 1000))
    b = country(div(1, "甲师", 900, 1000) + div(2, "乙师", 760, 1000))
    assert "甲师" in top(desk().answer("哪个师最缺步兵装备", a).rows)
    assert "乙师" not in top(desk().answer("哪个师最缺步兵装备", a).rows)
    assert "乙师" in top(desk().answer("哪个师最缺步兵装备", b).rows)


def test_missing_count_and_category_ratio_rankings_can_name_different_divisions():
    c = country(div(1, "甲师", 200, 1000) + div(2, "乙师", 10, 100))
    assert "甲师" in top(desk().answer("哪个师最缺步兵装备", c).rows)
    assert "乙师" in top(desk().answer("哪个师步兵装备率最低", c).rows)


def test_equal_gaps_are_named_as_ties():
    c = country(div(1, "甲师", 900, 1000) + div(2, "乙师", 900, 1000))
    text = str(desk().answer("哪个师最缺步兵装备", c).rows)
    assert "甲师" in text and "乙师" in text and "并列" in text


def test_partial_division_is_unknown_not_zero_and_never_ranked():
    c = country(div(1, "甲师", 760, 1000) + div(2, "乙师"))
    rows = desk().answer("哪个师最缺步兵装备", c).rows
    assert "甲师" in top(rows) and "乙师" not in top(rows)
    assert "乙师" in str(rows) and "未知" in str(rows)


def test_duplicate_division_ids_are_refused_and_named_as_duplicates():
    c = country(div(1, "甲师", 760, 1000) + div(1, "乙师", 900, 1000))
    text = str(desk().answer("哪个师最缺步兵装备", c).rows)
    assert "甲师" not in text and "乙师" not in text and "重复" in text


def test_reordering_the_same_divisions_keeps_the_same_answer():
    a = country(div(1, "甲师", 760, 1000) + div(2, "乙师", 900, 1000))
    b = country(div(2, "乙师", 900, 1000) + div(1, "甲师", 760, 1000))
    assert top(desk().answer("哪个师最缺步兵装备", a).rows) == top(desk().answer("哪个师最缺步兵装备", b).rows)


def test_a_remembered_division_is_resolved_again_and_refused_when_removed():
    first = country(div(1, "甲师", 760, 1000) + div(2, "乙师", 900, 1000))
    later = country(div(2, "乙师", 900, 1000))
    d = desk()
    d.answer("甲师缺什么", first)
    assert "未找到" in str(d.answer("它的编制呢", later).rows)


def test_a_replaced_identity_is_not_guessed_from_position():
    d = desk()
    d.answer("甲师缺什么", country(div(1, "甲师", 760, 1000)))
    assert "未找到" in str(d.answer("它的编制呢", country(div(9, "甲师", 760, 1000))).rows)


def test_reset_forgets_the_remembered_division():
    c = country(div(1, "甲师", 760, 1000))
    d = desk()
    d.answer("甲师缺什么", c)
    d.reset()
    assert "请先指定" in str(d.answer("它的编制呢", c).rows)


def test_no_division_means_no_invented_division_line_or_gap():
    stock_only = country(stock=nat(amount=0))
    report = desk().answer("哪个师最缺步兵装备，应该调哪条生产线？", stock_only)
    assert report.comparison is None and "240" not in str(report.rows) and "没有" in str(report.rows)


@pytest.mark.parametrize("net, expected", [(8, "约60天"), (0, "不估天数"), (-5, "不估天数")])
def test_national_days_use_only_a_positive_net_gain(net, expected):
    c = country(div(1, "甲师", 760, 1000), line(47, 2), stock=nat(amount=0, shortage=480, net=net))
    text = str(desk().answer("哪个师最缺步兵装备，应该调哪条生产线？", c).rows)
    assert expected in text and ("约60天" in text) == (net == 8)


def test_stock_sufficient_branch_recommends_reinforcement_first():
    c = country(div(1, "甲师", 760, 1000), line(47, 2), stock=nat(amount=300))
    report = desk().answer("哪个师最缺步兵装备，应该调哪条生产线？", c)
    assert report.options[0] == "reinforce" and "库存足够" in report.rows[0][1]


def test_known_resource_shortfall_comes_before_more_factories():
    blocked = line(47, 2, res="resources={resource=steel need=3}")
    c = country(div(1, "甲师", 760, 1000), blocked)
    assert desk().answer("哪个师最缺步兵装备，应该调哪条生产线？", c).options[0] == "resource"


def test_a_line_without_a_known_block_is_not_claimed_short():
    c = country(div(1, "甲师", 760, 1000), line(47, 2, arch="artillery_equipment"))
    report = desk().answer("哪个师最缺步兵装备，应该调哪条生产线？", c)
    assert report.options[0] != "resource" and "缺钢" not in str(report.rows)


@pytest.mark.parametrize("active, values, expected", [
    (2, [10, 30, 90], 20.0), (3, [10, 30, 90], 43.3), (0, [10], None), (2, [10], None),
    (True, [10, 30], None), (1, [101], None), (1, ["10"], None),
])
def test_active_efficiency_uses_only_active_slots_and_refuses_bad_values(active, values, expected):
    from advisor.materiel import active_efficiency
    assert active_efficiency(active, values) == expected


def test_line_detail_shows_efficiency_resource_and_unknown_daily_output():
    c = country(div(1, "甲师", 760, 1000), line(47, 2))
    d = desk()
    d.answer("哪条生产线最缺资源", c)
    text = str(d.answer("那条线呢", c).rows)
    assert "20%" in text and "钢" in text and "日产未知" in text


def test_typed_and_direct_identities_both_work():
    c = country(div(5, "丁师", 760, 1000) + 'division={id=6 name="戊师" equipment={equipment={archetype=infantry_equipment amount=900 required=1000}}}')
    d = desk()
    assert "丁师" in str(d.answer("哪个师最缺步兵装备", c).rows)
    assert "戊师" in str(d.answer("哪个师最缺步兵装备", c).rows)
    assert "丁师" in str(d.answer("丁师的编制呢", c).rows)


def test_a_line_without_an_id_is_numbered_for_this_answer_only():
    c = country(div(1, "甲师", 760, 1000), line(None, 2) + line(None, 1, eff=(50,)))
    d = desk()
    first = str(d.answer("哪条生产线最缺资源", c).rows)
    assert "第1条" in first and "第2条" in first
    assert "请说明" in str(d.answer("那条线呢", c).rows)


def test_paging_continues_through_the_remaining_divisions_then_says_so():
    divs = "".join(div(n, f"第{n}师", 500 + n * 50, 1000) for n in range(1, 6))
    c = country(divs)
    d = desk()
    first = str(d.answer("哪个师最缺步兵装备", c).rows)
    assert "第1师" in first and "第2师" in first and "第3师" in first and "第4师" not in first
    second = str(d.answer("继续", c).rows)
    assert "第4师" in second and "第5师" in second and "第1师" not in second
    assert "没有更多" in str(d.answer("继续", c).rows)


def test_comparison_contains_only_the_closed_measurement_subset():
    c = country(div(1, "秘密师", 760, 1000), line(47, 2, res="resources={resource=steel need=3}"))
    report = desk().answer("哪个师最缺步兵装备，应该调哪条生产线？", c)
    assert set(report.comparison) == {"category", "divisions", "lines"}
    assert all(set(d) <= {"gap", "fill_pct", "supply_pct", "organisation"} for d in report.comparison["divisions"])
    assert all(set(x) <= {"active", "requested", "efficiency_pct", "daily_output", "steel_need", "rubber_need",
                          "oil_need", "aluminium_need", "tungsten_need", "chromium_need", "coal_need"}
               for x in report.comparison["lines"])
    assert "秘密师" not in str(report.comparison) and "id" not in str(report.comparison)


def test_a_single_division_diagnostic_stays_local():
    report = desk().answer("三师缺什么", country(div(1, "三师", 760, 1000)))
    assert report.comparison is None and "三师" in str(report.rows)


def test_plain_national_production_questions_are_not_detailed():
    c = country(div(1, "甲师", 760, 1000), line(47, 2))
    assert desk().answer("工厂产量怎么样", c) is None
    assert desk().answer("为什么打不动", c) is None
    assert desk().answer("全国最缺钢", c) is None


def test_a_manual_one_shot_report_is_local_and_cites_the_player():
    report = desk().answer("装备核对：步兵装备 需求1000 已配760 库存0 日产12 全国缺口480 日净增8", None)
    text = str(report.rows)
    assert "240" in text and "60天" in text and "日产12" in text
    assert report.sources and all(label.startswith("依据：") for _, label in report.sources)
    assert any("玩家" in label for _, label in report.sources)


def test_a_malformed_manual_report_stays_local_and_invents_nothing():
    report = desk().answer("装备核对：步兵装备 需求 abc", None)
    assert "格式" in str(report.rows) and report.comparison is None and "240" not in str(report.rows)


def test_each_equipment_branch_is_ranked_on_its_own():
    divs = ('division={id={id=1 type=51} name="甲师" equipment={equipment={archetype=infantry_equipment amount=900 required=1000}'
            ' equipment={archetype=artillery_equipment amount=10 required=100}}}')
    c = country(divs + div(2, "乙师", 100, 1000, arch="infantry_equipment"))
    d = desk()
    assert "乙师" in top(d.answer("哪个师最缺步兵装备", c).rows)
    assert "甲师" in top(d.answer("哪个师最缺火炮", c).rows)


def test_options_are_fixed_codes_and_categories_are_exposed():
    from advisor.readiness import ACTIONS, CATEGORIES
    assert CATEGORIES["infantry_equipment"] == "步兵装备"
    c = country(div(1, "甲师", 760, 1000), line(47, 2))
    report = desk().answer("哪个师最缺步兵装备，应该调哪条生产线？", c)
    assert report.options and set(report.options) <= set(ACTIONS)
    assert all(isinstance(text, str) and text for text in ACTIONS.values())


def test_every_row_and_source_fits_the_panel():
    c = country(div(1, "甲师", 760, 1000), line(47, 2), stock=nat(amount=0, shortage=480, net=8))
    report = desk().answer("哪个师最缺步兵装备，应该调哪条生产线？", c)
    assert len(report.rows) <= 4 and all(width(text) <= 44 for _, text in report.rows)
    assert all(label.startswith("依据：") for _, label in report.sources)


# ---- rework: typed identity, variants, lines, templates, orders, paging and wording

def test_a_duplicate_or_malformed_typed_identity_is_refused():
    c = country(div(1, "甲师", 760, 1000) + 'division={id={id=1 type=51} name="乙师" equipment={equipment={archetype=infantry_equipment amount=100 required=1000}}}'
                + 'division={id={id=2 type="51"} name="丙师" equipment={equipment={archetype=infantry_equipment amount=100 required=1000}}}')
    text = str(desk().answer("哪个师最缺步兵装备", c).rows)
    assert "甲师" not in text and "乙师" not in text and "丙师" not in text and "重复" in text


def test_the_second_line_stock_comes_from_its_own_exact_typed_variant():
    c = country(div(1, "甲师", 760, 1000),
                line(None, 1, eff=(50,)) + line(None, 2, variant=(71, 70)),
                stock=("equipment={id={id=71 type=70} amount=123} "
                       "equipment={id={id=71 type=499} amount=499}"))
    text = str(desk().answer("第2条生产线的库存和效率", c).rows)
    assert "第2条生产线" in text and "123" in text and "499" not in text and "效率" in text


def test_missing_or_ambiguous_variant_records_stay_unknown():
    missing = country(div(1, "甲师", 760, 1000), line(None, 2, variant=(71, 70)))
    assert "库存未知" in str(desk().answer("第1条生产线的库存和效率", missing).rows)
    twice = country(div(1, "甲师", 760, 1000), line(None, 2, variant=(71, 70)),
                    stock="equipment={id={id=71 type=70} amount=123} equipment={id={id=71 type=70} amount=5}")
    assert "库存未知" in str(desk().answer("第1条生产线的库存和效率", twice).rows)


def test_line_labels_are_list_ordinals_even_when_ids_have_holes():
    c = country(div(1, "甲师", 760, 1000), line(47, 2) + line(90, 1, eff=(50,)))
    text = str(desk().answer("生产线效率", c).rows)
    assert "第1条" in text and "第2条" in text and "47" not in text and "90" not in text


def test_child_resources_use_positive_need_as_the_shortfall_and_contradictions_are_unknown():
    child = "resources={ {resource=steel need=2} {resource=tungsten need=0} }"
    c = country(div(1, "甲师", 760, 1000), line(None, 1, eff=(50,), res=child))
    text = str(desk().answer("第1条生产线的库存和效率", c).rows)
    assert "缺钢2" in text and "钨" not in text
    clash = country(div(1, "甲师", 760, 1000),
                    line(None, 1, eff=(50,), res="resources={resource=steel need=2} resources={resource=steel need=5}"))
    text = str(desk().answer("第1条生产线的库存和效率", clash).rows)
    assert "钢读数未知" in text and "缺钢" not in text


def test_strategy_chooses_the_line_with_a_shortfall_not_the_first_match():
    c = country(div(1, "甲师", 760, 1000),
                line(None, 2, res="resources={resource=steel need=0}") + line(None, 2, res="resources={resource=steel need=3}"),
                stock=nat(amount=0))
    report = desk().answer("哪个师最缺步兵装备，应该调哪条生产线？", c)
    assert report.options[0] == "resource" and "第2条" in texts(report.rows)


def test_national_stock_daily_and_days_questions_use_only_known_values():
    c = country(div(1, "甲师", 760, 1000), line(None, 2, daily=12) + line(None, 2, daily=8),
                stock=nat(amount=300, shortage=480, net=8))
    d = desk()
    assert "300" in texts(d.answer("步兵装备库存多少", c).rows)
    assert "日产20" in texts(d.answer("步兵装备日产多少", c).rows)
    assert "480" in texts(d.answer("步兵装备全国缺口", c).rows)
    assert "约60天" in texts(d.answer("步兵装备多久补齐", c).rows)
    partial = country(div(1, "甲师", 760, 1000), line(None, 2, daily=12) + line(None, 2),
                      stock=nat(amount=300, shortage=480, net=0))
    assert "日产未知" in texts(desk().answer("步兵装备日产多少", partial).rows)
    assert "不估天数" in texts(desk().answer("步兵装备多久补齐", partial).rows)


def test_a_zero_gap_needs_no_factory_reinforcement_or_comparison():
    c = country(div(1, "甲师", 1000, 1000), line(None, 2))
    report = desk().answer("哪个师最缺步兵装备，应该调哪条生产线？", c)
    assert "无缺口" in texts(report.rows) and report.options == () and report.comparison is None


def test_strategy_keeps_partial_cohort_and_tie_warnings_within_the_row_limit():
    c = country(div(1, "甲师", 760, 1000) + div(2, "戊师", 760, 1000) + div(3, "丙师"), line(None, 2),
                stock=nat(amount=0))
    report = desk().answer("哪个师最缺步兵装备，应该调哪条生产线？", c)
    joined = texts(report.rows)
    assert "并列" in joined and "未知" in joined and len(report.rows) <= 4


def test_strategy_comparison_is_limited_to_three_divisions_and_three_lines():
    divs = "".join(div(n, f"甲{n}师", 500 + n * 50, 1000) for n in range(1, 5))
    lines_ = "".join(line(None, 1, eff=(50,)) for _ in range(4))
    c = country(divs, lines_, stock=nat(amount=0))
    report = desk().answer("哪个师最缺步兵装备，应该调哪条生产线？", c)
    assert len(report.comparison["divisions"]) <= 3 and len(report.comparison["lines"]) <= 3
    assert "甲1师" not in str(report.comparison)


def test_direct_questions_never_build_a_comparison():
    c = country(div(1, "甲师", 760, 1000), line(None, 2))
    assert desk().answer("哪个师最缺步兵装备", c).comparison is None


def test_template_formations_are_translated_from_a_typed_template_join():
    templates = ('division_templates={division_template={id={id=7 type=52} name="步兵" '
                 'regiments={infantry={x=0 y=0} infantry={x=0 y=1}} support={engineer={x=0 y=0}} }}')
    c = country(div(1, "甲师", 760, 1000).replace("division={", "division={division_template_id={id=7 type=52} ", 1),
                templates=templates)
    text = texts(desk().answer("甲师的编制呢", c).rows)
    assert "步兵营×2" in text and "工兵连" in text


def test_direct_regiments_and_support_are_accepted():
    c = country('division={id={id=1 type=51} name="甲师" regiments={infantry={x=0 y=0}} support={engineer={x=0 y=0}}}')
    text = texts(desk().answer("甲师的支援连", c).rows)
    assert "步兵营" in text and "工兵连" in text


def test_a_missing_template_is_local_uncertainty():
    c = country(div(1, "甲师", 760, 1000).replace("division={", "division={division_template_id={id=7 type=52} ", 1))
    text = texts(desk().answer("甲师的编制呢", c).rows)
    assert "编制未知" in text and "步兵营" not in text


ORDERS = ('theatres={theatre={orders_group={name="西线军" member={unit={id=1 type=51}} execution_type=0 training=yes '
          'order_instance={postfix=o_strat_offensive_default} order_instance={virtual_order=yes}}}}')


def test_the_orders_join_exact_typed_unit_and_report_stance_training_and_one_nonvirtual_order():
    c = country(div(1, "甲师", 760, 1000), theatres=ORDERS)
    text = texts(desk().answer("甲师作战计划", c).rows)
    assert "西线军" in text and "谨慎" in text and "演习" in text and "非虚拟计划1项" in text
    assert "正在执行" not in text


def test_ambiguous_order_membership_is_unknown():
    twice = ORDERS.replace("theatres={theatre={orders_group={", "theatres={theatre={orders_group={name=\"东线军\" member={unit={id=1 type=51}}} orders_group={", 1)
    c = country(div(1, "甲师", 760, 1000), theatres=twice)
    assert "不唯一" in texts(desk().answer("甲师作战计划", c).rows)


def test_a_missing_unit_query_does_not_rank_the_other_divisions():
    c = country(div(1, "甲师", 760, 1000))
    text = str(desk().answer("丁师的编制呢", c).rows)
    assert "未找到" in text and "甲师" not in text


def test_manual_reports_accept_both_colons_stay_local_and_clear_the_selection():
    d = desk()
    assert "240" in str(d.answer("装备核对:步兵装备 需求1000 已配760 库存0", None).rows)
    assert "240" in str(d.answer("装备核对：步兵装备 需求1000 已配760 库存0", None).rows)
    d.answer("甲师缺什么", country(div(1, "甲师", 760, 1000)))
    d.answer("装备核对：步兵装备 需求 abc", None)
    assert "请先指定" in str(d.answer("它的编制呢", country(div(1, "甲师", 760, 1000))).rows)


def test_generic_units_of_two_equipment_types_are_not_ranked_by_mixing_percentages():
    c = country(div(1, "甲师", 900, 1000) + div(2, "乙师", 10, 100, arch="artillery_equipment"))
    rows = desk().answer("哪个师装备率最低", c).rows
    assert "没有可比" in rows[0][1] and len(rows) == 2 and "甲师" not in rows[0][1] and "乙师" not in rows[0][1]


def test_category_ratio_is_amount_over_required_without_equipment_ratio():
    c = country(div(1, "甲师", 200, 1000) + div(2, "乙师", 10, 100))
    assert "乙师" in top(desk().answer("哪个师步兵装备率最低", c).rows)


@pytest.mark.parametrize("question, label, name", [
    ("哪个师最缺中型坦克", "中型坦克", "甲师"),
    ("哪个师最缺摩托化步兵装备", "摩托化步兵装备", "甲师"),
])
def test_broader_and_longest_labels_pick_the_right_branch(question, label, name):
    c = country(f'division={{id={typed(1)} name="{name}" equipment={{equipment={{archetype=medium_tank_equipment amount=10 required=100}} '
                f'equipment={{archetype=motorized_equipment amount=100 required=1000}} }}}}'
                + div(2, "乙师", 900, 1000))
    assert name in top(desk().answer(question, c).rows) and label in str(desk().answer(question, c).rows)


def test_a_division_name_does_not_supply_a_category():
    c = country(f'division={{id={typed(1)} name="步兵师" equipment={{equipment={{archetype=artillery_equipment amount=50 required=100}}}}}}'
                + div(2, "乙师", 900, 1000))
    text = str(desk().answer("步兵师最缺火炮", c).rows)
    assert "火炮" in text and "步兵装备" not in text


def test_a_shorter_name_inside_a_longer_name_is_not_matched():
    c = country(div(1, "三师", 760, 1000) + div(2, "第十三师", 500, 1000))
    text = str(desk().answer("第十三师缺什么", c).rows)
    assert text.count("缺") == 1 and "第十三师" in text
    assert "第十三师" not in str(desk().answer("三师缺什么", c).rows)


def test_a_named_supply_query_shows_the_metric_first():
    c = country(f'division={{id={typed(1)} name="甲师" army_current_supply_ratio=0.5 max_supply=1 '
                'equipment={equipment={archetype=infantry_equipment amount=760 required=1000}}}')
    rows = desk().answer("甲师补给多少", c).rows
    assert "补给" in rows[0][1]


def test_continue_is_refused_when_no_readiness_page_is_active():
    assert desk().answer("继续", country(div(1, "甲师", 760, 1000))) is None


def test_continue_keeps_every_known_division_when_unknown_and_refused_rows_take_space():
    gaps = [450, 400, 350, 300, 250, 200]
    divs = "".join(div(n, f"第{n}师", 1000 - g, 1000) for n, g in enumerate(gaps, 1))
    divs += div(7, "丙师")
    divs += 'division={name="丁师" equipment={equipment={archetype=infantry_equipment amount=100 required=1000}}}'
    c = country(divs)
    d = desk()
    seen = []
    rows = d.answer("哪个师最缺步兵装备", c).rows
    seen += [t for _, t in rows if t.startswith("第")]
    for _ in range(6):
        result = d.answer("继续", c)
        if result is None or "没有更多" in texts(result.rows):
            break
        seen += [t for _, t in result.rows if t.startswith("第")]
    names = [t.split()[0] for t in seen]
    assert names == [f"第{n}师" for n in range(1, 7)]


def test_a_supply_ranking_gives_no_equipment_recommendation():
    c = country(f'division={{id={typed(1)} name="甲师" army_current_supply_ratio=0.2 max_supply=1 '
                'equipment={equipment={archetype=infantry_equipment amount=760 required=1000}}}'
                f'division={{id={typed(2)} name="乙师" army_current_supply_ratio=0.9 max_supply=1 '
                'equipment={equipment={archetype=infantry_equipment amount=760 required=1000}}}',
                lines=line(None, 2))
    report = desk().answer("哪个师补给最差，应该调哪条生产线", c)
    assert report.comparison is None and report.options == () and "补给" in texts(report.rows)


def test_why_follow_up_recomputes_after_stock_changes_and_refuses_a_removed_division():
    d = desk()
    with_stock = country(div(1, "甲师", 760, 1000), line(None, 2, res="resources={resource=steel need=3}"),
                         stock=nat(amount=300))
    d.answer("哪个师最缺步兵装备，应该调哪条生产线？", with_stock)
    assert "库存" in texts(d.answer("为什么不先加军工", with_stock).rows)
    no_stock = country(div(1, "甲师", 760, 1000), line(None, 2, res="resources={resource=steel need=3}"),
                       stock=nat(amount=0))
    reason = texts(d.answer("为什么不先加军工", no_stock).rows)
    assert "库存" not in reason and "资源缺口" in reason
    removed = country(div(9, "甲师", 760, 1000), line(None, 2, res="resources={resource=steel need=3}"))
    assert "未找到" in texts(d.answer("为什么不先加军工", removed).rows)


def test_every_ranking_row_stays_one_line_after_compaction():
    c = country("".join(div(n, f"第{n}师", 500 + n * 40, 1000) for n in range(1, 4)))
    rows = desk().answer("哪个师最缺步兵装备", c).rows
    assert len(compact(rows)) == len(rows)


def test_a_duplicate_template_identity_is_refused_and_named_as_uncertain():
    templates = ('division_templates={division_template={id={id=7 type=52} name="步兵" regiments={infantry={x=0 y=0}}} '
                 'division_template={id={id=7 type=52} name="坦克" regiments={armor={x=0 y=0}}}}')
    c = country(div(1, "甲师", 760, 1000).replace("division={", "division={division_template_id={id=7 type=52} ", 1),
                templates=templates)
    text = texts(desk().answer("甲师的编制呢", c).rows)
    assert "编制未知" in text and "步兵营" not in text and "装甲营" not in text


def test_a_division_with_no_order_group_reports_the_order_as_unknown():
    c = country(div(1, "甲师", 760, 1000))
    assert "作战计划未知" in texts(desk().answer("甲师作战计划", c).rows)


def test_a_division_template_is_named_only_when_it_is_unique():
    templated = parse('units={division={id={id=1 type=51} name="甲师" division_template_id=3 '
                      'equipment={equipment={archetype=infantry_equipment amount=760 required=1000}}}} '
                      'division_templates={division_template={id=3 name="步兵师"}}')
    named = str(desk().answer("甲师缺什么", templated).rows)
    assert "步兵师" in named and "编制" in named
    untemplated = country(div(1, "甲师", 760, 1000))
    text = str(desk().answer("甲师缺什么", untemplated).rows)
    assert "编制未知" in text and "步兵师" not in text


# ---- final fixes: scope, singletons, counts, support companies, strategy order, intent, misses, numerals

def test_an_explicitly_foreign_division_or_line_is_never_read():
    foreign = country(div(1, "甲师", 760, 1000).replace("division={", "division={owner=FRA ", 1), tag="GER")
    assert desk().answer("哪个师最缺步兵装备", foreign).rows[0][1].startswith("已读到的师中没有可比的")
    owned = country(div(1, "甲师", 760, 1000).replace("division={", "division={owner=GER ", 1), tag="GER")
    assert "甲师" in top(desk().answer("哪个师最缺步兵装备", owned).rows)
    unknown_owner = country(div(1, "甲师", 760, 1000).replace("division={", "division={owner=GER ", 1))
    assert desk().answer("哪个师最缺步兵装备", unknown_owner).rows[0][1].startswith("已读到的师中没有可比的")
    foreign_line = country(div(1, "甲师", 760, 1000),
                           lines=line(None, 2).replace("military_lines={", "military_lines={country=FRA ", 1), tag="GER")
    assert "第1条" not in texts(desk().answer("生产线效率", foreign_line).rows)


def test_a_duplicated_factory_efficiency_block_is_unknown():
    c = country(div(1, "甲师", 760, 1000),
                'military_lines={archetype=infantry_equipment active_factories=2 requested_factories=3 '
                'factory_efficiencies={10 30} factory_efficiencies={50} resources={resource=steel need=0}}')
    assert "效率未知" in texts(desk().answer("第1条生产线的库存和效率", c).rows)


def test_a_huge_number_is_unknown_and_never_crashes():
    c = country(div(1, "甲师", 10 ** 400, 1000))
    report = desk().answer("哪个师最缺步兵装备", c)
    assert report.rows and "甲师" not in top(report.rows)


def test_a_virtual_creator_order_is_never_counted_as_nonvirtual():
    c = country(div(1, "甲师", 760, 1000),
                theatres='theatres={theatre={orders_group={name="西线军" member={unit={id=1 type=51}} execution_type=0 '
                         'order_instance={postfix=o_a} order_instance={virtual_creator=yes postfix=o_b}}}}')
    assert "非虚拟计划1项" in texts(desk().answer("甲师作战计划", c).rows)


def test_an_unclassified_line_makes_the_national_daily_total_unknown():
    c = country(div(1, "甲师", 760, 1000), line(None, 2, daily=12, arch="infantry_equipment")
                + 'military_lines={active_factories=1 requested_factories=1 daily_output=8}',
                stock=nat(amount=300))
    assert "日产未知" in texts(desk().answer("步兵装备日产多少", c).rows)


def test_a_record_with_an_id_is_a_variant_not_national_stock():
    c = country(stock='equipment={id={id=71 type=70} archetype=infantry_equipment amount=123}')
    rows = desk().answer("步兵装备库存多少", c)
    assert "库存未知" in texts(rows.rows) and rows.sources == []


def test_the_line_detail_shows_the_factory_count_and_daily_output_on_its_last_row():
    c = country(div(1, "甲师", 760, 1000), line(None, 2, daily=12))
    last = desk().answer("第1条生产线的库存和效率", c).rows[-1][1]
    assert "军工2/3" in last and "日产12" in last


def test_support_companies_come_first_for_the_support_query_and_truncation_is_flagged():
    c = country('division={id={id=1 type=51} name="甲师" regiments={infantry={x=0 y=0}} '
                'support={logistics={x=0 y=0} artillery={x=0 y=0} anti_air={x=0 y=0} recon={x=0 y=0}}}')
    text = texts(desk().answer("甲师的支援连", c).rows)
    assert "后勤连" in text and "未显示" in text and text.index("后勤连") < text.index("炮兵连")


def test_strategy_keeps_the_short_line_in_the_comparison_even_when_it_is_the_fourth_match():
    lines_ = "".join(line(None, 1, eff=(50,), res="resources={resource=steel need=0}") for _ in range(3))
    c = country(div(1, "甲师", 760, 1000), lines_ + line(None, 2, res="resources={resource=steel need=3}"),
                stock=nat(amount=0))
    report = desk().answer("哪个师最缺步兵装备，应该调哪条生产线？", c)
    assert any(x.get("steel_need") == 3 for x in report.comparison["lines"])


def test_a_direct_question_without_action_intent_gets_no_comparison_or_options():
    c = country(div(1, "甲师", 760, 1000), line(None, 2))
    report = desk().answer("哪个师最缺步兵装备，有哪条生产线", c)
    assert report.comparison is None and report.options == ()


def test_a_generic_action_question_without_a_product_asks_for_one():
    c = country(div(1, "甲师", 760, 1000), line(None, 2))
    text = texts(desk().answer("哪个师最缺装备，应该调哪条生产线", c).rows)
    assert "指定一种装备" in text and desk().answer("哪个师最缺装备，应该调哪条生产线", c).comparison is None


def test_a_missing_division_clears_the_remembered_selection():
    c = country(div(1, "甲师", 760, 1000))
    d = desk()
    d.answer("甲师缺什么", c)
    assert "未找到" in texts(d.answer("丁师的编制呢", c).rows)
    assert "请先指定" in texts(d.answer("它的编制呢", c).rows)


def test_an_empty_ranking_clears_the_remembered_selection():
    c = country(div(1, "甲师", 760, 1000))
    d = desk()
    d.answer("甲师缺什么", c)
    assert "没有可比" in texts(d.answer("哪个师装备率最低", country(div(1, "甲师", 760, 1000))).rows)
    assert "请先指定" in texts(d.answer("它的编制呢", c).rows)


def test_a_missing_line_clears_the_remembered_line():
    c = country(div(1, "甲师", 760, 1000), line(47, 2))
    d = desk()
    d.answer("哪条生产线最缺资源", c)
    assert "未找到" in texts(d.answer("那条线呢", country(div(1, "甲师", 760, 1000))).rows)
    assert "请先问生产线" in texts(d.answer("那条线呢", c).rows)


def test_a_shorter_name_does_not_match_a_numeral_prefixed_name_when_only_the_short_one_exists():
    c = country(div(1, "三师", 760, 1000))
    assert "未找到" in texts(desk().answer("第十三师缺什么", c).rows)


def test_an_unrelated_topic_clears_the_remembered_division():
    c = country(div(1, "甲师", 760, 1000))
    d = desk()
    d.answer("甲师缺什么", c)
    assert desk().answer("工厂产量怎么样", c) is None
    d.answer("工厂产量怎么样", c)
    assert "请先指定" in texts(d.answer("它的编制呢", c).rows)


def test_local_national_and_line_questions_have_no_comparison_or_options():
    c = country(div(1, "甲师", 760, 1000), line(None, 2, daily=12), stock=nat(amount=300, shortage=480, net=8))
    d = desk()
    for q in ("生产线效率", "步兵装备库存多少"):
        report = d.answer(q, c)
        assert report.comparison is None and report.options == ()


def test_unknown_national_readings_cite_no_source():
    c = country(div(1, "甲师", 760, 1000))
    assert desk().answer("步兵装备全国缺口", c).sources == []


READY = "哪个师最缺步兵装备，应该调哪条生产线？"


def test_a_follow_up_without_country_data_is_local_uncertainty():
    d = desk()
    d.answer(READY, country(div(1, "甲师", 760, 1000), line(47, 2), stock=nat(amount=0)))
    assert "未读取本国数据" in texts(d.answer("然后呢", None).rows)


def test_a_stale_selection_after_the_division_vanishes_asks_for_reselection():
    d = desk()
    d.answer(READY, country(div(1, "甲师", 760, 1000), line(47, 2), stock=nat(amount=0)))
    text = texts(d.answer("然后呢", country(div(2, "乙师", 760, 1000), line(47, 2))).rows)
    assert "重新指定" in text


def test_a_malformed_stock_id_is_never_national_stock():
    c = country(div(1, "甲师", 760, 1000), stock='equipment={id=abc archetype=infantry_equipment amount=300}')
    assert "步兵装备库存未知" in texts(desk().answer("步兵装备库存多少", c).rows)


def test_a_zero_shortage_gives_no_day_estimate():
    c = country(div(1, "甲师", 760, 1000), stock=nat(amount=0, shortage=0, net=8))
    text = texts(desk().answer("步兵装备多久补齐", c).rows)
    assert "约0天" not in text and "约" not in text


def test_long_line_labels_keep_the_continue_hint_within_four_rows():
    lines_ = "".join(line(None, 3, eff=(100, 100, 100), arch="motorized_equipment",
                          res="resources={resource=tungsten need=123456}") for _ in range(4))
    c = country(div(1, "甲师", 760, 1000), lines_)
    d = desk()
    rows = d.answer("生产线效率", c).rows
    assert len(rows) <= 4 and any("继续" in t for _, t in rows)
    assert d.answer("运输机和海军轰炸机现在有必要生产吗，对比现在的产线而言", c) is None
    assert all(width(t) <= 44 for _, t in rows)


def test_an_oversized_manual_count_is_refused_before_arithmetic():
    report = desk().answer("装备核对：步兵装备 需求10 已配7 库存0 全国缺口" + "9" * 400 + " 日净增1", None)
    assert "格式" in texts(report.rows) and report.comparison is None and report.sources == []


def test_a_numeral_prefixed_name_is_not_matched_by_its_digit_suffix():
    c = country(div(3, "3师", 760, 1000))
    text = texts(desk().answer("13师缺什么", c).rows)
    assert "未找到" in text and "缺" not in text


def test_a_product_less_action_question_names_the_overall_ratio_leader_without_a_comparison():
    c = country(
        'division={id={id=1 type=51} name="第一师" equipment_ratio=0.9 '
        'equipment={equipment={archetype=infantry_equipment amount=100 required=1000}}}'
        'division={id={id=2 type=51} name="第二师" equipment_ratio=0.3 '
        'equipment={equipment={archetype=infantry_equipment amount=700 required=1000}}}')
    report = desk().answer("哪个师最缺装备，应该调哪条生产线？", c)
    text = texts(report.rows)
    assert "第二师" in text and "30%" in text and "指定一种装备" in text and report.comparison is None


def test_id_only_line_takes_its_archetype_from_the_stock_design():
    from advisor.copilot.clausewitz import parse
    from advisor.materiel import lines

    country = parse(
        'tag=GER production={ military_lines={ active_factories=6 equipment_variant_index={id=1058 type=70} } '
        'equipments={ equipment={ id={id=1058 type=70} type=infantry_equipment_1 amount=120 } } }'
    )
    assert lines(country)[0].archetype == "infantry_equipment"
