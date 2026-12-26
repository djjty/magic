"""Tests for Phase 1 filesystem intrinsics."""

import shutil
import sys

import pytest

from magic.compile import compile_source
from magic.jit_runner import run_jit

HAS_GCC = shutil.which("gcc") is not None


def test_fs_roundtrip_jit(tmp_path):
    data_file = tmp_path / "payload.txt"
    data_file.write_text("magic-fs", encoding="utf-8")
    path_lit = str(data_file).replace("\\", "\\\\")
    source = (
        "def main() -> int:\n"
        f'    out_path: str = "{path_lit}.out"\n'
        f'    h: int64 = __fs_open("{path_lit}", "rb")\n'
        "    if h == int64(0):\n"
        "        return 0\n"
        "    body: str = __fs_read_all(h)\n"
        "    _: int = __fs_close(h)\n"
        f'    w: int64 = __fs_open(out_path, "wb")\n'
        "    if w == int64(0):\n"
        "        return 0\n"
        "    _: int = __fs_write(w, body)\n"
        "    _: int = __fs_close(w)\n"
        f'    if __fs_exists(out_path) == 1:\n'
        "        return 1\n"
        "    return 0\n"
    )
    ir_text = compile_source(source)
    assert "__fs_open" in ir_text
    assert run_jit(ir_text, "main") == 1
    assert (tmp_path / "payload.txt.out").read_text(encoding="utf-8") == "magic-fs"


def test_handle_drop_closes_on_scope_exit(tmp_path):
    path_lit = str(tmp_path / "drop_me.txt").replace("\\", "\\\\")
    source = (
        "class FileHandle:\n"
        "    handle: int64\n"
        "\n"
        "    def __init__(self) -> None:\n"
        "        self.handle = int64(0)\n"
        "\n"
        "def main() -> int:\n"
        f'    path: str = "{path_lit}"\n'
        "    f: FileHandle = FileHandle()\n"
        '    f.handle = __fs_open(path, "wb")\n'
        "    if f.handle == int64(0):\n"
        "        return 0\n"
        "    _: int = __fs_write(f.handle, \"x\")\n"
        "    return 1\n"
    )
    ir_text = compile_source(source)
    assert "magic_handle_close" in ir_text
    assert run_jit(ir_text, "main") == 1
    # Drop should have closed the handle; reopening for append should still work.
    source2 = (
        "def main() -> int:\n"
        f'    h: int64 = __fs_open("{path_lit}", "ab")\n'
        "    if h == int64(0):\n"
        "        return 0\n"
        "    _: int = __fs_close(h)\n"
        "    return 1\n"
    )
    assert run_jit(compile_source(source2), "main") == 1


@pytest.mark.skipif(not HAS_GCC, reason="gcc required for fs runtime JIT library")
def test_fs_aot(tmp_path):
    from magic.build import build_executable

    data_file = tmp_path / "aot.txt"
    data_file.write_text("aot", encoding="utf-8")
    path_lit = str(data_file).replace("\\", "\\\\")
    source = (
        "def main():\n"
        f'    h: int64 = __fs_open("{path_lit}", "rb")\n'
        "    if h == int64(0):\n"
        "        return 1\n"
        "    _: int = __fs_close(h)\n"
        "    return 0\n"
    )
    ir_text = compile_source(source, emit_executable=True)
    out_exe = tmp_path / "fs.exe" if sys.platform == "win32" else tmp_path / "fs"
    build_executable(ir_text, out_exe, static=False)
    import subprocess

    completed = subprocess.run([str(out_exe)], capture_output=True, text=True, check=False)
    assert completed.returncode == 0
