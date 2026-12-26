"""AST + trivia printer for Magic source formatting."""

from __future__ import annotations

import re
from dataclasses import dataclass

from magic.ast_nodes import (
    AnnAssign,
    Assign,
    Attribute,
    AttributeAssign,
    AugAssign,
    Await,
    BinOp,
    BoolOp,
    Break,
    Call,
    CallExpr,
    ClassDef,
    Compare,
    ConstDecl,
    Constant,
    MacroDef,
    StaticDecl,
    Continue,
    EnumDef,
    ErrorStmt,
    ExceptHandler,
    Expr,
    ExprStmt,
    ExternFnDef,
    For,
    FormattedString,
    FunctionDef,
    GenericInstantiate,
    If,
    IfExpr,
    ImplDef,
    Import,
    LambdaExpr,
    ListComp,
    ListLiteral,
    MacroCall,
    Match,
    MethodCall,
    Name,
    ParFor,
    ParallelBlock,
    Param,
    Pass,
    Print,
    Program,
    Raise,
    Return,
    SliceExpr,
    SpawnExpr,
    Stmt,
    Subscript,
    SubscriptAssign,
    SuperCall,
    TraitDef,
    Try,
    TryExpr,
    TupleExpr,
    TupleUnpack,
    TypeAlias,
    UnaryOp,
    UnsafeBlock,
    UnsafeImpl,
    While,
)
from magic.ast_walk import iter_top_level_items
from magic.lexer import Trivia, lex_with_trivia
from magic.tokens import TokenKind
from magic.types import (
    ArcType,
    DynType,
    EnumType,
    FnParam,
    FnType,
    ListType,
    MagicType,
    OptionType,
    RcType,
    ResultType,
    TupleType,
    TypeAnnotation,
    TypeParam,
    WeakType,
)

INDENT = "    "
_INLINE_COMMENT_RE = re.compile(r"^[ \t]*[^#\s].*#", re.MULTILINE)
_TAB_RE = re.compile(r"\t")

# Binding strength of each expression form, mirroring the parser's precedence
# chain. `print_expr` parenthesises a node whose precedence is below the minimum
# its context requires, which is what keeps `1 + (2 + 3)` from being flattened
# into the differently-shaped `1 + 2 + 3`.
PREC_LOWEST = 0
PREC_TERNARY = 1
PREC_OR = 2
PREC_AND = 3
PREC_NOT = 4
PREC_COMPARE = 5
PREC_POSTFIX = 14
PREC_ATOM = 15

_BINOP_PRECEDENCE = {
    "|": 6,
    "^": 7,
    "&": 8,
    "<<": 9,
    ">>": 9,
    "+": 10,
    "-": 10,
    "*": 11,
    "/": 11,
    "//": 11,
    "%": 11,
    "**": 13,
}
_PREC_UNARY = 12
_RIGHT_ASSOCIATIVE = {"**"}


class UnsupportedNode(Exception):
    """Raised when the printer meets an AST node it cannot render faithfully.

    Rendering nothing at all is worse than refusing to format, so every walker
    fallthrough in this module raises instead of returning a placeholder.
    """

    def __init__(self, node: object):
        super().__init__(f"formatter cannot render {type(node).__name__}")
        self.node = node


def should_skip_formatting(source: str, program: Program) -> bool:
    """Return True when formatting could change semantics or lose information."""
    if _TAB_RE.search(source):
        return True
    if _INLINE_COMMENT_RE.search(source):
        return True
    if _has_error_stmt(program):
        return True
    return False


def _has_error_stmt(program: Program) -> bool:
    for _, _, kind, node in iter_top_level_items(program):
        if kind == "stmt":
            if isinstance(node, ErrorStmt):
                return True
        elif kind in {"class", "trait", "impl"}:
            if any(_stmts_have_error(method.body) for method in node.methods):
                return True
        elif kind in {"function", "macro"}:
            if _stmts_have_error(node.body):
                return True
        elif kind == "unsafe_impl":
            if _stmts_have_error(node.body):
                return True
    return False


def _stmts_have_error(stmts: list[Stmt]) -> bool:
    for stmt in stmts:
        if isinstance(stmt, ErrorStmt):
            return True
        if isinstance(stmt, If):
            if _stmts_have_error(stmt.body) or _stmts_have_error(stmt.orelse):
                return True
        elif isinstance(stmt, While):
            if _stmts_have_error(stmt.body) or _stmts_have_error(stmt.orelse):
                return True
        elif isinstance(stmt, (For, ParFor)):
            if _stmts_have_error(stmt.body):
                return True
        elif isinstance(stmt, Match):
            if any(_stmts_have_error(case.body) for case in stmt.cases):
                return True
        elif isinstance(stmt, UnsafeBlock):
            if _stmts_have_error(stmt.body):
                return True
        elif isinstance(stmt, ParallelBlock):
            if _stmts_have_error(stmt.body):
                return True
        elif isinstance(stmt, Try):
            if _stmts_have_error(stmt.body):
                return True
            for handler in stmt.handlers:
                if _stmts_have_error(handler.body):
                    return True
            if _stmts_have_error(stmt.finalbody):
                return True
    return False


def format_type_annotation(annotation: TypeAnnotation) -> str:
    if isinstance(annotation, MagicType):
        if annotation == MagicType.VOID:
            return "None"
        if annotation == MagicType.CLASS:
            return "class"
        if annotation == MagicType.TYPE:
            return "type"
        return annotation.value
    if isinstance(annotation, TypeParam):
        return annotation.name
    if isinstance(annotation, ListType):
        if annotation.element_class:
            return f"list[{annotation.element_class}]"
        return f"list[{format_type_annotation(annotation.element)}]"
    if isinstance(annotation, RcType):
        return f"Rc[{format_type_annotation(annotation.inner)}]"
    if isinstance(annotation, ArcType):
        return f"Arc[{format_type_annotation(annotation.inner)}]"
    if isinstance(annotation, WeakType):
        return f"weak[{format_type_annotation(annotation.inner)}]"
    if isinstance(annotation, FnType):
        params = ", ".join(format_fn_param(param) for param in annotation.params)
        return f"fn({params}) -> {format_type_annotation(annotation.return_type)}"
    if isinstance(annotation, DynType):
        return f"dyn {annotation.trait_name}"
    if isinstance(annotation, OptionType):
        return f"Option[{format_type_annotation(annotation.inner)}]"
    if isinstance(annotation, ResultType):
        ok = format_type_annotation(annotation.ok_type)
        err = format_type_annotation(annotation.err_type)
        return f"Result[{ok}, {err}]"
    if isinstance(annotation, TupleType):
        elements = ", ".join(format_type_annotation(element) for element in annotation.elements)
        return f"({elements})"
    if isinstance(annotation, EnumType):
        return annotation.name
    raise UnsupportedNode(annotation)


def format_type_params(names: list[str], bounds: dict[str, tuple[str, ...]]) -> str:
    parts: list[str] = []
    for name in names:
        bound = bounds.get(name)
        parts.append(f"{name}: {' + '.join(bound)}" if bound else name)
    return ", ".join(parts)


def format_fn_param(param: FnParam) -> str:
    if param.borrow == "ref":
        return f"ref {format_type_annotation(param.type)}"
    if param.borrow == "mut":
        return f"mut {format_type_annotation(param.type)}"
    return format_type_annotation(param.type)


def format_param(param: Param, printer: "SourcePrinter | None" = None) -> str:
    parts: list[str] = []
    if param.borrow == "ref":
        parts.append("ref")
    elif param.borrow == "mut":
        parts.append("mut")
    name = f"*{param.name}" if param.kind == "vararg" else param.name
    parts.append(name)
    if param.type is not None:
        parts[-1] = f"{name}: {format_type_annotation(param.type)}"
    rendered = " ".join(parts)
    if param.default is not None:
        if printer is None:
            raise UnsupportedNode(param)
        rendered += f" = {printer.print_expr(param.default)}"
    return rendered


def escape_string_body(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )


def escape_string(value: str) -> str:
    return f'"{escape_string_body(value)}"'


def format_fstring(expr: FormattedString, printer: "SourcePrinter") -> str:
    body: list[str] = []
    for part in expr.parts:
        if isinstance(part, str):
            body.append(escape_string_body(part).replace("{", "{{").replace("}", "}}"))
        else:
            body.append(f"{{{printer.print_expr(part)}}}")
    return f'f"{"".join(body)}"'


@dataclass
class TriviaEmitter:
    trivia: list[Trivia]
    comment_indents: dict[int, int]
    index: int = 0

    def emit(self, item: Trivia, printer: "SourcePrinter") -> None:
        if item.kind == "blank_line":
            printer.blank_line()
        else:
            depth = self.comment_indents.get(item.line, printer.pending_indent)
            printer.lines.append(f"{INDENT * depth}{item.text}")

    def emit_before(self, line: int | None, printer: "SourcePrinter") -> None:
        if line is None:
            return
        while self.index < len(self.trivia) and self.trivia[self.index].line < line:
            self.emit(self.trivia[self.index], printer)
            self.index += 1

    def emit_remaining(self, printer: "SourcePrinter") -> None:
        while self.index < len(self.trivia):
            self.emit(self.trivia[self.index], printer)
            self.index += 1


class SourcePrinter:
    def __init__(
        self, trivia: list[Trivia], comment_indents: dict[int, int] | None = None,
        code_lines: dict[int, str] | None = None,
    ):
        self.trivia = TriviaEmitter(sorted(trivia, key=lambda t: (t.line, t.col)), comment_indents or {})
        self.code_lines = code_lines or {}
        self.last_source_line = 0
        self.lines: list[str] = []
        self.pending_indent = 0

    def result(self) -> str:
        text = "\n".join(self.lines)
        if text and not text.endswith("\n"):
            text += "\n"
        return text

    def blank_line(self) -> None:
        if self.lines and self.lines[-1] != "":
            self.lines.append("")

    def write_line(self, text: str) -> None:
        if text == "":
            self.blank_line()
            return
        self.lines.append(f"{INDENT * self.pending_indent}{text}")

    def indented(self, callback) -> None:
        self.pending_indent += 1
        callback()
        self.pending_indent -= 1

    def emit_node_prefix(self, line: int | None) -> None:
        self.trivia.emit_before(line, self)
        if line is not None:
            self.last_source_line = max(self.last_source_line, line)

    def emit_clause_prefix(self, keyword: str, body: list[Stmt]) -> None:
        first_line = body[0].line if body else None
        if first_line is not None:
            for line in range(first_line - 1, self.last_source_line, -1):
                if self.code_lines.get(line) == keyword:
                    self.emit_node_prefix(line)
                    break

    def print_program(self, program: Program) -> None:
        for _line, _bucket, kind, node in iter_top_level_items(program):
            self.emit_node_prefix(getattr(node, "line", None))
            self.print_top_level_item(kind, node)
        self.trivia.emit_remaining(self)

    def print_top_level_item(self, kind: str, node: object) -> None:
        if kind == "import":
            self.print_import(node)
        elif kind == "type_alias":
            self.print_type_alias(node)
        elif kind == "const":
            self.print_const(node)
        elif kind == "static":
            self.print_static(node)
        elif kind == "macro":
            self.print_macro(node)
        elif kind == "enum":
            self.print_enum(node)
        elif kind == "trait":
            self.print_trait(node)
        elif kind == "impl":
            self.print_impl(node)
        elif kind == "unsafe_impl":
            self.print_unsafe_impl(node)
        elif kind == "extern_fn":
            self.print_extern_fn(node)
        elif kind == "class":
            self.print_class(node)
        elif kind == "function":
            self.print_function(node, top_level=True)
        elif kind == "stmt":
            self.print_stmt(node)
        else:
            raise UnsupportedNode(node)

    def print_const(self, decl: ConstDecl) -> None:
        annotation = format_type_annotation(decl.type)
        self.write_line(f"const {decl.name}: {annotation} = {self.print_expr(decl.value)}")

    def print_static(self, decl: StaticDecl) -> None:
        annotation = format_type_annotation(decl.type)
        keyword = "static mut" if decl.is_mut else "static"
        self.write_line(
            f"{keyword} {decl.name}: {annotation} = {self.print_expr(decl.value)}"
        )

    def print_macro(self, macro: MacroDef) -> None:
        header = f"macro {macro.name}({', '.join(macro.params)}):"
        if macro.value is not None:
            self.write_line(f"{header} {self.print_expr(macro.value)}")
            return
        self.write_line(header)
        self.indented(lambda: self._print_block(macro.body))

    def print_enum(self, enum_def: EnumDef) -> None:
        self.write_line(f"enum {enum_def.name}:")
        self.indented(lambda: self._print_enum_body(enum_def))

    def _print_enum_body(self, enum_def: EnumDef) -> None:
        for variant in enum_def.variants:
            self.emit_node_prefix(variant.line)
            if not variant.fields:
                self.write_line(variant.name)
                continue
            fields = ", ".join(
                f"{name}: {format_type_annotation(field_type)}" for name, field_type in variant.fields
            )
            self.write_line(f"{variant.name}({fields})")

    def print_trait(self, trait: TraitDef) -> None:
        self.write_line(f"trait {trait.name}:")
        self.indented(lambda: self._print_trait_body(trait))

    def _print_trait_body(self, trait: TraitDef) -> None:
        if not trait.associated_types and not trait.methods:
            self.write_line("pass")
            return
        for name, annotation in trait.associated_types.items():
            if annotation is None:
                self.write_line(f"type {name}:")
            else:
                self.write_line(f"type {name}: {format_type_annotation(annotation)}")
        for method in trait.methods:
            self.emit_node_prefix(method.line)
            self.print_function(method, top_level=False)

    def print_impl(self, impl: ImplDef) -> None:
        header = "impl"
        if impl.type_params:
            header += f"[{format_type_params(impl.type_params, impl.type_param_bounds)}]"
        self.write_line(f"{header} {impl.trait_name} for {impl.class_name}:")
        self.indented(lambda: self._print_impl_body(impl))

    def _print_impl_body(self, impl: ImplDef) -> None:
        if not impl.associated_types and not impl.methods:
            self.write_line("pass")
            return
        for name, annotation in impl.associated_types.items():
            self.write_line(f"type {name} = {format_type_annotation(annotation)}")
        for method in impl.methods:
            self.emit_node_prefix(method.line)
            self.print_function(method, top_level=False)

    def print_unsafe_impl(self, impl: UnsafeImpl) -> None:
        self.write_line(f"unsafe impl {impl.trait_name} for {impl.type_name}:")
        self.indented(lambda: self._print_block(impl.body))

    def print_extern_fn(self, extern: ExternFnDef) -> None:
        params = ", ".join(format_param(param) for param in extern.params)
        header = f"extern fn {extern.name}({params})"
        if extern.return_type is not None:
            header += f" -> {format_type_annotation(extern.return_type)}"
        if extern.link_name:
            header += f" = {extern.link_name}"
        self.write_line(header)

    def print_import(self, imp: Import) -> None:
        if imp.names is not None:
            parts = [f"from {imp.module} import"]
            if imp.star:
                self.write_line("from {} import *".format(imp.module))
                return
            rendered: list[str] = []
            for name, alias in imp.names:
                rendered.append(f"{name} as {alias}" if alias else name)
            self.write_line(f"from {imp.module} import {', '.join(rendered)}")
            return
        if imp.alias:
            self.write_line(f"import {imp.module} as {imp.alias}")
        else:
            self.write_line(f"import {imp.module}")

    def print_type_alias(self, alias: TypeAlias) -> None:
        self.write_line(f"type {alias.name} = {format_type_annotation(alias.target)}")

    def print_class(self, cls: ClassDef) -> None:
        if cls.derive_copy:
            self.write_line("#[derive(Copy)]")
        header = f"class {cls.name}"
        if cls.type_params:
            header += f"[{', '.join(cls.type_params)}]"
        if cls.base_classes:
            header += f"({', '.join(cls.base_classes)})"
        self.write_line(f"{header}:")
        self.indented(lambda: self._print_class_body(cls))

    def _print_class_body(self, cls: ClassDef) -> None:
        if not cls.fields and not cls.methods:
            self.write_line("pass")
            return
        for field_name, field_type, borrow in cls.fields:
            self.emit_node_prefix(cls.field_lines.get(field_name))
            # Field syntax puts the borrow and !Send markers after the colon.
            modifiers = ""
            if borrow == "ref":
                modifiers = "ref "
            elif borrow == "mut":
                modifiers = "mut "
            if field_name in cls.field_not_send:
                modifiers += "!Send "
            self.write_line(f"{field_name}: {modifiers}{format_type_annotation(field_type)}")
        for method in cls.methods:
            self.emit_node_prefix(method.line)
            self.print_function(method, top_level=False)

    def print_function(self, func: FunctionDef, *, top_level: bool) -> None:
        prefix = ""
        if func.is_private:
            prefix += "private "
        if func.is_unsafe:
            prefix += "unsafe "
        if func.is_async:
            prefix += "async "
        params = ", ".join(format_param(param, self) for param in func.params)
        header = f"{prefix}def {func.name}"
        if func.type_params:
            header += f"[{format_type_params(func.type_params, func.type_param_bounds)}]"
        header += f"({params})"
        if func.return_type is not None:
            header += f" -> {format_type_annotation(func.return_type)}"
        self.write_line(f"{header}:")
        self.indented(lambda: self._print_block(func.body))

    def _print_block(self, stmts: list[Stmt]) -> None:
        if not stmts:
            self.write_line("pass")
            return
        for stmt in stmts:
            self.emit_node_prefix(stmt.line)
            self.print_stmt(stmt)

    def print_stmt(self, stmt: Stmt) -> None:
        if isinstance(stmt, AnnAssign):
            prefix = "let " if stmt.is_let else ""
            if stmt.borrow == "ref":
                prefix += "ref "
            elif stmt.borrow == "mut":
                prefix += "mut "
            if stmt.value is None:
                self.write_line(f"{prefix}{stmt.name}: {format_type_annotation(stmt.type)}")
            else:
                self.write_line(
                    f"{prefix}{stmt.name}: {format_type_annotation(stmt.type)} = {self.print_expr(stmt.value)}"
                )
            return
        if isinstance(stmt, Assign):
            self.write_line(f"{stmt.name} = {self.print_expr(stmt.value)}")
            return
        if isinstance(stmt, AttributeAssign):
            self.write_line(f"{self.print_expr(stmt.obj)}.{stmt.attr} = {self.print_expr(stmt.value)}")
            return
        if isinstance(stmt, SubscriptAssign):
            target = self.print_expr(stmt.target, PREC_POSTFIX)
            self.write_line(
                f"{target}[{self.print_expr(stmt.index)}] = {self.print_expr(stmt.value)}"
            )
            return
        if isinstance(stmt, AugAssign):
            target = self.print_expr(stmt.target, PREC_POSTFIX)
            self.write_line(f"{target} {stmt.op}= {self.print_expr(stmt.value)}")
            return
        if isinstance(stmt, TupleUnpack):
            self.write_line(f"({', '.join(stmt.names)}) = {self.print_expr(stmt.value)}")
            return
        if isinstance(stmt, Return):
            if stmt.value is None:
                self.write_line("return")
            else:
                self.write_line(f"return {self.print_expr(stmt.value)}")
            return
        if isinstance(stmt, If):
            self.print_if(stmt)
            return
        if isinstance(stmt, While):
            self.write_line(f"while {self.print_expr(stmt.test)}:")
            self.indented(lambda: self._print_block(stmt.body))
            if stmt.orelse:
                self.emit_clause_prefix("else", stmt.orelse)
                self.write_line("else:")
                self.indented(lambda: self._print_block(stmt.orelse))
            return
        if isinstance(stmt, Break):
            self.write_line("break")
            return
        if isinstance(stmt, Continue):
            self.write_line("continue")
            return
        if isinstance(stmt, For):
            self.write_line(f"for {stmt.target} in {self.print_expr(stmt.iter_expr)}:")
            self.indented(lambda: self._print_block(stmt.body))
            return
        if isinstance(stmt, ParFor):
            self.write_line(f"par for {stmt.target} in {self.print_expr(stmt.iter_expr)}:")
            self.indented(lambda: self._print_block(stmt.body))
            return
        if isinstance(stmt, ParallelBlock):
            self.write_line("parallel:")
            self.indented(lambda: self._print_block(stmt.body))
            return
        if isinstance(stmt, Print):
            self.write_line(f"print({self.print_expr(stmt.value)})")
            return
        if isinstance(stmt, Pass):
            self.write_line("pass")
            return
        if isinstance(stmt, Raise):
            if stmt.value is None:
                self.write_line("raise")
            else:
                self.write_line(f"raise {self.print_expr(stmt.value)}")
            return
        if isinstance(stmt, Try):
            self.print_try(stmt)
            return
        if isinstance(stmt, Match):
            self.print_match(stmt)
            return
        if isinstance(stmt, UnsafeBlock):
            self.write_line("unsafe:")
            self.indented(lambda: self._print_block(stmt.body))
            return
        if isinstance(stmt, ExprStmt):
            self.write_line(self.print_expr(stmt.expr))
            return
        if isinstance(stmt, ErrorStmt):
            self.write_line("pass")
            return
        raise UnsupportedNode(stmt)

    def print_match(self, stmt: Match) -> None:
        self.write_line(f"match {self.print_expr(stmt.subject)}:")
        self.indented(lambda: self._print_match_cases(stmt))

    def _print_match_cases(self, stmt: Match) -> None:
        for case in stmt.cases:
            self.emit_node_prefix(case.line)
            header = f"case {self.print_expr(case.pattern)}"
            if case.guard is not None:
                header += f" if {self.print_expr(case.guard)}"
            self.write_line(f"{header}:")
            self.indented(lambda body=case.body: self._print_block(body))

    def print_if(self, stmt: If) -> None:
        self.write_line(f"if {self.print_expr(stmt.test)}:")
        self.indented(lambda: self._print_block(stmt.body))
        self._print_else_tail(stmt)

    def _print_elif_chain(self, stmt: If) -> None:
        self.write_line(f"elif {self.print_expr(stmt.test)}:")
        self.indented(lambda: self._print_block(stmt.body))
        self._print_else_tail(stmt)

    def _print_else_tail(self, stmt: If) -> None:
        """Emit the `elif`/`else` continuation of ``stmt``.

        An `elif` parses as a lone nested `If`; check the original token to
        distinguish it from an explicit nested `if` inside an `else` block.
        """
        if not stmt.orelse:
            return
        first = stmt.orelse[0]
        if len(stmt.orelse) == 1 and isinstance(first, If) and self.code_lines.get(first.line) == "elif":
            self.emit_node_prefix(first.line)
            self._print_elif_chain(first)
            return
        self.emit_clause_prefix("else", stmt.orelse)
        self.write_line("else:")
        self.indented(lambda: self._print_block(stmt.orelse))

    def print_try(self, stmt: Try) -> None:
        self.write_line("try:")
        self.indented(lambda: self._print_block(stmt.body))
        for handler in stmt.handlers:
            self.emit_node_prefix(handler.line)
            self.print_except_handler(handler)
        if stmt.finalbody:
            self.emit_clause_prefix("finally", stmt.finalbody)
            self.write_line("finally:")
            self.indented(lambda: self._print_block(stmt.finalbody))

    def print_except_handler(self, handler: ExceptHandler) -> None:
        if handler.exc_type is None:
            header = "except:"
        elif handler.name:
            header = f"except {handler.exc_type} as {handler.name}:"
        else:
            header = f"except {handler.exc_type}:"
        self.write_line(header)
        self.indented(lambda: self._print_block(handler.body))

    def print_expr(self, expr: Expr, min_prec: int = PREC_LOWEST) -> str:
        """Render ``expr``, parenthesising it when its context binds more tightly.

        ``min_prec`` is the weakest precedence that can appear unparenthesised at
        this position. Callers outside this method can leave it at the default.
        """
        text, prec = self._render_expr(expr)
        return f"({text})" if prec < min_prec else text

    def _render_expr(self, expr: Expr) -> tuple[str, int]:
        if isinstance(expr, Name):
            return expr.id, PREC_ATOM
        if isinstance(expr, Constant):
            if isinstance(expr.value, str):
                return escape_string(expr.value), PREC_ATOM
            if isinstance(expr.value, bool):
                return ("true" if expr.value else "false"), PREC_ATOM
            return str(expr.value), PREC_ATOM
        if isinstance(expr, BinOp):
            prec = _BINOP_PRECEDENCE.get(expr.op)
            if prec is None:
                raise UnsupportedNode(expr)
            if expr.op in _RIGHT_ASSOCIATIVE:
                left_min, right_min = prec + 1, prec
            else:
                left_min, right_min = prec, prec + 1
            left = self.print_expr(expr.left, left_min)
            right = self.print_expr(expr.right, right_min)
            return f"{left} {expr.op} {right}", prec
        if isinstance(expr, Compare):
            # Comparisons do not chain in Magic, so both sides bind tighter.
            left = self.print_expr(expr.left, PREC_COMPARE + 1)
            right = self.print_expr(expr.right, PREC_COMPARE + 1)
            return f"{left} {expr.op} {right}", PREC_COMPARE
        if isinstance(expr, BoolOp):
            prec = PREC_AND if expr.op == "and" else PREC_OR
            left = self.print_expr(expr.left, prec)
            right = self.print_expr(expr.right, prec + 1)
            return f"{left} {expr.op} {right}", prec
        if isinstance(expr, UnaryOp):
            if expr.op == "not":
                return f"not {self.print_expr(expr.operand, PREC_NOT + 1)}", PREC_NOT
            return f"{expr.op}{self.print_expr(expr.operand, _PREC_UNARY)}", _PREC_UNARY
        if isinstance(expr, IfExpr):
            body = self.print_expr(expr.body, PREC_OR)
            test = self.print_expr(expr.test, PREC_OR)
            orelse = self.print_expr(expr.orelse, PREC_TERNARY)
            return f"{body} if {test} else {orelse}", PREC_TERNARY
        if isinstance(expr, FormattedString):
            return format_fstring(expr, self), PREC_ATOM
        if isinstance(expr, Call):
            return f"{expr.func}({self._print_arguments(expr)})", PREC_ATOM
        if isinstance(expr, GenericInstantiate):
            type_args = ", ".join(format_type_annotation(arg) for arg in expr.type_args)
            args = ", ".join(self.print_expr(arg) for arg in expr.args)
            return f"{expr.name}[{type_args}]({args})", PREC_ATOM
        if isinstance(expr, CallExpr):
            args = ", ".join(self.print_expr(arg) for arg in expr.args)
            callee = self.print_expr(expr.callee, PREC_POSTFIX)
            return f"{callee}({args})", PREC_POSTFIX
        if isinstance(expr, Attribute):
            return f"{self.print_expr(expr.obj, PREC_POSTFIX)}.{expr.attr}", PREC_POSTFIX
        if isinstance(expr, MethodCall):
            args = ", ".join(self.print_expr(arg) for arg in expr.args)
            obj = self.print_expr(expr.obj, PREC_POSTFIX)
            return f"{obj}.{expr.method}({args})", PREC_POSTFIX
        if isinstance(expr, SuperCall):
            args = ", ".join(self.print_expr(arg) for arg in expr.args)
            if expr.method:
                return f"super().{expr.method}({args})", PREC_POSTFIX
            return f"super({args})", PREC_ATOM
        if isinstance(expr, ListLiteral):
            elems = ", ".join(self.print_expr(elem) for elem in expr.elements)
            return f"[{elems}]", PREC_ATOM
        if isinstance(expr, ListComp):
            header = f"{self.print_expr(expr.element)} for {expr.target} in "
            header += self.print_expr(expr.iter_expr, PREC_OR)
            if expr.condition is not None:
                header += f" if {self.print_expr(expr.condition, PREC_OR)}"
            return f"[{header}]", PREC_ATOM
        if isinstance(expr, Subscript):
            value = self.print_expr(expr.value, PREC_POSTFIX)
            return f"{value}[{self.print_expr(expr.index)}]", PREC_POSTFIX
        if isinstance(expr, SliceExpr):
            value = self.print_expr(expr.value, PREC_POSTFIX)
            lower = "" if expr.lower is None else self.print_expr(expr.lower)
            upper = "" if expr.upper is None else self.print_expr(expr.upper)
            bounds = f"{lower}:{upper}"
            if expr.step is not None:
                bounds += f":{self.print_expr(expr.step)}"
            return f"{value}[{bounds}]", PREC_POSTFIX
        if isinstance(expr, SpawnExpr):
            args = ", ".join(self.print_expr(arg) for arg in expr.args)
            callee = self.print_expr(expr.callee, PREC_POSTFIX)
            if isinstance(expr.callee, LambdaExpr) and not expr.args:
                return f"spawn {self.print_expr(expr.callee)}", PREC_ATOM
            if not isinstance(expr.callee, (Name, Attribute)):
                callee = f"({self.print_expr(expr.callee)})"
            return f"spawn {callee}({args})", PREC_ATOM
        if isinstance(expr, Await):
            return f"await {self.print_expr(expr.value, PREC_POSTFIX)}", PREC_POSTFIX
        if isinstance(expr, MacroCall):
            args = ", ".join(self.print_expr(arg) for arg in expr.args)
            return f"{expr.name}!({args})", PREC_ATOM
        if isinstance(expr, TryExpr):
            return f"{self.print_expr(expr.value, PREC_POSTFIX)}?", PREC_POSTFIX
        if isinstance(expr, TupleExpr):
            elements = ", ".join(self.print_expr(element) for element in expr.elements)
            return f"({elements})", PREC_ATOM
        if isinstance(expr, LambdaExpr):
            params = ", ".join(format_param(param, self) for param in expr.params)
            # A lambda body runs to the end of the expression, so a nested lambda
            # always needs brackets around it.
            return f"fn({params}) => {self.print_expr(expr.body)}", PREC_LOWEST
        raise UnsupportedNode(expr)

    def _print_arguments(self, call: Call) -> str:
        parts = [self.print_expr(arg) for arg in call.args]
        parts.extend(f"{name}={self.print_expr(value)}" for name, value in call.kwargs)
        return ", ".join(parts)

    def print_call(self, call: Call) -> str:
        args = ", ".join(self.print_expr(arg) for arg in call.args)
        return f"{call.func}({args})"


def format_program(source: str, program: Program) -> str:
    lex_result = lex_with_trivia(source)
    # Comments themselves do not affect lexer indentation. Use the lexical
    # stacks of the adjacent code lines to preserve a comment's scope even if
    # the next emitted node is outside a macro or other nested block.
    code_lines: dict[int, str] = {}
    stacks: dict[int, tuple[int, ...]] = {}
    stack = [0]
    for token in lex_result.tokens:
        if token.kind in {TokenKind.INDENT, TokenKind.DEDENT, TokenKind.NEWLINE, TokenKind.EOF}:
            continue
        if token.line in code_lines:
            continue
        indent = token.col - 1
        while stack[-1] > indent:
            stack.pop()
        if stack[-1] < indent:
            stack.append(indent)
        code_lines[token.line] = token.value
        stacks[token.line] = tuple(stack)
    comment_indents: dict[int, int] = {}
    previous = (0,)
    following = iter(stacks.items())
    current = next(following, None)
    for item in lex_result.trivia:
        while current is not None and current[0] < item.line:
            previous = current[1]
            current = next(following, None)
        adjacent = (previous, current[1] if current else (0,))
        _, depth = max(
            (width, depth) for levels in adjacent for depth, width in enumerate(levels)
            if width < item.col
        )
        comment_indents[item.line] = depth
    printer = SourcePrinter(lex_result.trivia, comment_indents, code_lines)
    printer.print_program(program)
    return printer.result()
