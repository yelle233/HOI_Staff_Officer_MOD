import importlib
import sys
from pathlib import Path

HELP = """随军参谋 0.4.2（实验版）

用法：
  python -m advisor            启动，等待游戏并回答问题（仅 Windows）
  python -m advisor --desktop  打开原生仪表盘（仅 Windows）
  python -m advisor --settings 直接打开原生模型设置页（仅 Windows）
  python -m advisor --web-settings 旧浏览器设置页，仅用于排错（仅 Windows）
  python -m advisor --check    检查程序能否运行，不需要游戏
  python -m advisor --health   执行开局红绿灯体检（插件/播放集/铁人/模型）
  python -m advisor --country-shape 只在本机输出本国数据结构（仅 Windows，不含数值与名称）
  python -m advisor --help     显示本说明
"""

ROOT = Path(__file__).resolve().parent.parent
SETUP_PAGE = Path(__file__).resolve().parent / "setup.html"
OCR_SCRIPT = Path(__file__).resolve().parent / "ocr.ps1"


def _probe_on_path():
    probe = str(ROOT / "probe")
    if probe not in sys.path:
        sys.path.insert(0, probe)


def check():
    _probe_on_path()
    for name in ("advisor.runtime", "advisor.settings", "advisor.desktop", "advisor.providers", "advisor.win32",
                 "advisor.world", "advisor.novice", "advisor.designer", "advisor.combat_diag",
                 "advisor.opener", "advisor.health", "advisor.aar", "codec_hoi", "icons", "pipe_client"):
        importlib.import_module(name)
    from advisor.facts import snapshot
    if not SETUP_PAGE.is_file():
        print("检查失败：找不到设置页面")
        return 1
    if not OCR_SCRIPT.is_file():
        print("检查失败：找不到 OCR 脚本 ocr.ps1")
        return 1
    if snapshot("GER", "fuel_status={fuel=10 max_fuel=100}").get("fuel_pct") != 10:
        print("检查失败：快照结果不正确")
        return 1
    print("随军参谋 0.4.2 OK")
    return 0


def show_country_shape(client):
    """Local stdout only: the schema of the current own country, without values, names, IDs or counts."""
    from advisor.facts import TAG, country_shape, read_country
    from advisor.runtime import _status_dict, _valid_pid
    refused = "无法读取本国结构，请确认游戏已就绪并重试。"
    try:
        before = _status_dict(client.call("status"))
        player = client.call("player")
        if not before or before.get("supported") is not True or not _valid_pid(before.get("pid")):
            print(refused)
            return 1
        if not isinstance(player, str) or not TAG.fullmatch(player):
            print(refused)
            return 1
        body = client.call("country", player)
        if not isinstance(body, str):
            print(refused)
            return 1
        _, country = read_country(player, body.partition("\x1f")[2])
        after = _status_dict(client.call("status"))
        if (country is None or not after or after.get("supported") is not True
                or after.get("pid") != before.get("pid") or client.call("player") != player):
            print(refused)
            return 1
        print("\n".join(country_shape(country, player)))
        return 0
    except Exception:
        print(refused)
        return 1


def _utf8_console():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if sys.platform == "win32":
        _utf8_console()
    if "--help" in argv or "-h" in argv:
        sys.stdout.write(HELP)
        return 0
    if "--check" in argv:
        return check()
    if "--health" in argv:
        _probe_on_path()
        from advisor import desktop, health, settings
        from advisor.transport import ModelError
        store = settings.Store()
        try:
            active = store.load()
            unreadable = False
        except ModelError:
            active = None
            unreadable = True
        panel_size = store.panel_size()
        user, game = desktop.locate(None)
        inst = desktop.inspect_install(ROOT, user, game, panel_size=panel_size)
        report = health.run_health_check(
            ROOT, user, game, inst, active, unreadable, store=store, panel_size=panel_size
        )
        print(health.format_cli_report(report))
        return 0
    if sys.platform != "win32":
        print("随军参谋只能在 Windows 上运行。")
        return 1
    _probe_on_path()
    if "--country-shape" in argv:
        import pipe_client
        return show_country_shape(pipe_client.Client(pipe_client.PipeTransport()))
    if "--desktop" in argv or "--settings" in argv:
        from advisor import desktop
        return desktop.open_window(settings="--settings" in argv)
    if "--web-settings" in argv:
        from advisor import settings
        from advisor.transport import ModelError
        try:
            settings.configure(settings.Store())
        except ModelError as exc:
            print(str(exc))
            return 1
        except Exception:
            print("设置没有完成，请重试。")
            return 1
        return 0
    from advisor import runtime
    return runtime.run()


if __name__ == "__main__":
    sys.exit(main())
