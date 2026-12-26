"""Free-variable analysis for Magic closure expressions."""

from __future__ import annotations

from magic.ast_nodes import (
    Attribute,
    Await,
    BinOp,
    BoolOp,
    Call,
    CallExpr,
    Compare,
    Constant,
    Expr,
    FormattedString,
    GenericInstantiate,
    IfExpr,
    LambdaExpr,
    ListComp,
    ListLiteral,
    MacroCall,
    MethodCall,
    Name,
    SliceExpr,
    SpawnExpr,
    Subscript,
    SuperCall,
    TryExpr,
    TupleExpr,
    UnaryOp,
)


def _collect_names(expr: Expr, *, bound: set[str], free: set[str]) -> None:
    if isinstance(expr, Name):
        if expr.id not in bound:
            free.add(expr.id)
        return
    if isinstance(expr, Constant):
        return
    if isinstance(expr, BinOp):
        _collect_names(expr.left, bound=bound, free=free)
        _collect_names(expr.right, bound=bound, free=free)
        return
    if isinstance(expr, (Compare, BoolOp)):
        _collect_names(expr.left, bound=bound, free=free)
        _collect_names(expr.right, bound=bound, free=free)
        return
    if isinstance(expr, UnaryOp):
        _collect_names(expr.operand, bound=bound, free=free)
        return
    if isinstance(expr, IfExpr):
        _collect_names(expr.test, bound=bound, free=free)
        _collect_names(expr.body, bound=bound, free=free)
        _collect_names(expr.orelse, bound=bound, free=free)
        return
    if isinstance(expr, FormattedString):
        for part in expr.parts:
            if not isinstance(part, str):
                _collect_names(part, bound=bound, free=free)
        return
    if isinstance(expr, SliceExpr):
        _collect_names(expr.value, bound=bound, free=free)
        for edge in (expr.lower, expr.upper, expr.step):
            if edge is not None:
                _collect_names(edge, bound=bound, free=free)
        return
    if isinstance(expr, ListComp):
        _collect_names(expr.iter_expr, bound=bound, free=free)
        inner_bound = set(bound)
        inner_bound.add(expr.target)
        _collect_names(expr.element, bound=inner_bound, free=free)
        if expr.condition is not None:
            _collect_names(expr.condition, bound=inner_bound, free=free)
        return
    if isinstance(expr, Await):
        _collect_names(expr.value, bound=bound, free=free)
        return
    if isinstance(expr, (Call, GenericInstantiate)):
        if isinstance(expr, Call) and isinstance(expr.func, str) and expr.func not in bound:
            free.add(expr.func)
        for arg in expr.args:
            _collect_names(arg, bound=bound, free=free)
        for _name, value in getattr(expr, "kwargs", ()):
            _collect_names(value, bound=bound, free=free)
        return
    if isinstance(expr, CallExpr):
        _collect_names(expr.callee, bound=bound, free=free)
        for arg in expr.args:
            _collect_names(arg, bound=bound, free=free)
        return
    if isinstance(expr, Attribute):
        _collect_names(expr.obj, bound=bound, free=free)
        return
    if isinstance(expr, MethodCall):
        _collect_names(expr.obj, bound=bound, free=free)
        for arg in expr.args:
            _collect_names(arg, bound=bound, free=free)
        return
    if isinstance(expr, ListLiteral):
        for element in expr.elements:
            _collect_names(element, bound=bound, free=free)
        return
    if isinstance(expr, Subscript):
        _collect_names(expr.value, bound=bound, free=free)
        _collect_names(expr.index, bound=bound, free=free)
        return
    if isinstance(expr, TupleExpr):
        for element in expr.elements:
            _collect_names(element, bound=bound, free=free)
        return
    if isinstance(expr, TryExpr):
        _collect_names(expr.value, bound=bound, free=free)
        return
    if isinstance(expr, SuperCall):
        for arg in expr.args:
            _collect_names(arg, bound=bound, free=free)
        return
    if isinstance(expr, MacroCall):
        for arg in expr.args:
            _collect_names(arg, bound=bound, free=free)
        return
    if isinstance(expr, SpawnExpr):
        _collect_names(expr.callee, bound=bound, free=free)
        for arg in expr.args:
            _collect_names(arg, bound=bound, free=free)
        return
    if isinstance(expr, LambdaExpr):
        inner_bound = set(bound)
        inner_bound.update(param.name for param in expr.params)
        _collect_names(expr.body, bound=inner_bound, free=free)
        return


def lambda_captures(expr: LambdaExpr) -> list[str]:
    """Return sorted free variables referenced by a lambda body."""
    bound = {param.name for param in expr.params}
    free: set[str] = set()
    _collect_names(expr.body, bound=bound, free=free)
    return sorted(free)


def annotate_lambda_captures(expr: LambdaExpr) -> LambdaExpr:
    """Fill ``captures`` on a lambda from its body."""
    expr.captures = lambda_captures(expr)
    return expr
