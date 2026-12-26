"""Document analysis for Magic LSP (parse + typecheck + ownership + symbol index)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from magic.async_gather_desugar import desugar_asyncio_gather
from magic.async_transform import transform_async
from magic.ast_nodes import Program
from magic.diagnostics import Diagnostic, DiagnosticSeverity, SymbolInfo, SymbolKind, TypeCheckResult
from magic.errors import MagicCompileError
from magic.lsp.index import (
    DocumentIndex,
    build_document_index,
    type_name_map_from_symbols,
)
from magic.modules import LoadedModule, ModuleLoader, default_search_paths
from magic.ownership import check_ownership_with_result
from magic.parser import parse_source
from magic.typechecker import typecheck_with_result


@dataclass
class ProjectIndex:
    """Cross-module declaration graph keyed by file path and module name."""

    modules: dict[str, DocumentIndex] = field(default_factory=dict)
    module_by_name: dict[str, DocumentIndex] = field(default_factory=dict)
    path_by_module: dict[str, str] = field(default_factory=dict)

    def index_for_path(self, path: str) -> DocumentIndex | None:
        resolved = str(Path(path).resolve())
        return self.modules.get(resolved)

    def resolve(self, path: str, line: int, col: int) -> SymbolInfo | None:
        index = self.index_for_path(path)
        if index is None:
            return None
        for ref in index.references:
            if _position_in_span(line, col, ref.line, ref.col, ref.line, ref.end_col):
                if ref.external_module and ref.external_name:
                    external = self._resolve_external(ref.external_module, ref.external_name)
                    if external is not None:
                        return external
                return ref.target
        decl = index.resolve(line, col)
        if decl is None:
            return None
        if decl.name in index.reexported:
            module_name, remote_name = index.reexported[decl.name]
            external = self._resolve_external(module_name, remote_name)
            if external is not None:
                return external
        if decl.kind == SymbolKind.MODULE:
            module_path = index.import_modules.get(decl.name, decl.name)
            module_index = self.module_by_name.get(module_path)
            if module_index is not None:
                if module_index.file != index.file:
                    return SymbolInfo(
                        name=module_path,
                        kind=SymbolKind.MODULE,
                        file=module_index.file,
                        line=1,
                        col=1,
                        end_line=1,
                        end_col=len(module_path) + 1,
                    )
        return decl

    def _resolve_external(self, module_name: str, symbol_name: str) -> SymbolInfo | None:
        module_index = self.module_by_name.get(module_name)
        if module_index is None:
            return None
        for decl in module_index.declarations:
            if decl.name != symbol_name:
                continue
            if decl.kind in {
                SymbolKind.FUNCTION,
                SymbolKind.METHOD,
                SymbolKind.CLASS,
                SymbolKind.CONST,
                SymbolKind.EXTERN,
                SymbolKind.TYPE_ALIAS,
                SymbolKind.ENUM,
                SymbolKind.TRAIT,
                SymbolKind.VARIABLE,
            }:
                return decl
        return None


@dataclass
class AnalysisResult:
    diagnostics: list[Diagnostic]
    symbols: list[SymbolInfo]
    index: DocumentIndex | None = None
    project: ProjectIndex | None = None


_PROJECT_CACHE: dict[str, tuple[float, ProjectIndex]] = {}


def _position_in_span(
    line: int,
    col: int,
    start_line: int,
    start_col: int,
    end_line: int,
    end_col: int,
) -> bool:
    if line < start_line or line > end_line:
        return False
    if line == start_line and col < start_col:
        return False
    if line == end_line and col >= end_col:
        return False
    return True


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _read_source(path: Path, overrides: dict[str, str]) -> str:
    key = str(path.resolve())
    if key in overrides:
        return overrides[key]
    return path.read_text(encoding="utf-8")


def _parse_program(source: str, *, source_file: str) -> tuple[Program, list[Diagnostic]]:
    parsed = parse_source(source, source_file=source_file, recover=True)
    program = parsed.program
    if getattr(program, "source_file", None) is None:
        program.source_file = source_file
    return program, list(parsed.diagnostics)


def _analyze_program(
    program: Program,
    source: str,
    *,
    source_file: str,
    module_name: str,
) -> tuple[list[Diagnostic], list[SymbolInfo], DocumentIndex]:
    diagnostics: list[Diagnostic] = list(getattr(program, "_parse_diagnostics", []) or [])
    program = desugar_asyncio_gather(program)
    index = build_document_index(
        program,
        source,
        source_file=source_file,
        module_name=module_name,
    )
    try:
        tc_result = typecheck_with_result(program, source_file=source_file, collect=True)
    except Exception as exc:  # pragma: no cover - keep indexing when tc throws
        tc_result = TypeCheckResult(
            diagnostics=[
                Diagnostic(message=str(exc), severity=DiagnosticSeverity.ERROR, file=source_file)
            ],
            symbols=[],
        )
    diagnostics.extend(tc_result.diagnostics)
    _apply_type_names(index, type_name_map_from_symbols(tc_result.symbols))
    if tc_result.ok:
        program = transform_async(program)
        own_result = check_ownership_with_result(
            program,
            source_file=source_file,
            collect=True,
        )
        diagnostics.extend(own_result.diagnostics)
    return diagnostics, tc_result.symbols, index


def _apply_type_names(
    index: DocumentIndex,
    type_names: dict[tuple[str | None, str, SymbolKind], str],
) -> None:
    updated: list[SymbolInfo] = []
    for decl in index.declarations:
        type_name = type_names.get((decl.container, decl.name, decl.kind))
        if type_name and type_name != decl.type_name:
            updated.append(
                SymbolInfo(
                    name=decl.name,
                    kind=decl.kind,
                    file=decl.file,
                    line=decl.line,
                    col=decl.col,
                    end_line=decl.end_line,
                    end_col=decl.end_col,
                    type_name=type_name,
                    container=decl.container,
                )
            )
        else:
            updated.append(decl)
    index.declarations = updated


def _load_module_tree(
    loader: ModuleLoader,
    path: Path,
    overrides: dict[str, str],
    *,
    loading: set[str] | None = None,
) -> LoadedModule:
    resolved = path.resolve()
    cache_key = str(resolved)
    loading = loading or set()
    if cache_key in loading:
        raise MagicCompileError(f"circular import detected at {resolved}")

    source = _read_source(resolved, overrides)
    program, _parse_diags = _parse_program(source, source_file=str(resolved))

    imports: dict[str, LoadedModule] = {}
    loading.add(cache_key)
    try:
        for import_stmt in program.imports:
            try:
                dep_path = loader._resolve_module_path(import_stmt.module, resolved.parent)
                dep = _load_module_tree(loader, dep_path, overrides, loading=loading)
            except (MagicCompileError, OSError):
                continue
            if import_stmt.names is None and not import_stmt.star:
                alias = import_stmt.alias or import_stmt.module
                imports[alias] = dep
            else:
                imports[import_stmt.module] = dep
    finally:
        loading.discard(cache_key)

    logical_name = loader._logical_module_name(resolved, resolved.stem)
    return LoadedModule(
        name=logical_name,
        path=resolved,
        program=program,
        imports=imports,
    )


def _populate_reexported(index: DocumentIndex, program: Program) -> None:
    reexported: dict[str, tuple[str, str]] = {}
    for import_stmt in program.imports:
        if not import_stmt.names:
            continue
        for imported_name, alias in import_stmt.names:
            local_name = alias or imported_name
            reexported[local_name] = (import_stmt.module, imported_name)
    index.reexported.update(reexported)


def _build_project_index(
    entry_path: Path,
    overrides: dict[str, str],
) -> ProjectIndex:
    resolved_entry = str(entry_path.resolve())
    override_mtimes = [0.0 for _ in overrides]
    entry_mtime = _mtime(entry_path)
    if resolved_entry in overrides:
        entry_mtime = 0.0
    cache_key = resolved_entry + "|" + "|".join(sorted(overrides.keys()))
    cached = _PROJECT_CACHE.get(cache_key)
    if cached is not None:
        stamp, project = cached
        if stamp >= max(entry_mtime, *override_mtimes):
            return project

    search_paths = default_search_paths(entry_path.parent)
    loader = ModuleLoader(search_paths=search_paths)
    root = _load_module_tree(loader, entry_path, overrides)

    project = ProjectIndex()
    seen: set[str] = set()

    def add_module(mod: LoadedModule) -> None:
        mod_path = str(mod.path.resolve())
        if mod_path in seen:
            return
        seen.add(mod_path)
        for dep in mod.imports.values():
            add_module(dep)

        source = _read_source(mod.path, overrides)
        program = mod.program
        if mod_path in overrides:
            program, parse_diags = _parse_program(source, source_file=mod_path)
            setattr(program, "_parse_diagnostics", parse_diags)
        _, symbols, index = _analyze_program(
            program,
            source,
            source_file=mod_path,
            module_name=mod.name,
        )
        _populate_reexported(index, program)
        project.modules[mod_path] = index
        project.module_by_name[mod.name] = index
        project.path_by_module[mod.name] = mod_path
        _ = symbols

    add_module(root)
    _PROJECT_CACHE[cache_key] = (max(entry_mtime, *override_mtimes, _mtime(entry_path)), project)
    return project


def analyze_source(
    source: str,
    *,
    source_file: str | None = None,
    buffers: dict[str, str] | None = None,
) -> AnalysisResult:
    """Run recoverable parse, typecheck, ownership, and LSP indexing."""
    if source_file is None:
        return _analyze_buffer_only(source, source_file="")

    path = Path(source_file)
    use_project = path.is_file()
    if buffers:
        for buffer_path in buffers:
            if Path(buffer_path).resolve() == path.resolve():
                use_project = True
                break

    if not use_project:
        return _analyze_buffer_only(source, source_file=source_file)

    resolved = str(path.resolve())
    overrides = {resolved: source}
    if buffers:
        for buffer_path, text in buffers.items():
            overrides[str(Path(buffer_path).resolve())] = text

    project = _build_project_index(path.resolve(), overrides)
    program, parse_diags = _parse_program(source, source_file=resolved)
    diagnostics, symbols, fresh_index = _analyze_program(
        program,
        source,
        source_file=resolved,
        module_name=path.stem,
    )
    diagnostics = parse_diags + diagnostics
    _populate_reexported(fresh_index, program)
    project.modules[resolved] = fresh_index
    project.module_by_name[path.stem] = fresh_index
    return AnalysisResult(
        diagnostics=diagnostics,
        symbols=symbols,
        index=fresh_index,
        project=project,
    )


def _analyze_buffer_only(source: str, *, source_file: str) -> AnalysisResult:
    parsed = parse_source(source, source_file=source_file or None, recover=True)
    diagnostics: list[Diagnostic] = list(parsed.diagnostics)
    program = parsed.program
    if source_file and getattr(program, "source_file", None) is None:
        program.source_file = source_file
    program = desugar_asyncio_gather(program)
    index = build_document_index(
        program,
        source,
        source_file=source_file,
        module_name=Path(source_file).stem if source_file else "buffer",
    )
    tc_result = typecheck_with_result(program, source_file=source_file or None, collect=True)
    diagnostics.extend(tc_result.diagnostics)
    symbols = list(tc_result.symbols)
    _apply_type_names(index, type_name_map_from_symbols(symbols))
    if tc_result.ok:
        program = transform_async(program)
        own_result = check_ownership_with_result(
            program,
            source_file=source_file or None,
            collect=True,
        )
        diagnostics.extend(own_result.diagnostics)
    return AnalysisResult(diagnostics=diagnostics, symbols=symbols, index=index)
