"""High-level compile pipeline for Magic source code."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from magic.adt_unify import unify_bootstrap_adts
from magic.ast_nodes import Program
from magic.async_gather_desugar import desugar_asyncio_gather
from magic.async_transform import transform_async
from magic.codegen import LLVMCodeGen
from magic.desugar_augassign import desugar_augassign
from magic.desugar_callconv import desugar_call_conventions
from magic.dyn_lower import lower_dyn
from magic.enum_check import check_enum_exhaustiveness
from magic.enum_lower import lower_enums
from magic.errors import MagicCompileError
from magic.extern_lower import lower_extern_functions
from magic.lexer import lex
from magic.macro_expand import expand_macros
from magic.modules import LoadedModule, ModuleLoader, default_search_paths
from magic.parser import Parser
from magic.ownership import check_ownership
from magic.result_desugar import desugar_result_try
from magic.trait_check import check_trait_coherence
from magic.trait_lower import lower_traits
from magic.typechecker import typecheck


def _prepare_program(program, *, enum_mode: str | None = None):
    # Macros expand first so that everything a macro body contains — including
    # augmented assignment — is lowered by the passes below exactly as if the user
    # had written it out by hand.
    program = expand_macros(program)
    program = desugar_augassign(program)
    exhaustiveness = check_enum_exhaustiveness(program)
    if exhaustiveness:
        raise MagicCompileError(exhaustiveness[0])
    program = lower_enums(program, mode=enum_mode)
    program = unify_bootstrap_adts(program)
    check_trait_coherence(program)
    program = lower_traits(program)
    program = lower_dyn(program)
    program = lower_extern_functions(program)
    program = desugar_result_try(program)
    program = desugar_asyncio_gather(program)
    # Runs last so that calls synthesized by the lowering passes above are
    # normalized too.
    program = desugar_call_conventions(program)
    return program


def compile_source(
    source: str,
    *,
    skip_typecheck: bool = False,
    check_own: bool = True,
    allow_rc_cycles: bool = False,
    emit_executable: bool = False,
    emit_debug_info: bool = False,
    enum_mode: str | None = None,
) -> str:
    """Compile Magic source to LLVM IR text.

    Set ``check_own=False`` to skip Rust-style ownership checking (e.g. REPL).
    ``skip_typecheck=True`` also skips ownership checking.
    """
    tokens = lex(source)
    program = Parser(tokens).parse()
    program = _prepare_program(program, enum_mode=enum_mode)
    if program.imports:
        raise MagicCompileError("imports require compile_file() with a source path")
    ownership_checked = check_own and not skip_typecheck
    if not skip_typecheck:
        typecheck(program)
        program = transform_async(program)
        if check_own:
            check_ownership(program, allow_rc_cycles=allow_rc_cycles)
    else:
        program = transform_async(program)
    return LLVMCodeGen().emit_module(
        program,
        emit_executable=emit_executable,
        emit_debug_info=emit_debug_info,
        ownership_checked=ownership_checked,
    )


def compile_file(
    path: Path,
    *,
    skip_typecheck: bool = False,
    check_own: bool = True,
    allow_rc_cycles: bool = False,
    emit_executable: bool = False,
    emit_debug_info: bool = False,
    search_paths: list[Path] | None = None,
    project_root: Path | None = None,
    package_map: dict[str, Path] | None = None,
    enum_mode: str | None = None,
) -> str:
    """Compile a Magic source file and its imports to LLVM IR text."""
    resolved = path.resolve()
    if search_paths is None and project_root is None and package_map is None:
        loader_paths = default_search_paths(resolved.parent)
    else:
        loader_paths = default_search_paths(
            resolved.parent,
            extra_paths=search_paths,
            project_root=project_root,
        )
    loader = ModuleLoader(search_paths=loader_paths, package_map=package_map)
    loaded = loader.load(resolved)
    ir_text, _count = compile_loaded_module(
        loader, loaded,
        skip_typecheck=skip_typecheck, check_own=check_own, allow_rc_cycles=allow_rc_cycles,
        emit_executable=emit_executable, emit_debug_info=emit_debug_info, enum_mode=enum_mode,
    )
    return ir_text


def compile_loaded_module(
    loader: ModuleLoader,
    loaded: LoadedModule,
    *,
    skip_typecheck: bool = False,
    check_own: bool = True,
    allow_rc_cycles: bool = False,
    emit_executable: bool = False,
    emit_debug_info: bool = False,
    enum_mode: str | None = None,
    check_types: Callable[[Program], int] = typecheck,
) -> tuple[str, int]:
    """Compile a resolved module graph and return IR and specialization count."""
    program = loader.merge(loaded)
    if emit_debug_info:
        # DWARF needs a file to attribute line numbers to; merge() drops it.
        program.source_file = str(loaded.path)
    program = _prepare_program(program, enum_mode=enum_mode)
    ownership_checked = check_own and not skip_typecheck
    count = 0
    if not skip_typecheck:
        count = check_types(program)
        program = transform_async(program)
        if check_own:
            check_ownership(program, allow_rc_cycles=allow_rc_cycles)
    else:
        program = transform_async(program)
    ir_text = LLVMCodeGen().emit_module(
        program,
        emit_executable=emit_executable,
        emit_debug_info=emit_debug_info,
        ownership_checked=ownership_checked,
    )
    return ir_text, count


def compile_and_run(source: str, func_name: str, *args: int) -> int:
    """Compile Magic source and JIT-run the named function."""
    from magic.jit_runner import run_jit

    ir_text = compile_source(source)
    return run_jit(ir_text, func_name, *args)
