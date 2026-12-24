"""Bounded snapshots of national equipment amounts, never names or individual variants."""

from collections import deque
from decimal import Decimal

from .copilot.errors import CopilotError
from .facts import game_date
from .materiel import CATEGORIES, national


class EquipmentHistory:
    def __init__(self):
        self.samples = deque(maxlen=8)
        self._last_date = None

    def observe(self, country, tag):
        """Return True on a known clock reversal, even across undated observations."""
        stamp = game_date(country) if country is not None else None
        rollback = stamp is not None and self._last_date is not None and stamp < self._last_date
        if rollback:
            self.samples.clear()
        if stamp is not None:
            self._last_date = stamp
        try:
            stocks = national(country, tag) if country is not None and tag else {}
        except (CopilotError, ValueError, OverflowError):
            stocks = {}
        sample = {key: (stock.amount, stock.shortage) for key in CATEGORIES
                  if (stock := stocks.get(key)) and (stock.amount is not None or stock.shortage is not None)}
        if sample:
            self.samples.append(sample)
        else:
            self.samples.clear()
        return rollback

    def lines(self, category=None):
        if not self.samples:
            return [("mil_factory", "本次未读到全国库存或缺口")]
        lines, periods = [], set()
        current = self.samples[-1]
        # Never substitute an older observation for a missing current value.
        for key, name in CATEGORIES.items():
            if key not in current or (category is not None and category != key):
                continue
            start = next((i for i, row in enumerate(self.samples) if key in row), None)
            if start is None or start == len(self.samples) - 1:
                continue
            changes = []
            for label, before, after in zip(("库存", "缺口"), self.samples[start][key], current[key]):
                if before is None or after is None:
                    continue
                delta = Decimal(str(after)) - Decimal(str(before))
                changes.append(label + (f"{delta:+f}" if delta else "不变"))
            if changes:
                periods.add(len(self.samples) - start)
                lines.append(("mil_factory", name + "：" + "，".join(changes)))
        if not lines:
            return [("mil_factory", "同类全国读数不足两次，暂无法对比")]
        period = "各类与首次读数对比"
        if len(periods) == 1:
            count = periods.pop()
            period = "较上次" if count == 2 else f"近{count}次观测首尾对比"
        return [("mil_factory", "全国装备：" + period)] + lines
