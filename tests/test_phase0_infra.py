"""Tests for Phase 0 runtime infrastructure (argv, stdin, bytes alias, convert, libm)."""

import shutil
import subprocess
import sys

import pytest

from magic.compile import compile_source
from magic.jit_runner import run_jit

HAS_GCC = shutil.which("gcc") is not None


def test_argv_intrinsic_jit():
    source = (
        "def main() -> int:\n"
        "    args: list[str] = __argv()\n"
        "    c: int = len(args)\n"
        "    if c >= 1:\n"
        "        first: str = args[0]\n"
        "        if __strlen(first) > 0:\n"
        "            return 1\n"
        "    return 0\n"
    )
    ir_text = compile_source(source)
    assert '@"__argv"' in ir_text
    assert run_jit(ir_text, "main", argv=["prog", "hello"]) == 1


def test_int64_float_convert_intrinsics():
    source = (
        "def main() -> int:\n"
        "    s: str = __int64_to_str(int64(9876543210))\n"
        "    n: int64 = __str_to_int64(s)\n"
        "    fs: str = __float64_to_str(float64(3.5))\n"
        "    f: float64 = __str_to_float64(fs)\n"
        "    if n == int64(9876543210):\n"
        "        if f > float64(3.4):\n"
        "            if f < float64(3.6):\n"
        "                return 1\n"
        "    return 0\n"
    )
    ir_text = compile_source(source)
    assert "magic_drop_str" in ir_text
    assert run_jit(ir_text, "main") == 1


def test_libm_sin_zero():
    source = (
        "def main() -> int:\n"
        "    v: float64 = __sin(float64(0.0))\n"
        "    if v == float64(0.0):\n"
        "        return 1\n"
        "    return 0\n"
    )
    ir_text = compile_source(source)
    assert "__sin" in ir_text
    assert run_jit(ir_text, "main") == 1


def test_bytes_type_alias_list_byte():
    source = (
        "def main() -> int:\n"
        "    xs: bytes = [byte(1), byte(2), byte(3)]\n"
        "    if len(xs) != 3:\n"
        "        return 0\n"
        "    if xs[1] != byte(2):\n"
        "        return 0\n"
        "    append(xs, byte(4))\n"
        "    if len(xs) != 4:\n"
        "        return 0\n"
        "    return 1\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 1


@pytest.mark.skipif(not HAS_GCC, reason="gcc required for argv runtime in AOT")
def test_argv_aot(tmp_path):
    from magic.build import build_executable

    source = (
        "def main():\n"
        "    args: list[str] = __argv()\n"
        "    if len(args) >= 2:\n"
        "        if __streq(args[1], \"magic\") == 1:\n"
        "            return 0\n"
        "    return 2\n"
    )
    ir_text = compile_source(source, emit_executable=True)
    out_exe = tmp_path / "argv.exe" if sys.platform == "win32" else tmp_path / "argv"
    build_executable(ir_text, out_exe, static=False)
    completed = subprocess.run(
        [str(out_exe), "magic"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0
