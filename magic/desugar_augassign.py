"""Lower augmented assignment (``x += e``) to plain assignment.

Running before the type checker keeps ``AugAssign`` out of the type checker,
ownership checker and code generator entirely: they only ever see the ordinary
``Assign`` / ``AttributeAssign`` / ``SubscriptAssign`` forms.

The one hazard is re-evaluating the target. ``a[f()] += 1`` must not call ``f``
twice, and a desugaring pass cannot introduce a typed temporary because element
and field types are not known until type checking. Rather than silently emitting
a double evaluation, targets whose sub-expressions are not obviously pure are
rejected with a message that tells the author to hoist the value themselves.
"""

from __future__ import annotations

from magic.ast_nodes import (
    Assign,
    Attribute,
    AttributeAssign,
    AugAssign,
    BinOp,
    Constant,
    Expr,
    Name,
    Program,
    Stmt,
    Subscript,
    SubscriptAssign,
)
from magic.ast_walk import map_program_stmts
from magic.errors import MagicCompileError


def _is_repeatable(expr: Expr) -> bool:
    """True when evaluating ``expr`` twice is observationally identical."""
    if isinstance(expr, (Name, Constant)):
        return True
    if isinstance(expr, Attribute):
        return _is_repeatable(expr.obj)
    if isinstance(expr, Subscript):
        return _is_repeatable(expr.value) and _is_repeatable(expr.index)
    return False


def _span(node: AugAssign) -> dict[str, int | bool | None]:
    return {
        "line": node.line,
        "col": node.col,
        "end_line": node.end_line,
        "end_col": node.end_col,
        "macro_generated": node.macro_generated,
    }


def _combined(stmt: AugAssign, read: Expr) -> BinOp:
    return BinOp(op=stmt.op, left=read, right=stmt.value, **_span(stmt))


def _desugar(stmt: Stmt) -> list[Stmt]:
    if not isinstance(stmt, AugAssign):
        return [stmt]

    target = stmt.target
    if isinstance(target, Name):
        return [
            Assign(
                name=target.id,
                value=_combined(stmt, Name(id=target.id, line=target.line, col=target.col)),
                **_span(stmt),
            )
        ]

    if isinstance(target, Attribute):
        if not _is_repeatable(target.obj):
            raise MagicCompileError(
                f"`{stmt.op}=` target has side effects; assign the object to a "
                "variable first",
                line=stmt.line,
                col=stmt.col,
            )
        read = Attribute(
            obj=target.obj, attr=target.attr, line=target.line, col=target.col
        )
        return [
            AttributeAssign(
                obj=target.obj,
                attr=target.attr,
                value=_combined(stmt, read),
                **_span(stmt),
            )
        ]

    if isinstance(target, Subscript):
        if not _is_repeatable(target):
            raise MagicCompileError(
                f"`{stmt.op}=` index expression has side effects; assign it to a "
                "variable first",
                line=stmt.line,
                col=stmt.col,
            )
        read = Subscript(
            value=target.value, index=target.index, line=target.line, col=target.col
        )
        return [
            SubscriptAssign(
                target=target.value,
                index=target.index,
                value=_combined(stmt, read),
                **_span(stmt),
            )
        ]

    raise MagicCompileError(
        f"invalid augmented assignment target: {type(target).__name__}",
        line=stmt.line,
        col=stmt.col,
    )


def desugar_augassign(program: Program) -> Program:
    """Rewrite every ``AugAssign`` in ``program`` into a plain assignment."""
    return map_program_stmts(program, _desugar)
