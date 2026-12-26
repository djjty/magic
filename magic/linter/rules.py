"""Lint rules operating on parsed Magic ASTs."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field, fields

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
    Constant,
    Continue,
    ErrorStmt,
    ExceptHandler,
    Expr,
    ExprStmt,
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
    UnaryOp,
    TypeAlias,
    UnsafeBlock,
    UnsafeImpl,
    While,
)
from magic.ast_walk import iter_top_level_items
from magic.diagnostics import Diagnostic, DiagnosticSeverity, span_from_node
from magic.linter.config import LintConfig
from magic.modules import _shadows_builtin_call
from magic.ownership import is_move_type
from magic.types import ArcType, ListType, MagicType, RcType, TypeAnnotation, TypeParam, WeakType


def _diag(
    message: str,
    *,
    code: str,
    severity: DiagnosticSeverity,
    node: object | None = None,
    file: str | None = None,
    line: int | None = None,
    col: int | None = None,
) -> Diagnostic:
    node_line, node_col, end_line, end_col = span_from_node(node) if node is not None else (None, None, None, None)
    return Diagnostic(
        message=message,
        severity=severity,
        code=code,
        file=file,
        line=line if line is not None else node_line,
        col=col if col is not None else node_col,
        end_line=end_line,
        end_col=end_col,
    )


@dataclass
class _Scope:
    names: dict[str, tuple[object, bool]] = field(default_factory=dict)
    parent: _Scope | None = None

    def define(self, name: str, node: object, *, used: bool = False) -> None:
        self.names[name] = (node, used)

    def mark_used(self, name: str) -> None:
        if name in self.names:
            node, _ = self.names[name]
            self.names[name] = (node, True)

    def lookup_defining_scope(self, name: str) -> tuple[_Scope, object] | None:
        scope: _Scope | None = self
        while scope is not None:
            if name in scope.names:
                return scope, scope.names[name][0]
            scope = scope.parent
        return None

    def would_shadow(self, name: str) -> object | None:
        outer: _Scope | None = self.parent
        while outer is not None:
            if name in outer.names:
                return outer.names[name][0]
            outer = outer.parent
        return None


class LintVisitor:
    """Collect lint diagnostics from a Magic program AST."""

    def __init__(self, program: Program, *, config: LintConfig, source_file: str | None = None):
        self.program = program
        self.config = config
        self.source_file = source_file or program.source_file
        self.diagnostics: list[Diagnostic] = []
        self.affine_classes = {cls.name for cls in program.classes if not cls.derive_copy}

    def run(self) -> list[Diagnostic]:
        scope = _Scope()
        for _line, _bucket, kind, node in iter_top_level_items(self.program):
            if kind == "import":
                self._check_import_usage(node)
                self._check_naming(node.module, node, kind="module")
                if node.alias:
                    self._check_naming(node.alias, node, kind="variable")
            elif kind == "type_alias":
                self._check_naming(node.name, node, kind="type_alias")
            elif kind in {"const", "static"}:
                self._visit_expr(node.value, scope)
            elif kind == "macro":
                # A macro body is a template: its parameters are not in scope
                # until expansion, so unresolved-name rules cannot apply here.
                pass
            elif kind == "enum":
                self._check_naming(node.name, node, kind="class")
            elif kind == "trait":
                self._check_naming(node.name, node, kind="class")
                self._visit_methods(node, scope)
            elif kind == "impl":
                self._visit_methods(node, scope)
            elif kind == "unsafe_impl":
                self._visit_block(node.body, _Scope(parent=scope), scope)
            elif kind == "class":
                self._check_naming(node.name, node, kind="class")
                self._visit_class(node, _Scope(parent=scope))
            elif kind == "function":
                self._check_naming(node.name, node, kind="function")
                self._visit_function(node, _Scope(parent=scope))
            elif kind == "stmt":
                self._visit_stmt(node, scope)
        return self.diagnostics

    def _visit_methods(self, container: TraitDef | ImplDef, scope: _Scope) -> None:
        for method in container.methods:
            self._check_naming(method.name, method, kind="function")
            self._visit_function(method, _Scope(parent=scope), is_method=True)

    def _report(self, diagnostic: Diagnostic) -> None:
        if diagnostic.file is None:
            self.diagnostics.append(
                Diagnostic(
                    message=diagnostic.message,
                    severity=diagnostic.severity,
                    code=diagnostic.code,
                    file=self.source_file,
                    line=diagnostic.line,
                    col=diagnostic.col,
                    end_line=diagnostic.end_line,
                    end_col=diagnostic.end_col,
                )
            )
        else:
            self.diagnostics.append(diagnostic)

    def _check_naming(self, name: str, node: object, *, kind: str) -> None:
        if name in self.config.ignore_names:
            return
        if kind == "class":
            if self.config.check_pascal_case and not self.config.pascal_case_re().match(name):
                self._report(
                    _diag(
                        f"class name '{name}' should match PascalCase",
                        code="naming-convention",
                        severity=DiagnosticSeverity.WARNING,
                        node=node,
                    )
                )
            return
        if kind in {"function", "variable", "parameter", "module", "type_alias"}:
            if self.config.check_snake_case and not self.config.snake_case_re().match(name):
                self._report(
                    _diag(
                        f"{kind.replace('_', ' ')} '{name}' should match snake_case",
                        code="naming-convention",
                        severity=DiagnosticSeverity.WARNING,
                        node=node,
                    )
                )

    def _define_name(self, scope: _Scope, name: str, node: object) -> None:
        if self.config.check_shadowing:
            outer_node = scope.would_shadow(name)
            if outer_node is not None:
                self._report(
                    _diag(
                        f"name '{name}' shadows an outer binding",
                        code="shadowed-name",
                        severity=DiagnosticSeverity.WARNING,
                        node=node,
                    )
                )
        scope.define(name, node)

    def _check_import_usage(self, imp: Import) -> None:
        if not self.config.check_unused:
            return
        if imp.star:
            return
        if imp.names is not None:
            for imported, alias in imp.names:
                bound = alias or imported
                if bound in self.config.ignore_names:
                    continue
                if not self._name_used_in_program(bound):
                    self._report(
                        _diag(
                            f"import '{imported}' from '{imp.module}' is unused",
                            code="unused-import",
                            severity=DiagnosticSeverity.WARNING,
                            node=imp,
                        )
                    )
            return
        bound = imp.alias or imp.module.split(".")[0]
        if bound in self.config.ignore_names:
            return
        if not self._name_used_in_program(bound):
            self._report(
                _diag(
                    f"import '{imp.module}' is unused",
                    code="unused-import",
                    severity=DiagnosticSeverity.WARNING,
                    node=imp,
                )
            )

    def _name_used_in_program(self, name: str) -> bool:
        return _NameUseCollector(name).visit_program(self.program)

    def _visit_class(self, cls: ClassDef, scope: _Scope) -> None:
        for field_name, _, _ in cls.fields:
            self._define_name(scope, field_name, cls)
            self._check_naming(field_name, cls, kind="variable")
        for method in cls.methods:
            self._check_naming(method.name, method, kind="function")
            method_scope = _Scope(parent=scope)
            self._visit_function(method, method_scope, is_method=True)

    def _visit_function(self, func: FunctionDef, scope: _Scope, *, is_method: bool = False) -> None:
        body_scope = _Scope(parent=scope)
        for param in func.params:
            self._define_name(body_scope, param.name, param)
            self._check_naming(param.name, param, kind="parameter")
        self._visit_block(func.body, body_scope, scope, report_unused=False)
        if self.config.check_unused:
            self._report_unused_in_scope(body_scope, param_names={p.name for p in func.params})

    def _visit_stmt(self, stmt: Stmt, scope: _Scope) -> None:
        if isinstance(stmt, ErrorStmt):
            return
        if isinstance(stmt, AnnAssign):
            self._define_name(scope, stmt.name, stmt)
            self._check_naming(stmt.name, stmt, kind="variable")
            if stmt.value is not None:
                self._visit_expr(stmt.value, scope)
            return
        if isinstance(stmt, Assign):
            self._define_name(scope, stmt.name, stmt)
            self._check_naming(stmt.name, stmt, kind="variable")
            self._visit_expr(stmt.value, scope)
            return
        if isinstance(stmt, AttributeAssign):
            self._visit_expr(stmt.obj, scope)
            self._visit_expr(stmt.value, scope)
            return
        if isinstance(stmt, SubscriptAssign):
            self._visit_expr(stmt.target, scope)
            self._visit_expr(stmt.index, scope)
            self._visit_expr(stmt.value, scope)
            return
        if isinstance(stmt, TupleUnpack):
            self._visit_expr(stmt.value, scope)
            for name in stmt.names:
                self._define_name(scope, name, stmt)
                self._check_naming(name, stmt, kind="variable")
            return
        if isinstance(stmt, Return):
            if stmt.value is not None:
                self._visit_expr(stmt.value, scope)
            return
        if isinstance(stmt, If):
            self._visit_expr(stmt.test, scope)
            then_scope = _Scope(parent=scope)
            self._visit_block(stmt.body, then_scope, scope)
            if stmt.orelse:
                else_scope = _Scope(parent=scope)
                self._visit_block(stmt.orelse, else_scope, scope)
            return
        if isinstance(stmt, AugAssign):
            self._visit_expr(stmt.target, scope)
            self._visit_expr(stmt.value, scope)
            return
        if isinstance(stmt, While):
            self._visit_expr(stmt.test, scope)
            loop_scope = _Scope(parent=scope)
            self._visit_block(stmt.body, loop_scope, scope)
            if stmt.orelse:
                else_scope = _Scope(parent=scope)
                self._visit_block(stmt.orelse, else_scope, scope)
            return
        if isinstance(stmt, (Break, Continue)):
            return
        if isinstance(stmt, (For, ParFor)):
            self._define_name(scope, stmt.target, stmt)
            self._check_naming(stmt.target, stmt, kind="variable")
            self._visit_expr(stmt.iter_expr, scope)
            loop_scope = _Scope(parent=scope)
            self._visit_block(stmt.body, loop_scope, scope)
            return
        if isinstance(stmt, ParallelBlock):
            block_scope = _Scope(parent=scope)
            self._visit_block(stmt.body, block_scope, scope)
            return
        if isinstance(stmt, Print):
            self._visit_expr(stmt.value, scope)
            return
        if isinstance(stmt, Pass):
            return
        if isinstance(stmt, Raise):
            if stmt.value is not None:
                self._visit_expr(stmt.value, scope)
            return
        if isinstance(stmt, Try):
            try_scope = _Scope(parent=scope)
            self._visit_block(stmt.body, try_scope, scope)
            for handler in stmt.handlers:
                self._visit_except_handler(handler, scope)
            if stmt.finalbody:
                final_scope = _Scope(parent=scope)
                self._visit_block(stmt.finalbody, final_scope, scope)
            return
        if isinstance(stmt, Match):
            self._visit_expr(stmt.subject, scope)
            for case in stmt.cases:
                self._visit_expr(case.pattern, scope)
                if case.guard is not None:
                    self._visit_expr(case.guard, scope)
                self._visit_block(case.body, _Scope(parent=scope), scope)
            return
        if isinstance(stmt, UnsafeBlock):
            self._visit_block(stmt.body, _Scope(parent=scope), scope)
            return
        if isinstance(stmt, ExprStmt):
            self._visit_expr(stmt.expr, scope)

    def _visit_except_handler(self, handler: ExceptHandler, scope: _Scope) -> None:
        if self.config.check_empty_except and _is_empty_handler_body(handler.body):
            self._report(
                _diag(
                    "empty except handler",
                    code="empty-except",
                    severity=DiagnosticSeverity.WARNING,
                    node=handler,
                )
            )
        handler_scope = _Scope(parent=scope)
        if handler.name:
            self._define_name(handler_scope, handler.name, handler)
            self._check_naming(handler.name, handler, kind="variable")
        self._visit_block(handler.body, handler_scope, scope)

    def _visit_block(
        self,
        stmts: list[Stmt],
        block_scope: _Scope,
        outer_scope: _Scope,
        *,
        report_unused: bool = True,
    ) -> None:
        unreachable = False
        for stmt in stmts:
            if unreachable and self.config.check_unreachable:
                self._report(
                    _diag(
                        "unreachable code after return",
                        code="unreachable-code",
                        severity=DiagnosticSeverity.WARNING,
                        node=stmt,
                    )
                )
            self._visit_stmt(stmt, block_scope)
            if isinstance(stmt, Return):
                unreachable = True
        if report_unused and self.config.check_unused:
            self._report_unused_in_scope(block_scope)

    def _is_owned_resource_binding(self, node: object) -> bool:
        if not isinstance(node, (Assign, AnnAssign)) or node.value is None:
            return False
        if isinstance(node, AnnAssign):
            if node.borrow:
                return False
            ann = node.type
            if isinstance(ann, (ListType, RcType, ArcType, WeakType)) or ann == MagicType.LIST:
                return True
            if isinstance(ann, TypeParam) and ann.name in self.affine_classes:
                return True
        value = node.value
        if isinstance(value, (ListLiteral, ListComp, SpawnExpr)):
            return True
        if isinstance(value, (Call, GenericInstantiate)):
            name = value.func if isinstance(value, Call) else value.name
            return name in self.affine_classes
        if isinstance(value, MethodCall) and isinstance(value.obj, Name):
            module = next(
                (imp.module for imp in self.program.imports
                 if imp.names is None and (imp.alias or imp.module) == value.obj.id),
                None,
            )
            return (module, value.method) in {
                ("file", "open"), ("fs", "open"), ("arena", "Arena"),
            }
        return False

    def _report_unused_in_scope(self, scope: _Scope, *, param_names: set[str] = frozenset()) -> None:
        for name, (node, used) in scope.names.items():
            if name in self.config.ignore_names or used:
                continue
            if self._is_owned_resource_binding(node):
                message, code = f"value never consumed: '{name}'", "value-never-consumed"
            elif name in param_names and not isinstance(node, (Assign, AnnAssign)):
                message, code = f"unused parameter '{name}'", "unused-parameter"
            else:
                message, code = f"unused variable '{name}'", "unused-variable"
            self._report(
                _diag(
                    message,
                    code=code,
                    severity=DiagnosticSeverity.WARNING,
                    node=node,
                )
            )

    def _visit_expr(self, expr: Expr, scope: _Scope) -> None:
        if isinstance(expr, Name):
            found = scope.lookup_defining_scope(expr.id)
            if found is not None:
                defining_scope, _ = found
                node, used = defining_scope.names[expr.id]
                defining_scope.names[expr.id] = (node, True)
            return
        if isinstance(expr, Constant):
            return
        if isinstance(expr, BinOp):
            self._visit_expr(expr.left, scope)
            self._visit_expr(expr.right, scope)
            return
        if isinstance(expr, (Compare, BoolOp)):
            self._visit_expr(expr.left, scope)
            self._visit_expr(expr.right, scope)
            return
        if isinstance(expr, UnaryOp):
            self._visit_expr(expr.operand, scope)
            return
        if isinstance(expr, IfExpr):
            self._visit_expr(expr.test, scope)
            self._visit_expr(expr.body, scope)
            self._visit_expr(expr.orelse, scope)
            return
        if isinstance(expr, FormattedString):
            for part in expr.parts:
                if not isinstance(part, str):
                    self._visit_expr(part, scope)
            return
        if isinstance(expr, SliceExpr):
            self._visit_expr(expr.value, scope)
            for edge in (expr.lower, expr.upper, expr.step):
                if edge is not None:
                    self._visit_expr(edge, scope)
            return
        if isinstance(expr, ListComp):
            self._visit_expr(expr.iter_expr, scope)
            comp_scope = _Scope(parent=scope)
            comp_scope.define(expr.target, expr, used=True)
            self._visit_expr(expr.element, comp_scope)
            if expr.condition is not None:
                self._visit_expr(expr.condition, comp_scope)
            return
        if isinstance(expr, Call):
            for arg in expr.args:
                self._visit_expr(arg, scope)
            for _name, value in expr.kwargs:
                self._visit_expr(value, scope)
            return
        if isinstance(expr, GenericInstantiate):
            for arg in expr.args:
                self._visit_expr(arg, scope)
            return
        if isinstance(expr, CallExpr):
            self._visit_expr(expr.callee, scope)
            for arg in expr.args:
                self._visit_expr(arg, scope)
            return
        if isinstance(expr, Attribute):
            self._visit_expr(expr.obj, scope)
            return
        if isinstance(expr, MethodCall):
            self._visit_expr(expr.obj, scope)
            for arg in expr.args:
                self._visit_expr(arg, scope)
            return
        if isinstance(expr, SuperCall):
            for arg in expr.args:
                self._visit_expr(arg, scope)
            return
        if isinstance(expr, ListLiteral):
            for elem in expr.elements:
                self._visit_expr(elem, scope)
            return
        if isinstance(expr, Subscript):
            self._visit_expr(expr.value, scope)
            self._visit_expr(expr.index, scope)
            return
        if isinstance(expr, SpawnExpr):
            self._visit_expr(expr.callee, scope)
            for arg in expr.args:
                self._visit_expr(arg, scope)
            return
        if isinstance(expr, Await):
            self._visit_expr(expr.value, scope)
            return
        if isinstance(expr, MacroCall):
            for arg in expr.args:
                self._visit_expr(arg, scope)
            return
        if isinstance(expr, TryExpr):
            self._visit_expr(expr.value, scope)
            return
        if isinstance(expr, TupleExpr):
            for element in expr.elements:
                self._visit_expr(element, scope)
            return
        if isinstance(expr, LambdaExpr):
            lambda_scope = _Scope(parent=scope)
            for param in expr.params:
                lambda_scope.define(param.name, param, used=True)
            self._visit_expr(expr.body, lambda_scope)


class _NameUseCollector:
    def __init__(self, target: str):
        self.target = target
        self.found = False

    def visit_program(self, program: Program) -> bool:
        for _line, _bucket, kind, node in iter_top_level_items(program):
            if kind == "function":
                self._visit_stmts(node.body)
            elif kind in {"class", "trait", "impl"}:
                for method in node.methods:
                    self._visit_stmts(method.body)
            elif kind == "unsafe_impl":
                self._visit_stmts(node.body)
            elif kind in {"const", "static"}:
                self._visit_expr(node.value)
            elif kind == "macro":
                if node.value is not None:
                    self._visit_expr(node.value)
                else:
                    self._visit_stmts(node.body)
            elif kind == "stmt":
                self._visit_stmt(node)
        return self.found

    def _visit_stmts(self, stmts: list[Stmt]) -> None:
        for stmt in stmts:
            self._visit_stmt(stmt)

    def _visit_stmt(self, stmt: Stmt) -> None:
        if isinstance(stmt, (AnnAssign, Assign)):
            if stmt.value is not None:
                self._visit_expr(stmt.value)
        elif isinstance(stmt, AttributeAssign):
            self._visit_expr(stmt.obj)
            self._visit_expr(stmt.value)
        elif isinstance(stmt, SubscriptAssign):
            self._visit_expr(stmt.target)
            self._visit_expr(stmt.index)
            self._visit_expr(stmt.value)
        elif isinstance(stmt, TupleUnpack):
            self._visit_expr(stmt.value)
        elif isinstance(stmt, Return) and stmt.value is not None:
            self._visit_expr(stmt.value)
        elif isinstance(stmt, If):
            self._visit_expr(stmt.test)
            self._visit_stmts(stmt.body)
            self._visit_stmts(stmt.orelse)
        elif isinstance(stmt, AugAssign):
            self._visit_expr(stmt.target)
            self._visit_expr(stmt.value)
        elif isinstance(stmt, While):
            self._visit_expr(stmt.test)
            self._visit_stmts(stmt.body)
            self._visit_stmts(stmt.orelse)
        elif isinstance(stmt, (For, ParFor)):
            self._visit_expr(stmt.iter_expr)
            self._visit_stmts(stmt.body)
        elif isinstance(stmt, ParallelBlock):
            self._visit_stmts(stmt.body)
        elif isinstance(stmt, Print):
            self._visit_expr(stmt.value)
        elif isinstance(stmt, Raise) and stmt.value is not None:
            self._visit_expr(stmt.value)
        elif isinstance(stmt, Try):
            self._visit_stmts(stmt.body)
            for handler in stmt.handlers:
                self._visit_stmts(handler.body)
            self._visit_stmts(stmt.finalbody)
        elif isinstance(stmt, Match):
            self._visit_expr(stmt.subject)
            for case in stmt.cases:
                self._visit_expr(case.pattern)
                if case.guard is not None:
                    self._visit_expr(case.guard)
                self._visit_stmts(case.body)
        elif isinstance(stmt, UnsafeBlock):
            self._visit_stmts(stmt.body)
        elif isinstance(stmt, ExprStmt):
            self._visit_expr(stmt.expr)

    def _visit_expr(self, expr: Expr) -> None:
        if self.found:
            return
        if isinstance(expr, Name):
            if expr.id == self.target:
                self.found = True
            return
        if isinstance(expr, Constant):
            return
        if isinstance(expr, BinOp):
            self._visit_expr(expr.left)
            self._visit_expr(expr.right)
        elif isinstance(expr, (Compare, BoolOp)):
            self._visit_expr(expr.left)
            self._visit_expr(expr.right)
        elif isinstance(expr, UnaryOp):
            self._visit_expr(expr.operand)
        elif isinstance(expr, IfExpr):
            self._visit_expr(expr.test)
            self._visit_expr(expr.body)
            self._visit_expr(expr.orelse)
        elif isinstance(expr, FormattedString):
            for part in expr.parts:
                if not isinstance(part, str):
                    self._visit_expr(part)
        elif isinstance(expr, SliceExpr):
            self._visit_expr(expr.value)
            for edge in (expr.lower, expr.upper, expr.step):
                if edge is not None:
                    self._visit_expr(edge)
        elif isinstance(expr, ListComp):
            self._visit_expr(expr.element)
            self._visit_expr(expr.iter_expr)
            if expr.condition is not None:
                self._visit_expr(expr.condition)
        elif isinstance(expr, Call):
            for arg in expr.args:
                self._visit_expr(arg)
            for _name, value in expr.kwargs:
                self._visit_expr(value)
        elif isinstance(expr, GenericInstantiate):
            for arg in expr.args:
                self._visit_expr(arg)
        elif isinstance(expr, CallExpr):
            self._visit_expr(expr.callee)
            for arg in expr.args:
                self._visit_expr(arg)
        elif isinstance(expr, Attribute):
            self._visit_expr(expr.obj)
        elif isinstance(expr, MethodCall):
            self._visit_expr(expr.obj)
            for arg in expr.args:
                self._visit_expr(arg)
        elif isinstance(expr, SuperCall):
            for arg in expr.args:
                self._visit_expr(arg)
        elif isinstance(expr, ListLiteral):
            for elem in expr.elements:
                self._visit_expr(elem)
        elif isinstance(expr, Subscript):
            self._visit_expr(expr.value)
            self._visit_expr(expr.index)
        elif isinstance(expr, SpawnExpr):
            self._visit_expr(expr.callee)
            for arg in expr.args:
                self._visit_expr(arg)
        elif isinstance(expr, Await):
            self._visit_expr(expr.value)
        elif isinstance(expr, MacroCall):
            for arg in expr.args:
                self._visit_expr(arg)
        elif isinstance(expr, TryExpr):
            self._visit_expr(expr.value)
        elif isinstance(expr, TupleExpr):
            for element in expr.elements:
                self._visit_expr(element)
        elif isinstance(expr, LambdaExpr):
            self._visit_expr(expr.body)

    def _visit_call(self, call: Call) -> None:
        for arg in call.args:
            self._visit_expr(arg)


def _is_empty_handler_body(body: list[Stmt]) -> bool:
    return not body


def _read_names(value: object) -> Iterator[Name]:
    if isinstance(value, Name):
        yield value
    elif isinstance(value, (IfExpr, BoolOp)):
        # Only the condition / left operand is unconditionally evaluated.
        yield from _read_names(value.test if isinstance(value, IfExpr) else value.left)
    elif isinstance(value, (LambdaExpr, ListComp, MacroCall)):
        return
    elif isinstance(value, Expr):
        for attr in fields(value):
            if attr.name != "overload":
                yield from _read_names(getattr(value, attr.name))
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _read_names(item)


class _OwnershipLinter:
    """Track only definite moves in straight-line, locally typed code."""

    def __init__(self, program: Program, source_file: str | None):
        self.source_file = source_file or program.source_file
        self.diagnostics: list[Diagnostic] = []
        self.classes = {cls.name for cls in program.classes}
        imported = {
            alias or name for imp in program.imports for name, alias in imp.names or []
        }
        self.functions = {
            fn.name: fn for fn in program.functions
            if not fn.type_params and not fn.is_async and fn.name not in imported
            and not _shadows_builtin_call(fn.name) and fn.name not in {"ref", "mut", "self"}
        }
        if any(imp.star for imp in program.imports):
            self.functions.clear()
        self._block(program.top_level)
        for function in program.functions:
            if not function.type_params:
                self._block(function.body, function)
        for cls in program.classes:
            if not cls.type_params:
                owned_fields = {name for name, _, borrow in cls.fields if not borrow}
                for method in cls.methods:
                    if not method.type_params:
                        self._block(method.body, method, owned_fields)

    def _move_type(self, annotation: TypeAnnotation | None) -> MagicType | None:
        if isinstance(annotation, ListType):
            return MagicType.LIST
        if isinstance(annotation, TypeParam) and annotation.name in self.classes:
            return MagicType.CLASS
        if isinstance(annotation, MagicType) and is_move_type(annotation):
            return annotation
        return None

    def _block(
        self, statements: list[Stmt], function: FunctionDef | None = None,
        owned_fields: set[str] | None = None,
    ) -> None:
        params = function.params if function else []
        known = {
            p.name: kind for p in params
            if p.name != "self" and (kind := self._move_type(p.type)) is not None
        }
        borrowed = {p.name for p in params if p.borrow and p.name in known}
        moved: set[str] = set()
        bindings = {p.name for p in params}

        def warn(code: str, message: str, node: Name) -> None:
            self.diagnostics.append(_diag(
                message, code=code, severity=DiagnosticSeverity.WARNING,
                node=node, file=self.source_file,
            ))

        def use(expr: Expr | None, *, move: bool = False, store: bool = False) -> None:
            if isinstance(expr, Call):
                fn = self.functions.get(expr.func) if expr.func not in bindings else None
                if fn and not expr.kwargs and len(expr.args) == len(fn.params):
                    for arg, param in zip(expr.args, fn.params):
                        takes_value = (
                            isinstance(arg, Name) and not param.borrow and param.kind == "pos"
                            and self._move_type(param.type) is not None
                            and known.get(arg.id) == self._move_type(param.type)
                        )
                        use(arg, move=takes_value)
                    return
            for name in _read_names(expr):
                if name.id in moved:
                    warn("use-after-move", f"`{name.id}` has already been moved", name)
                elif name is expr and move:
                    if name.id in borrowed:
                        if store:
                            warn("borrowed-value-store", f"cannot store borrowed parameter `{name.id}` as an owned value", name)
                    elif name.id in known:
                        moved.add(name.id)

        for stmt in statements:
            if isinstance(stmt, (AnnAssign, Assign)):
                value = stmt.value
                if isinstance(stmt, AnnAssign):
                    kind = self._move_type(stmt.type)
                    takes_value = kind is not None and not stmt.borrow
                else:
                    kind = (
                        known.get(value.id) if isinstance(value, Name)
                        else MagicType.STR if isinstance(value, Constant) and isinstance(value.value, str)
                        else MagicType.LIST if isinstance(value, ListLiteral)
                        else MagicType.CLASS if isinstance(value, Call) and value.func in self.classes and value.func not in bindings
                        else None
                    )
                    takes_value = True
                if isinstance(stmt, AnnAssign) and stmt.borrow:
                    # The compiler rejects moving this lender while a local
                    # borrow is active; don't infer a later move from it.
                    if isinstance(value, Name) and value.id not in borrowed and value.id not in moved:
                        known.pop(value.id, None)
                    kind = None
                use(value, move=takes_value, store=takes_value)
                bindings.add(stmt.name)
                if stmt.name not in borrowed:
                    moved.discard(stmt.name)  # a fresh value can reinitialize a moved binding
                    known.pop(stmt.name, None)
                    if kind is not None and value is not None:
                        known[stmt.name] = kind
            elif isinstance(stmt, AttributeAssign):
                use(stmt.obj)
                store = (
                    isinstance(stmt.obj, Name) and stmt.obj.id == "self"
                    and owned_fields is not None and stmt.attr in owned_fields
                )
                use(stmt.value, move=store, store=store)
            elif isinstance(stmt, SubscriptAssign):
                use(stmt.target)
                use(stmt.index)
                store = isinstance(stmt.target, Name) and known.get(stmt.target.id) == MagicType.LIST
                use(stmt.value, move=store, store=store)
            elif isinstance(stmt, (ExprStmt, Print, AugAssign, Return, Raise)):
                if isinstance(stmt, AugAssign):
                    use(stmt.target)
                use(stmt.expr if isinstance(stmt, ExprStmt) else stmt.value)
                if isinstance(stmt, (Return, Raise)):
                    break
            elif not isinstance(stmt, Pass):
                # Don't infer moves or carry state across a control-flow join,
                # unexpanded statement, or destructuring assignment.
                known.clear()
                moved.clear()
                borrowed.clear()
                bindings.update(self.functions)


def run_lint_rules(
    program: Program,
    *,
    config: LintConfig | None = None,
    source_file: str | None = None,
) -> list[Diagnostic]:
    """Run Magic-specific lint rules on a parsed program."""
    cfg = config or LintConfig()
    diagnostics = LintVisitor(program, config=cfg, source_file=source_file).run()
    if cfg.include_ownership_diagnostics:
        diagnostics.extend(_OwnershipLinter(program, source_file).diagnostics)
    return diagnostics
