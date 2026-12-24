"""Local diagnostic readings. No country text, prompts or telemetry are retained."""

import math
import re
from decimal import Decimal

from .copilot.errors import CopilotError
from .guide import _show
from .materiel import CATEGORIES, national


def _compare(report, facts, stocks):
    fields = {"军工投入": "active_mil", "船坞投入": "active_docks", "建造投入": "construction_active",
              "师数": "divisions", "空闲科研槽": "idle_research", "年份": "game_year"}
    readings = {key: facts.get(field) for key, field in fields.items()}
    for category, name in CATEGORIES.items():
        stock = stocks.get(category)
        readings[name + "库存"] = stock.amount if stock else None
        readings[name + "缺口"] = stock.shortage if stock else None

    invalid = [("", "格式：数据核对：军工投入8，船坞投入2"),
               ("", "最多四项，也可填步兵装备库存0")]
    items = re.split(r"[,，;；\s]+", report.strip())
    if len(items) > 4:
        return invalid
    rows = []
    for item in items:
        match = re.fullmatch(r"([\u4e00-\u9fff]+)=?(\d{1,13}(?:\.\d{1,6})?)", item)
        if not match or match[1] not in readings:
            return invalid
        field, value = match[1], readings.pop(match[1])
        if value is None:
            result = "未知"
        elif Decimal(str(value)) == Decimal(match[2]):
            result = "一致"
        else:
            result = f"不符，读到{_show(value)}"
        rows.append(("", field + result))
    return rows


def calibration(facts, country, player, report=""):
    """Readouts for comparison with the game UI; absence is not evidence of zero."""
    if not player or country is None or facts.get("tag") != player:
        return [("", "无法核对本国数据，请稍后重试")]

    def value(field):
        return _show(facts.get(field))

    def available(field):
        return "已读到" if facts.get(field) else "未知"

    try:
        stocks = national(country, player)
    except (CopilotError, ValueError, OverflowError):
        stocks = {}
    if report:
        return _compare(report.lstrip("：: "), facts, stocks)
    rows = [
        ("", "本机读数待对照，以游戏界面为准"),
        ("", f"年份{value('game_year')}，师数{value('divisions')}"),
        ("mil_factory", f"军工投入{value('active_mil')}，船坞投入{value('active_docks')}"),
        ("civ_factory", f"建造投入{value('construction_active')}，建造队列{available('construction_queue')}"),
        ("research", f"空闲科研槽{value('idle_research')}，在研项目{available('active_research')}"),
        ("army", f"师编制{available('army_composition')}，补给样本{value('supply_sample')}"),
    ]
    base_count = len(rows)
    for category, name in CATEGORIES.items():
        stock = stocks.get(category)
        if stock and (stock.amount is not None or stock.shortage is not None):
            rows.append(("mil_factory", f"{name}：库存{_show(stock.amount)}，缺口{_show(stock.shortage)}"))
            if len(rows) == base_count + 3:
                break
    if len(rows) == base_count:
        rows.append(("mil_factory", "全国装备库存与缺口未知"))
    return rows


def _ms(seconds):
    return "未知" if seconds is None else f"{seconds * 1000:.1f}ms"


class Performance:
    def __init__(self):
        self._start = self.rate = None
        self.native = self.round_trip = self.parse = self.answer_seconds = None

    def sample(self, frames, now):
        if type(frames) is not int or frames < 0:
            self._start = self.rate = None
            return
        if self._start is not None:
            count, start = self._start
            elapsed = now - start
            # Status checks can be back to back, or separated by a long model call.
            if frames >= count and 0 <= elapsed <= 30:
                if elapsed < 0.5:
                    return
                self.rate = (frames - count) / elapsed
                self._start = frames, now
                return
        self._start, self.rate = (frames, now), None

    def read(self, prefix, round_trip, parse):
        try:
            native_ms = float(prefix)
        except (ValueError, TypeError, OverflowError):
            native_ms = -1
        self.native = native_ms / 1000 if math.isfinite(native_ms) and native_ms >= 0 else None
        self.round_trip, self.parse = round_trip, parse

    def lines(self):
        rate = "采样不足" if self.rate is None else f"{self.rate:.1f}次/秒"
        return [
            ("", "本国读取往返" + _ms(self.round_trip)),
            ("", "其中序列化" + _ms(self.native)),
            ("", "本机解析" + _ms(self.parse) + "，上次回答" + _ms(self.answer_seconds)),
            ("", "近期画面呈现" + rate),
        ]
