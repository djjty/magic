"""RFC 004: extern fn ABI validation."""

import shutil
import subprocess

import pytest

from magic.build import build_executable
from magic.compile import compile_source
from magic.errors import MagicCompileError


def test_extern_accepts_scalars():
    source = (
        "extern fn add(a: int, b: int) -> int\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    ir = compile_source(source)
    assert "declare" in ir and "add" in ir


def test_extern_rejects_result_return():
    source = (
        "extern fn bad() -> Result[int, int]\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicCompileError, match="Option/Result"):
        compile_source(source)


def test_extern_rejects_str_param():
    source = (
        "extern fn bad(s: str) -> int\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicCompileError, match="C-representable"):
        compile_source(source)


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc required for native FFI")
def test_extern_function_pointer_arguments_and_results_use_the_c_abi(tmp_path):
    helper = tmp_path / "callbacks.c"
    helper.write_text(
        "typedef int (*Callback)(int);\n"
        "static int plus_one(int n) { return n + 1; }\n"
        "Callback return_c_callback(void) { return plus_one; }\n"
        "int call_c_callback(Callback cb, int n) { return cb(n); }\n",
        encoding="utf-8",
    )
    source = """
extern fn return_c_callback() -> fn(int) -> int
extern fn call_c_callback(cb: fn(int) -> int, n: int) -> int

def increment(n: int) -> int:
    return n + 1

def main() -> int:
    callback: fn(int) -> int = return_c_callback()
    return callback(19) + call_c_callback(increment, 21)
"""
    target = tmp_path / "ffi_probe.exe"
    build_executable(
        compile_source(source.lstrip(), emit_executable=True), target, extra_c_sources=[helper],
    )
    assert subprocess.run([str(target)], check=False).returncode == 42
