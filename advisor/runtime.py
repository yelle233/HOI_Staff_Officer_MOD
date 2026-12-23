import json
import os
import re
import threading
import time
import unicodedata
from pathlib import Path

import codec_hoi
import icons
import modinstall
import pipe_client
from .answer import MAX_LINES, MAX_LOCAL_LINES, compact, private_text
from .capture import Capture
from .coach import PRIVATE_REPLY, Coach
from .council import _LAWS
from .dialogue import LOCAL_COMMAND, Desk
from .facts import TAG, direct_experience, read_country
from .focus import FocusIndex
from .guide import Alerts, diagnose
from .observation import Observation, battle_lines, battle_topic, observe
from .references import VERSION, Library, extra_topic
from .settings import Store, read_percent
from .transport import chat, warmup_tls

PLUGIN_VERSION = "0.2.0"
ALERT_INTERVAL = 10
ALERT_ACTIVE_INTERVAL = 5
LOG_INTERVAL = 1
RETRY_SECONDS = 2
STEP_SECONDS = 0.03
HISTORY_ROUNDS = 4
ROUND_SEPARATOR = "§g————————————————————————§!"
MAX_ASKED = 44
MAX_SHOWN_ALERTS = 4
ALERTS_SHOWN_FIRST = 3
INPUT_BOX = "ai_advisor_input"
KEY_ENCODING = "AI_ADVISOR_ENCODING"
KEY_MARKERS = "AI_ADVISOR_MARKERS"
KEY_LOG = "AI_ADVISOR_LOG"
KEY_STATUS = "AI_ADVISOR_STATUS"
KEY_TITLE = "AI_ADVISOR_TITLE"
KEY_ALERT = "AI_ADVISOR_ALERT"
TITLE = "随军参谋"
RESTRICTED = "联机请先征得房主同意；本版本只读取你自己的国家数据。"
OFFLINE_HINT = "未设置模型，目前只显示本地判断。"
SETTINGS_HINT = "设置文件无法读取，请检查设置后重试。"
GENERIC_FAILURE = "这次没有得到回答，请稍后再试。"
FOCUS_UNKNOWN = "本地没有查到这个国策问题的可靠数据。"
UNCHECKED = "未读取本国数据，无法核对提示"
NO_ALERTS = "现在没有紧急提示。"
NO_MORE = "没有更多提示。"
MORE_HINT = "输入“更多提示”查看其余提醒"
PRIVATE_STATUS = "请移除路径或密钥后再提问"
STATUS_READY = "按回车发送"
STATUS_THINKING = "正在看局势…"
STATUS_NO_PLUGIN = "插件没有响应，请稍候"
STATUS_ALERT = "有新的紧急提示，输入“紧急提示”查看"
STATUS_RESOLVED = "紧急提示已全部解除"
STATUS_NEW_GAME = "检测到新的对局，已清空记录"
CLEAR_COMMAND = "清空对话"
ALERTS_COMMAND = "紧急提示"
MORE_COMMAND = "更多提示"
ARMY = "army"
SINGLE_MARK = b"Launching SINGLEPLAYER-game"
MULTI_MARK = b"Launching MULTIPLAYER-game"
POUND = "£"
MARKUP = '$[]§£@"\\'
ICON_MAP = dict(icons.PRIORITY)
ICON_MAP.update({
    "focus": "GFX_pol_idea",
    "railway": "GFX_railways_texticon",
    "research": "GFX_research_icon",
    "war_support": "GFX_war_support_icon",
})
_LOCAL_READING = re.compile(r"(?:我(?:的|国)?|全国|现在|目前)*(?:人力|政治点数|指挥点数?|战争支持度|稳定度|燃料(?:库存)?|组织度|空闲科研槽|补给率|建造在用|资源缺口)(?:还有|还剩|剩下|剩|有|是)?(?:多少|几个|几格|几点)?[？?。！!]*")
SOURCE_QUESTION = re.compile(r"(?:这个说法|这条|这个|这些)?(?:的)?(?:出处|来源|依据|从哪(?:里)?来(?:的)?|"
                             r"资料来源(?:是什么|在哪(?:里)?|哪里)?|这个说法从哪里来的)[？?。 ]*")
MANUAL_BATTLE = re.compile(r"我方(?:进攻|战斗)修正[：:]\s*(渡河|跨河|地形|补给不足|要塞|天气|城市战|夜战|山地)\s*(-[0-9]{1,3}(?:\.[0-9]{1,2})?)%[？?。 ]*")
LOOKUP = re.compile(r"查(?:一下)?\s*(?:wiki|攻略|资料|社区|更新日志|版本更新|补丁)|(?:社区|wiki)(?:攻略|怎么说)|"
                    r"^(?:版本更新|补丁说明|更新日志|联机误踢)[？?。 ]*$", re.I)
LOOKUP_TOPICS = (("渡河|跨河", "battle"), ("地形|山地", "terrain"), ("补给不足|补给|后勤", "supply"),
                 ("国策", "focus"), ("更新日志|版本更新|联机误踢|补丁说明|补丁", "patch"))
FOCUS_VISIBLE = re.compile(r"这个国策|这项国策|这个怎么走|为什么点不了|为啥点不了|灰色国策|这个点不了")
DEICTIC_FOCUS = re.compile(r"这个国策|这项国策|这个怎么走|灰色国策|这个点不了")
FOLLOW_ONLY = re.compile(r"为什么点不了|为啥点不了")
FOCUS_FOLLOW = re.compile(r"为什么|怎么|条件|点不了")
PAGING = re.compile(r"完整路线|继续")
AUTO_TOPIC = {"渡河": "battle", "跨河": "battle", "地形": "terrain", "山地": "terrain", "补给不足": "supply"}
EXTRA = {"渡河": "必须渡河时，先核对工兵支援", "跨河": "必须渡河时，先核对工兵支援",
         "地形": "先比较相邻省份的地形修正", "山地": "尽量从平缓方向进攻",
         "补给不足": "先查火车和卡车库存", "要塞": "先比较相邻省份的要塞等级"}
SEE_ALT_LINES = [(ARMY, "没读清这场战斗的己方修正"), (ARMY, "展开进攻修正，悬停后按 Alt+C"),
                 (ARMY, "也可照此格式输入实际数值："), (ARMY, "我方进攻修正：渡河 -30%")]
NO_SOURCES = [(ARMY, "上一条没有可核对的出处")]
_EMPTY = object()
DISCONNECT_PREFIXES = ("pipe unavailable", "cannot set message", "write failed", "read failed")


class Disconnected(Exception):
    pass


def _citation(ref):
    return "%s %s · %s" % (ref.label, ref.code, ref.version)


def _plain(text):
    return "".join(c for c in text if c.isprintable() and c not in MARKUP).strip()


def _is_disconnect(exc):
    if isinstance(exc, OSError):
        return True
    return isinstance(exc, pipe_client.ProbeError) and str(exc).startswith(DISCONNECT_PREFIXES)


def _status_dict(raw):
    if not isinstance(raw, str):
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _valid_pid(pid):
    return isinstance(pid, int) and not isinstance(pid, bool) and pid > 0


def _scan_log(path):
    single = multi = -1
    position = 0
    try:
        with open(path, "rb") as handle:
            for line in handle:
                found = line.rfind(SINGLE_MARK)
                if found >= 0:
                    single = position + found
                found = line.rfind(MULTI_MARK)
                if found >= 0:
                    multi = position + found
                position += len(line)
    except OSError:
        return (None, None)
    if single < 0 and multi < 0:
        return (None, None)
    if multi > single:
        return ("multi", multi)
    return ("single", single)


def _collect_icons(game_dir):
    available = icons.collect(game_dir)
    lower = {name.lower(): name for name in available}
    found = {}
    for concept, name in ICON_MAP.items():
        real = lower.get(name.lower())
        if real:
            found[concept] = icons.reference(real)
    return found


class Session:
    def __init__(self, client, coach, focus, game_log, clock=time.monotonic):
        self.client = client
        self.coach = coach
        self._focus_factory = focus
        self.game_log = Path(game_log)
        self.clock = clock
        self.connected = False
        self.hint = ""
        self.game_dir = None
        self.focus = None
        self.desk = None
        self.icons = {}
        self.pid = None
        self.encoding = "utf-8"
        self.pound = POUND.encode("utf-8")
        self.newline = b"\\n"
        self.written = {}
        self.notice = []
        self.history = []
        self.more = []
        self.alerts = Alerts()
        self.had_alerts = False
        self.paused = True
        self.auto_alerts = False
        self._auto_probe = None
        self.anchor = None
        self.local = (None, None, 0)
        self._generation = 0
        self.player = None
        self.last_check = None
        self._stat = None
        self._scan = (None, None)
        self.capture = None
        self.capture_factory = Capture
        self.library = Library()
        self.sources = []
        self.supported = False
        self.exe = None
        self.battle_action = None
        self._ready_ticket = None

    # ------------------------------------------------------------ connect

    def connect(self, status):
        if self.desk is not None:
            self.close()
        self.connected = False
        self.hint = ""
        if status.get("plugin") != PLUGIN_VERSION:
            self.hint = "插件版本是 %s，需要 %s。请重新运行“安装.bat”。" % (status.get("plugin"), PLUGIN_VERSION)
            return False
        if status.get("supported") is False:
            self.hint = "游戏版本不受支持，已停用读取和输入。请使用 1.20.2.1.0f3f 或等待适配。"
            return False
        modules = status.get("modules")
        exe = status.get("exe")
        pid = status.get("pid")
        if not (_valid_pid(pid) and isinstance(modules, dict) and isinstance(exe, str) and exe):
            self.hint = "插件状态不完整，请重新启动游戏后再试。"
            return False
        if not (modules.get("text") and modules.get("box") and status.get("present")):
            self.hint = "游戏还没有准备好文字和面板功能，请进入主菜单或对局后稍等。"
            return False
        self.game_dir = Path(exe).parent
        self.pid = pid
        self.encoding = self._read_encoding()
        if self.encoding is None:
            self.hint = "正在等待游戏加载文字，请稍候……"
            return False
        self._read_markers()
        try:
            self.icons = _collect_icons(self.game_dir)
        except OSError:
            self.icons = {}
        self.focus = self._focus_factory(self.game_dir) if self._focus_factory else None
        self.desk = Desk(self.game_dir)
        self.supported = status.get("supported") is True
        self.exe = exe
        self.close_capture()
        self._reset_visual()
        self.coach.reset()
        self.written = {}
        self.history = []
        self.more = []
        self.alerts = Alerts()
        self.had_alerts = False
        self.paused = True
        self.auto_alerts = False
        self._auto_probe = None
        self.anchor = None
        self.player = None
        self.last_check = None
        self.local = self._local_campaign()
        self.notice = self._build_notice()
        self.connected = True
        self._write_log()
        self._write(KEY_TITLE, TITLE)
        self._write(KEY_STATUS, STATUS_READY)
        self._write(KEY_ALERT, "")
        return True

    def _read_encoding(self):
        hex_text = self._probe("loc.hex", KEY_ENCODING)
        if not hex_text:
            return None
        return codec_hoi.detect_encoding(hex_text)

    def _read_markers(self):
        hex_text = self._probe("loc.hex", KEY_MARKERS)
        markers = codec_hoi.parse_markers(codec_hoi.from_hex(hex_text) or b"") if hex_text else None
        if markers and markers["pound"] and markers["linebreak"]:
            self.pound = markers["pound"]
            self.newline = markers["linebreak"]
        else:
            self.pound = POUND.encode(self.encoding, "replace")
            self.newline = b"\\n"

    def _build_notice(self):
        lines = []
        if self.local[0] != "single":
            lines.append(RESTRICTED)
        try:
            profile = self.coach.store.load()
        except Exception:
            lines.append(SETTINGS_HINT)
        else:
            if profile is None:
                lines.append(OFFLINE_HINT)
        return lines

    # ------------------------------------------------------------ loop

    def step(self):
        if not self.connected:
            return
        try:
            self._step()
        except Disconnected:
            self.close()
            raise

    def _step(self):
        now = self.clock()
        if self.last_check is None or now - self.last_check >= LOG_INTERVAL:
            self.last_check = now
            local = self._local_campaign()
            if local != self.local:
                self._refresh(local, None)
        self._sync_capture(self.local)
        if self.paused and self.auto_alerts and self.local[0] in ("single", "multi"):
            if self._auto_probe is None or now - self._auto_probe >= ALERT_ACTIVE_INTERVAL:
                self._auto_probe = now
                player = self._read_player()
                if player is not None:
                    self.player = player
                    self._accept(player)
                    self._check_alerts()
        alert_wait = ALERT_ACTIVE_INTERVAL if self.alerts.active else ALERT_INTERVAL
        if not self.paused and self.anchor is not None and now - self.anchor >= alert_wait:
            self.anchor = now
            self._check_alerts()
        # A question already queued when the frame appeared cannot belong to that frame.
        ticket = self.capture.ticket() if self.capture is not None else None
        ready, self._ready_ticket = self._ready_ticket, None
        question = self._poll()
        if question is _EMPTY:
            self._ready_ticket = ticket
        elif question:
            self._handle(question, ticket if ticket == ready else None)

    def _poll(self):
        try:
            return self.client.call("submit.poll", INPUT_BOX)
        except pipe_client.ProbeError as exc:
            message = str(exc)
            if message == "empty":
                return _EMPTY
            if message == "timeout":
                self._write(KEY_STATUS, STATUS_NO_PLUGIN)
            elif _is_disconnect(exc):
                raise Disconnected(message) from None
            return None
        except OSError as exc:
            raise Disconnected(str(exc)) from None

    def _handle(self, raw, ticket=None):
        if private_text(raw) or self.coach.contains_key(raw):
            self._drop_frame()
            self.desk.change_topic()
            self.sources = []
            self._write(KEY_STATUS, PRIVATE_STATUS)
            return
        question = _plain(raw)
        if not question:
            return
        if question == CLEAR_COMMAND:
            self._drop_frame()
            self._clear()
            return
        local, player = self._sync()
        self._write(KEY_STATUS, STATUS_THINKING)
        if question in (ALERTS_COMMAND, MORE_COMMAND):
            self._drop_frame()
            self.desk.change_topic()
            self.sources = []
            if question == ALERTS_COMMAND:
                self._alerts_command(player)
            else:
                self._more_command()
            return
        if SOURCE_QUESTION.fullmatch(question):
            self._drop_frame()
            self._push_round(question, compact(self.sources or NO_SOURCES), player)
            return
        report = unicodedata.normalize("NFKC", question).replace("\u2212", "-")
        report = re.sub(r"^(?:本场|这场(?:战斗)?|当前)\s*", "", report)
        manual = MANUAL_BATTLE.fullmatch(report)
        if manual or re.search(r"我方\s*(?:进攻|战斗)\s*修正(?:\s*:|\s+|.*[%\d])", report):
            self._drop_frame()
            self.desk.change_topic()
            self._reset_focus()
            self.coach.reset()
            lines = self._manual_battle(manual) if manual else []
            self.battle_action = EXTRA.get(manual[1], "展开己方进攻修正，核对其他减益") if lines else None
            self.sources = [(ARMY, "依据：玩家描述的战斗修正")] if lines else []
            if lines:
                self._accept(player)
            self._push_round(question, compact(lines or SEE_ALT_LINES), player)
            return
        previous, self.battle_action = self.battle_action, None
        if previous and re.fullmatch(r"(?:然后呢?|下一步呢?|具体(?:怎么做|怎么操作|点哪里)|怎么办|继续)[？?。！! ]*", question):
            self._drop_frame()
            self.sources = []
            self._push_round(question, compact([(ARMY, previous), (ARMY, "换了战斗请重新悬停后按 Alt+C")]), player)
            return
        facts, country = self._read_country(player)
        frame = self._take_frame(ticket)
        try:
            lines, sources = self._answer(raw, question, facts, frame, local, player, country)
        finally:
            self._drop_frame()
        if not self.connected:
            raise Disconnected("game process changed")
        if lines == [PRIVATE_REPLY]:
            self.sources = []
            self._write(KEY_STATUS, PRIVATE_STATUS)
            return
        self._require_process()
        after_local = self._local_campaign()
        after_player = self._read_player()
        if after_local != local or after_player != player:
            self._refresh(after_local, after_player)
            return
        self.sources = sources
        self._accept(player)
        self._push_round(question, lines, player)

    def _answer(self, raw, question, facts, frame, local, player, country):
        """Returns (lines, citations). Citations come only from evidence this answer actually used."""
        if LOOKUP.search(question) and not LOCAL_COMMAND.search(question):
            self.desk.change_topic()
            self._reset_focus()
            self.coach.reset()
            return self._lookup(question)
        valid = self._guard(frame, facts, local, player)

        def campaign():
            return self._same_campaign(local, player)

        def choose(report):
            if not (country is not None and player and self.supported and local[0] in ("single", "multi")):
                return None
            attempted = False

            def authorized():
                nonlocal attempted
                attempted = campaign() and self.supported
                return attempted

            choice = self.coach.compare(report.comparison, report.options, authorized)
            if not attempted:
                return None
            if not campaign():  # The final publish guard refreshes the campaign.
                return None, None
            # Even a refusal or timeout can outlive the selected division or line.
            _, fresh = self._read_country(player)
            return (choice if self.supported else None), fresh

        direct = _LOCAL_READING.fullmatch(question) or direct_experience(question)
        hint = None
        try:
            reply = self.desk.answer(question, country, facts, player, self.focus, choose)
            if reply is None and not direct:
                hint = self.desk.strategy.hint(question, facts | ({"tag": player} if player else {}))
        except Disconnected:
            raise
        except Exception:
            self.desk.change_topic()
            self._reset_focus()
            reply = [(ARMY, "本次明细无法核对，请重试")], []
        if reply is not None:
            self.coach.reset()
            lines, sources = reply
            return compact(lines), sources
        if self.focus is not None:
            try:
                lines, sources = self._focus(question, facts, frame, valid, campaign)
            except Disconnected:
                raise
            except Exception:
                return [(ARMY, FOCUS_UNKNOWN)], []
            if lines:
                self.coach.reset()
                return compact(lines), sources
        topic = battle_topic(question)
        if topic:
            lines, sources = self._battle(question, facts, frame, player, valid)
            if lines:
                self.coach.reset()
                return compact(lines), sources
            if topic == "specific":
                self.coach.reset()
                return compact(SEE_ALT_LINES), []
        try:
            local_lines = diagnose(question, facts)
        except Exception:
            local_lines = []
        if local_lines and direct:
            self.coach.remember_reading(question, facts)
            return compact(local_lines), [(ARMY, "依据：本机读取的本国数据")]
        if hint:
            self.coach.reset()
            return compact([hint] + local_lines), [(ARMY, "依据：本局目标与可用的本国读数")]
        if not campaign():
            return [], []
        enriched = self._enrich_facts(facts, country, player)
        try:
            lines = self.coach.ask(raw, enriched, local_lines)
        except Exception:
            return [("", GENERIC_FAILURE)], []
        if lines == [PRIVATE_REPLY]:
            return lines, []
        return compact(lines or []), []

    def _enrich_facts(self, facts, country=None, player=None):
        if not facts:
            return facts
        enriched = dict(facts)
        current = facts.get("current")
        if isinstance(current, str) and self.focus is not None:
            rules = getattr(self.focus, "_cached_rules", None)
            if rules is None and hasattr(self.focus, "_rules"):
                try:
                    rules = self.focus._rules
                except Exception:
                    rules = None
            if rules is not None and hasattr(rules, "names"):
                title = rules.names.get(current)
                if title:
                    enriched["current_focus_name"] = title
        ideas = []
        if country is not None and player:
            try:
                politics = country.block("politics")
                if politics is not None and all(e.value == player for e in politics.entries() if e.key in ("owner", "country")):
                    ideas_block = politics.block("ideas")
                    if ideas_block is not None and all(e.value == player for e in ideas_block.entries() if e.key in ("owner", "country")):
                        ideas = [item for item in ideas_block.bare() if isinstance(item, str)][:40]
            except Exception:
                ideas = []
        if ideas:
            laws = []
            spirits = []
            titles = {}
            if self.desk is not None and hasattr(self.desk, "council"):
                try:
                    titles = self.desk.council.rules.titles
                except Exception:
                    titles = {}
            for key in ideas:
                if key in _LAWS:
                    laws.append(_LAWS[key])
                elif key in titles and len(spirits) < 6:
                    spirits.append(titles[key])
            if laws:
                enriched["active_laws"] = laws[:4]
            if spirits:
                enriched["active_spirits"] = spirits
        return enriched

    def _guard(self, frame, facts, local, player):
        """One check before any frame-based step: recognised mode, same campaign, supported build, frame last."""
        def valid():
            return (frame is not None and local[0] in ("single", "multi") and self.supported
                    and player is not None and facts.get("tag") == player
                    and self._same_campaign(local, player) and frame.valid())
        return valid

    def _same_campaign(self, local, player):
        self._require_process()
        return (self.connected and self.local == local == self._local_campaign()
                and self.player == player == self._read_player())

    def _focus(self, question, facts, frame, valid, campaign):
        navigate = getattr(self.focus, "navigate", None)
        resolve = getattr(self.focus, "resolve_title", None) or (lambda text: None)
        target = getattr(self.focus, "target", None)
        follow = bool(target) and bool(FOLLOW_ONLY.search(question)) and not DEICTIC_FOCUS.search(question)
        visible = None
        if FOCUS_VISIBLE.search(question) and valid():
            try:
                visible = observe(frame, question, resolve).focus
            except Disconnected:
                raise
            except Exception:
                visible = None
            if visible and not valid():
                self._reset_focus()
                return [(ARMY, "画面已变化，请重新悬停国策后再问")], []
        if visible and DEICTIC_FOCUS.search(question):
            self._reset_focus()
        if FOCUS_VISIBLE.search(question) and visible is None and not follow and not getattr(
                self.focus, "matches", lambda q: False)(question):
            self._reset_focus()
            return [(ARMY, "没读到国策名称，请输入国策中文名或编号")], []
        rows = navigate(question, facts, visible=visible) if navigate else self.focus.answer(question, facts)
        if visible and not valid():
            self._reset_focus()
            return [(ARMY, "画面已变化，请重新悬停国策后再问")], []
        if not rows:
            return [], []
        sources = []
        if visible:
            sources.append(("focus", "依据：国策提示框"))
        if getattr(self.focus, "target", None):
            sources.append(("focus", "依据：本机国策规则"))
        refs = ()
        if (getattr(self.focus, "target", None) and FOCUS_FOLLOW.search(question)
                and not PAGING.search(question) and len(rows) < MAX_LOCAL_LINES):
            refs, _ = self._references("focus")
        if visible and not valid():
            self._reset_focus()
            return [(ARMY, "画面已变化，请重新悬停国策后再问")], []
        if refs and campaign():
            rows = list(rows) + [("focus", "参考：" + refs[0].hint)]
            sources.append(("focus", _citation(refs[0])))
        return rows, sources

    def _battle(self, question, facts, frame, player, valid):
        if not valid() or facts.get("tag") != player:
            return [], []
        store, send = self.coach.store, self.coach.send
        resolve = getattr(self.focus, "resolve_title", None) or (lambda text: None)
        try:
            obs = observe(frame, question, resolve, lambda png: read_percent(store, png, valid, send=send))
        except Disconnected:
            raise
        except Exception:
            return [], []
        lines = battle_lines(obs)
        if not lines or not valid():
            return [], []
        sources = [(ARMY, "依据：视觉模型读数，需核对" if obs.via_image else "依据：本场战斗窗口读数")]
        if (low := facts.get("critical_supply")) is not None and low > 0:
            lines.append(("supply", "全国另有低补给师，非本场判定"))
            sources.append(("supply", "依据：本国补给摘要"))
        extra = EXTRA.get(obs.modifier)
        if extra and not obs.via_image:
            lines[0] = self.coach.suggest(question, facts, [lines[0], (ARMY, extra)], valid) or lines[0]
        topic = AUTO_TOPIC.get(obs.modifier)
        if topic and len(lines) < MAX_LOCAL_LINES:
            refs, _ = self._references(topic)
            if refs and valid():
                lines.append((ARMY, refs[0].hint))
                sources.append((ARMY, _citation(refs[0])))
        if not valid():
            return [], []
        self.battle_action = extra if extra and lines[0][1] != extra else "展开己方进攻修正，核对其他减益"
        return lines[:MAX_LOCAL_LINES], sources

    def _manual_battle(self, match):
        lines = battle_lines(Observation(modifier=match[1], percent=float(match[2])))
        return [(icon, text.replace("本场", "按你描述", 1)) for icon, text in lines]

    def _lookup(self, question):
        topic = extra_topic(question) or next(
            (name for pattern, name in LOOKUP_TOPICS if re.search(pattern, question)), None)
        if topic is None:
            return compact([(ARMY, "请说明要查的主题，如渡河、补给、地形或补丁")]), []
        refs, message = self._references(topic)
        if message:
            return compact([(ARMY, message)]), []
        if not refs:
            return compact([(ARMY, "没有查到可核对的公开资料")]), []
        lines, sources = [], []
        for ref in refs[:2]:
            lines += [(ARMY, _citation(ref)), (ARMY, ref.hint)]
            sources.append((ARMY, _citation(ref)))
        return compact(lines, max_lines=MAX_LOCAL_LINES), sources

    def _references(self, topic):
        """Every public lookup passes here: known mode, supported build, valid player, web switch on."""
        if self.local[0] not in ("single", "multi") or not self.player:
            return (), "当前对局模式未识别，暂不联网查询"
        if not self.supported:
            return (), "版本未确认，暂不联网查询"
        if not self._web_enabled():
            return (), "联网查询未开启，可在设置中开启后再查"
        try:
            return tuple(self.library.lookup(topic, VERSION)), ""
        except Disconnected:
            raise
        except Exception:
            return (), ""

    def _web_enabled(self):
        try:
            return self.coach.store.web_enabled()
        except Exception:
            return False

    def _take_frame(self, ticket):
        if self.capture is None or ticket is None:
            return None
        frame = self.capture.take()
        return frame if frame is not None and frame.epoch == ticket else None

    def _drop_frame(self):
        self._ready_ticket = None
        if self.capture is not None:
            self.capture.reset()

    def _reset_focus(self):
        reset = getattr(self.focus, "reset", None)
        if reset:
            reset()

    def _reset_visual(self):
        self.sources = []
        self.battle_action = None
        self._drop_frame()
        self._reset_focus()

    def _sync_capture(self, local):
        wanted = (self.supported and self.connected and local[0] in ("single", "multi")
                  and not self.paused and self.player is not None)
        if wanted and self.capture is None:
            try:
                capture = self.capture_factory(self.pid, self.exe)
                capture.eligible = lambda: self._capture_eligible(local)
                self.capture = capture.__enter__()
            except Exception:
                self.capture = None
        elif not wanted:
            self.close_capture()

    def _capture_eligible(self, local):
        try:
            info = os.stat(self.game_log)
        except OSError:
            return False
        return (self.connected and not self.paused and self.local == local and self.player is not None
                and (info.st_mtime_ns, info.st_size, info.st_ino) == self._stat)

    def close_capture(self):
        self._ready_ticket = None
        if self.capture is not None:
            capture, self.capture = self.capture, None
            capture.__exit__(None, None, None)

    def close(self):
        self.connected = False
        if self.desk is not None:
            self.desk.reset()
        self.coach.reset()
        self.history.clear()
        self.more.clear()
        self._reset_visual()
        self.close_capture()

    def _accept(self, player):
        if player is None:
            return
        self.paused = False
        if self.anchor is None:
            self.anchor = self.clock()

    # ------------------------------------------------------------ campaign identity

    def _local_campaign(self):
        try:
            info = os.stat(self.game_log)
        except OSError:
            if self._stat is not None:
                self._generation += 1
            self._stat = None
            self._scan = (None, None)
            return (None, None, self._generation)
        key = (info.st_mtime_ns, info.st_size, info.st_ino)
        if key != self._stat:
            if self._stat is not None and (key[2] != self._stat[2] or key[1] < self._stat[1]):
                self._generation += 1
            self._scan = _scan_log(self.game_log)
            self._stat = key
        return (*self._scan, self._generation)

    def _changed(self, local, player):
        return local != self.local or player != self.player

    def _sync(self):
        self._require_process()
        local = self._local_campaign()
        player = self._read_player()
        if self.player is None and not self.history and not self.more:
            self.player = player
        if self._changed(local, player):
            self._refresh(local, player)
        return local, player

    def _refresh(self, local, player):
        self.coach.reset()
        self.desk.reset()
        self._reset_visual()
        self.close_capture()
        self.history = []
        self.more = []
        self.alerts = Alerts()
        self.had_alerts = False
        self.paused = True
        self.auto_alerts = False
        self._auto_probe = None
        self.anchor = None
        self.local = local
        self.player = player
        self.notice = self._build_notice()
        self._write_log()
        self._write(KEY_TITLE, TITLE)
        self._write(KEY_STATUS, STATUS_NEW_GAME)
        self._write(KEY_ALERT, "")
        self._auto_probe = None

    def _clear(self):
        self.coach.reset()
        self.desk.reset()
        self._reset_visual()
        self.history = []
        self.more = []
        self._write_log()
        self._write(KEY_STATUS, STATUS_READY)

    # ------------------------------------------------------------ alerts

    def _alerts_command(self, player):
        facts = self._read_facts(player)
        if not facts:
            self.more = []
            self._push_round(ALERTS_COMMAND, [(ARMY, UNCHECKED)], None)
            return
        self._accept(player)
        self._update_alerts(facts)
        active = list(self.alerts.active.values())
        if not active:
            self.more = []
            self._push_round(ALERTS_COMMAND, [(ARMY, NO_ALERTS)], player)
            return
        if len(active) > MAX_SHOWN_ALERTS:
            self.more = active[ALERTS_SHOWN_FIRST:]
            lines = active[:ALERTS_SHOWN_FIRST] + [(ARMY, MORE_HINT)]
        else:
            self.more = []
            lines = active
        self._push_round(ALERTS_COMMAND, lines, player)

    def _more_command(self):
        if not self.more:
            self._push_round(MORE_COMMAND, [(ARMY, NO_MORE)], None)
            return
        if len(self.more) <= MAX_SHOWN_ALERTS:
            lines, self.more = self.more, []
        else:
            lines = self.more[:ALERTS_SHOWN_FIRST] + [(ARMY, MORE_HINT)]
            self.more = self.more[ALERTS_SHOWN_FIRST:]
        self._push_round(MORE_COMMAND, lines, None)

    def _update_alerts(self, facts):
        before = self.alerts.active.copy()
        new = self.alerts.update(facts)
        if self.alerts.active != before:
            self.more = []
        self._write(KEY_TITLE, self._title())
        self._write(KEY_ALERT, self._alert_bubble())
        if self.had_alerts and not self.alerts.active:
            self._write(KEY_STATUS, STATUS_RESOLVED)
        elif new:
            self._write(KEY_STATUS, STATUS_ALERT)
        self.had_alerts = bool(self.alerts.active)

    def _alert_bubble(self):
        active = list(self.alerts.active.values())
        if not active:
            return ""
        icon, body = active[0]
        prefix = "§Y紧急(%d)：§!" % len(active) if len(active) > 1 else "§Y紧急：§!"
        return prefix + self._render(icon, body, self.player)

    def _check_alerts(self):
        self._require_process()
        local = self._local_campaign()
        player = self._read_player()
        if self._changed(local, player):
            self._refresh(local, player)
            return
        if player is None:
            self.paused = True
            return
        facts = self._read_facts(player)
        if facts:
            self._update_alerts(facts)

    def _title(self):
        count = len(self.alerts.active)
        return "%s（%d）" % (TITLE, count) if count else TITLE

    # ------------------------------------------------------------ reads

    def _probe(self, cmd, *args):
        try:
            return self.client.call(cmd, *args)
        except (pipe_client.ProbeError, OSError) as exc:
            if _is_disconnect(exc):
                raise Disconnected(str(exc)) from None
            return None

    def _read_player(self):
        tag = self._probe("player")
        return tag if tag and TAG.fullmatch(tag) else None

    def _read_facts(self, player):
        return self._read_country(player)[0]

    def _read_country(self, player):
        if not player:
            return {}, None
        body = self._probe("country", player)
        if not isinstance(body, str) or not body:
            return {}, None
        _, _, text = body.partition("\x1f")
        return read_country(player, text)

    def _require_process(self):
        status = _status_dict(self._probe("status"))
        if not status or status.get("pid") != self.pid or status.get("supported") is False:
            raise Disconnected("game process changed")

    # ------------------------------------------------------------ writes

    def _write(self, key, text):
        if self.written.get(key) == text:
            return
        data = codec_hoi.to_game_bytes(text, self.encoding, self.pound, self.newline)
        if self._probe("loc.set", key, data) is not None:
            self.written[key] = text

    def warmup(self):
        """Preload static focus/council rules and TLS certs in background so first replies are instant."""
        focus = self.focus
        desk = self.desk

        def _work():
            try:
                warmup_tls()
            except Exception:
                pass
            if focus is not None and hasattr(focus, "warmup"):
                try:
                    focus.warmup()
                except Exception:
                    pass
            if desk is not None and hasattr(desk, "council") and hasattr(desk.council.rules, "warmup"):
                try:
                    desk.council.rules.warmup()
                except Exception:
                    pass

        threading.Thread(target=_work, name="advisor-warmup", daemon=True).start()

    def _write_log(self):
        parts = list(self.notice)
        for index, (asked, answers) in enumerate(self.history):
            if index > 0:
                parts.append(ROUND_SEPARATOR)
            parts.append("你：" + asked)
            parts.extend(answers)
        self._write(KEY_LOG, "\\n".join(parts))

    def _render(self, icon, body, player):
        if icon.startswith("flag:"):
            tag = icon[5:]
            return "@%s %s" % (tag, body) if player and tag == player else body
        name = self.icons.get(icon) or self.icons.get(ARMY)
        return "%s%s %s" % (POUND, name, body) if name else body

    def _push_round(self, question, lines, player):
        asked = question if len(question) <= MAX_ASKED else question[:MAX_ASKED - 1] + "…"
        rendered = [self._render(icon, text, player) for icon, text in lines]
        self.history.insert(0, (asked, rendered))
        del self.history[HISTORY_ROUNDS:]
        self._write_log()
        self._write(KEY_STATUS, STATUS_READY)


def run():
    store = Store()
    coach = Coach(store, send=chat)
    game_log = modinstall.user_dir(modinstall.documents_dir()) / "logs" / "game.log"
    client = pipe_client.Client(pipe_client.PipeTransport())
    session = Session(client, coach, FocusIndex, game_log)
    session.auto_alerts = True
    seen_game = False
    failures = 0
    last_hint = None

    def say(hint):
        nonlocal last_hint
        if hint != last_hint:
            print(hint)
            last_hint = hint

    try:
        while True:
            status = _status_dict(_call_status(client))
            if status is None:
                if seen_game:
                    failures += 1
                    if failures == 1 or failures % 5 == 0:
                        if not modinstall.game_running():
                            say("游戏已退出，随军参谋也已结束。")
                            return 0
                    say("与游戏断开，等待重新连接……")
                else:
                    say("等待游戏启动……")
                time.sleep(RETRY_SECONDS)
                continue
            seen_game = True
            failures = 0
            try:
                if not session.connect(status):
                    say(session.hint)
                    time.sleep(RETRY_SECONDS)
                    continue
                say("已连接游戏，可以在面板里提问。")
                session.warmup()
                while True:
                    session.step()
                    time.sleep(STEP_SECONDS)
            except Disconnected:
                session.connected = False
                session.close_capture()
                failures = 0
    except KeyboardInterrupt:
        print("已退出。")
    finally:
        session.close()
    return 0


def _call_status(client):
    try:
        return client.call("status")
    except (pipe_client.ProbeError, OSError):
        return None
