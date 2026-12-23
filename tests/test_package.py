import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import package_probe as pp  # noqa: E402

CACHED_EMBED = ROOT / ".cache" / pp.EMBED_NAME


@pytest.fixture
def embed():
    if CACHED_EMBED.is_file() and pp.sha256_of(CACHED_EMBED) == pp.EMBED_SHA256:
        return CACHED_EMBED
    return pp.fetch_embed()


@pytest.fixture
def fake_dll(tmp_path):
    dll_bytes = b"MZ" + b"\0" * 64 + "HOI4 Staff Officer".encode("utf-16-le")
    path = tmp_path / "xinput1_3.dll"
    path.write_bytes(dll_bytes)
    return path


@pytest.fixture
def package(tmp_path, embed, fake_dll):
    return pp.build(tmp_path / "pkg.zip", fake_dll, embed)


def test_package_passes_its_own_check(package):
    assert pp.check(package) == []


def test_package_contains_launchers_python_probe_and_payload(package):
    with zipfile.ZipFile(package) as z:
        names = set(z.namelist())
    for name in ["安装.bat", "开始测试.bat", "卸载.bat", "使用说明.txt", "LICENSE", "THIRD_PARTY_NOTICES.md",
                 "python/python.exe", "python/python312.dll", "probe/probe.py", "probe/modinstall.py",
                 "payload/xinput1_3.dll", "payload/mod/ai_advisor/descriptor.mod",
                 "payload/mod/ai_advisor/interface/ai_advisor.gui"]:
        assert name in names, name
    assert not any(n.startswith(("tests/", "report/", "plugin/")) for n in names)


def test_launchers_are_crlf_and_switch_to_utf8_on_line_two(package):
    with zipfile.ZipFile(package) as z:
        for name in ["安装.bat", "开始测试.bat", "卸载.bat"]:
            data = z.read(name)
            assert data.count(b"\n") == data.count(b"\r\n"), name
            lines = data.split(b"\r\n")
            assert lines[0] == b"@echo off"
            assert lines[1] == b"chcp 65001 >nul"


def test_no_textures_and_only_embedded_executables(package):
    with zipfile.ZipFile(package) as z:
        names = z.namelist()
    assert not [n for n in names if n.lower().endswith((".dds", ".tga"))]
    exes = sorted(n for n in names if n.lower().endswith(".exe"))
    assert exes == ["python/python.exe", "python/pythonw.exe"]


def test_pth_points_python_at_probe_folder(package):
    with zipfile.ZipFile(package) as z:
        pth = z.read("python/python312._pth").decode("utf-8").splitlines()
    assert "..\\probe" in pth


def test_build_rejects_unexpected_embed(tmp_path, fake_dll):
    bogus = tmp_path / "bogus.zip"
    bogus.write_bytes(b"not python")
    with pytest.raises(ValueError, match="SHA-256"):
        pp.build(tmp_path / "out.zip", fake_dll, bogus)


def test_fetch_embed_accepts_matching_cache(tmp_path, embed):
    cache = tmp_path / "cache"
    cache.mkdir()
    shutil.copy(embed, cache / pp.EMBED_NAME)
    assert pp.fetch_embed(cache_dir=cache, url="http://invalid.example/unused") == cache / pp.EMBED_NAME


def test_fetch_embed_rejects_bad_download(tmp_path, monkeypatch):
    def fake_retrieve(url, filename):
        Path(filename).write_bytes(b"garbage")

    monkeypatch.setattr(urllib.request, "urlretrieve", fake_retrieve)
    with pytest.raises(ValueError, match="SHA-256"):
        pp.fetch_embed(cache_dir=tmp_path / "cache", url="http://invalid.example/x")
    assert not (tmp_path / "cache" / pp.EMBED_NAME).exists()


WINE = os.environ.get("HOI_WINE")
SHIPPED_DLL = ROOT / "plugin" / "build" / "xinput1_3.dll"
SHIPPED_HOST = ROOT / "plugin" / "build" / "host.exe"


@pytest.mark.skipif(not WINE or not SHIPPED_DLL.is_file(), reason="set HOI_WINE and build plugin/build")
def test_wine_end_to_end_from_shipped_zip(tmp_path):
    package = tmp_path / "pkg.zip"
    assert pp.main(["--dll", str(SHIPPED_DLL), "--out", str(package)]) == 0
    pkg = tmp_path / "unzipped"
    with zipfile.ZipFile(package) as z:
        z.extractall(pkg)
    host = tmp_path / "host"
    host.mkdir()
    shutil.copy(SHIPPED_HOST, host / "host.exe")
    shutil.copy(SHIPPED_DLL, host / "xinput1_3.dll")
    env = dict(os.environ, WINEDLLOVERRIDES="xinput1_3=n,b", WINEDEBUG="-all")
    host_proc = subprocess.Popen([WINE, str(host / "host.exe")], cwd=host, env=env,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(8)
        probe = subprocess.run(
            [WINE, str(pkg / "python" / "python.exe"), str(pkg / "probe" / "probe.py"), "--mode", "1",
             "--max-polls", "5"],
            cwd=pkg, env=dict(os.environ, WINEDEBUG="-all"), capture_output=True, text=True, timeout=240,
        )
    finally:
        host_proc.kill()
        host_proc.wait()
    assert probe.returncode == 0, probe.stdout + probe.stderr
    reports = sorted(p for p in pkg.glob("report-*") if p.is_dir())
    assert len(reports) == 1 and reports[0].is_dir()
    summary = (reports[0] / "summary.txt").read_text(encoding="utf-8")
    assert "插件版本：0.2.0" in summary
    assert "特征码（rva、出现次数）" in summary
    assert "文字模块不可用" in summary
    assert (pkg / (reports[0].name + ".zip")).is_file()
    status = json.loads((reports[0] / "status.json").read_text(encoding="utf-8"))
    assert status["supported"] is False
    assert status["present"] is False
    assert not any(status["modules"].values())
