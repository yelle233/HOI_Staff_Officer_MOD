import importlib
import sys
from pathlib import Path

HELP = """随军参谋 0.4.0（实验版）

用法：
  python -m advisor            启动，等待游戏并回答问题（仅 Windows）
  python -m advisor --settings 打开模型设置页面（仅 Windows）
  python -m advisor --check    检查程序能否运行，不需要游戏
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
    for name in ("advisor.runtime", "advisor.settings", "codec_hoi", "icons", "pipe_client"):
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
    print("随军参谋 0.4.0 OK")
    return 0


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
    if sys.platform != "win32":
        print("随军参谋只能在 Windows 上运行。")
        return 1
    _probe_on_path()
    if "--settings" in argv:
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
