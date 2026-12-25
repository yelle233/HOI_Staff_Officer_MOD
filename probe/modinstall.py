import ctypes
import os
import re
import stat
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

GAME_APP_ID = "394360"
GAME_EXE = "hoi4.exe"
GAME_FOLDER = "Hearts of Iron IV"
MARKER = "HOI4 Staff Officer"
MOD_TITLE = "随军参谋"
RELEASE_TITLE = MOD_TITLE + "（Staff Officer）"
PROBE_TITLE = MOD_TITLE + "（第 0 步测试包）"
PLUGIN_DLL = "xinput1_3.dll"
PLUGIN_LOG = "hoi4_ai_advisor.log"
MOD_DIR = "ai_advisor"
MOD_FILE = "ai_advisor.mod"
MOD_PATH_LINE = 'path="mod/ai_advisor"'
MOD_FILES = {
    "descriptor.mod",
    "interface/ai_advisor.gui",
    "common/scripted_guis/ai_advisor.txt",
    "common/scripted_localisation/ai_advisor.txt",
    "localisation/english/ai_advisor_l_english.yml",
    "localisation/simp_chinese/ai_advisor_l_simp_chinese.yml",
}
MOD_FOLDERS = {p.as_posix() for name in MOD_FILES for p in Path(name).parents}
PANEL_PRESETS = {
    "compact": {
        "y": -556, "w": 380, "h": 456, "cmd_x": 378,
        "log_w": 354, "log_h": 290, "log_mw": 330, "log_mh": 286,
        "q_xs": (2, 96, 190, 284), "q_y": 338, "ql_y": 344,
        "status_y": 374, "status_mw": 348,
        "input_y": 398, "input_w": 348, "edit_w": 332,
    },
    "standard": None,
    "large": {
        "y": -740, "w": 540, "h": 640, "cmd_x": 538,
        "log_w": 514, "log_h": 474, "log_mw": 490, "log_mh": 470,
        "q_xs": (16, 154, 292, 430), "q_y": 522, "ql_y": 528,
        "status_y": 558, "status_mw": 508,
        "input_y": 582, "input_w": 508, "edit_w": 492,
    },
}


def render_panel_gui(gui_bytes: bytes, panel_size: str = "standard") -> bytes:
    """Transform ai_advisor.gui coordinates for compact/large tiers; standard is byte-identical."""
    preset = PANEL_PRESETS.get(panel_size)
    if not preset:
        return gui_bytes
    text = gui_bytes.decode("utf-8")
    replacements = (
        ("position = { x = 10 y = -606 }", f"position = {{ x = 10 y = {preset['y']} }}"),
        ("size = { width = 420 height = 506 }", f"size = {{ width = {preset['w']} height = {preset['h']} }}"),
        ("position = { x = 418 y = 4 }", f"position = {{ x = {preset['cmd_x']} y = 4 }}"),
        ("size = { width = 394 height = 340 }", f"size = {{ width = {preset['log_w']} height = {preset['log_h']} }}"),
        ("maxWidth = 370\r\n\t\t\t\tmaxHeight = 336", f"maxWidth = {preset['log_mw']}\r\n\t\t\t\tmaxHeight = {preset['log_mh']}"),
        ("maxWidth = 370\n\t\t\t\tmaxHeight = 336", f"maxWidth = {preset['log_mw']}\n\t\t\t\tmaxHeight = {preset['log_mh']}"),
        ("position = { x = 16 y = 388 }", f"position = {{ x = {preset['q_xs'][0]} y = {preset['q_y']} }}"),
        ("position = { x = 16 y = 394 }", f"position = {{ x = {preset['q_xs'][0]} y = {preset['ql_y']} }}"),
        ("position = { x = 114 y = 388 }", f"position = {{ x = {preset['q_xs'][1]} y = {preset['q_y']} }}"),
        ("position = { x = 114 y = 394 }", f"position = {{ x = {preset['q_xs'][1]} y = {preset['ql_y']} }}"),
        ("position = { x = 212 y = 388 }", f"position = {{ x = {preset['q_xs'][2]} y = {preset['q_y']} }}"),
        ("position = { x = 212 y = 394 }", f"position = {{ x = {preset['q_xs'][2]} y = {preset['ql_y']} }}"),
        ("position = { x = 310 y = 388 }", f"position = {{ x = {preset['q_xs'][3]} y = {preset['q_y']} }}"),
        ("position = { x = 310 y = 394 }", f"position = {{ x = {preset['q_xs'][3]} y = {preset['ql_y']} }}"),
        ("position = { x = 16 y = 424 }", f"position = {{ x = 16 y = {preset['status_y']} }}"),
        ("maxWidth = 388", f"maxWidth = {preset['status_mw']}"),
        ("position = { x = 16 y = 448 }", f"position = {{ x = 16 y = {preset['input_y']} }}"),
        ("size = { width = 388 height = 34 }", f"size = {{ width = {preset['input_w']} height = 34 }}"),
        ("size = { x = 372 y = 22 }", f"size = {{ x = {preset['edit_w']} y = 22 }}"),
    )
    for old, new in replacements:
        text = text.replace(old, new)
    return text.encode("utf-8")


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
    return data.startswith(b"MZ") and any(
        (MARKER + suffix + "\0").encode("utf-16-le") in data
        for suffix in (" probe plugin", " plugin")
    )


def plugin_is_ours(path):
    try:
        return is_ours_bytes(_read_file(Path(path)) or b"")
    except Refused:
        return False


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
        creationflags=CREATE_NO_WINDOW,
        check=True,
        timeout=10,
    )
    return result.stdout.decode("ascii", "replace")


def game_running(list_processes=_tasklist):
    try:
        output = list_processes()
    except (OSError, subprocess.SubprocessError):
        return True
    return not output.strip() or GAME_EXE in output.lower()


def _refuse(path):
    raise Refused("无法确认文件归属或路径不安全：%s。已停止，未做任何修改。" % path)


def _exists(path, *, directory=False):
    """Only accept ordinary files/directories, including for dangling links."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if path.is_junction() or stat.S_ISLNK(info.st_mode):
        _refuse(path)
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            _refuse(path)
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        _refuse(path)
    return True


def _check_parents(path):
    for parent in reversed(path.parents):
        _exists(parent, directory=True)


def _read_file(path):
    _check_parents(path)
    return path.read_bytes() if _exists(path) else None


def _title(path, data, *, launcher=False):
    try:
        lines = data.decode("utf-8-sig").splitlines()
    except UnicodeDecodeError:
        _refuse(path)
    fields = {"name": [], "path": [], "archive": []}
    for line in lines:
        key, _, value = line.partition("#")[0].partition("=")
        key = key.strip().lower()
        if key in fields:
            fields[key].append(value.strip())
    expected_path = [MOD_PATH_LINE.partition("=")[2]] if launcher else []
    if fields["archive"] or fields["path"] != expected_path:
        _refuse(path)
    for title in (PROBE_TITLE, RELEASE_TITLE):
        if fields["name"] == ['"%s"' % title]:
            return title
    _refuse(path)


def _read_mod(root):
    """Validate every entry before descending; never follow a tree-wide glob."""
    files, folders = {}, []

    def visit(folder):
        for child in folder.iterdir():
            name = child.relative_to(root).as_posix()
            if name in MOD_FILES and _exists(child):
                files[name] = child.read_bytes()
            elif name in MOD_FOLDERS and _exists(child, directory=True):
                visit(child)
            else:
                _refuse(child)
        folders.append(folder)  # children first, for empty-directory removal

    _check_parents(root)
    if not _exists(root, directory=True):
        _refuse(root)
    visit(root)
    title = _title(root / "descriptor.mod", files.get("descriptor.mod", b""))
    return title, files, folders


def _check_mod_ours(mod_root):
    dst, launcher = mod_root / MOD_DIR, mod_root / MOD_FILE
    data = _read_file(launcher)
    if not _exists(dst, directory=True) and data is None:
        return {}, []
    title, files, folders = _read_mod(dst)
    if data is None or _title(launcher, data, launcher=True) != title:
        _refuse(launcher)
    old = {dst / name: content for name, content in files.items()}
    old[launcher] = data
    return old, folders


def _replace(path, data):
    if data is None:
        path.unlink()
        return
    temp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temp:
            temp.write(data)
        os.replace(temp.name, path)
    except BaseException:
        Path(temp.name).unlink(missing_ok=True)
        raise


@dataclass
class _Change:
    """A preflighted group of files sharing a backup location."""

    root: Path
    before: dict
    after: dict
    remove_dirs: tuple = ()
    backup_root: Path | None = None

    def schedule(self, plan):
        if plan is None:  # standalone public helper
            _apply([self])
        else:
            plan.append(self)

    def backup(self):
        if not self.before:
            return
        # Also retain known mod files on uninstall: they can contain local edits.
        if not self.after and not self.remove_dirs:
            return
        prefix = next(iter(self.before)).relative_to(self.root).parts[0]
        backup = Path(tempfile.mkdtemp(prefix=prefix + ".backup-", dir=self.backup_root or self.root))
        for path, data in self.before.items():
            saved = backup / path.relative_to(self.root)
            saved.parent.mkdir(parents=True, exist_ok=True)
            saved.write_bytes(data)
        print("原文件已备份：%s" % backup)


def _apply(plan):
    # Both destinations and the entire payload have been checked. Finish all
    # backups first; publish only whole files, with undo in reverse order.
    for change in plan:
        change.backup()
    with ExitStack() as undo:
        for change in plan:
            updates = change.after or dict.fromkeys(change.before)
            for path, data in updates.items():
                original = change.before.get(path)
                if _read_file(path) != original:
                    _refuse(path)
                for parent in reversed(path.parents):
                    if not parent.exists():
                        parent.mkdir()
                        undo.callback(parent.rmdir)
                _replace(path, data)
                undo.callback(_replace, path, original)
            for folder in change.remove_dirs:
                folder.rmdir()
                undo.callback(folder.mkdir)
        undo.pop_all()


def check_mod_target(user):
    _check_mod_ours(Path(user) / "mod")


def install_mod(user, mod_src, *, _plan=None, panel_size="standard"):
    mod_root = Path(user) / "mod"
    old, _ = _check_mod_ours(mod_root)
    title, files, _ = _read_mod(Path(mod_src))
    if title == RELEASE_TITLE and files.keys() != MOD_FILES:
        _refuse(mod_src)
    gui_key = "interface/ai_advisor.gui"
    if gui_key in files:
        files = dict(files)
        files[gui_key] = render_panel_gui(files[gui_key], panel_size)
    dst = mod_root / MOD_DIR
    new = {dst / name: data for name, data in files.items()}
    descriptor = files["descriptor.mod"].rstrip(b"\r\n")
    new[mod_root / MOD_FILE] = descriptor + b"\n" + MOD_PATH_LINE.encode() + b"\n"
    # Keep backups outside mod/ so game launchers never scan backup descriptors as duplicate mods.
    _Change(mod_root, old, new, backup_root=Path(user)).schedule(_plan)
    return dst


def uninstall_mod(user, *, _plan=None):
    mod_root = Path(user) / "mod"
    old, folders = _check_mod_ours(mod_root)
    if not old:
        return []
    _Change(mod_root, old, {}, tuple(folders), backup_root=Path(user)).schedule(_plan)
    return [str(mod_root / MOD_DIR), str(mod_root / MOD_FILE)]


def _plugin_target(game_dir):
    target = Path(game_dir) / PLUGIN_DLL
    data = _read_file(target)
    if data is not None and not is_ours_bytes(data):
        raise Refused("游戏目录里已有另一个 %s，已停止安装，未覆盖。" % PLUGIN_DLL)
    return target, {target: data} if data is not None else {}


def check_plugin_target(game_dir):
    return _plugin_target(game_dir)[0]


def install_plugin(game_dir, dll_src, *, _plan=None):
    target, old = _plugin_target(game_dir)
    data = _read_file(Path(dll_src))
    if not data or not is_ours_bytes(data):
        _refuse(dll_src)
    _Change(target.parent, old, {target: data}).schedule(_plan)
    return target


def uninstall_plugin(game_dir, *, _plan=None):
    target = Path(game_dir) / PLUGIN_DLL
    data = _read_file(target)
    if data is None:
        return [], []
    if not is_ours_bytes(data):
        return [], [str(target)]
    _Change(target.parent, {target: data}, {}).schedule(_plan)
    return [str(target)], []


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


GAME_RUNNING_HINT = "钢铁雄心4 可能正在运行或无法确认进程状态，请先关闭游戏再继续。"
PERMISSION_HINT = "复制文件失败（{error}）。请先关闭钢铁雄心4，然后重新打开随军参谋.exe 再试；若仍失败，请以管理员身份运行随军参谋.exe（程序不会自动提升权限）。"


@dataclass(frozen=True)
class Status:
    code: int
    lines: tuple = ()


ACTIONS = ("install", "update", "mod-only", "uninstall")


def _build(action, base, user, game, *, panel_size="standard"):
    """Preflight every destination and return (plan, info). Nothing is written here."""
    plan, info = [], {}
    user = Path(user)
    if action == "uninstall":
        removed, skipped = uninstall_plugin(game, _plan=plan) if game is not None else ([], [])
        info["removed"], info["skipped"] = removed, skipped
        info["removed"] = removed + uninstall_mod(user, _plan=plan)
        return plan, info
    if action in ("install", "update") and game is not None:
        info["dll"] = install_plugin(game, Path(base) / "payload" / PLUGIN_DLL, _plan=plan)
    info["mod"] = install_mod(user, Path(base) / "payload" / "mod" / MOD_DIR, _plan=plan, panel_size=panel_size)
    return plan, info


def _messages(action, game, info):
    if action == "uninstall":
        lines = ["没有找到游戏目录，跳过插件卸载。"] if game is None else []
        lines += ["已删除：%s" % path for path in info["removed"]]
        return lines + ["未删除（不是本插件）：%s" % path for path in info["skipped"]]
    lines = ["已放入插件：%s" % info["dll"]] if "dll" in info else []
    return lines + ["已安装模组：%s" % info["mod"],
                    "请打开启动器，在“模组”页启用“%s”。" % RELEASE_TITLE]


def perform(action, base, user, game, *, _checked=False, panel_size="standard"):
    """Non-interactive install, update, mod-only or uninstall. The caller owns prompts and console output."""
    if action not in ACTIONS:
        return Status(2, ("未知操作，已停止，未做任何修改。",))
    if not _checked and game_running():
        return Status(3, (GAME_RUNNING_HINT,))
    try:
        if action in ("install", "update") and game is None:
            return Status(4, ("没有找到游戏目录，已停止安装。",))
        plan, info = _build(action, base, user, game, panel_size=panel_size)
        # The game may have started during the directory prompt or preflight.
        if game_running():
            return Status(3, (GAME_RUNNING_HINT,))
        _apply(plan)
        return Status(0, tuple(_messages(action, game, info)))
    except Refused as exc:
        return Status(5, (str(exc),))
    except OSError as exc:
        return Status(6, (PERMISSION_HINT.format(error=exc),))


def apply_panel_size(base, user, panel_size, *, _checked=False):
    """Update only interface/ai_advisor.gui when the mod is already installed and game is closed."""
    if panel_size not in PANEL_PRESETS:
        return Status(2, ("未知面板尺寸档位。",))
    if not _checked and game_running():
        return Status(3, ("已保存尺寸偏好。游戏仍在运行，关闭游戏后再切换或重开游戏生效。",))
    try:
        mod_root = Path(user) / "mod"
        old, _ = _check_mod_ours(mod_root)
        if not old:
            return Status(0, ("已保存尺寸偏好，安装模组时会自动应用。",))
        gui_src = Path(base) / "payload" / "mod" / MOD_DIR / "interface" / "ai_advisor.gui"
        src_bytes = _read_file(gui_src)
        if not src_bytes:
            return Status(4, ("找不到源界面文件，已保存偏好。",))
        target = mod_root / MOD_DIR / "interface" / "ai_advisor.gui"
        rendered = render_panel_gui(src_bytes, panel_size)
        if old.get(target) == rendered:
            return Status(0, ("当前面板尺寸已是最新。",))
        _Change(mod_root, {target: old[target]}, {target: rendered}, backup_root=Path(user)).schedule(None)
        return Status(0, ("已更新游戏内面板尺寸，重启游戏后生效。",))
    except Refused as exc:
        return Status(5, (str(exc),))
    except OSError as exc:
        return Status(6, (PERMISSION_HINT.format(error=exc),))


def inspect(base, user, game, *, panel_size="standard"):
    """(state, detail) with no writes and no process check: choose, blocked, install, update or ready."""
    if game is None or not (Path(game) / GAME_EXE).is_file():
        return "choose", "没有找到游戏目录"
    try:
        plan, _ = _build("install", base, user, game, panel_size=panel_size)
    except Refused as exc:
        return "blocked", str(exc)
    except OSError as exc:
        return "blocked", PERMISSION_HINT.format(error=exc)
    changed = [change for change in plan if change.before != change.after]
    if not changed:
        return "ready", "已是最新版本"
    return ("update" if any(change.before for change in changed) else "install"), "需要写入游戏或模组文件"


def main(argv, base=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    base = Path(base) if base else Path(__file__).absolute().parent.parent
    action = argv[1] if len(argv) > 1 else ""
    if action not in ("install", "mod-only", "uninstall"):
        print("用法：modinstall.py install | mod-only | uninstall")
        return 2
    if game_running():
        print(GAME_RUNNING_HINT)
        return 3
    try:
        game = None if action == "mod-only" else _resolve_game_dir()
        user = user_dir(documents_dir())
    except OSError as exc:
        print(PERMISSION_HINT.format(error=exc))
        return 6
    result = perform(action, base, user, game, _checked=True)
    for line in result.lines:
        print(line)
    return result.code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
