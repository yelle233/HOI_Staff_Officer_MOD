import json

import pytest

from advisor.diagnostics import Performance
from test_runtime import ask, make, newest


def test_frame_samples_measure_the_whole_interval_not_the_last_status_gap():
    stats = Performance()
    stats.sample(100, 1.0)
    stats.sample(104, 1.01)
    assert stats.rate is None
    stats.sample(220, 3.0)
    assert stats.rate == pytest.approx(60.0)
    stats.sample(221, 3.01)
    assert stats.rate == pytest.approx(60.0)
    stats.sample(12, 4.0)
    assert stats.rate is None
    stats.sample(512, 60.0)
    assert stats.rate is None


@pytest.mark.parametrize("bad", [None, True, -1, "300", 42.5])
def test_unavailable_frame_counter_does_not_invent_an_fps_or_bridge_a_gap(bad):
    stats = Performance()
    stats.sample(5, 0.0)
    stats.sample(35, 1.0)
    assert stats.rate == 30
    stats.sample(bad, 1.5)
    stats.sample(100, 2.0)
    assert stats.rate is None


def test_serialization_is_inside_the_round_trip_not_added_to_it():
    stats = Performance()
    stats.read("6.500", 0.012, 0.034)
    stats.answer_seconds = 0.100
    text = str(stats.lines())
    assert all(label in text for label in ("序列化6.5ms", "往返12.0ms", "解析34.0ms", "上次回答100.0ms"))
    stats.read("nan", 0.005, 0.001)
    text = str(stats.lines())
    assert "序列化未知" in text and "nan" not in text


def test_same_tick_uses_one_read_but_the_next_question_always_refreshes(tmp_path):
    ctx = make(tmp_path)
    ctx.session.auto_alerts = True
    ask(ctx, "燃料多少")
    assert ctx.client.count("country") == 1
    assert "10%" in newest(ctx) and ctx.session.alerts.active
    ctx.clock.t = 10
    ctx.countries["GER"] = "fuel_status={fuel=80 max_fuel=100}"
    ask(ctx, "燃料多少")
    assert ctx.client.count("country") == 2
    assert "80%" in newest(ctx) and not ctx.session.alerts.active
    ctx.countries["GER"] = "fuel_status={fuel=25 max_fuel=100}"
    ask(ctx, "燃料多少")
    assert "25%" in newest(ctx) and ctx.client.count("country") == 3


def test_performance_is_local_and_does_not_trigger_a_read_or_cross_sessions(tmp_path):
    ctx = make(tmp_path, profile=True)
    ctx.client.replies["status"] = lambda: json.dumps(
        {"pid": ctx.state["pid"], "present_count": round(ctx.clock.t * 60)})

    def read(tag):
        ctx.clock.t += 0.025
        return "3.250\x1f" + ctx.countries[tag]

    ctx.client.replies["country"] = read
    ask(ctx, "指挥点有多少")
    ctx.clock.t = 2
    ask(ctx, "性能")
    shown = newest(ctx)
    assert "往返25.0ms" in shown and "序列化3.2ms" in shown
    assert "60.0次/秒" in shown and "上次回答25.0ms" in shown
    assert ctx.client.count("country") == 1 and not ctx.sent
    ctx.state["player"] = "FRA"
    ask(ctx, "性能")
    assert "25.0ms" not in newest(ctx) and "采样不足" in newest(ctx)


def test_calibration_separates_missing_from_zero_and_never_calls_model(tmp_path):
    body = ('date=1939.9.1.12 production={military_lines={active_factories=0} '
            'equipments={equipment={archetype=infantry_equipment amount=0 shortage=6} '
            'equipment={id={id=93 type=70} amount=999}}} '
            'units={division={name="PRIVATE" regiments={infantry={}}}}')
    ctx = make(tmp_path, profile=True, countries={"GER": body})
    ctx.session.llm_first = True
    ask(ctx, "数据核对")
    shown = newest(ctx)
    assert "1939" in shown and "军工投入0" in shown and "船坞投入未知" in shown
    assert "步兵装备" in shown and "库存0" in shown and "缺口6" in shown
    assert "待对照" in shown and "编制" in shown and "科研" in shown and "建造" in shown
    assert "999" not in shown and "PRIVATE" not in shown and not ctx.sent
    ctx.countries["GER"] = "tag=FRA manpower=233"
    ask(ctx, "数据核对")
    assert "无法核对" in newest(ctx) and "233" not in newest(ctx) and not ctx.sent


def test_manual_calibration_compares_same_metric_without_saving_or_sending_the_report(tmp_path):
    ctx = make(tmp_path, profile=True, countries={"GER": (
        "production={ military_lines={active_factories=8} equipments={ "
        "equipment={archetype=infantry_equipment amount=0 shortage=20} "
        "equipment={id={id=12 type=70} archetype=infantry_equipment amount=43} } }")})
    ctx.session.llm_first = True
    ask(ctx, "数据核对：军工投入8，船坞投入0，步兵装备库存43，步兵装备缺口20")
    text = newest(ctx)
    assert "军工投入一致" in text and "船坞投入未知" in text
    assert "步兵装备库存不符" in text and "读到0" in text and "步兵装备缺口一致" in text
    assert "43" not in ctx.client.last_log()
    ask(ctx, "数据核对：私人师名123，军工投入9 军工投入5")
    assert "格式" in newest(ctx) and "私人师名" not in ctx.client.last_log()
    assert not ctx.sent and not ctx.coach._history
