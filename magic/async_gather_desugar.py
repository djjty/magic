"""Desugar ``asyncio.gather(t1, t2)`` into concurrent typed ``GatherTask`` await."""

from __future__ import annotations

from dataclasses import replace

from magic.ast_nodes import (
    AnnAssign,
    Assign,
    Attribute,
    AttributeAssign,
    Await,
    Call,
    ClassDef,
    Compare,
    Constant,
    Expr,
    ExprStmt,
    FunctionDef,
    If,
    ListLiteral,
    MethodCall,
    Name,
    Param,
    Pass,
    Program,
    Return,
    Stmt,
)
from magic.async_transform import async_task_class_name, function_async_key
from magic.types import ListType, MagicType, TypeAnnotation, TypeParam


_GATHER_COUNTER = 0
_GATHER_CLASSES: list[ClassDef] = []
_GATHER_FUNCTIONS: list[FunctionDef] = []

_SOCKET_TASK_CLASSES = {
    "connect_async": "socket__ConnectTask",
    "write_async": "socket__WriteTask",
    "read_async": "socket__ReadTask",
}


def desugar_asyncio_gather(program: Program) -> Program:
    """Expand ``asyncio.gather`` call sites before async state-machine lowering."""
    global _GATHER_COUNTER, _GATHER_CLASSES, _GATHER_FUNCTIONS
    _GATHER_COUNTER = 0
    _GATHER_CLASSES = []
    _GATHER_FUNCTIONS = []
    async_keys = _collect_async_keys(program)

    new_functions = [_desugar_function(function, async_keys) for function in program.functions]
    new_classes = [
        replace(class_def, methods=[_desugar_function(method, async_keys) for method in class_def.methods])
        for class_def in program.classes
    ]
    new_top = _desugar_body(program.top_level, is_async=False, async_keys=async_keys)
    return replace(
        program,
        classes=new_classes + _GATHER_CLASSES,
        functions=new_functions + _GATHER_FUNCTIONS,
        top_level=new_top,
    )


def _collect_async_keys(program: Program) -> dict[str, str]:
    keys: dict[str, str] = {}
    for function in program.functions:
        if function.is_async:
            keys[function.name] = function_async_key(function, None)
    for class_def in program.classes:
        for method in class_def.methods:
            if method.is_async:
                keys[method.name] = function_async_key(method, class_def.name)
                keys[f"{class_def.name}.{method.name}"] = function_async_key(method, class_def.name)
    return keys


def _infer_task_class(expr: Expr, async_keys: dict[str, str]) -> str:
    if isinstance(expr, Call):
        key = async_keys.get(expr.func)
        if key is not None:
            return async_task_class_name(key)
    if isinstance(expr, MethodCall) and isinstance(expr.obj, Name):
        if expr.obj.id == "asyncio" and expr.method == "sleep_ms_async":
            return "asyncio__SleepTask"
        if expr.obj.id == "socket":
            task_class = _SOCKET_TASK_CLASSES.get(expr.method)
            if task_class is not None:
                return task_class
    return "asyncio__PollHandle"


def _desugar_function(function: FunctionDef, async_keys: dict[str, str]) -> FunctionDef:
    return replace(function, body=_desugar_body(function.body, is_async=function.is_async, async_keys=async_keys))


def _desugar_body(stmts: list[Stmt], *, is_async: bool, async_keys: dict[str, str]) -> list[Stmt]:
    pending: dict[str, tuple[Expr, Expr, int | None]] = {}
    out: list[Stmt] = []

    for stmt in stmts:
        if isinstance(stmt, Assign) and _is_gather_call(stmt.value):
            pending[stmt.name] = (stmt.value.args[0], stmt.value.args[1], stmt.line)
            continue
        if (
            isinstance(stmt, AnnAssign)
            and stmt.value is not None
            and _is_gather_call(stmt.value)
        ):
            pending[stmt.name] = (stmt.value.args[0], stmt.value.args[1], stmt.line)
            continue

        await_target, await_ann, result_name = _await_gather_target(stmt)
        if await_target is not None and await_target in pending:
            e1, e2, line = pending.pop(await_target)
            if not is_async:
                raise ValueError("asyncio.gather await expansion requires async function")
            out.extend(
                _expand_gather_async(
                    e1,
                    e2,
                    target=result_name or await_target,
                    target_ann=await_ann,
                    line=line or stmt.line,
                    async_keys=async_keys,
                )
            )
            continue

        if isinstance(stmt, AnnAssign) and stmt.value is not None and isinstance(stmt.value, Await):
            if _is_gather_call(stmt.value.value):
                if not is_async:
                    raise ValueError("asyncio.gather await expansion requires async function")
                out.extend(
                    _expand_gather_async(
                        stmt.value.value.args[0],
                        stmt.value.value.args[1],
                        target=stmt.name,
                        target_ann=stmt.type,
                        line=stmt.line,
                        async_keys=async_keys,
                    )
                )
                continue

        out.append(stmt)
    return out


def _await_gather_target(stmt: Stmt) -> tuple[str | None, object | None, str | None]:
    if isinstance(stmt, AnnAssign) and stmt.value is not None and isinstance(stmt.value, Await):
        inner = stmt.value.value
        if isinstance(inner, Name):
            return inner.id, stmt.type, stmt.name
    if isinstance(stmt, Assign) and isinstance(stmt.value, Await):
        inner = stmt.value.value
        if isinstance(inner, Name):
            return inner.id, None, stmt.name
    if isinstance(stmt, Return) and stmt.value is not None and isinstance(stmt.value, Await):
        inner = stmt.value.value
        if isinstance(inner, Name):
            return inner.id, MagicType.INT, None
    return None, None, None


def _is_gather_call(expr: Expr) -> bool:
    return (
        isinstance(expr, MethodCall)
        and isinstance(expr.obj, Name)
        and expr.obj.id == "asyncio"
        and expr.method == "gather"
        and len(expr.args) == 2
    )


def _gather_class_name(tag: str) -> str:
    return f"__gather_task_{tag}"


def _gather_new_name(tag: str) -> str:
    return f"__gather_new_{tag}"


def _inject_gather_task(
    tag: str,
    t0_class: str,
    t1_class: str,
    line: int | None,
) -> tuple[str, str]:
    class_name = _gather_class_name(tag)
    new_name = _gather_new_name(tag)
    t0_ann: TypeAnnotation = TypeParam(t0_class)
    t1_ann: TypeAnnotation = TypeParam(t1_class)

    poll_body: list[Stmt] = [
        If(
            test=Attribute(obj=Name(id="self"), attr="failed"),
            body=[Return(value=Constant(value=2))],
            orelse=[],
        ),
        If(
            test=Compare(op="==", left=Attribute(obj=Name(id="self"), attr="got0"), right=Constant(value=False)),
            body=[
                If(
                    test=Compare(
                        op="==",
                        left=MethodCall(obj=Attribute(obj=Name(id="self"), attr="t0"), method="poll", args=[]),
                        right=Constant(value=1),
                    ),
                    body=[
                        AttributeAssign(
                            obj=Name(id="self"),
                            attr="v0",
                            value=MethodCall(
                                obj=Attribute(obj=Name(id="self"), attr="t0"),
                                method="get",
                                args=[],
                            ),
                        ),
                        AttributeAssign(obj=Name(id="self"), attr="got0", value=Constant(value=True)),
                        If(
                            test=Compare(
                                op="==",
                                left=Attribute(obj=Name(id="self"), attr="v0"),
                                right=Constant(value=-1),
                            ),
                            body=[
                                AttributeAssign(obj=Name(id="self"), attr="failed", value=Constant(value=True)),
                                AttributeAssign(obj=Name(id="self"), attr="err", value=Attribute(obj=Name(id="self"), attr="v0")),
                                Return(value=Constant(value=2)),
                            ],
                            orelse=[],
                        ),
                    ],
                    orelse=[],
                )
            ],
            orelse=[],
        ),
        If(
            test=Compare(op="==", left=Attribute(obj=Name(id="self"), attr="got1"), right=Constant(value=False)),
            body=[
                If(
                    test=Compare(
                        op="==",
                        left=MethodCall(obj=Attribute(obj=Name(id="self"), attr="t1"), method="poll", args=[]),
                        right=Constant(value=1),
                    ),
                    body=[
                        AttributeAssign(
                            obj=Name(id="self"),
                            attr="v1",
                            value=MethodCall(
                                obj=Attribute(obj=Name(id="self"), attr="t1"),
                                method="get",
                                args=[],
                            ),
                        ),
                        AttributeAssign(obj=Name(id="self"), attr="got1", value=Constant(value=True)),
                        If(
                            test=Compare(
                                op="==",
                                left=Attribute(obj=Name(id="self"), attr="v1"),
                                right=Constant(value=-1),
                            ),
                            body=[
                                AttributeAssign(obj=Name(id="self"), attr="failed", value=Constant(value=True)),
                                AttributeAssign(obj=Name(id="self"), attr="err", value=Attribute(obj=Name(id="self"), attr="v1")),
                                Return(value=Constant(value=2)),
                            ],
                            orelse=[],
                        ),
                    ],
                    orelse=[],
                )
            ],
            orelse=[],
        ),
        If(
            test=Attribute(obj=Name(id="self"), attr="got0"),
            body=[
                If(
                    test=Attribute(obj=Name(id="self"), attr="got1"),
                    body=[Return(value=Constant(value=1))],
                    orelse=[],
                )
            ],
            orelse=[],
        ),
        Return(value=Constant(value=0)),
    ]

    get_body: list[Stmt] = [
        AnnAssign(
            name="xs",
            type=ListType(element=MagicType.INT),
            value=ListLiteral(elements=[]),
        ),
        ExprStmt(expr=Call(func="append", args=[Name(id="xs"), Attribute(obj=Name(id="self"), attr="v0")])),
        ExprStmt(expr=Call(func="append", args=[Name(id="xs"), Attribute(obj=Name(id="self"), attr="v1")])),
        Return(value=Name(id="xs")),
    ]

    _GATHER_CLASSES.append(
        ClassDef(
            line=line,
            name=class_name,
            type_params=[],
            base_classes=[],
            fields=[
                ("t0", t0_ann, None),
                ("t1", t1_ann, None),
                ("v0", MagicType.INT, None),
                ("v1", MagicType.INT, None),
                ("got0", MagicType.BOOL, None),
                ("got1", MagicType.BOOL, None),
                ("failed", MagicType.BOOL, None),
                ("err", MagicType.INT, None),
            ],
            methods=[
                FunctionDef(
                    name="__init__",
                    type_params=[],
                    params=[Param(name="self")],
                    return_type=MagicType.VOID,
                    body=[
                        AttributeAssign(obj=Name(id="self"), attr="v0", value=Constant(value=0)),
                        AttributeAssign(obj=Name(id="self"), attr="v1", value=Constant(value=0)),
                        AttributeAssign(obj=Name(id="self"), attr="got0", value=Constant(value=False)),
                        AttributeAssign(obj=Name(id="self"), attr="got1", value=Constant(value=False)),
                        AttributeAssign(obj=Name(id="self"), attr="failed", value=Constant(value=False)),
                        AttributeAssign(obj=Name(id="self"), attr="err", value=Constant(value=0)),
                        Pass(),
                    ],
                ),
                FunctionDef(
                    name="poll",
                    type_params=[],
                    params=[Param(name="self")],
                    return_type=MagicType.INT,
                    body=poll_body,
                ),
                FunctionDef(
                    name="get",
                    type_params=[],
                    params=[Param(name="self")],
                    return_type=ListType(element=MagicType.INT),
                    body=get_body,
                ),
            ],
        )
    )

    _GATHER_FUNCTIONS.append(
        FunctionDef(
            line=line,
            name=new_name,
            type_params=[],
            params=[
                Param(name="t0", type=t0_ann),
                Param(name="t1", type=t1_ann),
            ],
            return_type=TypeParam(class_name),
            body=[
                AnnAssign(
                    name="g",
                    type=TypeParam(class_name),
                    value=Call(func=class_name, args=[]),
                ),
                AttributeAssign(obj=Name(id="g"), attr="t0", value=Name(id="t0")),
                AttributeAssign(obj=Name(id="g"), attr="t1", value=Name(id="t1")),
                Return(value=Name(id="g")),
            ],
        )
    )
    return class_name, new_name


def _expand_gather_async(
    e1: Expr,
    e2: Expr,
    *,
    target: str,
    target_ann: object | None,
    line: int | None,
    async_keys: dict[str, str],
) -> list[Stmt]:
    global _GATHER_COUNTER
    _GATHER_COUNTER += 1
    tag = str(_GATHER_COUNTER)
    t0 = f"__gather_{tag}_t0"
    t1 = f"__gather_{tag}_t1"
    list_ann = target_ann if isinstance(target_ann, ListType) else ListType(element=MagicType.INT)
    t0_class = _infer_task_class(e1, async_keys)
    t1_class = _infer_task_class(e2, async_keys)
    _, new_name = _inject_gather_task(tag, t0_class, t1_class, line)

    return [
        Assign(line=line, name=t0, value=e1),
        Assign(line=line, name=t1, value=e2),
        AnnAssign(
            line=line,
            name=target,
            type=list_ann,
            value=Await(
                value=Call(
                    line=line,
                    func=new_name,
                    args=[Name(line=line, id=t0), Name(line=line, id=t1)],
                )
            ),
        ),
    ]
