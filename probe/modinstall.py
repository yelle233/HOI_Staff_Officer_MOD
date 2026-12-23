import ctypes
import re
import shutil
import subprocess
import sys
from pathlib import Path

GAME_APP_ID = "394360"
GAME_EXE = "hoi4.exe"
GAME_FOLDER = "Hearts of Iron IV"
MARKER = "HOI4 Staff Officer"
MOD_TITLE = "随军参谋"
PLUGIN_DLL = "xinput1_3.dll"
PLUGIN_LOG = "hoi4_ai_advisor.log"
MOD_DIR = "ai_advisor"
MOD_FILE = "ai_advisor.mod"
MOD_PATH_LINE = 'path="mod/ai_advisor"'
CREATE_NO_WINDOW = 0x08000000
FOLDERID_DOCUMENTS = "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"


class Refused(Exception):
    pass


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def documents_dir():
    try:
        shell32 = ctypes.WinDLL("shell32")
        ole32 = ctypes.WinDLL("ole32")
    except (AttributeError, OSError):
        return Path.home() / "Documents"
    guid = _GUID(0xFDD39AD0, 0x238F, 0x46AF, (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
    path = ctypes.c_wchar_p()
    hr = shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(path))
    if hr != 0:
        raise OSError("SHGetKnownFolderPath(FOLDERID_Documents) failed: %#x" % (hr & 0xFFFFFFFF))
    try:
        return Path(path.value)
    finally:
        ole32.CoTaskMemFree(path)


def user_dir(documents):
    return Path(documents) / "Paradox Interactive" / GAME_FOLDER


def is_ours_bytes(data):
    return MARKER.encode("utf-16-le") in data or MARKER.encode("ascii") in data


def plugin_is_ours(path):
    path = Path(path)
    return path.is_file() and is_ours_bytes(path.read_bytes())


def steam_root():
    try:
        import winreg
    except ImportError:
        return None
    candidates = [
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
    ]
    for hive, key, value in candidates:
        try:
            with winreg.OpenKey(hive, key) as k:
                path, _ = winreg.QueryValueEx(k, value)
                if path:
                    return Path(path)
        except OSError:
            continue
    return None


def library_paths(steam):
    libs = [Path(steam)]
    vdf = Path(steam) / "steamapps" / "libraryfolders.vdf"
    if vdf.is_file():
        text = vdf.read_text(encoding="utf-8", errors="replace")
        for raw in re.findall(r'"path"\s+"((?:[^"\\]|\\.)*)"', text):
            libs.append(Path(raw.replace("\\\\", "\\")))
    return libs


def find_game_dir(steam):
    if steam is None:
        return None
    for lib in library_paths(steam):
        manifest = lib / "steamapps" / ("appmanifest_%s.acf" % GAME_APP_ID)
        if not manifest.is_file():
            continue
        text = manifest.read_text(encoding="utf-8", errors="replace")
        m = re.search(r'"installdir"\s+"([^"]+)"', text)
        if not m:
            continue
        game = lib / "steamapps" / "common" / m.group(1)
        if (game / GAME_EXE).is_file():
            return game
    return None


def _tasklist():
    result = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq " + GAME_EXE, "/NH"],
        capture_output=True,
        text=True,
        creationflags=CREATE_NO_WINDOW,
    )
    return result.stdout


def game_running(list_processes=_tasklist):
    try:
        output = list_processes()
    except OSError:
        return False
    return GAME_EXE in output.lower()


def _check_mod_ours(mod_root):
    dst = mod_root / MOD_DIR
    launcher = mod_root / MOD_FILE
    if launcher.exists() and MOD_PATH_LINE not in launcher.read_text(encoding="utf-8", errors="replace"):
        raise Refused("mod/%s 不是本测试包的文件，已停止，未做任何修改。" % MOD_FILE)
    if dst.exists():
        descriptor = dst / "descriptor.mod"
        if not descriptor.is_file() or MOD_TITLE not in descriptor.read_text(encoding="utf-8", errors="replace"):
            raise Refused("mod/%s 不是本测试包的文件，已停止，未做任何修改。" % MOD_DIR)


def check_mod_target(user):
    _check_mod_ours(Path(user) / "mod")


def install_mod(user, mod_src):
    mod_root = Path(user) / "mod"
    mod_src = Path(mod_src)
    descriptor = (mod_src / "descriptor.mod").read_text(encoding="utf-8")
    _check_mod_ours(mod_root)
    mod_root.mkdir(parents=True, exist_ok=True)
    dst = mod_root / MOD_DIR
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(mod_src, dst)
    (mod_root / MOD_FILE).write_text(descriptor.rstrip("\n") + "\n" + MOD_PATH_LINE + "\n", encoding="utf-8", newline="\n")
    return dst


def uninstall_mod(user):
    mod_root = Path(user) / "mod"
    _check_mod_ours(mod_root)
    removed = []
    dst = mod_root / MOD_DIR
    launcher = mod_root / MOD_FILE
    if dst.exists():
        shutil.rmtree(dst)
        removed.append(str(dst))
    if launcher.exists():
        launcher.unlink()
        removed.append(str(launcher))
    return removed


def check_plugin_target(game_dir):
    target = Path(game_dir) / PLUGIN_DLL
    if target.exists() and not plugin_is_ours(target):
        raise Refused("游戏目录里已有另一个 %s，已停止安装，未覆盖。" % PLUGIN_DLL)
    return target


def install_plugin(game_dir, dll_src):
    target = check_plugin_target(game_dir)
    shutil.copyfile(dll_src, target)
    return target


def uninstall_plugin(game_dir):
    removed, skipped = [], []
    game = Path(game_dir)
    target = game / PLUGIN_DLL
    if target.exists():
        if plugin_is_ours(target):
            target.unlink()
            removed.append(str(target))
        else:
            skipped.append(str(target))
    log = game / PLUGIN_LOG
    if log.is_file():
        log.unlink()
        removed.append(str(log))
    return removed, skipped


def _ask_game_dir():
    while True:
        raw = input("找不到游戏目录。请粘贴游戏安装目录（里面有 hoi4.exe 的文件夹），直接回车跳过：").strip().strip('"')
        if not raw:
            return None
        game = Path(raw)
        if (game / GAME_EXE).is_file():
            return game
        print("这个目录里没有 hoi4.exe，请重新输入。")


def _resolve_game_dir():
    game = find_game_dir(steam_root())
    if game is None:
        game = _ask_game_dir()
    return game


PERMISSION_HINT = "复制文件失败（{error}）。请先关闭钢铁雄心4，然后右键“安装.bat”或“卸载.bat”，选择“以管理员身份运行”。"


def main(argv, base=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    base = Path(base) if base else Path(__file__).resolve().parent.parent
    action = argv[1] if len(argv) > 1 else ""
    if action not in ("install", "uninstall"):
        print("用法：modinstall.py install | uninstall")
        return 2
    if game_running():
        print("钢铁雄心4 正在运行，请先关闭游戏再继续。")
        return 3
    game = _resolve_game_dir()
    try:
        if action == "install":
            if game is None:
                print("没有找到游戏目录，已停止安装。")
                return 4
            check_mod_target(user_dir(documents_dir()))
            check_plugin_target(game)
            dll = install_plugin(game, base / "payload" / PLUGIN_DLL)
            print("已放入插件：%s" % dll)
            mod = install_mod(user_dir(documents_dir()), base / "payload" / "mod" / MOD_DIR)
            print("已安装模组：%s" % mod)
            print("请打开启动器，在“模组”页启用“随军参谋”。")
            return 0
        if game is not None:
            removed, skipped = uninstall_plugin(game)
            for path in removed:
                print("已删除：%s" % path)
            for path in skipped:
                print("未删除（不是本插件）：%s" % path)
        else:
            print("没有找到游戏目录，跳过插件卸载。")
        for path in uninstall_mod(user_dir(documents_dir())):
            print("已删除：%s" % path)
        return 0
    except Refused as exc:
        print(str(exc))
        return 5
    except OSError as exc:
        print(PERMISSION_HINT.format(error=exc))
        return 6


if __name__ == "__main__":
    sys.exit(main(sys.argv))
