"""Magic source linter."""

from __future__ import annotations

from pathlib import Path

from magic.desugar_augassign import desugar_augassign
from magic.diagnostics import Diagnostic, DiagnosticSeverity, ownership_hint_diagnostics
from magic.errors import MagicError
from magic.linter.config import LintConfig
from magic.linter.rules import run_lint_rules
from magic.macro_expand import expand_macros
from magic.ownership import check_ownership_with_result
from magic.parser import parse_source
from magic.typechecker import typecheck_with_result


def lint_source(
    source: str,
    file: str | None = None,
    *,
    config: LintConfig | None = None,
) -> list[Diagnostic]:
    """Lint Magic source and return all collected diagnostics."""
    cfg = config or LintConfig()
    diagnostics: list[Diagnostic] = []
    source_file = file or "<stdin>"

    parsed = parse_source(source, source_file=source_file, recover=True)
    program = parsed.program
    if cfg.include_parser_diagnostics:
        diagnostics.extend(parsed.diagnostics)
    diagnostics.extend(run_lint_rules(program, config=cfg, source_file=source_file))

    if cfg.include_typecheck_diagnostics or cfg.include_ownership_diagnostics:
        # Source-oriented rules should not see the generated temporaries or
        # control flow. Semantic diagnostics need the actual executable AST.
        try:
            program = desugar_augassign(expand_macros(program))
        except MagicError as exc:
            diagnostics.append(Diagnostic(
                message=str(exc), severity=DiagnosticSeverity.ERROR, code="macro-expansion",
                file=source_file, line=exc.line, col=exc.col,
            ))
            return _sort_diagnostics(_dedupe_diagnostics(diagnostics))

    if cfg.include_typecheck_diagnostics:
        try:
            type_result = typecheck_with_result(program, source_file=source_file, collect=True)
            diagnostics.extend(type_result.diagnostics)
        except MagicError as exc:
            diagnostics.append(
                Diagnostic(
                    message=str(exc),
                    severity=DiagnosticSeverity.ERROR,
                    code="type-error",
                    file=source_file,
                    line=getattr(exc, "line", None),
                    col=getattr(exc, "col", None),
                )
            )

    if cfg.include_ownership_diagnostics:
        try:
            ownership_result = check_ownership_with_result(program, source_file=source_file, collect=True)
            diagnostics.extend(ownership_result.diagnostics)
            diagnostics.extend(ownership_hint_diagnostics(ownership_result.diagnostics))
        except MagicError as exc:
            diagnostics.append(
                Diagnostic(
                    message=str(exc),
                    severity=DiagnosticSeverity.ERROR,
                    code="ownership-error",
                    file=source_file,
                    line=getattr(exc, "line", None),
                    col=getattr(exc, "col", None),
                )
            )

    return _sort_diagnostics(_dedupe_diagnostics(diagnostics))


def lint_file(path: str | Path, *, config: LintConfig | None = None) -> list[Diagnostic]:
    """Read and lint a Magic source file."""
    file_path = Path(path)
    source = file_path.read_text(encoding="utf-8")
    return lint_source(source, str(file_path), config=config)


def format_diagnostic(diag: Diagnostic) -> str:
    """Format a diagnostic for CLI output."""
    location = diag.file or "<unknown>"
    line = diag.line if diag.line is not None else 0
    col = diag.col if diag.col is not None else 0
    return f"{location}:{line}:{col}: {diag.severity.value} {diag.code} {diag.message}"


def has_errors(diagnostics: list[Diagnostic]) -> bool:
    return any(d.severity == DiagnosticSeverity.ERROR for d in diagnostics)


def _dedupe_diagnostics(diagnostics: list[Diagnostic]) -> list[Diagnostic]:
    seen: set[tuple] = set()
    unique: list[Diagnostic] = []
    for diag in diagnostics:
        key = (
            diag.file,
            diag.line,
            diag.col,
            diag.end_line,
            diag.end_col,
            diag.severity,
            diag.code,
            diag.message,
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(diag)
    return unique


def _sort_diagnostics(diagnostics: list[Diagnostic]) -> list[Diagnostic]:
    return sorted(
        diagnostics,
        key=lambda d: (
            d.file or "",
            d.line if d.line is not None else 0,
            d.col if d.col is not None else 0,
            d.code,
            d.message,
        ),
    )
