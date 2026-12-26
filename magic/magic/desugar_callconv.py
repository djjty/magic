"""Normalize call sites to plain positional arguments.

Default values, keyword arguments and ``*args`` are all resolved here, before
type checking. Every later stage — the type checker, the ownership checker,
generic monomorphization and code generation — therefore only ever sees a call
whose ``args`` line up one-for-one with the callee's parameters, and none of them
need to know these features exist.

Two shapes are handled:

* ``def f(a: int, b: int = 2)`` called as ``f(1)`` or ``f(1, b=3)`` becomes
  ``f(1, 2)`` / ``f(1, 3)``.
* ``def f(*xs: int)`` is rewritten to ``def f(xs: list[int])`` and ``f(1, 2)``
  becomes ``f([1, 2])``, which avoids introducing a real variadic calling
  convention.

Only free functions and class constructors are resolved: a method call's
receiver type is not known until type checking, so declaring a default or a
``*args`` parameter on a method is rejected outright rather than silently
ignored at the call site.
"""

from __future__ import annotations

import copy

from magic.ast_nodes import (
    Assign,
    AnnAssign,
    Attribute,
    AttributeAssign,
    Await,
    BinOp,
    BoolOp,
    Call,
    CallExpr,
    ClassDef,
    Compare,
    Expr,
    ExprStmt,
    FormattedString,
    FunctionDef,
    GenericInstantiate,
    IfExpr,
    LambdaExpr,
    ListComp,
    ListLiteral,
    MacroCall,
    MethodCall,
    Param,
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
    TryExpr,
    TupleExpr,
    TupleUnpack,
    UnaryOp,
)
from magic.ast_walk import iter_stmt_body_owners, map_program_stmts
from magic.errors import MagicCompileError
from magic.types import ListType, TypeAnnotation


class _Signature:
    """Parameter shape of one callable, as seen from the call site."""

    def __init__(self, name: str, params: list[Param]):
        self.name = name
        self.fixed = [p for p in params if p.kind != "vararg"]
        self.vararg = next((p for p in params if p.kind == "vararg"), None)

    @property
    def required(self) -> int:
        return sum(1 for p in self.fixed if p.default is None)


def _vararg_list_annotation(param: Param) -> TypeAnnotation:
    element = param.type
    if isinstance(element, ListType):
        return ListType(element=element)
    return ListType(element=element)


def _reject_method_call_conventions(methods: list[FunctionDef], owner: str) -> None:
    for method in methods:
        for param in method.params:
            if param.kind == "vararg":
                raise MagicCompileError(
                    f"`*{param.name}` is not supported on method "
                    f"`{owner}.{method.name}`; only free functions may take *args",
                    line=param.line or method.line,
                    col=param.col or method.col,
                )
            if param.default is not None and method.name != "__init__":
                raise MagicCompileError(
                    f"default parameter values are not supported on method "
                    f"`{owner}.{method.name}`",
                    line=param.line or method.line,
                    col=param.col or method.col,
                )


def _collect_signatures(program: Program) -> dict[str, _Signature]:
    signatures: dict[str, _Signature] = {}
    for function in program.functions:
        signatures[function.name] = _Signature(function.name, function.params)
    for class_def in program.classes:
        _reject_method_call_conventions(class_def.methods, class_def.name)
        for method in class_def.methods:
            if method.name != "__init__":
                continue
            if class_def.name in signatures:
                # A free function of the same name wins; the type checker resolves
                # that ambiguity and we must not second-guess it here.
                continue
            params = [p for p in method.params if p.name != "self"]
            # A constructor is reached through the class name at the call site.
            signatures[class_def.name] = _Signature(class_def.name, params)
    for trait in program.traits:
        _reject_method_call_conventions(trait.methods, trait.name)
    for impl in program.impls:
        _reject_method_call_conventions(
            impl.methods, f"{impl.trait_name} for {impl.class_name}"
        )
    return signatures


def _rewrite_vararg_signatures(program: Program) -> None:
    """Turn ``*xs: T`` into an ordinary ``xs: list[T]`` parameter."""
    for function in program.functions:
        for param in function.params:
            if param.kind != "vararg":
                continue
            if param.type is None:
                raise MagicCompileError(
                    f"`*{param.name}` requires an element type annotation",
                    line=param.line or function.line,
                    col=param.col or function.col,
                )
            param.type = _vararg_list_annotation(param)
            param.kind = "pos"


def _normalize_call(call: Call, signature: _Signature) -> None:
    positional = list(call.args)
    names = [param.name for param in signature.fixed]

    if not call.kwargs and signature.vararg is None and len(positional) == len(names):
        # Already canonical. Returning early also means a local variable that
        # happens to share a global function's name is left untouched.
        return

    seen: set[str] = set()
    for name, _value in call.kwargs:
        if name in seen:
            raise MagicCompileError(
                f"duplicate keyword argument `{name}` for `{signature.name}`",
                line=call.line,
                col=call.col,
            )
        seen.add(name)

    if signature.vararg is None and len(positional) > len(names):
        # Leave arity errors to the type checker so the message stays consistent.
        if not call.kwargs:
            return
        raise MagicCompileError(
            f"too many positional arguments for `{signature.name}`",
            line=call.line,
            col=call.col,
        )

    fixed_count = len(names)
    extra = positional[fixed_count:] if signature.vararg is not None else []
    slots: list[Expr | None] = list(positional[:fixed_count])
    slots.extend([None] * (fixed_count - len(slots)))

    for name, value in call.kwargs:
        if name not in names:
            raise MagicCompileError(
                f"`{signature.name}` has no parameter named `{name}`",
                line=call.line,
                col=call.col,
            )
        index = names.index(name)
        if index < len(positional):
            raise MagicCompileError(
                f"argument `{name}` for `{signature.name}` given both by position "
                "and by keyword",
                line=call.line,
                col=call.col,
            )
        slots[index] = value

    for index, param in enumerate(signature.fixed):
        if slots[index] is not None:
            continue
        if param.default is None:
            # Missing without a default: let the type checker report the arity.
            if not call.kwargs:
                return
            raise MagicCompileError(
                f"missing argument `{param.name}` for `{signature.name}`",
                line=call.line,
                col=call.col,
            )
        # Each call site gets its own copy so that later passes mutating one
        # site's AST cannot leak into another.
        slots[index] = copy.deepcopy(param.default)

    resolved = [slot for slot in slots if slot is not None]
    if signature.vararg is not None:
        resolved.append(
            ListLiteral(elements=list(extra), line=call.line, col=call.col)
        )
    call.args = resolved
    call.kwargs = []


def _visit_expr(expr: Expr | None, signatures: dict[str, _Signature]) -> None:
    if expr is None:
        return
    if isinstance(expr, Call):
        for arg in expr.args:
            _visit_expr(arg, signatures)
        for _name, value in expr.kwargs:
            _visit_expr(value, signatures)
        signature = signatures.get(expr.func)
        if signature is not None:
            _normalize_call(expr, signature)
        elif expr.kwargs:
            raise MagicCompileError(
                f"keyword arguments are not supported for `{expr.func}`",
                line=expr.line,
                col=expr.col,
            )
        return
    if isinstance(expr, (BinOp, Compare, BoolOp)):
        _visit_expr(expr.left, signatures)
        _visit_expr(expr.right, signatures)
        return
    if isinstance(expr, UnaryOp):
        _visit_expr(expr.operand, signatures)
        return
    if isinstance(expr, IfExpr):
        _visit_expr(expr.test, signatures)
        _visit_expr(expr.body, signatures)
        _visit_expr(expr.orelse, signatures)
        return
    if isinstance(expr, FormattedString):
        for part in expr.parts:
            if not isinstance(part, str):
                _visit_expr(part, signatures)
        return
    if isinstance(expr, (MacroCall, GenericInstantiate, SuperCall)):
        for arg in expr.args:
            _visit_expr(arg, signatures)
        return
    if isinstance(expr, CallExpr):
        _visit_expr(expr.callee, signatures)
        for arg in expr.args:
            _visit_expr(arg, signatures)
        return
    if isinstance(expr, MethodCall):
        _visit_expr(expr.obj, signatures)
        for arg in expr.args:
            _visit_expr(arg, signatures)
        return
    if isinstance(expr, SpawnExpr):
        _visit_expr(expr.callee, signatures)
        for arg in expr.args:
            _visit_expr(arg, signatures)
        return
    if isinstance(expr, Attribute):
        _visit_expr(expr.obj, signatures)
        return
    if isinstance(expr, (ListLiteral, TupleExpr)):
        for element in expr.elements:
            _visit_expr(element, signatures)
        return
    if isinstance(expr, ListComp):
        _visit_expr(expr.element, signatures)
        _visit_expr(expr.iter_expr, signatures)
        _visit_expr(expr.condition, signatures)
        return
    if isinstance(expr, Subscript):
        _visit_expr(expr.value, signatures)
        _visit_expr(expr.index, signatures)
        return
    if isinstance(expr, SliceExpr):
        _visit_expr(expr.value, signatures)
        _visit_expr(expr.lower, signatures)
        _visit_expr(expr.upper, signatures)
        _visit_expr(expr.step, signatures)
        return
    if isinstance(expr, (Await, TryExpr)):
        _visit_expr(expr.value, signatures)
        return
    if isinstance(expr, LambdaExpr):
        _visit_expr(expr.body, signatures)
        return


def _visit_stmt(stmt: Stmt, signatures: dict[str, _Signature]) -> list[Stmt]:
    if isinstance(stmt, (AnnAssign, Assign, AttributeAssign, Return, Raise, TupleUnpack)):
        _visit_expr(getattr(stmt, "value", None), signatures)
        if isinstance(stmt, AttributeAssign):
            _visit_expr(stmt.obj, signatures)
    elif isinstance(stmt, SubscriptAssign):
        _visit_expr(stmt.target, signatures)
        _visit_expr(stmt.index, signatures)
        _visit_expr(stmt.value, signatures)
    elif isinstance(stmt, (Print, ExprStmt)):
        _visit_expr(getattr(stmt, "value", None) or stmt.expr, signatures)
    else:
        for attribute in ("test", "iter_expr", "subject"):
            _visit_expr(getattr(stmt, attribute, None), signatures)
        for case in getattr(stmt, "cases", []):
            _visit_expr(case.pattern, signatures)
            _visit_expr(case.guard, signatures)
    return [stmt]


def desugar_call_conventions(program: Program) -> Program:
    """Resolve defaults, keyword arguments and ``*args`` across ``program``."""
    signatures = _collect_signatures(program)
    _rewrite_vararg_signatures(program)
    map_program_stmts(program, lambda stmt: _visit_stmt(stmt, signatures))
    # Default value expressions and match-case guards are not statement values,
    # so they need an explicit sweep.
    for owner, _attribute in iter_stmt_body_owners(program):
        for param in getattr(owner, "params", []):
            _visit_expr(param.default, signatures)
    for constant in program.constants:
        _visit_expr(constant.value, signatures)
    return program


__all__ = ["desugar_call_conventions"]
