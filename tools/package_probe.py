import argparse
import hashlib
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EMBED_URL = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"
EMBED_NAME = "python-3.12.10-embed-amd64.zip"
EMBED_SHA256 = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"
CACHE_DIR = ROOT / ".cache"
PROBE_DIR = ROOT / "probe"
MOD_DIR = ROOT / "mod" / "ai_advisor"
DEFAULT_DLL = ROOT / "plugin" / "build" / "xinput1_3.dll"
DEFAULT_OUT = ROOT / "dist" / "hoi4-staff-officer-probe.zip"
ROOT_SCRIPTS = ["安装.bat", "开始测试.bat", "卸载.bat", "使用说明.txt"]
PROBE_MODULES = ["pipe_client.py", "icons.py", "modinstall.py", "report.py", "probe.py", "codec_hoi.py"]
PTH_NAME = "python312._pth"
PTH_EXTRA = "..\\probe"
ALLOWED_EXE = {"python/python.exe", "python/pythonw.exe"}
FORBIDDEN_SUFFIXES = (".dds", ".tga", ".exe")


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def fetch_embed(cache_dir=CACHE_DIR, url=EMBED_URL):
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / EMBED_NAME
    if target.is_file() and sha256_of(target) == EMBED_SHA256:
        return target
    with tempfile.TemporaryDirectory() as tmp:
        part = Path(tmp) / EMBED_NAME
        urllib.request.urlretrieve(url, part)
        if sha256_of(part) != EMBED_SHA256:
            raise ValueError("%s: SHA-256 mismatch, expected %s" % (EMBED_NAME, EMBED_SHA256))
        shutil.move(str(part), target)
    return target


def _embed_entries(embed_zip):
    with zipfile.ZipFile(embed_zip) as src:
        for info in src.infolist():
            if info.is_dir():
                continue
            yield info.filename, src.read(info)


def _tree_files(root):
    for path in sorted(Path(root).rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
            yield path


def build(out_zip, dll, embed_zip):
    embed_zip = Path(embed_zip)
    if sha256_of(embed_zip) != EMBED_SHA256:
        raise ValueError("%s: SHA-256 mismatch, expected %s" % (embed_zip.name, EMBED_SHA256))
    out_zip = Path(out_zip)
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    if out_zip.exists():
        out_zip.unlink()
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as out:
        for name in ROOT_SCRIPTS:
            out.write(PROBE_DIR / name, name)
        out.write(ROOT / "LICENSE", "LICENSE")
        out.write(ROOT / "THIRD_PARTY_NOTICES.md", "THIRD_PARTY_NOTICES.md")
        for name, data in _embed_entries(embed_zip):
            arcname = "python/" + name
            if name == PTH_NAME:
                text = data.decode("utf-8")
                lines = text.splitlines()
                lines.insert(lines.index(".") + 1 if "." in lines else 0, PTH_EXTRA)
                data = ("\r\n".join(lines) + "\r\n").encode("utf-8")
            out.writestr(arcname, data)
        for module in PROBE_MODULES:
            out.write(PROBE_DIR / module, "probe/" + module)
        out.write(dll, "payload/xinput1_3.dll")
        for path in _tree_files(MOD_DIR):
            out.write(path, "payload/mod/ai_advisor/" + path.relative_to(MOD_DIR).as_posix())
    return out_zip


def check(zip_path):
    problems = []
    with zipfile.ZipFile(zip_path) as z:
        names = set(z.namelist())
        required = ROOT_SCRIPTS + ["LICENSE", "THIRD_PARTY_NOTICES.md", "python/python.exe", "python/python312.dll",
                                   "python/" + PTH_NAME, "payload/xinput1_3.dll",
                                   "payload/mod/ai_advisor/descriptor.mod",
                                   "payload/mod/ai_advisor/interface/ai_advisor.gui",
                                   "payload/mod/ai_advisor/common/scripted_guis/ai_advisor.txt",
                                   "payload/mod/ai_advisor/common/scripted_localisation/ai_advisor.txt"]
        required += ["probe/" + m for m in PROBE_MODULES]
        required += ["payload/mod/ai_advisor/localisation/simp_chinese/ai_advisor_l_simp_chinese.yml",
                     "payload/mod/ai_advisor/localisation/english/ai_advisor_l_english.yml"]
        for name in required:
            if name not in names:
                problems.append("missing " + name)
        for name in names:
            lower = name.lower()
            if lower.endswith(FORBIDDEN_SUFFIXES) and name not in ALLOWED_EXE:
                problems.append("forbidden file " + name)
            if "__pycache__" in name or lower.startswith("tests/") or lower.startswith("report"):
                problems.append("unexpected " + name)
        for name in ROOT_SCRIPTS[:3]:
            data = z.read(name)
            if b"\r\n" not in data or data.replace(b"\r\n", b"").find(b"\n") != -1:
                problems.append(name + " is not CRLF")
            if data.split(b"\r\n")[1] != b"chcp 65001 >nul":
                problems.append(name + " does not run chcp 65001 on line 2")
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--dll", default=str(DEFAULT_DLL))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args(argv)
    embed = fetch_embed()
    out = build(args.out, Path(args.dll), embed)
    problems = check(out)
    if problems:
        print("\n".join(problems))
        return 1
    print("%s  %d bytes  sha256 %s" % (out, out.stat().st_size, sha256_of(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
