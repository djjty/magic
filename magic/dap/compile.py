"""Compile Magic source to a debug executable for DAP sessions."""

from __future__ import annotations

import re
from pathlib import Path

from magic.async_transform import transform_async
from magic.build import build_executable
from magic.codegen import LLVMCodeGen
from magic.compile import _prepare_program
from magic.modules import ModuleLoader, default_search_paths
from magic.ownership import check_ownership
from magic.parser import parse_source
from magic.typechecker import typecheck


def _link_debug_executable(ir_text: str, out_path: Path) -> Path:
    # LLVM treats a missing DICompileUnit emissionKind as NoDebug, even when
    # DISubprogram/DILocation metadata is present in the input IR.
    ir_text = re.sub(
        r"(^!\d+ = distinct !DICompileUnit\()(?![^\n]*\bemissionKind:)",
        r"\g<1>emissionKind: FullDebug, ",
        ir_text,
        flags=re.MULTILINE,
    )
    return build_executable(ir_text, out_path, debug=True, opt_level=0, static=False)


def compile_debug_executable(source_path: Path, out_path: Path) -> Path:
    """Compile a .magic file to a native executable with DWARF debug info."""
    resolved = source_path.resolve()
    loader = ModuleLoader(search_paths=default_search_paths(resolved.parent))
    loaded = loader.load(resolved)
    program = loader.merge(loaded)
    program.source_file = str(resolved)
    program = _prepare_program(program)
    typecheck(program)
    program = transform_async(program)
    check_ownership(program)
    ir_text = LLVMCodeGen().emit_module(
        program,
        emit_executable=True,
        emit_debug_info=True,
    )
    return _link_debug_executable(ir_text, out_path)


def compile_debug_source(source: str, out_path: Path, *, source_file: str | None = None) -> Path:
    """Compile in-memory Magic source to a debug executable."""
    parsed = parse_source(source, source_file=source_file, recover=False)
    program = parsed.program
    if source_file:
        program.source_file = source_file
    program = _prepare_program(program)
    typecheck(program)
    program = transform_async(program)
    check_ownership(program)
    ir_text = LLVMCodeGen().emit_module(
        program,
        emit_executable=True,
        emit_debug_info=True,
    )
    return _link_debug_executable(ir_text, out_path)
