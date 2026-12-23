import json
import sys
import time
from datetime import datetime
from pathlib import Path

import icons
import modinstall
import pipe_client
from report import Report

try:
    import msvcrt
except ImportError:
    msvcrt = None

ENCODING_SAMPLE = "补给测试"
ENCODING_KEY = "AI_ADVISOR_ENCODING"
MARKERS_KEY = "AI_ADVISOR_MARKERS"
FORBIDDEN = set('$[]§£@"\\')
LINE_BREAK = "\\n"
POUND = "£"
LOG_KEY = "AI_ADVISOR_LOG"
INPUT_BOX = "ai_advisor_input"
MULTI_MARKER = "Launching MULTIPLAYER-game"
SINGLE_MARKER = "Launching SINGLEPLAYER-game"
PLUGIN_WAIT_SECONDS = 900
ENCODING_HINT_SECONDS = 180
MESSAGE_EVERY_SECONDS = 10
LAUNCH_LINES_MAX = 20
PLUGIN_LOG_NAME = "hoi4_ai_advisor.log"
CONCEPT_ZH = {
    "supply": "补给",
    "organisation": "组织度",
    "manpower": "人力",
    "stability": "稳定度",
    "war_support": "战争支持",
    "political_power": "政治点数",
    "command_power": "指挥点数",
    "civ_factory": "民用工厂",
    "mil_factory": "军工厂",
    "fuel": "燃料",
    "army": "陆军",
}
SAMPLE_ANSWERS = [
    ("supply", "测试回答 1：面板能收到你的提问"),
    ("manpower", "测试回答 2：这一行带有图标"),
    ("stability", "测试回答 3：请看面板是否自动刷新"),
    ("fuel", "测试回答 4：这不是模型回答"),
]


def sanitize(text):
    return "".join(ch for ch in text if ch not in FORBIDDEN and ord(ch) >= 0x20 and ord(ch) != 0x7F)


def detect_encoding(hex_text):
    try:
        data = bytes.fromhex(hex_text.strip())
    except ValueError:
        return None
    if data == ENCODING_SAMPLE.encode("utf-8"):
        return "utf-8"
    if data == ENCODING_SAMPLE.encode("gb18030"):
        return "gb18030"
    return None


def from_hex(text):
    try:
        return bytes.fromhex(text.strip())
    except ValueError:
        return None


def parse_markers(data):
    a = data.find(b"A")
    b = data.find(b"B", a + 1) if a >= 0 else -1
    c = data.find(b"C", b + 1) if b >= 0 else -1
    d = data.find(b"D", c + 1) if c >= 0 else -1
    if min(a, b, c, d) < 0:
        return None
    return {
        "pound": data[a + 1:b],
        "section": data[b + 1:c],
        "linebreak": data[c + 1:d],
    }


def to_game_bytes(text, encoding, pound):
    parts = text.split(POUND)
    return pound.join(part.encode(encoding, "replace") for part in parts)


def render(question, lines, icon_map, max_lines=4):
    parts = []
    if question:
        parts.append(sanitize(question))
    for concept, text in lines[:max_lines]:
        prefix = ""
        if concept and concept.startswith("flag:"):
            tag = "".join(ch for ch in concept[5:] if ch.isascii() and ch.isalnum())
            prefix = "@%s" % tag
        elif concept and concept in icon_map:
            prefix = POUND + icons.reference(icon_map[concept])
        body = sanitize(text)
        parts.append(("%s %s" % (prefix, body)) if prefix else body)
    return LINE_BREAK.join(parts)


def multiplayer(log_text):
    multi = log_text.rfind(MULTI_MARKER)
    single = log_text.rfind(SINGLE_MARKER)
    if multi < 0 and single < 0:
        return None
    return multi > single


def launch_lines(log_text, limit=LAUNCH_LINES_MAX):
    return [line for line in log_text.splitlines() if "Launching" in line][:limit]


def read_text(path):
    if path is None or not Path(path).is_file():
        return None
    return Path(path).read_text(encoding="utf-8", errors="replace")


def missing_patterns(scan):
    problems = []
    either = ("box_dtor", "box_dtor_old")
    for name, info in scan.items():
        if name in either:
            continue
        if not info or info.get("rva") is None or info.get("count") != 1:
            problems.append(name)
    if not any(scan.get(n, {}).get("rva") is not None and scan.get(n, {}).get("count") == 1 for n in either):
        problems.append("box_dtor/box_dtor_old")
    return problems


def missing_message(count):
    return "有 %d 项没有识别，请把游戏目录里的 hoi4.exe 也发给开发者" % count


def wait_for_status(client, sleep=time.sleep, quit_check=lambda: False, notify=print,
                    timeout=PLUGIN_WAIT_SECONDS):
    last = None
    for elapsed in range(timeout):
        if quit_check():
            raise KeyboardInterrupt
        try:
            return json.loads(client.call("status"))
        except (pipe_client.ProbeError, OSError, ValueError) as exc:
            last = exc
        if elapsed % MESSAGE_EVERY_SECONDS == 0:
            notify("等待插件响应（已等 %d 秒，最多 %d 秒）……" % (elapsed, timeout))
        sleep(1)
    raise pipe_client.ProbeError("插件没有响应（%s）。请确认游戏已经启动，并且已运行“安装.bat”。" % last)


class Session:
    def __init__(self, client, out, game_log, mode, sleep=time.sleep, quit_check=lambda: False, notify=print):
        self.client = client
        self.out = out
        self.game_log = game_log
        self.mode = mode
        self.sleep = sleep
        self.quit_check = quit_check
        self.notify = notify
        self.status = {}
        self.error = None
        self.ready = False
        self.picked = {}
        self.available = {}
        self.markers = None
        self.encoding = None
        self.encoding_hex = None
        self.text_encoding = "utf-8"
        self.pound = POUND.encode("utf-8")
        self.world_done = False
        self.multiplayer = None
        self.notes = []
        self.events = []
        self.missing = []

    def _try(self, cmd, *args):
        try:
            return self.client.call(cmd, *args)
        except (pipe_client.ProbeError, OSError) as exc:
            self.notes.append("%s: %s" % (cmd, exc))
            return None

    def _probe(self, cmd, *args):
        try:
            return self.client.call(cmd, *args)
        except (pipe_client.ProbeError, OSError):
            return None

    def _set_log(self, text):
        data = to_game_bytes(text, self.text_encoding, self.pound)
        return self._try("loc.set", LOG_KEY, data) is not None

    def _game_dir(self):
        exe = self.status.get("exe") or ""
        return Path(exe).parent if exe else None

    def _refresh_status(self):
        try:
            self.status = json.loads(self.client.call("status"))
        except (pipe_client.ProbeError, OSError, ValueError) as exc:
            self.notes.append("status: %s" % exc)
        self.missing = missing_patterns(self.status.get("scan", {}))
        self.out.write("status.json", json.dumps(self.status, ensure_ascii=False, indent=2))

    def _collect_icons(self):
        game = self._game_dir()
        self.available = icons.collect(game) if game else {}
        self.picked = icons.pick(self.available)
        self.out.write(
            "icons.json",
            json.dumps(
                {"count": len(self.available), "available": self.available, "picked": self.picked},
                ensure_ascii=False,
                indent=2,
            ),
        )

    def _write_plugin_log(self):
        game = self._game_dir()
        text = read_text(game / PLUGIN_LOG_NAME) if game else None
        if text is not None:
            self.out.write("plugin_log.txt", text)

    def _write_launch_lines(self):
        text = read_text(self.game_log)
        lines = launch_lines(text) if text is not None else []
        self.out.write("game_log_launch.txt", "\n".join(lines) + "\n" if lines else "(game.log not found or no Launching lines)\n")

    def _wait_for_encoding(self):
        key = ENCODING_KEY.encode("utf-8")
        self.notify("正在等待插件读到游戏文字（%s）。请在游戏里进入主菜单或对局。" % ENCODING_KEY)
        elapsed = 0
        while True:
            if self.quit_check():
                raise KeyboardInterrupt
            hex_text = self._probe("loc.hex", ENCODING_KEY)
            if hex_text and from_hex(hex_text) not in (None, key):
                return hex_text
            if elapsed and elapsed % (ENCODING_HINT_SECONDS) == 0:
                self.notify("仍在等待。如果一直等不到，请确认启动器里已启用模组“随军参谋”，并且游戏已进入主菜单或对局。")
                self._refresh_status()
                if not self.status.get("modules", {}).get("text", False):
                    return None
            elif elapsed and elapsed % MESSAGE_EVERY_SECONDS == 0:
                self.notify("仍在等待游戏文字（已等 %d 秒）……" % elapsed)
            self.sleep(1)
            elapsed += 1

    def start(self):
        try:
            self.status = wait_for_status(self.client, sleep=self.sleep, quit_check=self.quit_check,
                                          notify=self.notify)
        except pipe_client.ProbeError as exc:
            self.error = str(exc)
            return
        self.out.write("status.json", json.dumps(self.status, ensure_ascii=False, indent=2))
        self._collect_icons()
        self._write_plugin_log()
        self._write_launch_lines()
        self.missing = missing_patterns(self.status.get("scan", {}))
        if self.missing:
            self.notify(missing_message(len(self.missing)))
        if not self.status.get("modules", {}).get("text", False):
            self.notes.append("文字模块不可用，无法继续测试：插件没有识别到游戏的文字函数（见特征码结果）。")
            self.notify("文字模块不可用，直接生成报告。")
            self.write_summary()
            return

        self.encoding_hex = self._wait_for_encoding()
        if self.encoding_hex is None:
            self.notes.append("没有读到 AI_ADVISOR_ENCODING，可能是游戏未进入对局，或模组未启用。")
            self.write_summary()
            return
        self.encoding = detect_encoding(self.encoding_hex)
        if self.encoding is None:
            self.notes.append("无法判断文字编码，文字按 utf-8 发送，£ 也按 utf-8 发送。")
            self.text_encoding = "utf-8"
        else:
            self.text_encoding = self.encoding
        markers_hex = self._try("loc.hex", MARKERS_KEY)
        self.markers = None
        if markers_hex and from_hex(markers_hex):
            self.markers = parse_markers(from_hex(markers_hex))
            self.markers_raw = markers_hex
        if self.markers:
            self.pound = self.markers["pound"]
        else:
            self.pound = POUND.encode(self.text_encoding, "replace")
            self.notes.append("没有解析到 %s，£ 按 %s 发送。" % (MARKERS_KEY, self.text_encoding))
        self.out.write(
            "markers.json",
            json.dumps(
                {
                    "raw_hex": markers_hex,
                    "pound_hex": self.pound.hex(),
                    "section_hex": self.markers["section"].hex() if self.markers else None,
                    "linebreak_hex": self.markers["linebreak"].hex() if self.markers else None,
                    "text_encoding": self.text_encoding,
                },
                ensure_ascii=False,
                indent=2,
            ),
        )
        self.ready = True
        player = self._try("player")
        log_text = read_text(self.game_log)
        self.multiplayer = multiplayer(log_text) if log_text is not None else None
        welcome = [(None, "插件已连接，可以开始测试。")]
        if player:
            welcome.append(("flag:%s" % player, "本国国旗测试"))
        for concept in self.picked:
            welcome.append((concept, "图标测试：%s" % CONCEPT_ZH.get(concept, concept)))
        self._set_log(render(None, welcome, self.picked, max_lines=40))
        self.write_summary()

    def poll(self):
        try:
            return self.client.call("submit.poll", INPUT_BOX)
        except pipe_client.ProbeError:
            return None
        except OSError as exc:
            self.notes.append("submit.poll: %s" % exc)
            return None

    def world_skip_reason(self, mp):
        if self.mode != "single":
            return "多人模式，未执行整局读取"
        if mp is True:
            return "游戏日志显示多人模式，未执行整局读取"
        return None

    def handle_question(self, question):
        event = {"time": datetime.now().strftime("%H:%M:%S"), "question": question}
        text = read_text(self.game_log)
        mp = multiplayer(text) if text is not None else None
        self.multiplayer = mp
        event["multiplayer"] = mp
        event["log_updated"] = self._set_log(render(question, SAMPLE_ANSWERS, self.picked))
        player = self._try("player")
        event["player"] = player
        if player:
            body = self._try("country", player)
            if body is not None:
                ms, _, country_text = body.partition("\x1f")
                if not self.events:
                    self.out.write("country.txt", country_text)
                event["country"] = {"ms": ms, "size": len(country_text)}
        skip = self.world_skip_reason(mp)
        if skip:
            event["world"] = {"skipped": skip}
        elif not self.world_done:
            self.world_done = True
            world_path = str(self.out.path("world.txt").resolve())
            body = self._try("world", world_path)
            if body is not None:
                self.out.write("world.json", body)
                try:
                    event["world"] = json.loads(body)
                except ValueError:
                    event["world"] = {"error": "reply is not JSON", "raw": body[:200]}
        self.events.append(event)
        self._write_launch_lines()
        self._write_plugin_log()
        self.write_summary()

    def write_summary(self):
        status = self.status
        lines = [
            "第 0 步测试摘要",
            "生成时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "测试类型：%s" % ("单人" if self.mode == "single" else "多人"),
            "插件版本：%s" % status.get("plugin", "未知"),
            "游戏版本：%s" % (status.get("version") or "未识别"),
            "游戏程序：%s" % (status.get("exe") or "未知"),
            "进程号：%s" % status.get("pid", "未知"),
            "文字编码：%s（样例字节 %s）" % (self.encoding or "未判断，按 utf-8", self.encoding_hex or "无"),
            "£ 字节：%s" % self.pound.hex(),
            "标记（%s）：%s" % (MARKERS_KEY, self.markers if self.markers else "未读到"),
            "语言：%s" % (status.get("language") or "未知"),
            "模块：%s" % json.dumps(status.get("modules", {}), ensure_ascii=False),
            "Present 挂接：%s，frame_thread=%s，hwnd=%s"
            % (status.get("present"), status.get("frame_thread"), status.get("hwnd")),
            "图标：找到 %d 个，选中 %s" % (len(self.available), json.dumps(self.picked, ensure_ascii=False)),
            "多人模式（游戏日志）：%s" % self.multiplayer,
            "特征码（rva、出现次数）：",
        ]
        for name, info in status.get("scan", {}).items():
            lines.append("  %s = %s" % (name, json.dumps(info)))
        if self.missing:
            lines.append(missing_message(len(self.missing)) + "：" + "、".join(self.missing))
        lines.append("提问次数：%d" % len(self.events))
        for index, event in enumerate(self.events, 1):
            lines.append("第 %d 次提问 %s：%s" % (index, event["time"], event["question"]))
            lines.append("  面板写入：%s" % ("成功" if event["log_updated"] else "失败"))
            if "country" in event:
                lines.append("  本国数据：%s 毫秒，%d 字节" % (event["country"]["ms"], event["country"]["size"]))
            if "world" in event:
                lines.append("  整局读取：%s" % json.dumps(event["world"], ensure_ascii=False))
        if self.error:
            lines.append("错误：%s" % self.error)
        for note in self.notes:
            lines.append("备注：%s" % note)
        self.out.write("summary.txt", "\n".join(lines) + "\n")

    def finish(self):
        self.write_summary()


def run(client, out_dir, zip_path, game_log, mode, sleep=time.sleep, quit_check=lambda: False,
        notify=print, max_polls=None, poll_seconds=0.1, home=None):
    out = Report(out_dir, home=home)
    session = Session(client, out, game_log, mode, sleep=sleep, quit_check=quit_check, notify=notify)
    try:
        session.start()
        polls = 0
        while session.ready and (max_polls is None or polls < max_polls):
            if quit_check():
                break
            sleep(poll_seconds)
            polls += 1
            question = session.poll()
            if question:
                session.handle_question(question)
                out.zip_to(zip_path)
    except KeyboardInterrupt:
        pass
    finally:
        session.finish()
        out.zip_to(zip_path)
    return session


def console_quit_requested():
    if msvcrt is None:
        return False
    while msvcrt.kbhit():
        if msvcrt.getwch() in ("q", "Q"):
            return True
    return False


def ask_mode(ask=input):
    print("这次测试：1 单人  2 多人")
    while True:
        answer = ask("> ").strip()
        if answer in ("1", "2"):
            return "single" if answer == "1" else "multi"
        print("请输入 1 或 2。")


def new_report_name(base, now=None):
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    name = "report-" + stamp
    counter = 2
    while (base / name).exists() or (base / (name + ".zip")).exists():
        name = "report-%s-%d" % (stamp, counter)
        counter += 1
    return name


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    max_polls = int(argv[argv.index("--max-polls") + 1]) if "--max-polls" in argv else None
    mode = None
    if "--mode" in argv:
        raw = argv[argv.index("--mode") + 1]
        mode = "single" if raw in ("1", "single") else "multi"
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    base = Path(__file__).resolve().parent.parent
    name = new_report_name(base)
    out_dir = base / name
    zip_path = base / (name + ".zip")
    game_log = modinstall.user_dir(modinstall.documents_dir()) / "logs" / "game.log"
    try:
        if mode is None:
            mode = ask_mode()
        print("测试开始。请在游戏里按 Alt+C 或点左下角的“随军参谋”打开面板，用中文输入法输入问题后按回车。")
        print("测试结束后，在本窗口按 Q 键（或 Ctrl+C）生成报告。报告文件：%s" % zip_path.name)
        run(pipe_client.Client(pipe_client.PipeTransport()), out_dir, zip_path, game_log, mode,
            quit_check=console_quit_requested, notify=print, max_polls=max_polls)
    except KeyboardInterrupt:
        pass
    print("报告已生成：%s" % zip_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
