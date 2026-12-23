import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "plugin" / "src"


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs host g++")
def test_native_core_checks(tmp_path):
    exe = tmp_path / "test_core"
    subprocess.run(
        [
            "g++", "-std=c++17", "-Wall", "-Wextra", "-I", str(SRC),
            str(ROOT / "tests" / "native" / "test_core.cpp"), str(SRC / "core.cpp"), "-o", str(exe),
        ],
        check=True,
    )
    result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "all native core checks passed" in result.stdout
