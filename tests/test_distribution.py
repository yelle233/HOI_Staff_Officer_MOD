import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from unittest.mock import Mock

import pytest

from tools import package_probe as pp

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "probe"))
import modinstall as mi  # noqa: E402
from advisor import __main__ as entry  # noqa: E402

TITLE = "随军参谋（Staff Officer）"
PROBE_DESCRIPTOR = 'name="随军参谋（第 0 步测试包）"\nversion="0.1.0-probe"\n'
MOD = ROOT / "mod/ai_advisor"
MOD_FILES = {
    "descriptor.mod", "common/scripted_guis/ai_advisor.txt", "common/scripted_localisation/ai_advisor.txt",
    "interface/ai_advisor.gui",
    "localisation/english/ai_advisor_l_english.yml", "localisation/simp_chinese/ai_advisor_l_simp_chinese.yml",
}
SOURCES = {
    "LICENSE", "THIRD_PARTY_NOTICES.md", "README.md", "advisor/__init__.py", "advisor/__main__.py",
    "advisor/setup.html", "advisor/settings.py", "advisor/transport.py", "advisor/focus.py", "advisor/guide.py",
    "advisor/coach.py", "advisor/events.py", "advisor/diagnostics.py", "advisor/trends.py", "advisor/playbook.py", "advisor/world.py", "advisor/answer.py", "advisor/facts.py", "advisor/runtime.py",
    "advisor/capture.py", "advisor/observation.py", "advisor/references.py", "advisor/ocr.ps1",
    "advisor/dialogue.py", "advisor/readiness.py", "advisor/materiel.py",
    "advisor/council.py", "advisor/front.py", "advisor/strategy.py",
    "advisor/providers.py", "advisor/desktop.py", "advisor/win32.py",
    "advisor/copilot/__init__.py", "advisor/copilot/clausewitz.py", "advisor/copilot/errors.py",
    "probe/pipe_client.py", "probe/modinstall.py", "probe/icons.py", "probe/codec_hoi.py",
}
DLL = b"MZ" + "HOI4 Staff Officer plugin\0".encode("utf-16-le")
GUI_BYTES = b"MZ" + "参谋主页\0模型设置\0保存并启用\0".encode("utf-16-le")
PROBE_DLL = b"MZ" + "HOI4 Staff Officer probe plugin\0".encode("utf-16-le")
GAME_RUNNING_HINT = "钢铁雄心4 可能正在运行或无法确认进程状态，请先关闭游戏再继续。"


def test_release_title_and_disconnected_instructions():
    descriptor = (MOD / "descriptor.mod").read_text(encoding="utf-8").splitlines()
    assert {f'name="{TITLE}"', 'version="0.4.2"', 'supported_version="1.20.*"'} <= set(descriptor)
    assert TITLE in (ROOT / "probe/使用说明.txt").read_text(encoding="utf-8").splitlines()[5]
    for lang in ("english", "simp_chinese"):
        text = (MOD / f"localisation/{lang}/ai_advisor_l_{lang}.yml").read_text(encoding="utf-8")
        assert text.startswith(f"\ufeffl_{lang}:")
        assert 'AI_ADVISOR_LOG:0 "请先运行“随军参谋.exe”安装插件，再启动参谋。"' in text
        assert "随军参谋.exe" in next(line for line in text.splitlines() if "AI_ADVISOR_STATUS:" in line)
        assert not re.search(r"\.bat\b", text)
        assert "Alt+C" in text


@pytest.fixture
def machine(tmp_path, monkeypatch):
    base = tmp_path / "package"
    shutil.copytree(MOD, base / "payload/mod/ai_advisor")
    (base / "payload" / mi.PLUGIN_DLL).write_bytes(DLL + b"new")
    game = tmp_path / "game"
    game.mkdir()
    (game / "hoi4.exe").write_bytes(b"game")
    docs = tmp_path / "docs"
    monkeypatch.setattr(mi, "game_running", lambda: False)
    monkeypatch.setattr(mi, "_resolve_game_dir", lambda: game)
    monkeypatch.setattr(mi, "documents_dir", lambda: docs)
    return base, game, mi.user_dir(docs) / "mod"


def run(base, action="install"):
    return mi.main(["modinstall.py", action], base=base)


def files(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("error", [
    OSError("tasklist unavailable"),
    subprocess.CalledProcessError(1, "tasklist"),
    subprocess.TimeoutExpired("tasklist", 10),
])
def test_game_running_refuses_failed_process_checks(error):
    assert mi.game_running(Mock(side_effect=error)) is True


@pytest.mark.parametrize("output, expected", [
    ("", True),
    (" \r\n", True),
    ("INFO: No tasks are running which match the specified criteria.\r\n", False),
    ("HOI4.exe                   1234 Console                    1    123,456 K\r\n", True),
])
def test_game_running_requires_nonempty_output(output, expected):
    assert mi.game_running(lambda: output) is expected


def test_tasklist_checks_exit_status_and_limits_wait(monkeypatch):
    tasklist = Mock(side_effect=subprocess.CalledProcessError(1, "tasklist"))
    monkeypatch.setattr(subprocess, "run", tasklist)
    assert mi.game_running() is True
    tasklist.assert_called_once_with(
        ["tasklist", "/FI", "IMAGENAME eq hoi4.exe", "/NH"],
        capture_output=True, creationflags=mi.CREATE_NO_WINDOW, check=True, timeout=10,
    )


def test_tasklist_decodes_non_ascii_output(monkeypatch):
    result = subprocess.CompletedProcess("tasklist", 0, stdout=b"hoi4.exe \xff\r\n")
    monkeypatch.setattr(subprocess, "run", Mock(return_value=result))
    assert mi._tasklist() == "hoi4.exe \ufffd\r\n"


def test_running_game_refuses_before_prompt(machine, monkeypatch, capsys):
    base, _, _ = machine
    monkeypatch.setattr(mi, "game_running", lambda: True)
    monkeypatch.setattr(mi, "_resolve_game_dir", lambda: pytest.fail("asked for game directory"))
    assert run(base) == 3
    assert GAME_RUNNING_HINT in capsys.readouterr().out


@pytest.mark.parametrize("action", ["install", "mod-only", "uninstall"])
def test_game_starting_during_preflight_refuses_before_backups(machine, monkeypatch, capsys, action):
    base, game, mods = machine
    assert run(base) == 0
    (game / mi.PLUGIN_DLL).write_bytes(PROBE_DLL)
    (mods / mi.MOD_DIR / "interface/ai_advisor.gui").write_bytes(b"my edits")
    before = files(game), files(mods)
    monkeypatch.setattr(mi, "game_running", Mock(side_effect=[False, True]))
    assert run(base, action) == 3
    assert GAME_RUNNING_HINT in capsys.readouterr().out
    assert (files(game), files(mods)) == before
    assert not any(game.glob("*.backup-*"))
    assert not any(mods.glob("*.backup-*"))
    assert not any(mods.parent.glob("*.backup-*"))


@pytest.mark.parametrize("foreign", [
    b"MZunrelated.dll",
    b"MZHOI4 Staff Officer plugin\0",
    b"MZ" + "HOI4 Staff Officer\0".encode("utf-16-le"),
    b"MZ" + "HOI4 Staff Officer plugin helper\0".encode("utf-16-le"),
    DLL[:-2],  # unterminated description
    DLL[2:],  # missing MZ header
], ids=["unrelated", "ascii", "bare-marker", "longer-description", "unterminated", "no-header"])
def test_incomplete_or_foreign_plugin_is_never_replaced_or_removed(machine, foreign):
    base, game, mods = machine
    (game / mi.PLUGIN_DLL).write_bytes(foreign)
    before = files(game)
    assert run(base) == 5
    assert run(base, "uninstall") == 0
    assert files(game) == before
    assert not mods.exists()


@pytest.mark.parametrize("existing", [None, b"foreign", DLL])
def test_mod_only_does_not_even_locate_game(machine, monkeypatch, existing):
    base, game, mods = machine
    (base / "payload" / mi.PLUGIN_DLL).unlink()
    if existing:
        (game / mi.PLUGIN_DLL).write_bytes(existing)
    (game / "winhttp.dll").write_bytes(b"another plugin")
    before = files(game)
    monkeypatch.setattr(mi, "_resolve_game_dir", lambda: pytest.fail("mod-only looked for a game directory"))
    assert run(base, "mod-only") == 0
    assert files(game) == before
    assert files(mods / mi.MOD_DIR) == files(MOD)
    assert (mods / mi.MOD_FILE).read_text(encoding="utf-8").endswith(mi.MOD_PATH_LINE + "\n")


def test_upgrade_backs_up_entire_probe_and_plugin_before_replacement(machine):
    base, game, mods = machine
    dst = mods / mi.MOD_DIR
    shutil.copytree(MOD, dst)
    (dst / "descriptor.mod").write_text(PROBE_DESCRIPTOR, encoding="utf-8")
    (dst / "interface/ai_advisor.gui").write_bytes(b"my edits")
    (mods / mi.MOD_FILE).write_text(PROBE_DESCRIPTOR + mi.MOD_PATH_LINE + "\n", encoding="utf-8")
    (game / mi.PLUGIN_DLL).write_bytes(PROBE_DLL)
    old = files(mods)
    assert run(base) == 0
    assert files(dst) == files(MOD)
    assert TITLE in (mods / mi.MOD_FILE).read_text(encoding="utf-8")
    assert (game / mi.PLUGIN_DLL).read_bytes() == DLL + b"new"
    assert not any(mods.glob("*.backup-*"))
    backup = next(p for p in mods.parent.glob("*.backup-*") if p.is_dir())
    assert files(backup) == old
    assert PROBE_DLL in files(game).values()
    (dst / "interface/ai_advisor.gui").write_bytes(b"second edits")
    assert run(base) == 0
    assert not any(mods.glob("*.backup-*"))
    assert files(backup) == old
    assert b"second edits" in files(mods.parent).values()


@pytest.mark.parametrize("upgrading", [False, True])
def test_failed_last_write_rolls_back_both_destinations(machine, monkeypatch, upgrading):
    base, game, mods = machine
    if upgrading:
        assert run(base) == 0
        (game / mi.PLUGIN_DLL).write_bytes(DLL + b"previous")
        (mods / mi.MOD_DIR / "interface/ai_advisor.gui").write_bytes(b"my edits")
    original = files(mods)
    replace = os.replace

    def fail_launcher(src, dest, **kwargs):
        if Path(dest) == mods / mi.MOD_FILE:
            assert (game / mi.PLUGIN_DLL).read_bytes() == DLL + b"new"
            if upgrading:
                assert DLL + b"previous" in files(game).values()
                assert b"my edits" in files(mods.parent).values()
                assert not any(mods.glob("*.backup-*"))
            raise PermissionError("launcher locked")
        return replace(src, dest, **kwargs)

    monkeypatch.setattr(os, "replace", fail_launcher)
    assert run(base) == 6
    if upgrading:
        assert (game / mi.PLUGIN_DLL).read_bytes() == DLL + b"previous"
        assert {path: (mods / path).read_bytes() for path in original} == original
    else:
        assert not (game / mi.PLUGIN_DLL).exists()
        assert not (mods / mi.MOD_DIR).exists()
        assert not (mods / mi.MOD_FILE).exists()


def test_failed_uninstall_restores_plugin_edited_mod_and_launcher(machine, monkeypatch):
    base, game, mods = machine
    assert run(base) == 0
    dst = mods / mi.MOD_DIR
    (dst / "interface/ai_advisor.gui").write_bytes(b"local changes")
    before = files(game), files(mods)
    rmdir = Path.rmdir

    def locked(path):
        if path == dst:
            raise PermissionError("directory locked")
        rmdir(path)

    monkeypatch.setattr(Path, "rmdir", locked)
    assert run(base, "uninstall") == 6
    assert files(game) == before[0]
    assert {path: (mods / path).read_bytes() for path in before[1]} == before[1]


@pytest.mark.parametrize("case", ["foreign", "missing-launcher", "mixed", "extra", "directory", "bad-name"])
def test_uncertain_ownership_refuses_before_install_or_uninstall(machine, case):
    base, game, mods = machine
    assert run(base) == 0
    dst = mods / mi.MOD_DIR
    launcher = mods / mi.MOD_FILE
    if case == "foreign":
        launcher.write_text('name="Other"\n' + mi.MOD_PATH_LINE, encoding="utf-8")
    if case == "missing-launcher":
        launcher.unlink()
    if case == "mixed":
        launcher.write_text(PROBE_DESCRIPTOR + mi.MOD_PATH_LINE + "\n", encoding="utf-8")
    if case == "extra":
        (dst / "interface/personal.txt").write_bytes(b"mine")
    if case == "directory":
        (dst / "my directory").mkdir()
    if case == "bad-name":
        (dst / "descriptor.mod").write_text('name="另一个随军参谋"', encoding="utf-8")
    before = files(game), files(mods)
    for action in ("install", "uninstall"):
        assert run(base, action) == 5
        assert (files(game), files(mods)) == before


@pytest.mark.parametrize("case", ["dll", "launcher", "nested", "broken", "ancestor", "junction"])
def test_links_and_junctions_are_refused_before_writes(machine, case, tmp_path, monkeypatch):
    base, game, mods = machine
    assert run(base) == 0
    dst = mods / mi.MOD_DIR
    path = {"dll": game / mi.PLUGIN_DLL, "launcher": mods / mi.MOD_FILE,
            "nested": dst / "interface/ai_advisor.gui", "broken": dst / "descriptor.mod",
            "ancestor": mods, "junction": dst / "common/scripted_guis"}[case]
    if case == "junction":
        monkeypatch.setattr(Path, "is_junction", lambda self: self == path)
    else:
        other = tmp_path / "elsewhere"
        path.rename(other)
        path.symlink_to(tmp_path / "missing" if case == "broken" else other, target_is_directory=other.is_dir())
    before = files(tmp_path)
    for action in ("install", "uninstall"):
        assert run(base, action) == 5
        assert files(tmp_path) == before


@pytest.mark.parametrize("invalid", ["foreign-dll", "missing-gui", "source-link"])
def test_bad_payload_does_not_create_or_replace_anything(machine, invalid):
    base, game, mods = machine
    src = base / "payload/mod/ai_advisor"
    if invalid == "foreign-dll":
        (base / "payload" / mi.PLUGIN_DLL).write_bytes(b"MZ" + mi.MARKER.encode("utf-16-le"))
    elif invalid == "missing-gui":
        (src / "interface/ai_advisor.gui").unlink()
    else:
        (src / "interface/ai_advisor.gui").unlink()
        (src / "interface/ai_advisor.gui").symlink_to(src / "descriptor.mod")
    before = files(game)
    assert run(base) != 0
    assert files(game) == before
    assert not mods.exists()


def test_uninstall_skips_foreign_plugin_logs_and_other_mods(machine):
    base, game, mods = machine
    (game / mi.PLUGIN_LOG).write_bytes(b"existing log")
    (game / "version.dll").write_bytes(b"other plugin")
    assert run(base) == 0
    (game / mi.PLUGIN_DLL).write_bytes(b"foreign")
    (mods / "other.mod").write_bytes(b"other mod")
    before = files(game)
    assert run(base, "uninstall") == 0
    assert files(game) == before
    assert not (mods / mi.MOD_DIR).exists() and not (mods / mi.MOD_FILE).exists()
    assert (mods / "other.mod").read_bytes() == b"other mod"


@pytest.fixture
def distribution(tmp_path, monkeypatch):
    from tools import package_advisor as package

    root = tmp_path / "private user"
    for name in SOURCES:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, path)
    shutil.copytree(MOD, root / "mod/ai_advisor")
    for name in ("report-1.zip", "save.hoi4", "tests/test.py", ".cache/hoi4.exe", "probe/probe.py",
                 "advisor/key.json", "advisor/copilot/extra.py", "mod/ai_advisor/texture.dds"):
        path = root / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"excluded")
    dll = tmp_path / mi.PLUGIN_DLL
    dll.write_bytes(DLL)
    (tmp_path / "staff_officer.exe").write_bytes(GUI_BYTES)
    embed = tmp_path / pp.EMBED_NAME
    with zipfile.ZipFile(embed, "w") as runtime:
        for name in ("python.exe", "pythonw.exe", "python312.dll", "python312.zip", "LICENSE.txt"):
            runtime.writestr(name, b"runtime")
        runtime.writestr(pp.PTH_NAME, b"python312.zip\r\n.\r\n\r\n#import site\r\n")
    monkeypatch.setattr(pp, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(pp, "EMBED_SHA256", pp.sha256_of(embed))
    monkeypatch.setattr(package, "ROOT", root)
    return package, tmp_path / "distribution.zip", dll, embed


def test_distribution_exact_allowlist_runtime_and_gui_executable(distribution, tmp_path):
    package, out, dll, embed = distribution
    assert package.DEFAULT_OUT == ROOT / "dist/hoi4-staff-officer-0.4.2.zip"
    assert {"advisor/capture.py", "advisor/observation.py", "advisor/references.py", "advisor/ocr.ps1"} <= SOURCES
    assert package.build(out, dll, embed) == out
    assert package.check(out) == []
    with zipfile.ZipFile(out) as z, zipfile.ZipFile(embed) as runtime:
        expected = SOURCES | {"随军参谋.exe", "payload/xinput1_3.dll"}
        expected |= {"payload/mod/ai_advisor/" + name for name in MOD_FILES}
        expected |= {"python/" + name for name in runtime.namelist()}
        assert sorted(z.namelist()) == sorted(expected)
        assert [n for n in z.namelist() if "/" not in n and n.endswith(".exe")] == ["随军参谋.exe"]
        assert not any(n.lower().endswith(".bat") for n in z.namelist())
        assert z.read("随军参谋.exe") == dll.with_name("staff_officer.exe").read_bytes()
        for name in expected:
            data = z.read(name)
            assert str(tmp_path).encode() not in data and str(Path.home()).encode() not in data
            if name.startswith("python/") and not name.endswith("._pth"):
                assert data == runtime.read(name.removeprefix("python/"))
        pth = z.read("python/python312._pth").decode().splitlines()
        assert pth == ["python312.zip", ".", "..", "..\\probe", "", "#import site"]
    with zipfile.ZipFile(out, "a") as z:
        z.writestr("python/private.txt", "secret")
        z.writestr("probe/probe.py", "unwanted")
    problems = "\n".join(package.check(out))
    assert "private.txt" in problems and "probe.py" in problems


FORMAL_TEXT = [
    ROOT / "README.md", ROOT / "probe/modinstall.py", ROOT / "advisor/runtime.py", ROOT / "advisor/__main__.py",
    ROOT / "advisor/setup.html", ROOT / "advisor/desktop.py", ROOT / "advisor/win32.py",
    ROOT / "plugin/launcher.cpp", ROOT / "plugin/launcher.rc", *sorted(MOD.rglob("*.yml")),
]


def test_formal_release_text_names_no_batch_file_and_uses_the_exe():
    for path in FORMAL_TEXT:
        assert not re.search(r"\.bat\b", path.read_text(encoding="utf-8")), path
    launcher = (ROOT / "plugin/launcher.cpp").read_text(encoding="utf-8")
    assert "随军参谋异常退出。请完整解压后重试，或运行 python\\\\python.exe -m advisor --check。" in launcher
    assert "删除此配置" in (ROOT / "plugin/launcher.rc").read_text(encoding="utf-8")
    assert "删除此模型" not in (ROOT / "plugin/launcher.rc").read_text(encoding="utf-8")


def test_permission_hint_keeps_the_admin_advice_without_a_batch_file():
    assert not re.search(r"\.bat\b", mi.PERMISSION_HINT) and "随军参谋.exe" in mi.PERMISSION_HINT
    assert "管理员" in mi.PERMISSION_HINT


def test_package_failures_do_not_replace_any_archive(distribution):
    package, out, dll, embed = distribution
    other = out.with_name("other.zip")
    with zipfile.ZipFile(other, "w") as unrelated:
        unrelated.writestr("mine", "other data")
    saved = other.read_bytes()
    with pytest.raises(FileExistsError):
        package.build(other, dll, embed)
    assert other.read_bytes() == saved
    package.build(out, dll, embed)
    previous = out.read_bytes()
    (package.ROOT / "README.md").write_text(str(package.ROOT), encoding="utf-8")
    with pytest.raises(ValueError, match="local path"):
        package.build(out, dll, embed)
    assert out.read_bytes() == previous
    (package.ROOT / "README.md").unlink()
    with pytest.raises(FileNotFoundError):
        package.build(out, dll, embed)
    assert out.read_bytes() == previous
    embed.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="SHA-256"):
        package.build(out, dll, embed)
    assert out.read_bytes() == previous


def test_build_refuses_linked_source_folders(distribution, tmp_path):
    package, out, dll, embed = distribution
    copilot = package.ROOT / "advisor/copilot"
    copilot.rename(tmp_path / "elsewhere")
    copilot.symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    with pytest.raises(ValueError, match="linked source"):
        package.build(out, dll, embed)
    assert not out.exists()


def test_check_fails_without_the_ocr_script(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(entry, "OCR_SCRIPT", tmp_path / "missing.ps1")
    assert entry.check() == 1
    assert "找不到" in capsys.readouterr().out


def test_check_reports_the_release_version(capsys):
    assert entry.check() == 0
    assert "0.4.2 OK" in capsys.readouterr().out


def test_dashboard_install_update_and_uninstall(machine):
    from advisor.desktop import inspect_install, manage
    base, game, mods = machine
    user = mods.parent
    assert inspect_install(base, user, game).action == "install"
    manage("install", base, user, game)
    assert inspect_install(base, user, game).action == "start"
    (game / mi.PLUGIN_DLL).write_bytes(DLL + b"old")
    assert inspect_install(base, user, game).action == "update"
    manage("uninstall", base, user, game)
    assert inspect_install(base, user, game).action == "install"


def test_dashboard_reports_foreign_files_and_a_missing_game_without_changes(machine, tmp_path):
    from advisor.desktop import inspect_install
    base, game, mods = machine
    user = mods.parent
    (game / mi.PLUGIN_DLL).write_bytes(b"not ours")
    before = files(tmp_path)
    assert inspect_install(base, user, game).action == "blocked"
    assert files(tmp_path) == before
    assert inspect_install(base, user, None).action == "choose"


def test_mod_only_dashboard_action_installs_the_mod_without_a_game(machine):
    from advisor.desktop import manage
    base, game, mods = machine
    result = manage("mod-only", base, mods.parent, None)
    assert result.code == 0 and (mods / "ai_advisor").is_dir()
    assert not (game / mi.PLUGIN_DLL).exists()


def test_unknown_action_is_refused_before_anything_is_written(machine):
    base, game, mods = machine
    result = mi.perform("delete-everything", base, mods.parent, game)
    assert result.code == 2 and not mods.exists()


def test_build_rejects_a_gui_without_utf16_chinese_labels_and_keeps_the_previous_release(distribution, tmp_path):
    package, out, dll, embed = distribution
    package.build(out, dll, embed)
    previous = out.read_bytes()
    (tmp_path / "staff_officer.exe").write_bytes(b"MZ" + "参谋主页 模型设置 保存并启用".encode("utf-8"))
    with pytest.raises(ValueError, match="missing Chinese dialog resources"):
        package.build(out, dll, embed)
    assert out.read_bytes() == previous


def test_check_detects_stale_modified_or_mislabelled_native_and_source_files(distribution, tmp_path):
    package, out, dll, embed = distribution
    package.build(out, dll, embed)
    assert package.check(out, dll=dll) == []
    gui = tmp_path / "staff_officer.exe"
    saved = gui.read_bytes()
    gui.write_bytes(saved + b"\0changed")
    assert "incorrect content 随军参谋.exe" in package.check(out, dll=dll)
    gui.write_bytes(saved)
    dll.write_bytes(DLL + b"changed")
    assert "incorrect content payload/xinput1_3.dll" in package.check(out, dll=dll)
    dll.write_bytes(DLL)
    readme = package.ROOT / "README.md"
    original = readme.read_bytes()
    readme.write_bytes(original + b"\nstale edit")
    assert "incorrect content README.md" in package.check(out)
    readme.write_bytes(original)
    assert package.check(out, dll=dll) == []
