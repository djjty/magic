"""Restricted scalar evaluation for the pre-typecheck macro pass."""

from __future__ import annotations

import math
import operator
from collections.abc import Callable

from magic.ast_nodes import BinOp, BoolOp, Compare, Constant, Expr, IfExpr, Name, UnaryOp
from magic.numeric import infer_int_literal

Scalar = int | float | str | bool

_ARITHMETIC = {"+": operator.add, "-": operator.sub, "*": operator.mul}
_COMPARISONS = {
    "==": operator.eq, "!=": operator.ne, "<": operator.lt, "<=": operator.le,
    ">": operator.gt, ">=": operator.ge,
}


class ComptimeError(ValueError):
    """A fragment is outside the comptime subset or cannot be folded."""


def _checked(value: Scalar) -> Scalar:
    if type(value) is int and not -(1 << 63) <= value < (1 << 63):
        raise ComptimeError("integer exceeds the signed 64-bit comptime range")
    if isinstance(value, float) and not math.isfinite(value):
        raise ComptimeError("nonfinite float is not a comptime literal")
    if isinstance(value, str) and len(value) > 1_048_576:
        raise ComptimeError("comptime string exceeds 1048576 characters")
    return value


def scalar_type_name(value: Scalar) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, str):
        return "str"
    if isinstance(value, float):
        return "float64"
    return infer_int_literal(value).value


def fold_scalar(expr: Expr, resolve_const: Callable[[str], Scalar]) -> Scalar:
    """Evaluate only opt-in AST nodes; never call a Magic function."""
    def fold(child: Expr) -> Scalar:
        return fold_scalar(child, resolve_const)

    match expr:
        case Constant(value=value):
            return _checked(value)
        case Name(id=name):
            return resolve_const(name)
        case BoolOp(op=op, left=left, right=right):
            lhs = fold(left)
            if type(lhs) is bool:
                if (op == "and" and not lhs) or (op == "or" and lhs):
                    return lhs
                rhs = fold(right)
                if type(rhs) is bool:
                    return rhs
        case IfExpr(test=test, body=body, orelse=orelse):
            condition = fold(test)
            if type(condition) in {int, bool}:
                return fold(body if condition else orelse)
        case UnaryOp(op=op, operand=operand):
            value = fold(operand)
            if op == "not" and type(value) is bool:
                return not value
            if op == "~" and type(value) is int:
                return ~value
        case BinOp(op=op, left=left, right=right):
            lhs, rhs = fold(left), fold(right)
            if type(lhs) is type(rhs):
                if op == "+" and type(lhs) is str:
                    return _checked(lhs + rhs)
                if type(lhs) in {int, float}:
                    if op in _ARITHMETIC:
                        return _checked(_ARITHMETIC[op](lhs, rhs))
                    if op in {"/", "%"} or (op == "//" and type(lhs) is int):
                        if rhs == 0:
                            raise ComptimeError("division by zero")
                        if op == "//":
                            return _checked(lhs // rhs)
                        if op == "%":
                            return _checked(lhs % rhs)
                        if type(lhs) is float:
                            return _checked(lhs / rhs)
                        # Magic's integer `/` truncates toward zero.
                        quotient = abs(lhs) // abs(rhs)
                        return _checked(-quotient if (lhs < 0) != (rhs < 0) else quotient)
        case Compare(op=op, left=left, right=right):
            lhs, rhs = fold(left), fold(right)
            if type(lhs) is type(rhs) and op in _COMPARISONS:
                if type(lhs) in {int, float, str} or op in {"==", "!="}:
                    return _COMPARISONS[op](lhs, rhs)
    raise ComptimeError("expected a pure constant expression with supported scalar operators")
