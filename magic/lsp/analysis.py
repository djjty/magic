"""Document analysis for Magic LSP (parse + typecheck + ownership + symbol index)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from magic.async_gather_desugar import desugar_asyncio_gather
from magic.async_transform import transform_async
from magic.ast_nodes import Program
from magic.desugar_augassign import desugar_augassign
from magic.diagnostics import Diagnostic, DiagnosticSeverity, SymbolInfo, SymbolKind, TypeCheckResult
from magic.errors import MagicCompileError, MagicSyntaxError
from magic.lsp.index import (
    DocumentIndex,
    build_document_index,
    type_name_map_from_symbols,
)
from magic.macro_expand import expand_macros
from magic.ownership import check_ownership_with_result
from magic.parser import parse_source
from magic.typechecker import typecheck_with_result


@dataclass
class AnalysisResult:
    diagnostics: list[Diagnostic]
    symbols: list[SymbolInfo]
    index: DocumentIndex | None = None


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
    diagnostics: list[Diagnostic] = []
    index = build_document_index(
        program,
        source,
        source_file=source_file,
        module_name=module_name,
    )
    try:
        program = desugar_asyncio_gather(desugar_augassign(expand_macros(program)))
        tc_result = typecheck_with_result(program, source_file=source_file, collect=True)
    except MagicCompileError as exc:
        diagnostics.append(Diagnostic(
            message=str(exc), severity=DiagnosticSeverity.ERROR, file=source_file,
            line=exc.line, col=exc.col,
        ))
        return diagnostics, [], index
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
        try:
            own_result = check_ownership_with_result(
                transform_async(program), source_file=source_file, collect=True,
            )
            diagnostics.extend(own_result.diagnostics)
        except MagicCompileError as exc:
            diagnostics.append(Diagnostic(
                message=str(exc), severity=DiagnosticSeverity.ERROR, file=source_file,
                line=exc.line, col=exc.col,
            ))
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


def index_source(source: str, *, source_file: str) -> DocumentIndex:
    """Index source declarations without typechecking workspace files."""
    program, _ = _parse_program(source, source_file=source_file)
    return build_document_index(program, source, source_file=source_file)


def analyze_source(
    source: str,
    *,
    source_file: str | None = None,
) -> AnalysisResult:
    """Run recoverable parse, typecheck, ownership, and LSP indexing."""
    file = source_file or ""
    try:
        program, parse_diags = _parse_program(source, source_file=file)
    except MagicSyntaxError as exc:
        return AnalysisResult([Diagnostic(
            message=str(exc), severity=DiagnosticSeverity.ERROR, code="syntax-error",
            file=file, line=exc.line, col=exc.col,
        )], [])
    diagnostics, symbols, index = _analyze_program(
        program,
        source,
        source_file=file,
        module_name=Path(file).stem if file else "buffer",
    )
    top_level_sites = {(decl.name, decl.line, decl.col) for decl in index.top_level}
    index.top_level = [
        decl for decl in index.declarations
        if (decl.name, decl.line, decl.col) in top_level_sites
    ]
    return AnalysisResult(parse_diags + diagnostics, symbols, index)
