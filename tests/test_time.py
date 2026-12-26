"""Tests for Phase 1 time intrinsics."""

import shutil

import pytest

from magic.compile import compile_source
from magic.jit_runner import run_jit

HAS_GCC = shutil.which("gcc") is not None


def test_time64_positive():
    source = (
        "def main() -> int:\n"
        "    t: int64 = __time64()\n"
        "    if t > int64(0):\n"
        "        return 1\n"
        "    return 0\n"
    )
    assert run_jit(compile_source(source), "main") == 1


def test_monotonic_and_sleep():
    source = (
        "def main() -> int:\n"
        "    before: int64 = __monotonic_ms()\n"
        "    _: int = __sleep_ms(40)\n"
        "    after: int64 = __monotonic_ms()\n"
        "    if after >= before:\n"
        "        ms: int64 = __now_ms()\n"
        "        if ms > int64(0):\n"
        "            return 1\n"
        "    return 0\n"
    )
    ir_text = compile_source(source)
    assert "__monotonic_ms" in ir_text
    assert run_jit(ir_text, "main") == 1


@pytest.mark.skipif(not HAS_GCC, reason="gcc required for time runtime JIT library")
def test_time64_aot(tmp_path):
    from magic.build import build_executable

    source = (
        "def main():\n"
        "    t: int64 = __time64()\n"
        "    if t > int64(0):\n"
        "        return 0\n"
        "    return 1\n"
    )
    ir_text = compile_source(source, emit_executable=True)
    out_exe = tmp_path / "time64.exe"
    build_executable(ir_text, out_exe, static=False)
    import subprocess
    import sys

    completed = subprocess.run([str(out_exe)], capture_output=True, text=True, check=False)
    assert completed.returncode == 0
