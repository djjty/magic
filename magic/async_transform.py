"""Compile-time async/await → state-machine desugaring (C-B1).

Each ``async def`` becomes:
- ``__async_frame_<name>`` class (state, params, live locals, pending task, result)
- ``__async_poll_<name>`` poll function (0 = pending, 1 = ready)
- ``__async_task_<name>`` task wrapper with ``poll()`` / ``get()``
- sync entry function returning the task wrapper
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from magic.ast_nodes import (
    AnnAssign,
    Assign,
    Attribute,
    AttributeAssign,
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
    Match,
    MethodCall,
    Name,
    Param,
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
    TryExpr,
    TupleExpr,
    Try,
    UnaryOp,
    UnsafeBlock,
    While,
)
from magic.errors import MagicCompileError
from magic.types import ListType, MagicType, TypeAnnotation, TypeParam


@dataclass
class _Segment:
    stmts: list[Stmt] = field(default_factory=list)
    await_expr: Expr | None = None
    await_target: str | None = None


def async_task_class_name(func_key: str) -> str:
    return f"__async_task_{func_key}"


def async_frame_class_name(func_key: str) -> str:
    return f"__async_frame_{func_key}"


def async_poll_function_name(func_key: str) -> str:
    return f"__async_poll_{func_key}"


def function_async_key(function: FunctionDef, class_name: str | None = None) -> str:
    if class_name is not None:
        return f"{class_name}__{function.name}"
    return function.name


def _collect_async_func_keys(program: Program) -> dict[str, str]:
    """Map callable name (in source) to async transform key."""
    keys: dict[str, str] = {}
    for function in program.functions:
        if function.is_async:
            keys[function.name] = function_async_key(function, None)
    for class_def in program.classes:
        for method in class_def.methods:
            if method.is_async:
                keys[f"{class_def.name}.{method.name}"] = function_async_key(
                    method, class_def.name
                )
                keys[method.name] = function_async_key(method, class_def.name)
    return keys


def _collect_async_return_types(program: Program) -> dict[str, TypeAnnotation]:
    out: dict[str, TypeAnnotation] = {}
    for function in program.functions:
        if function.is_async:
            key = function_async_key(function, None)
            out[async_task_class_name(key)] = function.return_type or MagicType.INT
    for class_def in program.classes:
        for method in class_def.methods:
            if method.is_async:
                key = function_async_key(method, class_def.name)
                out[async_task_class_name(key)] = method.return_type or MagicType.INT
    return out


def transform_async(program: Program) -> Program:
    """Desugar async functions into state machines; mutates and returns program."""
    async_keys = _collect_async_func_keys(program)
    async_return_types = _collect_async_return_types(program)
    new_classes: list[ClassDef] = list(program.classes)
    new_functions: list[FunctionDef] = []

    for function in program.functions:
        if function.is_async:
            generated = _transform_async_function(function, None, async_keys, async_return_types)
            new_classes.extend(generated.classes)
            new_functions.extend(generated.poll_functions)
            new_functions.extend(generated.adapter_functions)
            new_functions.append(generated.entry_function)
        else:
            new_functions.append(function)

    for class_def in program.classes:
        new_methods: list[FunctionDef] = []
        extra_classes: list[ClassDef] = []
        extra_polls: list[FunctionDef] = []
        for method in class_def.methods:
            if method.is_async:
                generated = _transform_async_function(method, class_def.name, async_keys, async_return_types)
                extra_classes.extend(generated.classes)
                extra_polls.extend(generated.poll_functions)
                extra_polls.extend(generated.adapter_functions)
                new_methods.append(generated.entry_function)
            else:
                new_methods.append(method)
        class_def.methods = new_methods
        new_classes.extend(extra_classes)
        new_functions.extend(extra_polls)

    program.classes = new_classes
    program.functions = new_functions
    return program


@dataclass
class _GeneratedAsync:
    classes: list[ClassDef]
    poll_functions: list[FunctionDef]
    adapter_functions: list[FunctionDef]
    entry_function: FunctionDef


def _transform_async_function(
    function: FunctionDef,
    class_name: str | None,
    async_keys: dict[str, str],
    async_return_types: dict[str, TypeAnnotation],
) -> _GeneratedAsync:
    if function.type_params:
        raise MagicCompileError(
            f"async generic functions are not supported: {function.name}",
            line=function.line,
            col=function.col,
        )
    _reject_await_in_try(function.body)
    _reject_await_with_loop_control(function.body)

    func_key = function_async_key(function, class_name)
    frame_name = async_frame_class_name(func_key)
    task_name = async_task_class_name(func_key)
    poll_name = async_poll_function_name(func_key)
    return_type = function.return_type or MagicType.INT

    param_names = [p.name for p in function.params if p.name != "self"]
    local_names = _collect_local_names(function.body, param_names)
    local_types = _collect_local_types(function.body, param_names, function.params, async_keys)
    frame_fields: list[tuple[str, TypeAnnotation, str | None]] = [
        ("state", MagicType.INT, None),
        ("__pending", MagicType.CLASS, None),
        ("__result", return_type, None),
    ]
    for param in function.params:
        if param.name == "self":
            continue
        frame_fields.append((param.name, param.type or MagicType.INT, param.borrow))
    for name in sorted(local_names):
        if name not in param_names:
            frame_fields.append((name, local_types.get(name, MagicType.CLASS), None))

    segments = _split_segments(function.body, frame_names=set(param_names) | local_names)
    pending_classes: set[str] = set()
    for segment in segments:
        if segment.await_expr is not None:
            pending_classes.add(
                _resolve_pending_class(segment.await_expr, local_types, async_keys)
            )
    adapter_functions = _build_adapter_functions(
        frame_name,
        pending_classes,
        local_types,
        async_keys,
        return_type,
        async_return_types,
    )
    frame_names = set(param_names) | local_names
    poll_body = _build_poll_body(
        frame_name,
        segments,
        return_type,
        local_types,
        async_keys,
        frame_names,
    )

    poll_fn = FunctionDef(
        name=poll_name,
        type_params=[],
        params=[Param(name="frame", type=TypeParam(frame_name), borrow="mut")],
        return_type=MagicType.INT,
        body=poll_body,
    )

    task_class = ClassDef(
        name=task_name,
        type_params=[],
        base_classes=[],
        fields=[("frame", TypeParam(frame_name), None)],
        methods=[
            FunctionDef(
                name="__init__",
                type_params=[],
                params=[Param(name="self")],
                return_type=MagicType.VOID,
                body=[Pass()],
            ),
            FunctionDef(
                name="poll",
                type_params=[],
                params=[Param(name="self")],
                return_type=MagicType.INT,
                body=[
                    Return(
                        value=Call(
                            func=poll_name,
                            args=[Attribute(obj=Name(id="self"), attr="frame")],
                        )
                    )
                ],
            ),
            FunctionDef(
                name="get",
                type_params=[],
                params=[Param(name="self")],
                return_type=return_type,
                body=[
                    Return(
                        value=Attribute(
                            obj=Attribute(obj=Name(id="self"), attr="frame"),
                            attr="__result",
                        )
                    )
                ],
            ),
        ],
    )

    frame_class = ClassDef(
        name=frame_name,
        type_params=[],
        base_classes=[],
        fields=frame_fields,
        methods=[
            FunctionDef(
                name="__init__",
                type_params=[],
                params=[Param(name="self")],
                return_type=MagicType.VOID,
                body=[Pass()],
            ),
        ],
    )

    task_frame = Attribute(obj=Name(id="task"), attr="frame")
    entry_body: list[Stmt] = [
        AnnAssign(
            name="task",
            type=TypeParam(task_name),
            value=Call(func=task_name, args=[]),
        ),
        AttributeAssign(
            obj=Name(id="task"),
            attr="frame",
            value=Call(func=frame_name, args=[]),
        ),
        AttributeAssign(
            obj=task_frame,
            attr="state",
            value=Constant(value=0),
        ),
        AttributeAssign(
            obj=task_frame,
            attr="__pending",
            value=Constant(value=0),
        ),
    ]
    for param in function.params:
        if param.name == "self":
            continue
        entry_body.append(
            AttributeAssign(
                obj=task_frame,
                attr=param.name,
                value=Name(id=param.name),
            )
        )
    entry_body.append(Return(value=Name(id="task")))

    entry_fn = FunctionDef(
        name=function.name,
        type_params=[],
        params=list(function.params),
        return_type=TypeParam(task_name),
        body=entry_body,
        is_async=False,
    )

    return _GeneratedAsync(
        classes=[frame_class, task_class],
        poll_functions=[poll_fn],
        adapter_functions=adapter_functions,
        entry_function=entry_fn,
    )


def _reject_await_in_try(stmts: list[Stmt]) -> None:
    for stmt in stmts:
        if isinstance(stmt, Try):
            for inner in stmt.body:
                if _stmt_contains_await(inner):
                    raise MagicCompileError(
                        "await inside try is not supported in async MVP",
                        line=inner.line,
                        col=inner.col,
                    )
            for handler in stmt.handlers:
                for inner in handler.body:
                    if _stmt_contains_await(inner):
                        raise MagicCompileError(
                            "await inside try is not supported in async MVP",
                            line=inner.line,
                            col=inner.col,
                        )
            for inner in stmt.finalbody:
                if _stmt_contains_await(inner):
                    raise MagicCompileError(
                        "await inside try is not supported in async MVP",
                        line=inner.line,
                        col=inner.col,
                    )
        elif isinstance(stmt, (If, While, For, ParFor, ParallelBlock)):
            _reject_await_in_try(_nested_stmts(stmt))


def _reject_await_with_loop_control(stmts: list[Stmt]) -> None:
    """Reject `break`/`continue` in a loop body that also suspends on `await`.

    The state machine turns each `await` into a separate resumption entry point.
    A loop that both suspends and exits early would need its `break` target to
    survive across resumptions, which the current frame layout cannot express, so
    say so instead of emitting silently wrong control flow.
    """
    for stmt in stmts:
        if isinstance(stmt, (While, For, ParFor)):
            body = list(stmt.body) + list(getattr(stmt, "orelse", []))
            if any(_stmt_contains_await(inner) for inner in body) and _has_loop_control(body):
                raise MagicCompileError(
                    "a loop body inside an async function cannot use both `await` "
                    "and `break`/`continue`",
                    line=stmt.line,
                    col=stmt.col,
                )
        _reject_await_with_loop_control(_nested_stmts(stmt))


def _has_loop_control(stmts: list[Stmt]) -> bool:
    """True when any statement is a `break`/`continue` bound to the enclosing loop."""
    for stmt in stmts:
        if isinstance(stmt, (Break, Continue)):
            return True
        # A nested loop captures its own break/continue, so do not look inside it.
        if isinstance(stmt, If):
            if _has_loop_control(list(stmt.body) + list(stmt.orelse)):
                return True
        elif isinstance(stmt, (UnsafeBlock, ParallelBlock)):
            if _has_loop_control(stmt.body):
                return True
        elif isinstance(stmt, Try):
            if _has_loop_control(list(stmt.body) + list(stmt.finalbody)):
                return True
            if any(_has_loop_control(handler.body) for handler in stmt.handlers):
                return True
        elif isinstance(stmt, Match):
            if any(_has_loop_control(case.body) for case in stmt.cases):
                return True
    return False


def _nested_stmts(stmt: Stmt) -> list[Stmt]:
    if isinstance(stmt, If):
        return list(stmt.body) + list(stmt.orelse)
    if isinstance(stmt, While):
        return list(stmt.body) + list(stmt.orelse)
    if isinstance(stmt, (For, ParFor)):
        return list(stmt.body)
    if isinstance(stmt, (ParallelBlock, UnsafeBlock)):
        return list(stmt.body)
    if isinstance(stmt, Try):
        nested = list(stmt.body) + list(stmt.finalbody)
        for handler in stmt.handlers:
            nested.extend(handler.body)
        return nested
    if isinstance(stmt, Match):
        return [inner for case in stmt.cases for inner in case.body]
    return []


def _stmt_contains_await(stmt: Stmt) -> bool:
    if isinstance(stmt, Return) and stmt.value is not None:
        return _expr_contains_await(stmt.value)
    if isinstance(stmt, (Assign, AnnAssign, AttributeAssign, SubscriptAssign, Print, ExprStmt)):
        expr = getattr(stmt, "value", None) or getattr(stmt, "expr", None)
        if expr is not None and _expr_contains_await(expr):
            return True
    if isinstance(stmt, If):
        return any(_stmt_contains_await(s) for s in stmt.body + stmt.orelse)
    if isinstance(stmt, While):
        return any(_stmt_contains_await(s) for s in stmt.body + stmt.orelse)
    if isinstance(stmt, (For, ParFor, ParallelBlock, UnsafeBlock)):
        return any(_stmt_contains_await(s) for s in stmt.body)
    if isinstance(stmt, Try):
        if any(_stmt_contains_await(s) for s in stmt.body + stmt.finalbody):
            return True
        return any(
            _stmt_contains_await(s) for handler in stmt.handlers for s in handler.body
        )
    if isinstance(stmt, Match):
        if _expr_contains_await(stmt.subject):
            return True
        return any(_stmt_contains_await(s) for case in stmt.cases for s in case.body)
    return False


def _expr_contains_await(expr: Expr) -> bool:
    """Detect `await` anywhere inside an expression.

    Missing a node kind here does not raise; it silently reports "no await",
    which makes the state-machine rewrite drop the suspension point. Every new
    expression node must be added.
    """
    if isinstance(expr, Await):
        return True
    if isinstance(expr, (BinOp, Compare, BoolOp)):
        return _expr_contains_await(expr.left) or _expr_contains_await(expr.right)
    if isinstance(expr, UnaryOp):
        return _expr_contains_await(expr.operand)
    if isinstance(expr, IfExpr):
        return (
            _expr_contains_await(expr.test)
            or _expr_contains_await(expr.body)
            or _expr_contains_await(expr.orelse)
        )
    if isinstance(expr, FormattedString):
        return any(
            _expr_contains_await(part) for part in expr.parts if not isinstance(part, str)
        )
    if isinstance(expr, SliceExpr):
        return _expr_contains_await(expr.value) or any(
            _expr_contains_await(edge)
            for edge in (expr.lower, expr.upper, expr.step)
            if edge is not None
        )
    if isinstance(expr, ListComp):
        return (
            _expr_contains_await(expr.element)
            or _expr_contains_await(expr.iter_expr)
            or (expr.condition is not None and _expr_contains_await(expr.condition))
        )
    if isinstance(expr, TryExpr):
        return _expr_contains_await(expr.value)
    if isinstance(expr, TupleExpr):
        return any(_expr_contains_await(element) for element in expr.elements)
    if isinstance(expr, LambdaExpr):
        return _expr_contains_await(expr.body)
    if isinstance(expr, Call):
        return any(_expr_contains_await(arg) for arg in expr.args) or any(
            _expr_contains_await(value) for _name, value in expr.kwargs
        )
    if isinstance(expr, CallExpr):
        return _expr_contains_await(expr.callee) or any(
            _expr_contains_await(arg) for arg in expr.args
        )
    if isinstance(expr, Attribute):
        return _expr_contains_await(expr.obj)
    if isinstance(expr, MethodCall):
        return _expr_contains_await(expr.obj) or any(
            _expr_contains_await(arg) for arg in expr.args
        )
    if isinstance(expr, ListLiteral):
        return any(_expr_contains_await(el) for el in expr.elements)
    if isinstance(expr, Subscript):
        return _expr_contains_await(expr.value) or _expr_contains_await(expr.index)
    if isinstance(expr, SpawnExpr):
        return _expr_contains_await(expr.callee) or any(
            _expr_contains_await(arg) for arg in expr.args
        )
    if isinstance(expr, GenericInstantiate):
        return any(_expr_contains_await(arg) for arg in expr.args)
    if isinstance(expr, SuperCall):
        return any(_expr_contains_await(arg) for arg in expr.args)
    return False


def _socket_task_class(method: str) -> str | None:
    mapping = {
        "connect_async": "socket__ConnectTask",
        "write_async": "socket__WriteTask",
        "read_async": "socket__ReadTask",
        "close_async": "socket__CloseTask",
    }
    return mapping.get(method)


def _infer_expr_type(expr: Expr, async_keys: dict[str, str]) -> TypeAnnotation | None:
    if isinstance(expr, Call):
        key = async_keys.get(expr.func)
        if key is not None:
            return TypeParam(async_task_class_name(key))
        return MagicType.CLASS
    if isinstance(expr, MethodCall) and isinstance(expr.obj, Name):
        if expr.obj.id == "asyncio" and expr.method == "sleep_ms_async":
            return TypeParam("asyncio__SleepTask")
        if expr.obj.id == "asyncio" and expr.method == "run_in_executor":
            return TypeParam("asyncio__ExecutorTask")
        if expr.obj.id == "asyncio" and expr.method in {"__gather_new", "gather"}:
            return TypeParam("asyncio__GatherTask")
        if expr.obj.id == "socket":
            task_class = _socket_task_class(expr.method)
            if task_class is not None:
                return TypeParam(task_class)
    if isinstance(expr, Name):
        return None
    if isinstance(expr, Await):
        return None
    return MagicType.CLASS


def _collect_local_types(
    stmts: list[Stmt],
    param_names: list[str],
    params: list[Param],
    async_keys: dict[str, str],
) -> dict[str, TypeAnnotation]:
    types: dict[str, TypeAnnotation] = {}
    for param in params:
        if param.name != "self" and param.type is not None:
            types[param.name] = param.type

    def walk(body: list[Stmt]) -> None:
        for stmt in body:
            if isinstance(stmt, AnnAssign):
                types[stmt.name] = stmt.type
            elif isinstance(stmt, Assign):
                inferred = _infer_expr_type(stmt.value, async_keys)
                if inferred is not None:
                    types[stmt.name] = inferred
            elif isinstance(stmt, If):
                walk(stmt.body)
                walk(stmt.orelse)
            elif isinstance(stmt, (While, For, ParFor, ParallelBlock)):
                if isinstance(stmt, For):
                    types.setdefault(stmt.target, MagicType.INT)
                walk(stmt.body)

    walk(stmts)
    return types


def _collect_local_names(stmts: list[Stmt], params: list[str]) -> set[str]:
    names: set[str] = set()
    for stmt in stmts:
        if isinstance(stmt, AnnAssign):
            if stmt.name not in params:
                names.add(stmt.name)
        elif isinstance(stmt, Assign):
            if stmt.name not in params and "." not in stmt.name:
                names.add(stmt.name)
        elif isinstance(stmt, If):
            names.update(_collect_local_names(stmt.body, params))
            names.update(_collect_local_names(stmt.orelse, params))
        elif isinstance(stmt, (While, For, ParFor, ParallelBlock)):
            if isinstance(stmt, For):
                names.add(stmt.target)
            names.update(_collect_local_names(stmt.body, params))
    return names


def _split_segments(stmts: list[Stmt], frame_names: set[str] | None = None) -> list[_Segment]:
    if frame_names is None:
        frame_names = set()
    segments: list[_Segment] = []
    current = _Segment()

    for stmt in stmts:
        await_info = _extract_await(stmt)
        if await_info is None:
            current.stmts.extend(_rewrite_stmt_for_frame(stmt, frame_names))
            continue
        inner_stmt, await_expr, target = await_info
        if inner_stmt is not None:
            current.stmts.extend(_rewrite_stmt_for_frame(inner_stmt, frame_names))
        if current.stmts or current.await_expr is not None:
            segments.append(current)
        current = _Segment()
        current.await_expr = await_expr
        current.await_target = target
        segments.append(current)
        current = _Segment()

    if current.stmts or not segments:
        segments.append(current)
    return [seg for seg in segments if seg.stmts or seg.await_expr is not None]


def _extract_await(stmt: Stmt) -> tuple[Stmt | None, Expr, str | None] | None:
    if isinstance(stmt, AnnAssign) and stmt.value is not None and isinstance(stmt.value, Await):
        return None, stmt.value.value, stmt.name
    if isinstance(stmt, Assign) and isinstance(stmt.value, Await):
        return None, stmt.value.value, stmt.name
    if isinstance(stmt, Return) and stmt.value is not None and isinstance(stmt.value, Await):
        return None, stmt.value.value, "__result"
    if isinstance(stmt, ExprStmt) and isinstance(stmt.expr, Await):
        return None, stmt.expr.value, None
    return None


def _frame_attr_assign(attr: str, value: Expr) -> AttributeAssign:
    return AttributeAssign(obj=Name(id="frame"), attr=attr, value=value)


def _frame(name: str) -> Expr:
    return Attribute(obj=Name(id="frame"), attr=name)


def _rewrite_expr_for_frame(expr: Expr, frame_names: set[str]) -> Expr:
    if isinstance(expr, Name):
        if expr.id in frame_names:
            return _frame(expr.id)
        return expr
    if isinstance(expr, BinOp):
        return BinOp(
            op=expr.op,
            left=_rewrite_expr_for_frame(expr.left, frame_names),
            right=_rewrite_expr_for_frame(expr.right, frame_names),
        )
    if isinstance(expr, Compare):
        return Compare(
            op=expr.op,
            left=_rewrite_expr_for_frame(expr.left, frame_names),
            right=_rewrite_expr_for_frame(expr.right, frame_names),
        )
    if isinstance(expr, BoolOp):
        return BoolOp(
            op=expr.op,
            left=_rewrite_expr_for_frame(expr.left, frame_names),
            right=_rewrite_expr_for_frame(expr.right, frame_names),
        )
    if isinstance(expr, UnaryOp):
        return UnaryOp(
            op=expr.op, operand=_rewrite_expr_for_frame(expr.operand, frame_names)
        )
    if isinstance(expr, IfExpr):
        return IfExpr(
            test=_rewrite_expr_for_frame(expr.test, frame_names),
            body=_rewrite_expr_for_frame(expr.body, frame_names),
            orelse=_rewrite_expr_for_frame(expr.orelse, frame_names),
        )
    if isinstance(expr, FormattedString):
        return FormattedString(
            parts=[
                part
                if isinstance(part, str)
                else _rewrite_expr_for_frame(part, frame_names)
                for part in expr.parts
            ]
        )
    if isinstance(expr, SliceExpr):
        return SliceExpr(
            value=_rewrite_expr_for_frame(expr.value, frame_names),
            lower=None
            if expr.lower is None
            else _rewrite_expr_for_frame(expr.lower, frame_names),
            upper=None
            if expr.upper is None
            else _rewrite_expr_for_frame(expr.upper, frame_names),
            step=None
            if expr.step is None
            else _rewrite_expr_for_frame(expr.step, frame_names),
        )
    if isinstance(expr, TupleExpr):
        return TupleExpr(
            elements=[_rewrite_expr_for_frame(el, frame_names) for el in expr.elements]
        )
    if isinstance(expr, TryExpr):
        return TryExpr(value=_rewrite_expr_for_frame(expr.value, frame_names))
    if isinstance(expr, Call):
        return Call(
            func=expr.func,
            args=[_rewrite_expr_for_frame(arg, frame_names) for arg in expr.args],
            kwargs=[
                (name, _rewrite_expr_for_frame(value, frame_names))
                for name, value in expr.kwargs
            ],
        )
    if isinstance(expr, CallExpr):
        return CallExpr(
            callee=_rewrite_expr_for_frame(expr.callee, frame_names),
            args=[_rewrite_expr_for_frame(arg, frame_names) for arg in expr.args],
        )
    if isinstance(expr, Attribute):
        if isinstance(expr.obj, Name) and expr.obj.id in frame_names:
            return Attribute(obj=_frame(expr.obj.id), attr=expr.attr)
        return Attribute(obj=_rewrite_expr_for_frame(expr.obj, frame_names), attr=expr.attr)
    if isinstance(expr, MethodCall):
        obj = expr.obj
        if isinstance(obj, Name) and obj.id in frame_names:
            return MethodCall(
                obj=_frame(obj.id),
                method=expr.method,
                args=[_rewrite_expr_for_frame(arg, frame_names) for arg in expr.args],
            )
        return MethodCall(
            obj=_rewrite_expr_for_frame(obj, frame_names),
            method=expr.method,
            args=[_rewrite_expr_for_frame(arg, frame_names) for arg in expr.args],
        )
    if isinstance(expr, ListLiteral):
        return ListLiteral(elements=[_rewrite_expr_for_frame(el, frame_names) for el in expr.elements])
    if isinstance(expr, Subscript):
        return Subscript(
            value=_rewrite_expr_for_frame(expr.value, frame_names),
            index=_rewrite_expr_for_frame(expr.index, frame_names),
        )
    if isinstance(expr, SpawnExpr):
        return SpawnExpr(
            callee=_rewrite_expr_for_frame(expr.callee, frame_names),
            args=[_rewrite_expr_for_frame(arg, frame_names) for arg in expr.args],
            fn_type=expr.fn_type,
        )
    if isinstance(expr, GenericInstantiate):
        return GenericInstantiate(
            name=expr.name,
            type_args=expr.type_args,
            args=[_rewrite_expr_for_frame(arg, frame_names) for arg in expr.args],
        )
    return expr


def _rewrite_stmt_for_frame(stmt: Stmt, frame_names: set[str]) -> list[Stmt]:
    if isinstance(stmt, AnnAssign):
        if stmt.value is None:
            return [Pass()]
        return [
            AttributeAssign(
                obj=Name(id="frame"),
                attr=stmt.name,
                value=_rewrite_expr_for_frame(stmt.value, frame_names),
            )
        ]
    if isinstance(stmt, Assign):
        if "." in stmt.name:
            return [stmt]
        return [
            AttributeAssign(
                obj=Name(id="frame"),
                attr=stmt.name,
                value=_rewrite_expr_for_frame(stmt.value, frame_names),
            )
        ]
    if isinstance(stmt, Return):
        if stmt.value is None:
            return [Return(value=Constant(value=1))]
        return [
            _frame_attr_assign("__result", _rewrite_expr_for_frame(stmt.value, frame_names)),
            Return(value=Constant(value=1)),
        ]
    if isinstance(stmt, If):
        return [
            If(
                test=_rewrite_expr_for_frame(stmt.test, frame_names),
                body=_flatten_stmts_for_frame(stmt.body, frame_names),
                orelse=_flatten_stmts_for_frame(stmt.orelse, frame_names),
            )
        ]
    if isinstance(stmt, While):
        return [
            While(
                test=_rewrite_expr_for_frame(stmt.test, frame_names),
                body=_flatten_stmts_for_frame(stmt.body, frame_names),
                orelse=_flatten_stmts_for_frame(stmt.orelse, frame_names),
            )
        ]
    if isinstance(stmt, (Break, Continue)):
        # Loop control needs no frame rewriting; it only affects control flow
        # inside a single resumption, which `_reject_await_with_loop_control`
        # guarantees is entirely contained in one segment.
        return [stmt]
    if isinstance(stmt, Print):
        return [Print(value=_rewrite_expr_for_frame(stmt.value, frame_names))]
    if isinstance(stmt, ExprStmt):
        return [ExprStmt(expr=_rewrite_expr_for_frame(stmt.expr, frame_names))]
    return [stmt]


def _flatten_stmts_for_frame(stmts: list[Stmt], frame_names: set[str]) -> list[Stmt]:
    out: list[Stmt] = []
    for stmt in stmts:
        out.extend(_rewrite_stmt_for_frame(stmt, frame_names))
    return out


def _poll_adapter_name(frame_name: str, task_class: str) -> str:
    return f"__async_poll_ad_{len(frame_name)}_{frame_name}_{task_class}"


def _get_adapter_name(frame_name: str, task_class: str) -> str:
    return f"__async_get_ad_{len(frame_name)}_{frame_name}_{task_class}"


def _resolve_pending_class(
    expr: Expr,
    local_types: dict[str, TypeAnnotation],
    async_keys: dict[str, str],
) -> str:
    if isinstance(expr, Call):
        key = async_keys.get(expr.func)
        if key is not None:
            return async_task_class_name(key)
        if expr.func.startswith("__gather_new_"):
            return f"__gather_task_{expr.func[len('__gather_new_'):]}"
    if isinstance(expr, Name):
        ann = local_types.get(expr.id)
        if isinstance(ann, TypeParam):
            return ann.name
    if isinstance(expr, MethodCall) and isinstance(expr.obj, Name):
        if expr.obj.id == "asyncio" and expr.method == "sleep_ms_async":
            return "asyncio__SleepTask"
        if expr.obj.id == "asyncio" and expr.method == "run_in_executor":
            return "asyncio__ExecutorTask"
        if expr.obj.id == "asyncio" and expr.method in {"__gather_new", "gather"}:
            return "asyncio__GatherTask"
        if expr.obj.id == "socket":
            task_class = _socket_task_class(expr.method)
            if task_class is not None:
                return task_class
    raise MagicCompileError(
        f"unsupported await expression: {type(expr).__name__}",
        line=getattr(expr, "line", None),
        col=getattr(expr, "col", None),
    )


def _resolve_get_return_type(
    task_class: str,
    default: TypeAnnotation,
    async_keys: dict[str, str],
    async_return_types: dict[str, TypeAnnotation],
) -> TypeAnnotation:
    if task_class == "asyncio__SleepTask":
        return MagicType.INT
    if task_class == "socket__ConnectTask":
        return TypeParam("socket__TcpSocket")
    if task_class in {"socket__WriteTask", "socket__CloseTask"}:
        return MagicType.INT
    if task_class == "socket__ReadTask":
        return MagicType.STR
    if task_class == "asyncio__GatherTask":
        return ListType(element=MagicType.INT)
    if task_class.startswith("__gather_task_"):
        return ListType(element=MagicType.INT)
    if task_class.startswith("__async_task_"):
        return async_return_types.get(task_class, default)
    return default


def _build_adapter_functions(
    frame_name: str,
    pending_classes: set[str],
    local_types: dict[str, TypeAnnotation],
    async_keys: dict[str, str],
    default_return: TypeAnnotation,
    async_return_types: dict[str, TypeAnnotation],
) -> list[FunctionDef]:
    adapters: list[FunctionDef] = []
    for task_class in sorted(pending_classes):
        # Two async functions can await the same socket task, but each emits
        # its own adapters whose result signature can depend on that frame.
        poll_name = _poll_adapter_name(frame_name, task_class)
        get_name = _get_adapter_name(frame_name, task_class)
        get_return = _resolve_get_return_type(
            task_class, default_return, async_keys, async_return_types
        )
        if task_class.startswith("__async_task_"):
            func_key = task_class[len("__async_task_") :]
            inner_poll = async_poll_function_name(func_key)
            adapters.append(
                FunctionDef(
                    name=poll_name,
                    type_params=[],
                    params=[Param(name="task", type=TypeParam(task_class), borrow="ref")],
                    return_type=MagicType.INT,
                    body=[
                        Return(
                            value=Call(
                                func=inner_poll,
                                args=[Attribute(obj=Name(id="task"), attr="frame")],
                            )
                        )
                    ],
                )
            )
            adapters.append(
                FunctionDef(
                    name=get_name,
                    type_params=[],
                    params=[Param(name="task", type=TypeParam(task_class), borrow="ref")],
                    return_type=get_return,
                    body=[
                        Return(
                            value=Attribute(
                                obj=Attribute(obj=Name(id="task"), attr="frame"),
                                attr="__result",
                            )
                        )
                    ],
                )
            )
            continue
        adapters.append(
            FunctionDef(
                name=poll_name,
                type_params=[],
                params=[Param(name="task", type=TypeParam(task_class), borrow="ref")],
                return_type=MagicType.INT,
                body=[Return(value=MethodCall(obj=Name(id="task"), method="poll", args=[]))],
            )
        )
        adapters.append(
            FunctionDef(
                name=get_name,
                type_params=[],
                params=[Param(name="task", type=TypeParam(task_class), borrow="ref")],
                return_type=get_return,
                body=[Return(value=MethodCall(obj=Name(id="task"), method="get", args=[]))],
            )
        )
    return adapters


def _build_poll_body(
    frame_name: str,
    segments: list[_Segment],
    return_type: TypeAnnotation,
    local_types: dict[str, TypeAnnotation],
    async_keys: dict[str, str],
    frame_names: set[str],
) -> list[Stmt]:
    states: list[Stmt] = []
    state_id = 0
    for segment in segments:
        if segment.await_expr is not None:
            states.extend(
                _build_await_states(
                    frame_name,
                    segment,
                    state_id,
                    return_type,
                    local_types,
                    async_keys,
                    frame_names,
                )
            )
            state_id += 2
            continue
        if not segment.stmts:
            continue
        body = list(segment.stmts)
        body.append(_frame_attr_assign("state", Constant(value=state_id + 1)))
        body.append(Return(value=Constant(value=0)))
        states.append(_state_if(state_id, body))
        state_id += 1

    final_body = [Return(value=Constant(value=1))]
    states.append(_state_if(state_id, final_body))
    return _chain_if(states)


def _build_await_states(
    frame_name: str,
    segment: _Segment,
    state_id: int,
    return_type: TypeAnnotation,
    local_types: dict[str, TypeAnnotation],
    async_keys: dict[str, str],
    frame_names: set[str],
) -> list[Stmt]:
    pending_class = _resolve_pending_class(segment.await_expr, local_types, async_keys)
    poll_ad = _poll_adapter_name(frame_name, pending_class)
    get_ad = _get_adapter_name(frame_name, pending_class)
    start_body: list[Stmt] = [
        _frame_attr_assign(
            "__pending",
            _rewrite_expr_for_frame(segment.await_expr, frame_names),  # type: ignore[arg-type]
        ),
        _frame_attr_assign("state", Constant(value=state_id + 1)),
        Return(value=Constant(value=0)),
    ]
    wait_body: list[Stmt] = [
        If(
            test=Compare(
                op="==",
                left=Call(
                    func=poll_ad,
                    args=[_rewrite_expr_for_frame(_frame("__pending"), frame_names)],
                ),
                right=Constant(value=0),
            ),
            body=[Return(value=Constant(value=0))],
            orelse=[],
        )
    ]
    if segment.await_target is not None and segment.await_target != "__result":
        wait_body.append(
            _frame_attr_assign(
                segment.await_target,
                Call(func=get_ad, args=[_rewrite_expr_for_frame(_frame("__pending"), frame_names)]),
            )
        )
    elif segment.await_target == "__result":
        wait_body.append(
            _frame_attr_assign(
                "__result",
                Call(func=get_ad, args=[_rewrite_expr_for_frame(_frame("__pending"), frame_names)]),
            )
        )
    wait_body.append(_frame_attr_assign("state", Constant(value=state_id + 2)))
    wait_body.append(Return(value=Constant(value=0)))
    return [_state_if(state_id, start_body), _state_if(state_id + 1, wait_body)]


def _state_if(state_id: int, body: list[Stmt]) -> Stmt:
    return If(
        test=Compare(
            op="==",
            left=Attribute(obj=Name(id="frame"), attr="state"),
            right=Constant(value=state_id),
        ),
        body=body,
        orelse=[],
    )


def _chain_if(states: list[Stmt]) -> list[Stmt]:
    if not states:
        return [Return(value=Constant(value=1))]
    if len(states) == 1:
        return states
    chained = states[-1]
    for stmt in reversed(states[:-1]):
        if isinstance(stmt, If):
            stmt.orelse = [chained]
            chained = stmt
    return [chained]
