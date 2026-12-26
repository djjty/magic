"""Tests for LLVM debug info emission."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from magic.build import build_executable, emit_object_file
from magic.codegen import LLVMCodeGen
from magic.lexer import lex
from magic.parser import Parser
from magic.typechecker import typecheck


HAS_GCC = shutil.which("gcc") is not None


def _compile_ir(source: str, *, debug: bool = False) -> str:
    program = Parser(lex(source), source_file="sample.magic").parse()
    typecheck(program)
    return LLVMCodeGen().emit_module(program, emit_debug_info=debug)


def test_ir_contains_debug_metadata_when_enabled():
    source = (
        "def main() -> int:\n"
        "    x: int = 1\n"
        "    return x\n"
    )
    ir_text = _compile_ir(source, debug=True)
    assert "DISubprogram" in ir_text
    assert "DILocation" in ir_text
    assert "llvm.dbg.cu" in ir_text


def test_ir_has_no_debug_metadata_by_default():
    source = "def main() -> int:\n    return 0\n"
    ir_text = _compile_ir(source, debug=False)
    assert "DISubprogram" not in ir_text
    assert "DILocation" not in ir_text


@pytest.mark.skipif(not HAS_GCC, reason="gcc not available on PATH")
def test_debug_build_emits_object(tmp_path: Path):
    source = (
        "def main() -> int:\n"
        "    return 42\n"
    )
    ir_text = _compile_ir(source, debug=True)
    obj_path = tmp_path / "debug.o"
    emit_object_file(ir_text, obj_path, debug=True)
    assert obj_path.is_file()
    assert obj_path.stat().st_size > 0

    out_exe = tmp_path / "prog.exe" if shutil.which("gcc") else tmp_path / "prog"
    if out_exe.suffix != ".exe":
        import sys

        out_exe = tmp_path / ("prog.exe" if sys.platform == "win32" else "prog")
    build_executable(ir_text, out_exe, static=False, debug=True)
    assert out_exe.is_file()
