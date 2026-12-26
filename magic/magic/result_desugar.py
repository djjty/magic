"""Desugar the postfix `?` operator on Result values."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace

from magic.ast_nodes import (
    AnnAssign,
    Assign,
    Attribute,
    AttributeAssign,
    Await,
    BinOp,
    BoolOp,
    Call,
    CallExpr,
    Compare,
    Constant,
    Expr,
    ExprStmt,
    For,
    FormattedString,
    FunctionDef,
    GenericInstantiate,
    If,
    IfExpr,
    LambdaExpr,
    ListComp,
    ListLiteral,
    MacroCall,
    Match,
    MethodCall,
    Name,
    ParFor,
    ParallelBlock,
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
    Try,
    TryExpr,
    TupleExpr,
    TupleUnpack,
    UnaryOp,
    UnsafeBlock,
    While,
)
from magic.adt import RESULT_TAG_ERR
from magic.errors import MagicCompileError
from magic.types import ResultType


@dataclass(frozen=True)
class _Ctx:
    """Whether `?` may propagate here, and the Result type it propagates as."""

    propagate_result: bool
    result_type: ResultType | None = None
    #: Result return types by function name, used to type the `?` temporary from
    #: the callee rather than the enclosing function. The two differ whenever the
    #: Ok types differ, as in `Result[Option[int], str]` calling `Result[int, str]`.
    callee_results: dict[str, ResultType] = field(default_factory=dict)


#: Statements that only hold expressions; `?` in any of them expands in place.
_VALUE_FIELDS: dict[type, tuple[str, ...]] = {
    Return: ("value",),
    AnnAssign: ("value",),
    Assign: ("value",),
    Print: ("value",),
    Raise: ("value",),
    TupleUnpack: ("value",),
    AttributeAssign: ("obj", "value"),
    SubscriptAssign: ("target", "index", "value"),
}


def desugar_result_try(program: Program) -> Program:
    """Expand `expr?` into Result tag checks with early return."""
    callee_results = _collect_result_returns(program)
    functions = [
        _desugar_function(function, callee_results) for function in program.functions
    ]
    classes = []
    for class_def in program.classes:
        methods = [
            _desugar_function(method, callee_results) for method in class_def.methods
        ]
        classes.append(replace(class_def, methods=methods))
    top_level, _ = _desugar_stmts(
        program.top_level,
        0,
        _Ctx(propagate_result=False, callee_results=callee_results),
    )
    return replace(program, functions=functions, classes=classes, top_level=top_level)


def _collect_result_returns(program: Program) -> dict[str, ResultType]:
    results: dict[str, ResultType] = {}
    for function in program.functions:
        if isinstance(function.return_type, ResultType):
            results[function.name] = function.return_type
    return results


def _desugar_function(
    function: FunctionDef, callee_results: dict[str, ResultType]
) -> FunctionDef:
    propagate = isinstance(function.return_type, ResultType)
    ctx = _Ctx(
        propagate_result=propagate,
        result_type=function.return_type if propagate else None,
        callee_results=callee_results,
    )
    body, _ = _desugar_stmts(function.body, 0, ctx)
    return replace(function, body=body)


def _desugar_stmts(stmts: list[Stmt], counter: int, ctx: _Ctx) -> tuple[list[Stmt], int]:
    out: list[Stmt] = []
    for stmt in stmts:
        expanded, counter = _desugar_stmt(stmt, counter, ctx)
        out.extend(expanded)
    return out, counter


def _desugar_stmt(stmt: Stmt, counter: int, ctx: _Ctx) -> tuple[list[Stmt], int]:
    value_fields = _VALUE_FIELDS.get(type(stmt))
    if value_fields is not None:
        prefix: list[Stmt] = []
        updates: dict[str, Expr] = {}
        for field_name in value_fields:
            value = getattr(stmt, field_name)
            if value is None:
                continue
            expr, field_prefix, counter = _desugar_expr(value, counter, ctx)
            prefix.extend(field_prefix)
            updates[field_name] = expr
        if not prefix:
            return [stmt], counter
        return prefix + [replace(stmt, **updates)], counter

    if isinstance(stmt, ExprStmt):
        expr, prefix, counter = _desugar_expr(stmt.expr, counter, ctx)
        if not prefix:
            return [stmt], counter
        if isinstance(stmt.expr, TryExpr):
            # `f()?` as a bare statement only propagates the error; the unwrapped
            # Ok payload has nowhere to go, so drop the residual expression.
            return prefix, counter
        return prefix + [replace(stmt, expr=expr)], counter

    if isinstance(stmt, If):
        test, prefix, counter = _desugar_expr(stmt.test, counter, ctx)
        body, counter = _desugar_stmts(stmt.body, counter, ctx)
        orelse, counter = _desugar_stmts(stmt.orelse, counter, ctx)
        return prefix + [replace(stmt, test=test, body=body, orelse=orelse)], counter

    if isinstance(stmt, While):
        # The condition is re-evaluated every iteration, so a hoisted `?` check
        # would only run once and then reuse a stale unwrapped value.
        test, counter = _desugar_expr_in_place(
            stmt.test, counter, ctx, position="a `while` condition"
        )
        body, counter = _desugar_stmts(stmt.body, counter, ctx)
        return [replace(stmt, test=test, body=body)], counter

    if isinstance(stmt, For):
        # The iterable is evaluated once, so hoisting the check above the loop
        # keeps the original evaluation order.
        iter_expr, prefix, counter = _desugar_expr(stmt.iter_expr, counter, ctx)
        body, counter = _desugar_stmts(stmt.body, counter, ctx)
        return prefix + [replace(stmt, iter_expr=iter_expr, body=body)], counter

    if isinstance(stmt, ParFor):
        iter_expr, counter = _desugar_expr_in_place(
            stmt.iter_expr, counter, ctx, position="a `par for` iterable"
        )
        _, body_counter = _desugar_stmts(stmt.body, counter, ctx)
        if body_counter != counter:
            raise MagicCompileError(
                "`?` is not supported inside a `par for` body, which must stay a "
                "single accumulation statement; unwrap the Result before the loop",
                stmt.line,
                stmt.col,
            )
        return [replace(stmt, iter_expr=iter_expr)], counter

    if isinstance(stmt, (ParallelBlock, UnsafeBlock)):
        body, counter = _desugar_stmts(stmt.body, counter, ctx)
        return [replace(stmt, body=body)], counter

    if isinstance(stmt, Try):
        body, counter = _desugar_stmts(stmt.body, counter, ctx)
        handlers = []
        for handler in stmt.handlers:
            handler_body, counter = _desugar_stmts(handler.body, counter, ctx)
            handlers.append(replace(handler, body=handler_body))
        finalbody, counter = _desugar_stmts(stmt.finalbody, counter, ctx)
        return [
            replace(stmt, body=body, handlers=handlers, finalbody=finalbody)
        ], counter

    if isinstance(stmt, Match):
        # Codegen binds payload fields off the subject's declared annotation, which
        # is only available for a named subject, so refuse to rewrite it here.
        subject, counter = _desugar_expr_in_place(
            stmt.subject, counter, ctx, position="a `match` subject"
        )
        cases = []
        for case in stmt.cases:
            guard = case.guard
            if guard is not None:
                # Guards run as part of pattern dispatch; a hoisted check would
                # execute even for arms that never match.
                guard, counter = _desugar_expr_in_place(
                    guard, counter, ctx, position="a `match` guard"
                )
            case_body, counter = _desugar_stmts(case.body, counter, ctx)
            cases.append(replace(case, guard=guard, body=case_body))
        return [replace(stmt, subject=subject, cases=cases)], counter

    return [stmt], counter


def _desugar_expr_in_place(
    expr: Expr, counter: int, ctx: _Ctx, *, position: str
) -> tuple[Expr, int]:
    """Desugar an expression that cannot accept hoisted setup statements."""
    rewritten, prefix, counter = _desugar_expr(expr, counter, ctx)
    if prefix:
        raise MagicCompileError(
            f"`?` is not supported in {position}; bind the Result to a variable "
            "and apply `?` there instead",
            expr.line,
            expr.col,
        )
    return rewritten, counter


def _callee_result_type(expr: Expr, ctx: _Ctx) -> ResultType | None:
    """Result type of the call `?` is applied to, when it is a known function."""
    if isinstance(expr, Await):
        return _callee_result_type(expr.value, ctx)
    if isinstance(expr, Call):
        return ctx.callee_results.get(expr.func)
    return None


def _is_trivial(expr: Expr) -> bool:
    """True when re-evaluating an expression cannot be observed."""
    if isinstance(expr, (Name, Constant)):
        return True
    if isinstance(expr, Attribute):
        return _is_trivial(expr.obj)
    return False


def _formatted_parts(
    parts: list[str | Expr], indices: list[int], values: list[Expr]
) -> list[str | Expr]:
    merged = list(parts)
    for index, value in zip(indices, values, strict=True):
        merged[index] = value
    return merged


def _operands(expr: Expr) -> tuple[list[Expr], Callable[[list[Expr]], Expr]] | None:
    """Split an expression into its operands, in evaluation order, plus a rebuild.

    Only expressions whose operands all run unconditionally appear here; nodes
    with conditional or deferred operands are handled separately so that a `?`
    hoisted out of them cannot start running when it should not.
    """
    if isinstance(expr, (BinOp, Compare)):
        return (
            [expr.left, expr.right],
            lambda values: replace(expr, left=values[0], right=values[1]),
        )
    if isinstance(expr, UnaryOp):
        return [expr.operand], lambda values: replace(expr, operand=values[0])
    if isinstance(expr, Attribute):
        return [expr.obj], lambda values: replace(expr, obj=values[0])
    if isinstance(expr, Await):
        return [expr.value], lambda values: replace(expr, value=values[0])
    if isinstance(expr, Subscript):
        return (
            [expr.value, expr.index],
            lambda values: replace(expr, value=values[0], index=values[1]),
        )
    if isinstance(expr, SliceExpr):
        bounds = [
            name for name in ("lower", "upper", "step") if getattr(expr, name) is not None
        ]
        operands = [expr.value] + [getattr(expr, name) for name in bounds]
        return operands, lambda values: replace(
            expr, value=values[0], **dict(zip(bounds, values[1:], strict=True))
        )
    if isinstance(expr, Call):
        keywords = [name for name, _ in expr.kwargs]
        positional = len(expr.args)
        return (
            list(expr.args) + [value for _, value in expr.kwargs],
            lambda values: replace(
                expr,
                args=values[:positional],
                kwargs=list(zip(keywords, values[positional:], strict=True)),
            ),
        )
    if isinstance(expr, (MacroCall, GenericInstantiate, SuperCall)):
        return list(expr.args), lambda values: replace(expr, args=values)
    if isinstance(expr, CallExpr):
        return (
            [expr.callee, *expr.args],
            lambda values: replace(expr, callee=values[0], args=values[1:]),
        )
    if isinstance(expr, MethodCall):
        return (
            [expr.obj, *expr.args],
            lambda values: replace(expr, obj=values[0], args=values[1:]),
        )
    if isinstance(expr, (ListLiteral, TupleExpr)):
        return list(expr.elements), lambda values: replace(expr, elements=values)
    if isinstance(expr, FormattedString):
        indices = [
            index for index, part in enumerate(expr.parts) if not isinstance(part, str)
        ]
        return (
            [expr.parts[index] for index in indices],
            lambda values: replace(
                expr, parts=_formatted_parts(expr.parts, indices, values)
            ),
        )
    return None


def _desugar_conditional_expr(
    expr: Expr, counter: int, ctx: _Ctx
) -> tuple[Expr, list[Stmt], int] | None:
    """Handle expressions with operands that may not run, or run elsewhere."""
    if isinstance(expr, BoolOp):
        left, prefix, counter = _desugar_expr(expr.left, counter, ctx)
        # The right operand is skipped when the left one decides the result, so a
        # hoisted check there would run when it must not.
        right, counter = _desugar_expr_in_place(
            expr.right, counter, ctx, position=f"the right operand of `{expr.op}`"
        )
        if not prefix:
            return expr, [], counter
        return replace(expr, left=left, right=right), prefix, counter
    if isinstance(expr, IfExpr):
        test, prefix, counter = _desugar_expr(expr.test, counter, ctx)
        body, counter = _desugar_expr_in_place(
            expr.body, counter, ctx, position="a conditional-expression branch"
        )
        orelse, counter = _desugar_expr_in_place(
            expr.orelse, counter, ctx, position="a conditional-expression branch"
        )
        if not prefix:
            return expr, [], counter
        return replace(expr, test=test, body=body, orelse=orelse), prefix, counter
    if isinstance(expr, ListComp):
        iter_expr, prefix, counter = _desugar_expr(expr.iter_expr, counter, ctx)
        # The element and the filter run once per item; a single hoisted check
        # would unwrap one value and then reuse it for every iteration.
        element, counter = _desugar_expr_in_place(
            expr.element, counter, ctx, position="a list-comprehension element"
        )
        condition = expr.condition
        if condition is not None:
            condition, counter = _desugar_expr_in_place(
                condition, counter, ctx, position="a list-comprehension condition"
            )
        if not prefix:
            return expr, [], counter
        return (
            replace(expr, iter_expr=iter_expr, element=element, condition=condition),
            prefix,
            counter,
        )
    if isinstance(expr, LambdaExpr):
        # The body runs when the closure is called, which may be after the
        # enclosing function has already returned.
        body, counter = _desugar_expr_in_place(
            expr.body, counter, ctx, position="a lambda body"
        )
        return replace(expr, body=body), [], counter
    if isinstance(expr, SpawnExpr):
        callee, counter = _desugar_expr_in_place(
            expr.callee, counter, ctx, position="a `spawn` callee"
        )
        args: list[Expr] = []
        for arg in expr.args:
            rewritten, counter = _desugar_expr_in_place(
                arg, counter, ctx, position="a `spawn` argument"
            )
            args.append(rewritten)
        return replace(expr, callee=callee, args=args), [], counter
    return None


def _desugar_expr(expr: Expr, counter: int, ctx: _Ctx) -> tuple[Expr, list[Stmt], int]:
    if isinstance(expr, TryExpr):
        if not ctx.propagate_result:
            raise MagicCompileError(
                "`?` requires the enclosing function to return Result[T, E]",
                expr.line,
                expr.col,
            )
        counter += 1
        tmp = f"__try{counter}"
        inner, prefix, counter = _desugar_expr(expr.value, counter, ctx)
        inner_result = _callee_result_type(inner, ctx) or ctx.result_type
        if isinstance(inner_result, ResultType):
            bind: Stmt = AnnAssign(
                name=tmp,
                type=inner_result,
                value=inner,
                line=expr.line,
                col=expr.col,
            )
        else:
            bind = Assign(name=tmp, value=inner, line=expr.line, col=expr.col)
        # Re-wrap rather than returning the temporary directly: the callee's Ok
        # type may differ from this function's, and only the error carries over.
        propagated: Expr = Call(
            func="Err",
            args=[
                Attribute(
                    obj=Name(id=tmp, line=expr.line, col=expr.col),
                    attr="error",
                    line=expr.line,
                    col=expr.col,
                )
            ],
            line=expr.line,
            col=expr.col,
        )
        setup: list[Stmt] = [
            bind,
            If(
                test=Compare(
                    op="==",
                    left=Attribute(
                        obj=Name(id=tmp, line=expr.line, col=expr.col),
                        attr="tag",
                        line=expr.line,
                        col=expr.col,
                    ),
                    right=Constant(value=RESULT_TAG_ERR, line=expr.line, col=expr.col),
                    line=expr.line,
                    col=expr.col,
                ),
                body=[Return(value=propagated, line=expr.line, col=expr.col)],
                orelse=[],
                line=expr.line,
                col=expr.col,
            ),
        ]
        result = Attribute(
            obj=Name(id=tmp, line=expr.line, col=expr.col),
            attr="value",
            line=expr.line,
            col=expr.col,
        )
        return result, prefix + setup, counter

    conditional = _desugar_conditional_expr(expr, counter, ctx)
    if conditional is not None:
        return conditional

    decomposed = _operands(expr)
    if decomposed is None:
        return expr, [], counter
    operands, rebuild = decomposed
    prefix: list[Stmt] = []
    rewritten: list[Expr] = []
    for operand in operands:
        replacement, extra, counter = _desugar_expr(operand, counter, ctx)
        if extra:
            # Operands to the left of the `?` must still run first, so pin the
            # ones that can be observed to temporaries ahead of the hoisted
            # tag check.
            for index, earlier in enumerate(rewritten):
                if _is_trivial(earlier):
                    continue
                counter += 1
                pinned = f"__try_arg{counter}"
                prefix.append(
                    Assign(
                        name=pinned,
                        value=earlier,
                        line=earlier.line,
                        col=earlier.col,
                    )
                )
                rewritten[index] = Name(
                    id=pinned, line=earlier.line, col=earlier.col
                )
            prefix.extend(extra)
        rewritten.append(replacement)
    if not prefix:
        return expr, [], counter
    return rebuild(rewritten), prefix, counter
