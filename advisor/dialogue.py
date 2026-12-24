"""Route local questions. Only a bounded readiness comparison can request an outside choice."""

import re
from copy import deepcopy

from .answer import clean
from .council import Council
from .front import Front
from .readiness import ACTIONS, Readiness, mentions
from .strategy import Strategy


# Do not turn a goal or a malformed manual report containing "查 Wiki" into a lookup.
LOCAL_COMMAND = re.compile(r"这局我想|(?:本局的?|这局的?|我的|设定|更换|取消)(?:长期)?目标|装备\s*核对|趋势|阶段计划|本局计划|战略计划|^当前阶段(?:$|[\s:：,，？?])|装备变化")
_DETAIL = re.compile(r"(?:这|那)条线|第[\d一二三四五六七八九十]+条(?:生产)?线|"
                     r"它的(?:编制|库存|日产|全国缺口|日净增)|该线的(?:库存|日产|全国缺口|日净增)|"
                     r"第[\d一二三四五六七八九十百]+(?:步兵|装甲|机械化|摩托化|骑兵|山地)?师|"
                     r"[一二三四五六七八九十\d]+师(?:补给|装备|编制|组织度)|已配\s*\d|日净增\s*[+-]?\d")


def _objects(country):
    """Only direct own records, including names of objects with unusable IDs."""
    for units in country.blocks("units"):
        for division in units.blocks("division"):
            yield division, "请说明要核对该师的补给、装备还是编制"
    for theatres in country.blocks("theatres"):
        for theatre in theatres.blocks("theatre"):
            groups = theatre.blocks("field_marshal_group")
            for group in groups:
                yield group, "请说明要核对的集团军群指挥链"
            for parent in [theatre, *groups]:
                for group in parent.blocks("orders_group"):
                    yield group, "请说明要核对的集团军指挥链"
    for characters in country.blocks("characters"):
        for person in characters.blocks("character"):
            yield person, "请说明要核对将领特长还是顾问任命"
    for production in country.blocks("production"):
        for line in production.blocks("military_lines"):
            yield line, "请按序号指定生产线和要核对的指标"


def _clarify(question, country):
    if _DETAIL.search(question):
        return [("army", "请重新说明目标、师名或生产线编号")], []
    if country is not None:
        query = clean(question).casefold()
        for record, hint in _objects(country):
            for name in record.values("name"):
                if isinstance(name, str) and (label := clean(name).casefold()) and mentions(query, label):
                    return [("army", hint)], []
    return None


class Desk:
    def __init__(self, game_dir):
        self.strategy = Strategy()
        self.readiness = Readiness()
        self.council = Council(game_dir)
        self.front = Front(game_dir)

    def reset(self):
        self.strategy.reset()
        self.change_topic()

    def change_topic(self):
        self.readiness.reset()
        self.council.reset()

    def answer(self, question, country, facts, player, focus, choose):
        reply = self.strategy.answer(question, facts | ({"tag": player} if player else {}), focus)
        if reply is not None:
            self.change_topic()
            return reply  # Strategy uses a separate route; leave the ordinary focus cursor alone.
        reply = self._detail(question, country, player, choose)
        if reply is not None and (reset := getattr(focus, "reset", None)):
            reset()
        return reply

    def _detail(self, question, country, player, choose):
        if LOCAL_COMMAND.search(question) and not clean(question).startswith("装备核对:"):
            self.change_topic()
            return [("army", "请重新说明目标或按“装备核对:”格式填写")], []
        reply = self.front.answer(question, country, tag=player)
        if reply is not None:
            self.change_topic()
            return reply
        reply = self.council.answer(question, country, tag=player)
        if reply is not None:
            self.readiness.reset()
            return reply
        self.council.reset()
        # Only selection and paging state. A replay must see the *pre*-question cursor.
        before = deepcopy(self.readiness)
        report = self.readiness.answer(question, country)
        if report is None:
            self.readiness.reset()
            return _clarify(question, country)
        if report.comparison and report.options:
            result = choose(report)
            if result is not None:
                choice, fresh = result
                # Compare both the decision and selected identities, not the advancing game clock.
                if (fresh is None or before.answer(question, fresh) != report
                        or vars(before) != vars(self.readiness)):
                    self.readiness.reset()
                    return [("army", "战备读数已变化，请重新提问")], []
                if choice in report.options:
                    report.rows[0] = report.rows[0][0], ACTIONS[choice]
        return report.rows, report.sources
