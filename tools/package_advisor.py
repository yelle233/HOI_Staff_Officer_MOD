"""Build the Windows Staff Officer release, not the diagnostic probe."""

import argparse
import sys
import tempfile
import zipfile
from pathlib import Path

if __package__:
    from . import package_probe as pp
else:  # python3 tools/package_advisor.py
    import package_probe as pp


ROOT = pp.ROOT
DEFAULT_DLL = pp.DEFAULT_DLL
DEFAULT_OUT = ROOT / "dist" / "hoi4-staff-officer-0.4.2.zip"
SOURCES = (
    "LICENSE", "THIRD_PARTY_NOTICES.md", "README.md",
    "advisor/__init__.py", "advisor/__main__.py", "advisor/setup.html",
    "advisor/settings.py", "advisor/transport.py", "advisor/focus.py",
    "advisor/guide.py", "advisor/coach.py", "advisor/events.py", "advisor/diagnostics.py", "advisor/trends.py",
    "advisor/playbook.py", "advisor/world.py",
    "advisor/answer.py", "advisor/providers.py", "advisor/desktop.py", "advisor/win32.py",
    "advisor/facts.py", "advisor/runtime.py", "advisor/capture.py", "advisor/observation.py",
    "advisor/dialogue.py", "advisor/readiness.py", "advisor/materiel.py",
    "advisor/council.py", "advisor/front.py", "advisor/strategy.py",
    "advisor/references.py", "advisor/ocr.ps1", "advisor/copilot/__init__.py",
    "advisor/copilot/clausewitz.py", "advisor/copilot/errors.py",
    "probe/pipe_client.py", "probe/modinstall.py", "probe/icons.py", "probe/codec_hoi.py",
)
MOD_FILES = (
    "mod/ai_advisor/descriptor.mod",
    "mod/ai_advisor/common/scripted_guis/ai_advisor.txt",
    "mod/ai_advisor/common/scripted_localisation/ai_advisor.txt",
    "mod/ai_advisor/interface/ai_advisor.gui",
    "mod/ai_advisor/localisation/english/ai_advisor_l_english.yml",
    "mod/ai_advisor/localisation/simp_chinese/ai_advisor_l_simp_chinese.yml",
)
PLUGIN = "payload/xinput1_3.dll"
GUI = "随军参谋.exe"
GUI_LABELS = ("参谋主页", "模型设置", "保存并启用")


def _runtime(embed_zip):
    if pp.sha256_of(embed_zip) != pp.EMBED_SHA256:
        raise ValueError("%s: SHA-256 mismatch, expected %s" % (embed_zip, pp.EMBED_SHA256))
    for name, data in pp._embed_entries(embed_zip):
        if name == pp.PTH_NAME:
            lines = data.decode("utf-8").splitlines()
            index = lines.index(".") + 1
            lines[index:index] = ["..", pp.PTH_EXTRA]
            data = ("\r\n".join(lines) + "\r\n").encode("utf-8")
        yield "python/" + name, data


def _sources(dll):
    paths = {name: ROOT / name for name in SOURCES}
    paths.update({"payload/" + name: ROOT / name for name in MOD_FILES})
    paths[PLUGIN] = Path(dll)
    paths[GUI] = Path(dll).with_name("staff_officer.exe")
    return paths


def check(zip_path, *, embed_zip=None, dll=None):
    """Verify names, text sources, runtime and the GUI's Chinese labels. With dll, the native files must also equal the build."""
    if embed_zip is None:
        embed_zip = pp.CACHE_DIR / pp.EMBED_NAME
    sources = _sources(dll if dll is not None else DEFAULT_DLL)
    expected = {}
    problems = []
    try:
        expected.update(_runtime(embed_zip))
        with zipfile.ZipFile(zip_path) as archive:
            names = set(archive.namelist())
            allowed = sources.keys() | expected.keys()
            if len(names) != len(archive.infolist()):
                problems.append("duplicate archive entries")
            problems.extend("missing " + name for name in sorted(allowed - names))
            problems.extend("unexpected " + name for name in sorted(names - allowed))
            for name in names & expected.keys():
                if archive.read(name) != expected[name]:
                    problems.append("incorrect content " + name)
            local_paths = [str(p).encode(enc) for p in (ROOT, Path.home()) if p.parent != p
                           for enc in ("utf-8", "utf-16-le")]
            for name in names & sources.keys():
                data = archive.read(name)
                if name == GUI and (not data.startswith(b"MZ")
                                    or not all(t.encode("utf-16-le") in data for t in GUI_LABELS)):
                    problems.append("missing Chinese dialog resources " + name)
                if (name not in (PLUGIN, GUI) or dll is not None) and data != sources[name].read_bytes():
                    problems.append("incorrect content " + name)
                if any(path in data for path in local_paths):
                    problems.append("local path in " + name)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        problems.append(str(exc))
    return problems


def build(out_zip, dll, embed_zip):
    out_zip = Path(out_zip)
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    # A failed build must never truncate the previous release. Only replace a
    # prior advisor bundle, even if --out was pointed at another archive.
    with tempfile.TemporaryDirectory(dir=out_zip.parent) as staging:
        candidate = Path(staging) / "advisor.zip"
        with zipfile.ZipFile(candidate, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in _runtime(embed_zip):
                archive.writestr(name, data)
            for name, path in _sources(dll).items():
                if any(p.is_symlink() or p.is_junction() for p in (*reversed(path.parents), path)):
                    raise ValueError("refusing linked source " + name)
                archive.write(path, name)
            names = set(archive.namelist())
        problems = check(candidate, embed_zip=embed_zip, dll=dll)
        if problems:
            raise ValueError("\n".join(problems))
        if out_zip.is_symlink() or out_zip.is_junction():
            raise FileExistsError(out_zip)
        if out_zip.exists():
            if not zipfile.is_zipfile(out_zip):
                raise FileExistsError(out_zip)
            with zipfile.ZipFile(out_zip) as previous:
                if set(previous.namelist()) != names:
                    raise FileExistsError(out_zip)
        candidate.replace(out_zip)
    return out_zip


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dll", type=Path, default=DEFAULT_DLL)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    try:
        out = build(args.out, args.dll, pp.fetch_embed())
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print("Packaging failed: %s" % exc, file=sys.stderr)
        return 1
    print("%s  %d bytes  sha256 %s" % (out, out.stat().st_size, pp.sha256_of(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
