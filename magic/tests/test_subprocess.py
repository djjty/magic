"""Tests for stdlib subprocess.magic."""

import shutil
import sys

import pytest

from magic.compile import compile_file
from magic.jit_runner import run_jit


def _jit(tmp_path, source: str) -> int:
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    return run_jit(compile_file(main_mod), "main")


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc required for subprocess JIT runtime")
def test_subprocess_run_exit_code(tmp_path):
    if sys.platform == "win32":
        cmd = "cmd /C exit 42"
    else:
        cmd = "exit 42"
    source = (
        "import subprocess\n\n"
        "def main():\n"
        f"    code: int = subprocess.run(\"{cmd}\")\n"
        "    if code == 42:\n"
        "        return 1\n"
        "    return 0\n"
    )
    assert _jit(tmp_path, source) == 1


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc required for subprocess JIT runtime")
def test_subprocess_run_capture(tmp_path):
    if sys.platform == "win32":
        cmd = "cmd /C echo hello"
    else:
        cmd = "echo hello"
    source = (
        "import subprocess\n"
        "import str\n\n"
        "def main():\n"
        f"    out: str = subprocess.run_capture(\"{cmd}\")\n"
        "    if __strlen(out) < 5:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1
