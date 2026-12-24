from advisor.facts import read_country
from advisor.trends import EquipmentHistory


def record(history, body, date=""):
    _, country = read_country("GER", f'{date} production={{equipments={{ {body} }}}}')
    return history.observe(country, "GER")


def test_change_uses_only_same_national_category_across_observations():
    history = EquipmentHistory()
    record(history, "equipment={archetype=infantry_equipment amount=75.1 shortage=25} "
                    'equipment={archetype=private_design name="SECRET" amount=99}')
    record(history, "equipment={archetype=infantry_equipment amount=95.2 shortage=5} "
                    "equipment={archetype=infantry_equipment id=3 amount=991} "
                    "equipment={archetype=artillery_equipment amount=50}")
    result = str(history.lines())
    assert "步兵装备" in result and "库存+20.1" in result and "缺口-20" in result
    assert all(s not in result for s in ("日均", "每日", "火炮", "991", "SECRET", "private_design"))
    assert "库存+20.1" not in str(history.lines("artillery_equipment"))
    assert "SECRET" not in repr(history.samples)


def test_rollback_and_missing_or_duplicate_stock_never_reuse_old_values():
    history = EquipmentHistory()
    row = "equipment={archetype=infantry_equipment amount=30 shortage=1}"
    assert not record(history, row, "date=1939.9.2.14")
    assert not record(history, row.replace("30", "20"), "date=1939.9.2.18")
    assert "库存-10" in str(history.lines())
    record(history, row + " " + row)
    assert "库存-10" not in str(history.lines())
    assert record(history, row, "date=1939.9.2.10")
    assert len(history.samples) == 1
    for i in range(12):
        record(history, f"equipment={{archetype=infantry_equipment shortage={i}}}")
    assert len(history.samples) == 8
    assert "缺口+7" in str(history.lines()) and "库存+" not in str(history.lines())
    record(history, "", "date=1940.1.1")
    assert "缺口+7" not in str(history.lines())


def test_first_question_without_stock_does_not_hide_later_comparable_observations():
    history = EquipmentHistory()
    record(history, "")
    record(history, "equipment={archetype=artillery_equipment amount=70}")
    record(history, "equipment={archetype=artillery_equipment amount=0}")
    result = str(history.lines())
    assert "较上次" in result and "库存-70" in result
