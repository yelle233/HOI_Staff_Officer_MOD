import json
import os
import re
import time
from pathlib import Path

import codec_hoi
import icons
import modinstall
import pipe_client
from .answer import compact, private_text
from .coach import PRIVATE_REPLY, Coach
from .facts import TAG, snapshot
from .focus import FocusIndex
from .guide import Alerts, diagnose
from .settings import Store
from .transport import chat

PLUGIN_VERSION = "0.2.0"
ALERT_INTERVAL = 60
LOG_INTERVAL = 1
RETRY_SECONDS = 2
STEP_SECONDS = 0.1
HISTORY_ROUNDS = 4
MAX_ASKED = 44
MAX_SHOWN_ALERTS = 4
ALERTS_SHOWN_FIRST = 3
INPUT_BOX = "ai_advisor_input"
KEY_ENCODING = "AI_ADVISOR_ENCODING"
KEY_MARKERS = "AI_ADVISOR_MARKERS"
KEY_LOG = "AI_ADVISOR_LOG"
KEY_STATUS = "AI_ADVISOR_STATUS"
KEY_TITLE = "AI_ADVISOR_TITLE"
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
_LOCAL_READING = re.compile(r"(?:我(?:的|国)?|全国|现在|目前)*(?:人力|政治点数|指挥点数?|战争支持度|稳定度|燃料(?:库存)?|组织度|空闲科研槽|补给率)(?:还有|剩下|剩|有|是)?(?:多少|几个|几格)?[？?。！!]*")
DISCONNECT_PREFIXES = ("pipe unavailable", "cannot set message", "write failed", "read failed")


class Disconnected(Exception):
    pass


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
        self.anchor = None
        self.local = (None, None, 0)
        self._generation = 0
        self.player = None
        self.last_check = None
        self._stat = None
        self._scan = (None, None)

    # ------------------------------------------------------------ connect

    def connect(self, status):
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
        self.coach.reset()
        self.written = {}
        self.history = []
        self.more = []
        self.alerts = Alerts()
        self.had_alerts = False
        self.paused = True
        self.anchor = None
        self.player = None
        self.last_check = None
        self.local = self._local_campaign()
        self.notice = self._build_notice()
        self.connected = True
        self._write_log()
        self._write(KEY_TITLE, TITLE)
        self._write(KEY_STATUS, STATUS_READY)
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
        now = self.clock()
        if self.last_check is None or now - self.last_check >= LOG_INTERVAL:
            self.last_check = now
            local = self._local_campaign()
            if local != self.local:
                self._refresh(local, None)
        if not self.paused and self.anchor is not None and now - self.anchor >= ALERT_INTERVAL:
            self.anchor = now
            self._check_alerts()
        question = self._poll()
        if question:
            self._handle(question)

    def _poll(self):
        try:
            return self.client.call("submit.poll", INPUT_BOX)
        except pipe_client.ProbeError as exc:
            message = str(exc)
            if message == "timeout":
                self._write(KEY_STATUS, STATUS_NO_PLUGIN)
            elif _is_disconnect(exc):
                raise Disconnected(message) from None
            return None
        except OSError as exc:
            raise Disconnected(str(exc)) from None

    def _handle(self, raw):
        if private_text(raw) or self.coach.contains_key(raw):
            self._write(KEY_STATUS, PRIVATE_STATUS)
            return
        question = _plain(raw)
        if not question:
            return
        if question == CLEAR_COMMAND:
            self._clear()
            return
        local, player = self._sync()
        self._write(KEY_STATUS, STATUS_THINKING)
        if question == ALERTS_COMMAND:
            self._alerts_command(player)
            return
        if question == MORE_COMMAND:
            self._more_command()
            return
        facts = self._read_facts(player)
        lines = self._answer_lines(raw, question, facts)
        if lines == [PRIVATE_REPLY]:
            self._write(KEY_STATUS, PRIVATE_STATUS)
            return
        self._require_process()
        after_local = self._local_campaign()
        after_player = self._read_player()
        if after_local != local or after_player != player:
            self._refresh(after_local, after_player)
            return
        self._accept(player)
        self._push_round(question, lines, player)

    def _answer_lines(self, raw, question, facts):
        if self.focus is not None:
            try:
                lines = self.focus.answer(question, facts)
            except Exception:
                return [(ARMY, FOCUS_UNKNOWN)]
            if lines:
                self.coach.reset()
                return compact(lines)
        try:
            local = diagnose(question, facts)
        except Exception:
            local = []
        if local and _LOCAL_READING.fullmatch(question):
            self.coach.remember_reading(question, facts)
            return compact(local)
        try:
            lines = self.coach.ask(raw, facts, local)
        except Exception:
            return [("", GENERIC_FAILURE)]
        if lines == [PRIVATE_REPLY]:
            return lines
        return compact(lines or [])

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
        self.history = []
        self.more = []
        self.alerts = Alerts()
        self.had_alerts = False
        self.paused = True
        self.anchor = None
        self.local = local
        self.player = player
        self.notice = self._build_notice()
        self._write_log()
        self._write(KEY_TITLE, TITLE)
        self._write(KEY_STATUS, STATUS_NEW_GAME)

    def _clear(self):
        self.coach.reset()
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
        if self.had_alerts and not self.alerts.active:
            self._write(KEY_STATUS, STATUS_RESOLVED)
        elif new:
            self._write(KEY_STATUS, STATUS_ALERT)
        self.had_alerts = bool(self.alerts.active)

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
        if not player:
            return {}
        body = self._probe("country", player)
        if not body:
            return {}
        _, _, text = body.partition("\x1f")
        return snapshot(player, text)

    def _require_process(self):
        status = _status_dict(self._probe("status"))
        if not status or status.get("pid") != self.pid:
            self.connected = False
            self.coach.reset()
            self.history.clear()
            self.more.clear()
            raise Disconnected("game process changed")

    # ------------------------------------------------------------ writes

    def _write(self, key, text):
        if self.written.get(key) == text:
            return
        data = codec_hoi.to_game_bytes(text, self.encoding, self.pound, self.newline)
        if self._probe("loc.set", key, data) is not None:
            self.written[key] = text

    def _write_log(self):
        parts = list(self.notice)
        for asked, answers in self.history:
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
                while True:
                    session.step()
                    time.sleep(STEP_SECONDS)
            except Disconnected:
                session.connected = False
                failures = 0
    except KeyboardInterrupt:
        print("已退出。")
    return 0


def _call_status(client):
    try:
        return client.call("status")
    except (pipe_client.ProbeError, OSError):
        return None
