"""Unified diagnostic reporting for Magic compiler tooling."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from magic.errors import MagicCompileError, MagicError, MagicSyntaxError, MagicTypeError


class DiagnosticSeverity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"
    HINT = "hint"


@dataclass(frozen=True)
class Diagnostic:
    """A single compiler diagnostic with optional source span."""

    message: str
    severity: DiagnosticSeverity = DiagnosticSeverity.ERROR
    code: str = "magic-error"
    file: str | None = None
    line: int | None = None
    col: int | None = None
    end_line: int | None = None
    end_col: int | None = None

    def format(self) -> str:
        location = ""
        if self.file and self.line is not None:
            location = f"{self.file}:{self.line}"
            if self.col is not None:
                location = f"{location}:{self.col}"
            location = f"{location}: "
        elif self.line is not None:
            location = f"line {self.line}: "
        prefix = f"[{self.code}] " if self.code else ""
        return f"{location}{prefix}{self.message}"


@dataclass
class DiagnosticCollector:
    """Collect diagnostics instead of failing on the first error."""

    file: str | None = None
    diagnostics: list[Diagnostic] = field(default_factory=list)

    def report(
        self,
        message: str,
        *,
        severity: DiagnosticSeverity = DiagnosticSeverity.ERROR,
        code: str = "magic-error",
        line: int | None = None,
        col: int | None = None,
        end_line: int | None = None,
        end_col: int | None = None,
        file: str | None = None,
    ) -> None:
        self.diagnostics.append(
            Diagnostic(
                message=message,
                severity=severity,
                code=code,
                file=file if file is not None else self.file,
                line=line,
                col=col,
                end_line=end_line,
                end_col=end_col,
            )
        )

    def report_from_error(
        self,
        exc: MagicError,
        *,
        code: str = "magic-error",
        file: str | None = None,
    ) -> None:
        line = getattr(exc, "line", None)
        col = getattr(exc, "col", None)
        severity = DiagnosticSeverity.ERROR
        if code == "magic-error":
            if isinstance(exc, MagicSyntaxError):
                code = "syntax-error"
            elif isinstance(exc, MagicTypeError):
                code = "type-error"
            elif isinstance(exc, MagicCompileError):
                code = "compile-error"
        self.report(
            str(exc),
            severity=severity,
            code=code,
            line=line,
            col=col,
            file=file,
        )

    @property
    def has_errors(self) -> bool:
        return any(d.severity == DiagnosticSeverity.ERROR for d in self.diagnostics)


class SymbolKind(str, Enum):
    CLASS = "class"
    FUNCTION = "function"
    METHOD = "method"
    PARAMETER = "parameter"
    VARIABLE = "variable"
    TYPE_ALIAS = "type_alias"
    FIELD = "field"
    MODULE = "module"
    ENUM = "enum"
    ENUM_MEMBER = "enum_member"
    TRAIT = "trait"
    ASSOC_TYPE = "assoc_type"
    CONST = "const"
    MACRO = "macro"
    EXTERN = "extern"


@dataclass(frozen=True)
class SymbolInfo:
    """Exported symbol for LSP hover, completion, and go-to-definition."""

    name: str
    kind: SymbolKind
    file: str | None = None
    line: int | None = None
    col: int | None = None
    end_line: int | None = None
    end_col: int | None = None
    type_name: str | None = None
    container: str | None = None


@dataclass
class TypeCheckResult:
    diagnostics: list[Diagnostic] = field(default_factory=list)
    symbols: list[SymbolInfo] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(d.severity == DiagnosticSeverity.ERROR for d in self.diagnostics)


@dataclass
class OwnershipCheckResult:
    diagnostics: list[Diagnostic] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(d.severity == DiagnosticSeverity.ERROR for d in self.diagnostics)


@dataclass
class ParseResult:
    program: object
    diagnostics: list[Diagnostic] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(d.severity == DiagnosticSeverity.ERROR for d in self.diagnostics)


def span_from_node(node: object) -> tuple[int | None, int | None, int | None, int | None]:
    """Extract line/col/end span fields from an AST node."""
    line = getattr(node, "line", None)
    col = getattr(node, "col", None)
    end_line = getattr(node, "end_line", None)
    end_col = getattr(node, "end_col", None)
    return line, col, end_line, end_col


def symbol_from_node(
    *,
    name: str,
    kind: SymbolKind,
    node: object | None = None,
    file: str | None = None,
    type_name: str | None = None,
    container: str | None = None,
) -> SymbolInfo:
    line, col, end_line, end_col = span_from_node(node) if node is not None else (None, None, None, None)
    return SymbolInfo(
        name=name,
        kind=kind,
        file=file,
        line=line,
        col=col,
        end_line=end_line,
        end_col=end_col,
        type_name=type_name,
        container=container,
    )


def ownership_hint_diagnostics(diagnostics: list[Diagnostic]) -> list[Diagnostic]:
    """Derive non-fatal ownership hints from ownership error diagnostics."""
    hints: list[Diagnostic] = []
    for diag in diagnostics:
        if diag.code != "ownership-error":
            continue
        lowered = diag.message.lower()
        if "move" in lowered or "after move" in lowered or "use of moved" in lowered:
            hints.append(
                Diagnostic(
                    message="hint: value was moved; use `ref`/`mut` borrow or clone via `Rc`/`Arc` if shared ownership is intended",
                    severity=DiagnosticSeverity.HINT,
                    code="ownership-hint",
                    file=diag.file,
                    line=diag.line,
                    col=diag.col,
                )
            )
        elif "borrow" in lowered:
            hints.append(
                Diagnostic(
                    message="hint: check borrow lifetime ends before use; shorten borrow scope or restructure",
                    severity=DiagnosticSeverity.HINT,
                    code="ownership-hint",
                    file=diag.file,
                    line=diag.line,
                    col=diag.col,
                )
            )
    return hints
