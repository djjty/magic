"""Static type checker for Magic programs."""

from __future__ import annotations

from dataclasses import dataclass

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
    ConstDecl,
    StaticDecl,
    Continue,
    ErrorStmt,
    Expr,
    ExprStmt,
    For,
    FormattedString,
    FunctionDef,
    GenericInstantiate,
    If,
    IfExpr,
    Import,
    ListComp,
    ListLiteral,
    MethodCall,
    Name,
    ParFor,
    ParallelBlock,
    Pass,
    Param,
    Print,
    Program,
    Raise,
    Return,
    SliceExpr,
    Stmt,
    Subscript,
    SubscriptAssign,
    SpawnExpr,
    SuperCall,
    Try,
    TupleExpr,
    TupleUnpack,
    UnaryOp,
    LambdaExpr,
    Match,
    While,
    UnsafeBlock,
)
from magic.adt_unify import (
    check_bootstrap_match_exhaustiveness,
    parse_bootstrap_adt_pattern,
)
from magic.async_transform import async_task_class_name, function_async_key
from magic.closure_analysis import annotate_lambda_captures
from magic.copy_types import check_copy_derives, is_scalar_copy
from magic.diagnostics import (
    DiagnosticCollector,
    SymbolInfo,
    SymbolKind,
    TypeCheckResult,
    symbol_from_node,
)
from magic.errors import MagicCompileError, MagicTypeError
from magic.builtins import BUILTIN_FUNCTIONS, BUILTIN_LIST_RETURN_ELEMENTS
from magic.inheritance import compute_mro, flatten_fields
from magic.modules import module_symbol_name
from magic.generics import (
    BUILTIN_HASH_EQ_TYPES,
    generic_map_class_name,
    infer_type_args_from_call,
    infer_type_args_from_class_init,
    instantiate_class,
    instantiate_function,
    lower_generic_class_annotations,
    resolve_collection_impl,
    synthesize_generic_map_class,
    type_arg_to_magic_type,
)
from magic.adt import (
    OPTION_TAG_NONE,
    OPTION_TAG_SOME,
    RESULT_TAG_ERR,
    RESULT_TAG_OK,
    option_types_compatible,
    result_types_compatible,
    tuple_types_compatible,
)
from magic.enum_codegen import parse_enum_pattern
from magic.thread_handles import inject_join_handle
from magic.types import (
    ArcType,
    EnumType,
    FnParam,
    FnType,
    GenericClassType,
    ListType,
    MagicType,
    OptionType,
    RcType,
    ResultType,
    TupleType,
    TypeAnnotation,
    TypeParam,
    WeakType,
    arc_inner_class_name,
    arc_types_compatible,
    fn_types_compatible,
    function_def_to_fn_type,
    is_send_annotation,
    is_sync_annotation,
    list_element_class_name,
    list_element_type,
    parse_type_name,
    rc_inner_class_name,
    rc_types_compatible,
    weak_matches_rc,
)
from magic.type_registry import (
    is_known_type_name,
    resolve_type_annotation,
    resolve_type_value_name,
)
from magic.trait_check import (
    OPERATOR_TRAIT_METHODS,
    blanket_applies_to_class,
    resolve_trait_assoc_annotation,
    trait_assoc_path,
)

#: Binary operators that dispatch to an operator trait when the left operand is a
#: class. `Neg` is reached through `0 - x`, which is how the parser spells unary
#: minus.
OPERATOR_BINOP_TRAITS: dict[str, str] = {
    "+": "Add",
    "-": "Sub",
    "*": "Mul",
    "/": "Div",
}
from magic.numeric import (
    cast_target_type,
    infer_float_literal,
    infer_int_literal,
    is_cast_function,
    is_integer_type,
    is_numeric_type,
)


BodyKey = tuple[str | None, str]  # class (or None), function name
CheckedBodies = dict[BodyKey, list[Stmt]]


@dataclass
class FunctionSig:
    params: list[MagicType]
    param_annotations: list[TypeAnnotation | None]
    return_type: MagicType


@dataclass
class ClassInfo:
    name: str
    base_classes: list[str]
    resolution_order: list[str]
    fields: dict[str, MagicType]
    methods: dict[str, FunctionSig]
    field_order: list[tuple[str, MagicType]]


class TypeChecker:
    def __init__(
        self,
        *,
        collector: DiagnosticCollector | None = None,
        source_file: str | None = None,
    ) -> None:
        self.collector = collector
        self.source_file = source_file
        self.symbols: list[SymbolInfo] = []
        self.program: Program | None = None
        self.classes: dict[str, ClassInfo] = {}
        self.functions: dict[str, FunctionSig] = {}
        self.function_return_annotations: dict[str, TypeAnnotation | None] = {}
        self.generic_functions: dict[str, FunctionDef] = {}
        self.generic_classes: dict[str, ClassDef] = {}
        self.modules: dict[str, str] = {}
        self.imported_names: dict[str, str] = {}
        self.pending_import_from: list[Import] = []
        self.locals: dict[str, MagicType] = {}
        self.list_element_types: dict[str, MagicType] = {}
        self.list_element_classes: dict[str, str] = {}
        self.list_type_annotations: dict[str, ListType] = {}
        self.var_annotations: dict[str, TypeAnnotation] = {}
        self.fn_type_annotations: dict[str, FnType] = {}
        self.fn_send_errors: dict[str, str | None] = {}
        self.function_fn_types: dict[str, FnType] = {}
        self.instance_classes: dict[str, str] = {}
        self.current_class: str | None = None
        self.current_function: FunctionSig | None = None
        self.current_function_return_annotation: TypeAnnotation | None = None
        self.class_defs: dict[str, ClassDef] = {}
        self.type_aliases: dict[str, TypeAnnotation] = {}
        self.in_async: bool = False
        self.async_functions: set[str] = set()
        self.async_task_result: dict[str, TypeAnnotation] = {}
        self.awaitable_result: dict[str, TypeAnnotation] = {}
        self.let_bindings: set[str] = set()
        self.private_functions: set[str] = set()
        self.constants: dict[str, TypeAnnotation] = {}
        self.const_values: dict[str, Expr] = {}
        self.statics: dict[str, TypeAnnotation] = {}
        self.mutable_statics: set[str] = set()
        self.unsafe_depth: int = 0
        self.unsafe_functions: set[str] = set()
        self.enum_types: dict[str, EnumType] = {}
        self.trait_impls: set[tuple[str, str]] = set()
        self.trait_assoc_defs: dict[str, tuple[str, ...]] = {}
        self.trait_assoc_impls: dict[tuple[str, str], dict[str, TypeAnnotation]] = {}
        self.current_type_param_bounds: dict[str, tuple[str, ...]] = {}
        self.current_type_params: set[str] = set()

    def _source_path(self) -> str | None:
        if self.source_file is not None:
            return self.source_file
        if self.program is not None:
            return self.program.source_file
        return None

    def _report_type_error(self, exc: MagicTypeError) -> None:
        if self.collector is not None:
            self.collector.report_from_error(exc, code="type-error", file=self._source_path())
            return
        raise exc

    def _run_guarded(self, callback) -> None:
        if self.collector is None:
            callback()
            return
        try:
            callback()
        except MagicTypeError as exc:
            self._report_type_error(exc)

    def _register_symbol(self, symbol: SymbolInfo) -> None:
        self.symbols.append(symbol)

    def _type_name(self, annotation: TypeAnnotation | MagicType | None) -> str | None:
        if annotation is None:
            return None
        if isinstance(annotation, MagicType):
            return annotation.value
        return str(annotation)

    def export_symbols(self) -> list[SymbolInfo]:
        return list(self.symbols)

    def check(self, program: Program, *, checked_bodies: CheckedBodies | None = None) -> None:
        self.program = program
        self.monomorphizations = 0
        self.copy_classes = check_copy_derives(program)
        self._specialize_collection_annotations(program)
        self.symbols = []
        self.unsafe_send_types = {
            impl.type_name for impl in program.unsafe_impls if impl.trait_name == "Send"
        }
        self.unsafe_sync_types = {
            impl.type_name for impl in program.unsafe_impls if impl.trait_name == "Sync"
        }
        self.enum_types = dict(program.enum_types)
        self.trait_impls = set(program.trait_impls)
        self.trait_assoc_defs = dict(program.trait_assoc_defs)
        self.trait_assoc_impls = dict(program.trait_assoc_impls)
        source_path = self._source_path()
        for alias in program.type_aliases:
            self._register_symbol(
                symbol_from_node(
                    name=alias.name,
                    kind=SymbolKind.TYPE_ALIAS,
                    node=alias,
                    file=source_path,
                    type_name=self._type_name(alias.target),
                )
            )
        for import_stmt in program.imports:
            self._register_symbol(
                symbol_from_node(
                    name=import_stmt.module,
                    kind=SymbolKind.MODULE,
                    node=import_stmt,
                    file=source_path,
                )
            )
        for class_def in program.classes:
            self._register_symbol(
                symbol_from_node(
                    name=class_def.name,
                    kind=SymbolKind.CLASS,
                    node=class_def,
                    file=source_path,
                )
            )
            for field_name, field_type, _borrow in class_def.fields:
                self._register_symbol(
                    SymbolInfo(
                        name=field_name,
                        kind=SymbolKind.FIELD,
                        file=source_path,
                        line=class_def.field_lines.get(field_name),
                        col=None,
                        type_name=self._type_name(field_type),
                        container=class_def.name,
                    )
                )
            for method in class_def.methods:
                self._register_symbol(
                    symbol_from_node(
                        name=method.name,
                        kind=SymbolKind.METHOD,
                        node=method,
                        file=source_path,
                        type_name=self._type_name(method.return_type),
                        container=class_def.name,
                    )
                )
        for function in program.functions:
            self._register_symbol(
                symbol_from_node(
                    name=function.name,
                    kind=SymbolKind.FUNCTION,
                    node=function,
                    file=source_path,
                    type_name=self._type_name(function.return_type),
                )
            )
        self._inject_builtin_exceptions()
        inject_join_handle(program)
        for alias in program.type_aliases:
            if alias.name in self.type_aliases:
                raise MagicTypeError(f"duplicate type alias: {alias.name}")
            self.type_aliases[alias.name] = alias.target
        for const_decl in program.constants:
            self._register_constant(const_decl)
        for static_decl in program.statics:
            self._register_static(static_decl)
        for extern in program.extern_functions:
            params = []
            param_anns = []
            for param in extern.params:
                ann = param.type or MagicType.INT
                params.append(self._annotation_to_magic_type(ann))
                param_anns.append(ann)
            ret = extern.return_type or MagicType.INT
            self.functions[extern.name] = FunctionSig(
                params=params,
                param_annotations=param_anns,
                return_type=self._annotation_to_magic_type(ret),
            )
            self.function_return_annotations[extern.name] = ret
        if "bytes" not in self.type_aliases:
            self.type_aliases["bytes"] = ListType(element=MagicType.BYTE)
        for name, (params, return_type) in BUILTIN_FUNCTIONS.items():
            self.functions[name] = FunctionSig(
                params=params,
                param_annotations=[None] * len(params),
                return_type=return_type,
            )
        for import_stmt in program.imports:
            if import_stmt.names is not None or import_stmt.star:
                self.pending_import_from.append(import_stmt)
            else:
                self._register_import(import_stmt)
        for class_def in program.classes:
            self.class_defs[class_def.name] = class_def
        self._register_async_task_stubs(program)
        pending = [class_def for class_def in program.classes if not class_def.type_params]
        while pending:
            progress = False
            for class_def in list(pending):
                if all(base in self.classes for base in class_def.base_classes):
                    self._register_class(class_def)
                    pending.remove(class_def)
                    progress = True
            if not progress:
                missing = pending[0]
                bases = ", ".join(missing.base_classes) or "<none>"
                raise MagicTypeError(f"undefined or cyclic base class(es): {bases}")
        for function in program.functions:
            self._register_function(function)
            if function.is_unsafe:
                self.unsafe_functions.add(function.name)
        for class_def in program.classes:
            for method in class_def.methods:
                if method.is_unsafe:
                    self.unsafe_functions.add(f"{class_def.name}.{method.name}")
        for class_def in program.classes:
            if class_def.type_params:
                self.generic_classes[class_def.name] = class_def
        for import_stmt in self.pending_import_from:
            self._register_import_from(import_stmt)
        self._register_implicit_stdlib()

        def check_body(function: FunctionDef, class_name: str | None) -> None:
            key = (class_name, function.name)
            if checked_bodies is not None and key in checked_bodies:
                function.body = checked_bodies[key]
            else:
                self._check_function(function, class_name)

        for class_def in program.classes:
            if class_def.type_params:
                continue
            for method in class_def.methods:
                check_body(method, class_def.name)
        for function in program.functions:
            if function.type_params:
                continue
            check_body(function, None)
        if program.top_level:
            self._check_top_level(program.top_level)

    def _register_implicit_stdlib(self) -> None:
        if "str" not in self.modules:
            self.modules["str"] = "str"
        if "str__len" not in self.functions:
            self.functions["str__len"] = FunctionSig(
                params=[MagicType.STR],
                param_annotations=[MagicType.STR],
                return_type=MagicType.INT,
            )

    def _inject_builtin_exceptions(self) -> None:
        assert self.program is not None
        builtins = [
            ("Exception", []),
            ("ZeroDivisionError", ["Exception"]),
            ("ValueError", ["Exception"]),
            ("ActiveError", []),
        ]
        existing = {class_def.name for class_def in self.program.classes}
        injected: list[ClassDef] = []
        for name, bases in builtins:
            if name in existing:
                continue
            injected.append(
                ClassDef(
                    name=name,
                    type_params=[],
                    base_classes=bases,
                    fields=[],
                    methods=[],
                )
            )
        if injected:
            self.program.classes = injected + self.program.classes
        active_error = next(
            (class_def for class_def in self.program.classes if class_def.name == "ActiveError"),
            None,
        )
        if active_error is not None and not active_error.fields:
            active_error.fields = [("message", MagicType.STR, None), ("code", MagicType.INT, None)]

    def _register_async_task_stubs(self, program: Program) -> None:
        existing = set(self.class_defs.keys())
        created: list[str] = []

        def add_stub(func: FunctionDef, class_name: str | None) -> None:
            task_name = async_task_class_name(function_async_key(func, class_name))
            if task_name in existing:
                return
            return_type = func.return_type or MagicType.INT
            frame_name = f"__async_frame_{function_async_key(func, class_name)}"
            poll_method = FunctionDef(
                name="poll",
                type_params=[],
                params=[Param(name="self")],
                return_type=MagicType.INT,
                body=[Return(value=Constant(value=0))],
            )
            get_method = FunctionDef(
                name="get",
                type_params=[],
                params=[Param(name="self")],
                return_type=return_type,
                body=[Return(value=Constant(value=0))],
            )
            init_method = FunctionDef(
                name="__init__",
                type_params=[],
                params=[Param(name="self")],
                return_type=MagicType.VOID,
                body=[Pass()],
            )
            class_def = ClassDef(
                name=task_name,
                type_params=[],
                base_classes=[],
                fields=[("frame", TypeParam(frame_name), None)],
                methods=[init_method, poll_method, get_method],
            )
            self.class_defs[task_name] = class_def
            existing.add(task_name)
            created.append(task_name)

        for function in program.functions:
            if function.is_async:
                add_stub(function, None)
        for class_def in program.classes:
            for method in class_def.methods:
                if method.is_async:
                    add_stub(method, class_def.name)

        for task_name in created:
            if task_name not in self.classes:
                self._register_class(self.class_defs[task_name])

        self.awaitable_result["asyncio__SleepTask"] = MagicType.INT
        self.awaitable_result["SleepTask"] = MagicType.INT
        self.awaitable_result["asyncio__GatherTask"] = ListType(element=MagicType.INT)
        self.awaitable_result["GatherTask"] = ListType(element=MagicType.INT)
        self.awaitable_result["asyncio__ExecutorTask"] = MagicType.INT
        self.awaitable_result["ExecutorTask"] = MagicType.INT

    def _annotation_to_magic_type(self, annotation: TypeAnnotation) -> MagicType:
        if isinstance(annotation, FnType):
            return MagicType.FN
        if isinstance(annotation, ListType):
            return MagicType.LIST
        if isinstance(annotation, OptionType):
            return MagicType.OPTION
        if isinstance(annotation, ResultType):
            return MagicType.RESULT
        if isinstance(annotation, TupleType):
            return MagicType.TUPLE
        if isinstance(annotation, (RcType, WeakType)):
            return self._annotation_to_magic_type(annotation.inner)
        if isinstance(annotation, ArcType):
            return self._annotation_to_magic_type(annotation.inner)
        return self._concrete_magic_type(annotation)

    def _resolve_annotation(self, annotation: TypeAnnotation) -> TypeAnnotation:
        return resolve_type_annotation(annotation, type_aliases=self.type_aliases)

    def _trait_assoc_path(self, annotation: TypeAnnotation) -> tuple[str, str] | None:
        return trait_assoc_path(annotation, self.trait_assoc_defs, type_aliases=self.type_aliases)

    def _impl_classes_for_trait(self, trait_name: str) -> list[str]:
        candidates: list[str] = []
        if self.current_class is not None and (trait_name, self.current_class) in self.trait_impls:
            candidates.append(self.current_class)
        for class_name in self.instance_classes.values():
            if (trait_name, class_name) in self.trait_impls and class_name not in candidates:
                candidates.append(class_name)
        return candidates

    def _resolve_trait_assoc_type(self, annotation: TypeAnnotation) -> TypeAnnotation:
        resolved = self._resolve_annotation(annotation)
        impl_classes: list[str] = []
        if isinstance(resolved, TypeParam) and "__" in resolved.name:
            prefix, _assoc = resolved.name.split("__", 1)
            if prefix == "Self":
                if self.current_class is not None:
                    impl_classes = [self.current_class]
            elif prefix in self.current_type_param_bounds:
                impl_classes = self._impl_classes_for_type_param(prefix)
            elif prefix in self.trait_assoc_defs:
                trait_name = prefix
                impl_classes = self._impl_classes_for_trait(trait_name)
                if not impl_classes:
                    in_scope = sorted(set(self.instance_classes.values()))
                    if len(in_scope) == 1:
                        impl_classes = in_scope
                    else:
                        non_impl = [
                            name for name in in_scope if (trait_name, name) not in self.trait_impls
                        ]
                        if len(in_scope) == 1 and non_impl:
                            raise MagicTypeError(
                                f"type `{non_impl[0]}` does not implement trait `{trait_name}`"
                            )
            elif prefix in self.current_type_params:
                raise MagicTypeError(
                    f"cannot resolve `{prefix}.{_assoc}`: type parameter `{prefix}` is unbounded"
                )
            else:
                return annotation
        else:
            path = self._trait_assoc_path(annotation)
            if path is None:
                return annotation
            trait_name, _assoc_name = path
            impl_classes = self._impl_classes_for_trait(trait_name)
            if not impl_classes:
                in_scope = sorted(set(self.instance_classes.values()))
                if len(in_scope) == 1:
                    impl_classes = in_scope
                else:
                    non_impl = [name for name in in_scope if (trait_name, name) not in self.trait_impls]
                    if len(in_scope) == 1 and non_impl:
                        raise MagicTypeError(
                            f"type `{non_impl[0]}` does not implement trait `{trait_name}`"
                        )
        return resolve_trait_assoc_annotation(
            annotation,
            trait_assoc_defs=self.trait_assoc_defs,
            trait_assoc_impls=self.trait_assoc_impls,
            trait_impls=self.trait_impls,
            impl_classes=impl_classes,
            type_aliases=self.type_aliases,
            error_type=MagicTypeError,
            type_param_bounds=self.current_type_param_bounds,
            self_class=self.current_class,
        )

    def _impl_classes_for_type_param(self, param_name: str) -> list[str]:
        classes: list[str] = []
        if self.current_function is not None:
            param_items = self.current_function.param_annotations
            for index, param_ann in enumerate(param_items):
                if param_ann is None:
                    continue
                resolved = self._resolve_annotation(param_ann)
                if isinstance(resolved, TypeParam) and resolved.name == param_name:
                    for var_name, class_name in self.instance_classes.items():
                        if var_name not in self.locals:
                            continue
                        if var_name == "self":
                            continue
                        if class_name not in classes:
                            classes.append(class_name)
        for var_name, class_name in self.instance_classes.items():
            ann = self.var_annotations.get(var_name)
            if ann is None:
                continue
            resolved = self._resolve_annotation(ann)
            if isinstance(resolved, TypeParam) and resolved.name == param_name:
                if class_name not in classes:
                    classes.append(class_name)
        return classes

    def _register_param_instance_class(self, param: Param) -> None:
        if param.type is None:
            return
        resolved = self._resolve_annotation(param.type)
        if isinstance(resolved, TypeParam) and resolved.name in self.class_defs:
            self.instance_classes[param.name] = resolved.name
        if isinstance(resolved, (RcType, WeakType)):
            self.var_annotations[param.name] = resolved
            rc_class = rc_inner_class_name(
                resolved if isinstance(resolved, RcType) else RcType(inner=resolved.inner)
            )
            if rc_class is not None:
                self.instance_classes[param.name] = rc_class
        if isinstance(resolved, ArcType):
            self.var_annotations[param.name] = resolved
            arc_class = arc_inner_class_name(resolved)
            if arc_class is not None:
                self.instance_classes[param.name] = arc_class

    def _concrete_magic_type(self, annotation: TypeAnnotation | None) -> MagicType:
        if annotation is None:
            return MagicType.INT
        annotation = self._resolve_annotation(annotation)
        assoc_resolved = self._resolve_trait_assoc_type(annotation)
        if assoc_resolved is not annotation:
            return self._concrete_magic_type(assoc_resolved)
        if isinstance(annotation, TypeParam):
            if annotation.name.startswith("__enum_"):
                return MagicType.ENUM
            if annotation.name in self.class_defs:
                return MagicType.CLASS
            if annotation.name in self.type_aliases:
                return self._concrete_magic_type(self.type_aliases[annotation.name])
            raise MagicTypeError(f"unknown type: {annotation.name}")
        if isinstance(annotation, ListType):
            return MagicType.LIST
        if isinstance(annotation, OptionType):
            return MagicType.OPTION
        if isinstance(annotation, ResultType):
            return MagicType.RESULT
        if isinstance(annotation, TupleType):
            return MagicType.TUPLE
        if isinstance(annotation, EnumType):
            return MagicType.ENUM
        return annotation

    def _enum_type_for_name(self, name: str) -> EnumType | None:
        if name in self.enum_types:
            return self.enum_types[name]
        if name in self.type_aliases:
            resolved = self._resolve_annotation(self.type_aliases[name])
            if isinstance(resolved, TypeParam) and resolved.name.startswith("__enum_"):
                enum_name = resolved.name[len("__enum_") :]
                return self.enum_types.get(enum_name)
        return None

    def _check_type_param_bounds(
        self,
        template: FunctionDef,
        type_args: list[MagicType],
        *,
        class_names: list[str | None] | None = None,
    ) -> None:
        if not template.type_param_bounds:
            return
        class_names = class_names or [None] * len(type_args)
        for param_name, bounds in template.type_param_bounds.items():
            if param_name not in template.type_params:
                continue
            index = template.type_params.index(param_name)
            if index >= len(type_args):
                continue
            type_arg = type_args[index]
            class_name = class_names[index] if index < len(class_names) else None
            for bound in bounds:
                if bound == "Copy":
                    if class_name not in self.copy_classes and not is_scalar_copy(type_arg):
                        raise MagicTypeError(f"type `{class_name or type_arg.value}` is not Copy")
                elif bound == "Send":
                    if class_name is not None and class_name in self.unsafe_send_types:
                        continue
                    ann: TypeAnnotation = (
                        TypeParam(class_name) if class_name else type_arg
                    )
                    if not is_send_annotation(
                        ann,
                        class_field_annotations=self._class_field_annotations(),
                        class_field_not_send=self._class_field_not_send(),
                        type_aliases=self.type_aliases,
                    ):
                        raise MagicTypeError(
                            f"type `{class_name or type_arg.value}` is not Send"
                        )
                elif bound == "Sync":
                    if class_name is not None and class_name in self.unsafe_sync_types:
                        continue
                    ann = TypeParam(class_name) if class_name else type_arg
                    if not is_sync_annotation(
                        ann,
                        class_field_annotations=self._class_field_annotations(),
                        type_aliases=self.type_aliases,
                        unsafe_sync_types=self.unsafe_sync_types,
                    ):
                        raise MagicTypeError(
                            f"type `{class_name or type_arg.value}` is not Sync"
                        )
                elif class_name is not None and (bound, class_name) not in self.trait_impls:
                    raise MagicTypeError(
                        f"type `{class_name}` does not implement trait `{bound}`"
                    )

    def _class_names(self) -> set[str]:
        return set(self.classes.keys()) | set(self.class_defs.keys())

    def _is_type_value_name(self, name: str) -> bool:
        return is_known_type_name(
            name,
            class_names=self._class_names(),
            type_aliases=set(self.type_aliases),
        )

    def _check_type_value_expr(self, expr: Expr) -> None:
        if isinstance(expr, Name):
            if not self._is_type_value_name(expr.id):
                raise MagicTypeError(f"unknown type value: {expr.id}")
            return
        raise MagicTypeError("type test must be a type name")

    def _resolve_type_value(self, name: str) -> TypeAnnotation | str:
        resolved = resolve_type_value_name(
            name,
            class_names=self._class_names(),
            type_aliases=self.type_aliases,
        )
        if resolved is None:
            raise MagicTypeError(f"unknown type value: {name}")
        return resolved

    def _function_return_class_name(self, func_name: str) -> str | None:
        assert self.program is not None
        for function in self.program.functions:
            if function.name != func_name:
                continue
            ret = self._resolve_annotation(function.return_type) if function.return_type is not None else None
            if isinstance(ret, TypeParam) and ret.name in self.class_defs:
                return ret.name
        return None

    def _function_return_list_type(self, func_name: str) -> ListType | None:
        assert self.program is not None
        for function in self.program.functions:
            if function.name != func_name:
                continue
            ret = function.return_type
            if isinstance(ret, ListType):
                return ret
        return None

    def _resolve_field_type(self, annotation: TypeAnnotation) -> MagicType:
        if isinstance(annotation, FnType):
            return MagicType.FN
        if isinstance(annotation, (RcType, WeakType)):
            return MagicType.CLASS
        return self._concrete_magic_type(annotation)

    def _record_fn_type_annotation(self, name: str, annotation: FnType) -> None:
        resolved = self._resolve_annotation(annotation)
        if not isinstance(resolved, FnType):
            raise MagicTypeError(f"expected fn type annotation for {name}")
        if name in self.fn_type_annotations and self.fn_type_annotations[name] != resolved:
            raise MagicTypeError(f"conflicting fn type for {name}")
        self.fn_type_annotations[name] = resolved

    def _function_name_for_value(self, name: str) -> str | None:
        if name in self.locals:
            return None
        if name in self.imported_names:
            mangled = self.imported_names[name]
            if mangled in self.function_fn_types:
                return mangled
            return None
        if name in self.function_fn_types:
            return name
        return None

    def _resolve_fn_value_type(self, expr: Expr) -> FnType | None:
        if isinstance(expr, Call):
            callee = self.fn_type_annotations.get(expr.func)
            ret_ann = (
                callee.return_type if callee is not None
                else self.function_return_annotations.get(self.imported_names.get(expr.func, expr.func))
            )
            if isinstance(ret_ann, FnType):
                return self._resolve_annotation(ret_ann)
            return None
        if isinstance(expr, CallExpr):
            callee = self._resolve_fn_value_type(expr.callee)
            if callee is not None:
                ret_ann = self._resolve_annotation(callee.return_type)
                return ret_ann if isinstance(ret_ann, FnType) else None
        if isinstance(expr, Name):
            if expr.id in self.fn_type_annotations:
                return self.fn_type_annotations[expr.id]
            func_name = self._function_name_for_value(expr.id)
            if func_name is not None:
                return self.function_fn_types[func_name]
            if expr.id in self.classes:
                class_info = self.classes[expr.id]
                init_sig = class_info.methods.get("__init__")
                if init_sig is None:
                    return None
                return None
            return None
        if isinstance(expr, Attribute):
            if isinstance(expr.obj, Name) and expr.obj.id in self.modules:
                key = module_symbol_name(self.modules[expr.obj.id], expr.attr)
                return self.function_fn_types.get(key)
            _, class_name = self._check_attribute_target(expr.obj)
            if class_name is None:
                return None
            class_info = self.classes[class_name]
            field_ann = class_info.fields.get(expr.attr)
            if isinstance(field_ann, FnType):
                return self._resolve_annotation(field_ann)
            return None
        if isinstance(expr, Subscript):
            container_type = self._check_expr(expr.value)
            if container_type != MagicType.LIST:
                return None
            list_ann = self._list_annotation_for_subscript(expr)
            if list_ann is None:
                return None
            inner = list_ann.element
            if isinstance(inner, FnType):
                return self._resolve_annotation(inner)
            return None
        if isinstance(expr, LambdaExpr):
            return expr.fn_type
        return None

    def _check_fn_call(self, fn_type: FnType, args: list[Expr]) -> MagicType:
        resolved = self._resolve_annotation(fn_type)
        if not isinstance(resolved, FnType):
            raise MagicTypeError("indirect call requires fn(...) type")
        if len(args) != len(resolved.params):
            raise MagicTypeError(
                f"fn call expects {len(resolved.params)} arguments, got {len(args)}"
            )
        for arg, param in zip(args, resolved.params, strict=True):
            arg_type = self._check_expr(arg)
            expected_type = self._annotation_to_magic_type(param.type)
            self._check_collection_argument(arg, arg_type, param.type)
            supplied = self._expr_type_annotation(arg)
            if isinstance(param.type, (RcType, ArcType, WeakType)):
                # A plain class pointer has no refcount header, even when its
                # payload type matches the wrapped class.
                if type(supplied) is not type(param.type) or not self._assign_compatible(param.type, arg_type, arg):
                    raise MagicTypeError("argument must match the fn parameter's shared-ownership type")
            elif isinstance(supplied, (RcType, ArcType, WeakType)):
                raise MagicTypeError("cannot pass a shared-ownership value to a plain fn parameter")
            elif isinstance(param.type, (FnType, ListType, OptionType, ResultType, TupleType)):
                if not self._assign_compatible(param.type, arg_type, arg):
                    raise MagicTypeError("argument type does not match the fn parameter annotation")
            elif isinstance(param.type, TypeParam) and param.type.name in self.class_defs:
                actual_class = self._expr_class_name(arg)
                if actual_class is not None and actual_class != param.type.name:
                    raise MagicTypeError(f"argument type mismatch for fn call: expected {param.type.name}, got {actual_class}")
            if param.borrow in {"ref", "mut"}:
                if not isinstance(arg, Name):
                    raise MagicTypeError("fn ref/mut parameter requires a variable argument")
                if arg.id not in self.locals:
                    raise MagicTypeError(f"undefined variable: {arg.id}")
                if self.locals[arg.id] != expected_type:
                    raise MagicTypeError(
                        f"argument type mismatch for fn call: "
                        f"expected {expected_type.value}, got {self.locals[arg.id].value}"
                    )
            elif arg_type != expected_type:
                raise MagicTypeError(
                    f"argument type mismatch for fn call: "
                    f"expected {expected_type.value}, got {arg_type.value}"
                )
        return self._annotation_to_magic_type(resolved.return_type)

    def _class_field_annotations(self) -> dict[str, list[tuple[str, TypeAnnotation]]]:
        from magic.inheritance import flatten_fields

        result: dict[str, list[tuple[str, TypeAnnotation]]] = {}
        for class_name, class_def in self.class_defs.items():
            if class_def.type_params:
                continue
            try:
                field_order = flatten_fields(class_def, self.class_defs)
            except Exception:
                continue
            result[class_name] = [(name, ann) for name, ann, _borrow in field_order]
        return result

    def _class_field_not_send(self) -> dict[str, set[str]]:
        from magic.inheritance import flatten_fields

        blocked = {}
        for cls in self.class_defs.values():
            if cls.type_params:
                continue
            names = set(cls.field_not_send)
            info = self.classes.get(cls.name)
            fields = cls.fields
            if info is not None:
                for base in info.resolution_order[1:]:
                    names.update(self.class_defs[base].field_not_send)
                fields = flatten_fields(cls, self.class_defs)
            names.update(
                name for name, _ann, borrow in fields
                if borrow in {"ref", "mut"}
            )
            if names:
                blocked[cls.name] = names
        return blocked

    def _expr_type_annotation(self, expr: Expr) -> TypeAnnotation | None:
        if isinstance(expr, Name):
            return self.var_annotations.get(expr.id) or self.list_type_annotations.get(expr.id)
        return None

    def _callable_send_error(self, expr: Expr | None) -> str | None:
        unknown = "cannot prove that the function value's captures are Send"
        if isinstance(expr, LambdaExpr):
            return expr.send_error
        if isinstance(expr, Name):
            if expr.id in self.locals:
                return self.fn_send_errors.get(expr.id, unknown)
            if self._function_name_for_value(expr.id) is not None:
                return None
        if isinstance(expr, Attribute) and isinstance(expr.obj, Name) and expr.obj.id in self.modules:
            return None
        if isinstance(expr, IfExpr):
            return self._callable_send_error(expr.body) or self._callable_send_error(expr.orelse)
        return unknown

    def _record_callable_send(self, name: str, expr: Expr | None) -> None:
        # A non-Send assignment taints the local even across control-flow joins.
        current = self.fn_send_errors.get(name)
        self.fn_send_errors[name] = current or self._callable_send_error(expr)

    def _require_send(self, expr: Expr, context: str) -> None:
        if self._resolve_fn_value_type(expr) is not None:
            error = self._callable_send_error(expr)
            if error is not None:
                raise MagicTypeError(f"{error} ({context})")
            return
        ann = self._expr_type_annotation(expr)
        if ann is None and isinstance(expr, Name) and expr.id in self.instance_classes:
            ann = TypeParam(self.instance_classes[expr.id])
        if ann is None:
            return
        self._require_send_annotation(ann, context, name=expr.id if isinstance(expr, Name) else None)

    def _require_send_annotation(self, ann: TypeAnnotation, context: str, *, name: str | None = None) -> None:
        resolved = self._resolve_annotation(ann)
        if isinstance(resolved, TypeParam) and resolved.name in self.unsafe_send_types:
            return
        if name in self.unsafe_send_types:
            return
        if isinstance(resolved, RcType):
            raise MagicTypeError(
                f"Rc[{rc_inner_class_name(resolved) or '?'}] cannot be sent across threads ({context})"
            )
        if isinstance(resolved, WeakType):
            raise MagicTypeError(f"weak[...] cannot be sent across threads ({context})")
        if not is_send_annotation(
            resolved,
            class_field_annotations=self._class_field_annotations(),
            class_field_not_send=self._class_field_not_send(),
            type_aliases=self.type_aliases,
        ):
            raise MagicTypeError(f"type is not Send ({context})")

    def _check_call_argument(
        self,
        arg: Expr,
        expected: MagicType,
        expected_ann: TypeAnnotation | None,
    ) -> None:
        arg_type = self._check_expr(arg)
        self._check_collection_argument(arg, arg_type, expected_ann)
        if isinstance(expected_ann, FnType):
            if not self._assign_compatible(expected_ann, arg_type, arg):
                raise MagicTypeError(
                    f"argument type mismatch: expected fn type, got {arg_type.value}"
                )
            return
        if isinstance(expected_ann, TypeParam) and expected_ann.name.startswith("__dyn_"):
            trait_name = self._dyn_trait_name(expected_ann.name)
            if trait_name is None or not self._can_coerce_to_dyn(trait_name, arg, arg_type):
                raise MagicTypeError(
                    f"argument type mismatch: expected dyn {trait_name}, got {arg_type.value}"
                )
            return
        if arg_type != expected:
            raise MagicTypeError(
                f"argument type mismatch: expected {expected.value}, got {arg_type.value}"
            )

    def _field_list_element(self, annotation: TypeAnnotation) -> MagicType | None:
        if isinstance(annotation, ListType):
            return list_element_type(annotation)
        return None

    def _list_literal_matches(self, expected: ListType, literal: ListLiteral) -> bool:
        if not literal.elements:
            return True
        inner = expected.element
        if isinstance(inner, ListType):
            for element in literal.elements:
                if isinstance(element, ListLiteral):
                    if not self._list_literal_matches(inner, element):
                        return False
                elif isinstance(element, Name):
                    if self._list_element_for_var(element.id) != list_element_type(inner):
                        return False
                    inner_class = list_element_class_name(inner)
                    if inner_class is not None and self.list_element_classes.get(element.id) != inner_class:
                        return False
                else:
                    return False
            return True
        expected_elem = list_element_type(expected)
        expected_class = list_element_class_name(expected)
        if isinstance(expected.element, FnType):
            for element in literal.elements:
                el_type = self._check_expr(element)
                if el_type != MagicType.FN:
                    return False
                actual_fn = self._resolve_fn_value_type(element)
                if actual_fn is None:
                    return False
                if not fn_types_compatible(expected.element, actual_fn):
                    return False
            return True
        for element in literal.elements:
            el_type = self._check_expr(element)
            if expected_class is not None:
                if el_type != MagicType.CLASS:
                    return False
                if isinstance(element, Call) and element.func != expected_class:
                    return False
            elif el_type != expected_elem:
                return False
        return True

    def _call_target_name(self, expr: Call | MethodCall) -> str | None:
        if isinstance(expr, Call):
            return expr.func
        if isinstance(expr.obj, Name) and expr.obj.id in self.modules:
            module_name = self.modules[expr.obj.id]
            return module_symbol_name(module_name, expr.method)
        return None

    def _expr_class_name(self, expr: Expr) -> str | None:
        if isinstance(expr, Call):
            if expr.func in self.classes:
                return expr.func
            return self.instance_classes.get(expr.func)
        if isinstance(expr, Name):
            return self.instance_classes.get(expr.id)
        return None

    def _collection_annotation_name(self, annotation: TypeAnnotation | None) -> str | None:
        if annotation is not None:
            resolved = self._resolve_annotation(annotation)
            if isinstance(resolved, TypeParam) and resolved.name.startswith(
                ("collections__HashMap__", "collections__Set__")
            ):
                return resolved.name
        return None

    def _collection_expr_class(self, expr: Expr) -> str | None:
        if isinstance(expr, GenericInstantiate):
            return expr.name if expr.name in self.classes else self._function_return_class_name(expr.name)
        if isinstance(expr, Call):
            target = self.imported_names.get(expr.func, expr.func)
            return self._expr_class_name(expr) or self._function_return_class_name(target)
        if isinstance(expr, Attribute):
            _, class_name = self._check_attribute_target(expr)
            return class_name
        if isinstance(expr, MethodCall):
            target = self._call_target_name(expr)
            if target is not None:
                return target if target in self.classes else self._function_return_class_name(target)
            _, class_name = self._check_attribute_target(expr.obj)
            if class_name is not None:
                field = self.classes[class_name].fields.get(expr.method)
                if isinstance(field, FnType):
                    return self._collection_annotation_name(field.return_type)
                owner = self._resolve_method_class(class_name, expr.method)
                member = next(method for method in self.class_defs[owner].methods if method.name == expr.method)
                if not member.is_async:
                    return self._collection_annotation_name(member.return_type)
        if isinstance(expr, IfExpr):
            body_class = self._collection_expr_class(expr.body)
            return body_class if body_class == self._collection_expr_class(expr.orelse) else None
        return self._expr_class_name(expr)

    def _check_collection_argument(
        self, arg: Expr, actual: MagicType, expected: TypeAnnotation | None
    ) -> None:
        name = self._collection_annotation_name(expected)
        if name is not None and (actual != MagicType.CLASS or self._collection_expr_class(arg) != name):
            raise MagicTypeError(f"argument type mismatch: expected {name}")

    def _dyn_trait_name(self, dyn_class: str) -> str | None:
        prefix = "__dyn_"
        if dyn_class.startswith(prefix):
            return dyn_class[len(prefix) :]
        return None

    def _can_coerce_to_dyn(self, trait_name: str, value_expr: Expr, actual: MagicType) -> bool:
        if actual != MagicType.CLASS or self.program is None:
            return False
        value_class = self._expr_class_name(value_expr)
        if value_class is None:
            return False
        return value_class in self.program.dyn_impl_map.get(trait_name, [])

    def _payload_compatible(self, expected: TypeAnnotation, value_expr: Expr) -> bool:
        """Check an ADT payload argument, recursing for a nested ADT payload."""
        resolved = self._resolve_annotation(expected)
        return self._assign_compatible(resolved, self._check_expr(value_expr), value_expr)

    def _assign_compatible(
        self,
        expected: TypeAnnotation,
        actual: MagicType,
        value_expr: Expr,
    ) -> bool:
        expected = self._resolve_trait_assoc_type(expected)
        if isinstance(expected, TypeParam) and expected.name.startswith("__dyn_"):
            trait_name = self._dyn_trait_name(expected.name)
            if trait_name is None:
                return False
            return self._can_coerce_to_dyn(trait_name, value_expr, actual)
        if isinstance(expected, ListType):
            if actual != MagicType.LIST:
                return False
            expected_elem = list_element_type(expected)
            expected_class = list_element_class_name(expected)
            if isinstance(value_expr, ListLiteral):
                return self._list_literal_matches(expected, value_expr)
            if isinstance(value_expr, ListComp):
                if value_expr.element_type is None:
                    self._check_list_comp(value_expr)
                return self._list_types_compatible(expected, value_expr.element_type)
            if isinstance(value_expr, Call) and value_expr.func in BUILTIN_LIST_RETURN_ELEMENTS:
                return self._list_types_compatible(
                    expected,
                    BUILTIN_LIST_RETURN_ELEMENTS[value_expr.func],
                )
            call_target = self._call_target_name(value_expr) if isinstance(value_expr, (Call, MethodCall)) else None
            if call_target is not None:
                ret_ann = self.function_return_annotations.get(call_target)
                if isinstance(ret_ann, ListType):
                    return self._list_types_compatible(expected, ret_ann)
            if isinstance(value_expr, Call):
                return_list = self._function_return_list_type(value_expr.func)
                if return_list is not None:
                    return self._list_types_compatible(expected, return_list)
            if isinstance(value_expr, MethodCall):
                if isinstance(value_expr.obj, Name) and value_expr.obj.id in self.modules:
                    module_name = self.modules[value_expr.obj.id]
                    func_name = module_symbol_name(module_name, value_expr.method)
                    return_list = self._function_return_list_type(func_name)
                    if return_list is not None:
                        return self._list_types_compatible(expected, return_list)
            if isinstance(value_expr, Name):
                if self._list_element_for_var(value_expr.id) != expected_elem:
                    return False
                if expected_class is not None:
                    return self.list_element_classes.get(value_expr.id) == expected_class
                return True
            if isinstance(value_expr, Subscript):
                actual_ann = self._list_annotation_for_subscript(value_expr)
                if actual_ann is None:
                    return False
                return self._list_types_compatible(expected, actual_ann)
            return expected_elem == MagicType.INT
        if isinstance(expected, RcType):
            if actual != MagicType.CLASS:
                return False
            expected_class = rc_inner_class_name(expected)
            if expected_class is None:
                return False
            if isinstance(value_expr, Call) and value_expr.func == expected_class:
                return True
            if isinstance(value_expr, Call) and value_expr.func == "__rc_upgrade":
                if len(value_expr.args) != 1 or not isinstance(value_expr.args[0], Name):
                    return False
                weak_ann = self.var_annotations.get(value_expr.args[0].id)
                return isinstance(weak_ann, WeakType) and weak_matches_rc(weak_ann, expected)
            if isinstance(value_expr, Name):
                src_ann = self.var_annotations.get(value_expr.id)
                return isinstance(src_ann, RcType) and rc_types_compatible(expected, src_ann)
            return False
        if isinstance(expected, ArcType):
            if actual != MagicType.CLASS:
                return False
            expected_class = arc_inner_class_name(expected)
            if expected_class is None:
                return False
            if not is_send_annotation(
                expected,
                class_field_annotations=self._class_field_annotations(),
                class_field_not_send=self._class_field_not_send(),
                type_aliases=self.type_aliases,
            ):
                return False
            if isinstance(value_expr, Call) and value_expr.func == expected_class:
                return True
            if isinstance(value_expr, Name):
                src_ann = self.var_annotations.get(value_expr.id)
                return isinstance(src_ann, ArcType) and arc_types_compatible(expected, src_ann)
            return False
        if isinstance(expected, WeakType):
            if actual != MagicType.CLASS:
                return False
            if isinstance(value_expr, Name):
                src_ann = self.var_annotations.get(value_expr.id)
                return isinstance(src_ann, RcType) and weak_matches_rc(expected, src_ann)
            return False
        if isinstance(expected, FnType):
            if actual != MagicType.FN:
                return False
            actual_fn = self._resolve_fn_value_type(value_expr)
            if actual_fn is None:
                return False
            resolved_expected = self._resolve_annotation(expected)
            if not isinstance(resolved_expected, FnType):
                return False
            return fn_types_compatible(resolved_expected, actual_fn)
        if isinstance(expected, EnumType) or (
            isinstance(expected, TypeParam) and expected.name.startswith("__enum_")
        ):
            if actual != MagicType.ENUM:
                return False
            expected_enum = (
                expected
                if isinstance(expected, EnumType)
                else self.enum_types.get(expected.name[len("__enum_") :])
            )
            if expected_enum is None:
                return False
            if isinstance(value_expr, Attribute) and isinstance(value_expr.obj, Name):
                src_enum = self._enum_type_for_name(value_expr.obj.id)
                return src_enum is not None and src_enum.name == expected_enum.name
            if isinstance(value_expr, Call) and isinstance(value_expr.func, Attribute):
                obj = value_expr.func.obj
                if isinstance(obj, Name):
                    src_enum = self._enum_type_for_name(obj.id)
                    return src_enum is not None and src_enum.name == expected_enum.name
            if isinstance(value_expr, MethodCall) and isinstance(value_expr.obj, Name):
                src_enum = self._enum_type_for_name(value_expr.obj.id)
                return src_enum is not None and src_enum.name == expected_enum.name
            if isinstance(value_expr, Name):
                src_ann = self.var_annotations.get(value_expr.id)
                if isinstance(src_ann, EnumType):
                    return src_ann.name == expected_enum.name
            return False
        if isinstance(expected, OptionType):
            if actual != MagicType.OPTION:
                return False
            if isinstance(value_expr, Call) and value_expr.func == "None":
                return len(value_expr.args) == 0
            if isinstance(value_expr, Call) and value_expr.func == "Some":
                if len(value_expr.args) != 1:
                    return False
                return self._payload_compatible(expected.inner, value_expr.args[0])
            if isinstance(value_expr, Name):
                src_ann = self.var_annotations.get(value_expr.id)
                return isinstance(src_ann, OptionType) and option_types_compatible(
                    expected, src_ann
                )
            if isinstance(value_expr, Await) and isinstance(value_expr.value, Call):
                if value_expr.value.func in self.async_functions:
                    ret_ann = self.function_return_annotations.get(value_expr.value.func)
                    if isinstance(ret_ann, OptionType):
                        return option_types_compatible(
                            expected, self._resolve_annotation(ret_ann)
                        )
            if isinstance(value_expr, Call):
                ret_ann = self.function_return_annotations.get(value_expr.func)
                if ret_ann is None:
                    try:
                        _, target = self._resolve_callable(value_expr.func)
                        ret_ann = self.function_return_annotations.get(target)
                    except MagicTypeError:
                        ret_ann = None
                if isinstance(ret_ann, OptionType):
                    return option_types_compatible(
                        expected, self._resolve_annotation(ret_ann)
                    )
            return False
        if isinstance(expected, ResultType):
            if actual != MagicType.RESULT:
                return False
            if isinstance(value_expr, Call) and value_expr.func == "Ok":
                if len(value_expr.args) != 1:
                    return False
                return self._payload_compatible(expected.ok_type, value_expr.args[0])
            if isinstance(value_expr, Call) and value_expr.func == "Err":
                if len(value_expr.args) != 1:
                    return False
                return self._payload_compatible(expected.err_type, value_expr.args[0])
            if isinstance(value_expr, Name):
                src_ann = self.var_annotations.get(value_expr.id)
                return isinstance(src_ann, ResultType) and result_types_compatible(
                    expected, src_ann
                )
            if isinstance(value_expr, Await) and isinstance(value_expr.value, Call):
                if value_expr.value.func in self.async_functions:
                    ret_ann = self.function_return_annotations.get(value_expr.value.func)
                    if isinstance(ret_ann, ResultType):
                        return result_types_compatible(
                            expected, self._resolve_annotation(ret_ann)
                        )
            call_target = value_expr.func if isinstance(value_expr, Call) else None
            if call_target is not None:
                ret_ann = self.function_return_annotations.get(call_target)
                if ret_ann is None:
                    try:
                        _, target = self._resolve_callable(call_target)
                        ret_ann = self.function_return_annotations.get(target)
                    except MagicTypeError:
                        ret_ann = None
                if isinstance(ret_ann, ResultType):
                    return result_types_compatible(
                        expected, self._resolve_annotation(ret_ann)
                    )
            return False
        if isinstance(expected, TupleType):
            if actual != MagicType.TUPLE:
                return False
            if isinstance(value_expr, TupleExpr):
                if len(value_expr.elements) != len(expected.elements):
                    return False
                for element_expr, element_ann in zip(
                    value_expr.elements, expected.elements, strict=True
                ):
                    element_type = self._check_expr(element_expr)
                    resolved = self._resolve_annotation(element_ann)
                    if isinstance(resolved, MagicType):
                        if element_type != resolved:
                            return False
                    elif isinstance(resolved, TupleType):
                        if element_type != MagicType.TUPLE:
                            return False
                    else:
                        return False
                return True
            if isinstance(value_expr, Name):
                src_ann = self.var_annotations.get(value_expr.id)
                return isinstance(src_ann, TupleType) and tuple_types_compatible(
                    expected, src_ann
                )
            if isinstance(value_expr, Call):
                ret_ann = self.function_return_annotations.get(value_expr.func)
                if ret_ann is None:
                    try:
                        _, target = self._resolve_callable(value_expr.func)
                        ret_ann = self.function_return_annotations.get(target)
                    except MagicTypeError:
                        ret_ann = None
                if isinstance(ret_ann, TupleType):
                    return tuple_types_compatible(
                        expected, self._resolve_annotation(ret_ann)
                    )
            return False
        if isinstance(expected, TypeParam):
            if expected.name in self.type_aliases:
                return self._assign_compatible(
                    self._resolve_annotation(expected),
                    actual,
                    value_expr,
                )
            collection_name = self._collection_annotation_name(expected)
            if collection_name is not None:
                return actual == MagicType.CLASS and self._collection_expr_class(value_expr) == collection_name
            return actual == MagicType.CLASS
        if isinstance(expected, MagicType):
            if expected == MagicType.TYPE:
                return actual == MagicType.TYPE
            if expected == MagicType.FN and actual == MagicType.FN:
                if isinstance(value_expr, Call):
                    ret_ann = self.function_return_annotations.get(value_expr.func)
                    if isinstance(ret_ann, FnType):
                        resolved_ret = self._resolve_annotation(ret_ann)
                        if isinstance(resolved_ret, FnType):
                            return True
                return True
            return actual == expected
        resolved = self._resolve_annotation(expected)
        if isinstance(resolved, MagicType) and resolved == MagicType.TYPE:
            return actual == MagicType.TYPE
        if isinstance(resolved, MagicType):
            return actual == resolved
        return actual == self._annotation_to_magic_type(resolved)

    def _record_list_element_type(self, name: str, element: MagicType) -> None:
        if name in self.list_element_types and self.list_element_types[name] != element:
            raise MagicTypeError(
                f"list {name} element type mismatch: "
                f"{self.list_element_types[name].value} vs {element.value}"
            )
        self.list_element_types[name] = element

    def _record_list_element_class(self, name: str, class_name: str) -> None:
        if name in self.list_element_classes and self.list_element_classes[name] != class_name:
            raise MagicTypeError(
                f"list {name} element class mismatch: "
                f"{self.list_element_classes[name]} vs {class_name}"
            )
        self.list_element_classes[name] = class_name

    def _record_list_type_annotation(self, name: str, annotation: ListType) -> None:
        self.list_type_annotations[name] = annotation
        self._record_list_element_type(name, list_element_type(annotation))
        class_name = list_element_class_name(annotation)
        if class_name is not None:
            self._record_list_element_class(name, class_name)

    def _list_annotation_for_expr(self, expr: Expr) -> ListType | None:
        if isinstance(expr, Name):
            return self.list_type_annotations.get(expr.id)
        if isinstance(expr, Attribute):
            obj_type, class_name = self._check_attribute_target(expr.obj)
            if obj_type != MagicType.CLASS or class_name is None:
                return None
            field_ann = self.classes[class_name].fields.get(expr.attr)
            if isinstance(field_ann, ListType):
                return field_ann
        return None

    def _list_annotation_for_subscript(self, expr: Subscript) -> ListType | None:
        src_ann = self._list_annotation_for_expr(expr.value)
        if src_ann is None:
            return None
        inner = src_ann.element
        if isinstance(inner, ListType):
            return inner
        if isinstance(inner, FnType):
            return ListType(element=inner)
        if isinstance(inner, MagicType):
            return ListType(
                element=inner,
                element_class=src_ann.element_class if inner == MagicType.CLASS else None,
            )
        return None

    def _list_types_compatible(self, expected: ListType, actual: ListType) -> bool:
        if list_element_type(expected) != list_element_type(actual):
            return False
        expected_class = list_element_class_name(expected)
        actual_class = list_element_class_name(actual)
        if expected_class is not None or actual_class is not None:
            return expected_class == actual_class
        return True

    def _list_element_for_var(self, name: str) -> MagicType:
        if name not in self.list_element_types:
            return MagicType.INT
        return self.list_element_types[name]

    def _check_list_literal(self, expr: ListLiteral) -> MagicType:
        if not expr.elements:
            return MagicType.LIST
        element_type = self._check_expr(expr.elements[0])
        for element in expr.elements[1:]:
            other = self._check_expr(element)
            if other != element_type:
                raise MagicTypeError("list literal elements must have the same type")
        return MagicType.LIST

    def _list_literal_element_type(self, expr: ListLiteral) -> MagicType:
        if not expr.elements:
            return MagicType.INT
        return self._check_expr(expr.elements[0])

    def _ensure_class_instantiated(self, class_def: ClassDef) -> str:
        if class_def.name in self.classes:
            return class_def.name
        assert self.program is not None
        self.monomorphizations += 1
        self.program.classes.append(class_def)
        self.class_defs[class_def.name] = class_def
        if class_def.base_classes and not all(base in self.classes for base in class_def.base_classes):
            pending = [class_def]
            while pending:
                progress = False
                for pending_def in list(pending):
                    if all(base in self.classes for base in pending_def.base_classes):
                        self._register_class(pending_def)
                        pending.remove(pending_def)
                        progress = True
                if not progress:
                    raise MagicTypeError(
                        f"undefined or cyclic base class(es) for {class_def.name}"
                    )
        else:
            self._register_class(class_def)
        saved_locals = dict(self.locals)
        saved_instances = dict(self.instance_classes)
        saved_class = self.current_class
        saved_func = self.current_function
        for method in class_def.methods:
            self._check_function(method, class_def.name)
        self.locals = saved_locals
        self.instance_classes = saved_instances
        self.current_class = saved_class
        self.current_function = saved_func
        return class_def.name

    def _ensure_function_instantiated(self, function: FunctionDef) -> str:
        if function.name in self.functions:
            return function.name
        assert self.program is not None
        self.monomorphizations += 1
        self.program.functions.append(function)
        self._register_function(function)
        saved_locals = dict(self.locals)
        saved_instances = dict(self.instance_classes)
        saved_class = self.current_class
        saved_func = self.current_function
        saved_bounds = dict(self.current_type_param_bounds)
        self.current_type_param_bounds = dict(function.type_param_bounds)
        self._check_function(function, None)
        self.locals = saved_locals
        self.instance_classes = saved_instances
        self.current_class = saved_class
        self.current_function = saved_func
        self.current_type_param_bounds = saved_bounds
        return function.name

    def _list_element_type_for_arg(self, arg: Expr) -> MagicType | None:
        if isinstance(arg, Name):
            elem = self.list_element_types.get(arg.id)
            if elem is not None:
                return elem
        ann = self._list_annotation_for_expr(arg)
        if ann is not None:
            return list_element_type(ann)
        return None

    def _list_elements_for_args(self, args: list[Expr]) -> list[MagicType | None]:
        return [self._list_element_type_for_arg(arg) for arg in args]

    @staticmethod
    def _specialize_collection(
        template: ClassDef, annotations: list[TypeAnnotation], class_defs: dict[str, ClassDef]
    ) -> ClassDef:
        if len(template.type_params) != len(annotations):
            raise MagicTypeError("type argument count mismatch")
        try:
            type_args = [type_arg_to_magic_type(arg) for arg in annotations]
        except ValueError:
            type_args = []
        if not type_args or any(arg not in BUILTIN_HASH_EQ_TYPES for arg in type_args):
            name = template.name.rsplit("__", 1)[-1]
            raise MagicTypeError(f"{name} type arguments must be built-in hash/equality types")
        impl_name = resolve_collection_impl(template.name, type_args)
        if impl_name is not None:
            impl_template = class_defs.get(module_symbol_name("collections", impl_name))
            if impl_template is not None:
                return instantiate_class(template, type_args, impl_template=impl_template)
        return synthesize_generic_map_class(template.name, annotations)

    def _specialize_collection_annotations(self, program: Program) -> None:
        # Signatures and fields may use a specialization before its first
        # constructor call. Lower them all before registering any class.
        templates = {"collections__HashMap", "collections__Set"}
        class_defs = {item.name: item for item in program.classes}
        aliases = {item.name: item.target for item in program.type_aliases}
        names: dict[str, str] = {}
        modules: dict[str, str] = {}
        for imp in program.imports:
            if imp.names is None and not imp.star:
                modules[imp.alias or imp.module] = imp.module
            elif imp.module == "collections":
                for name, alias in imp.names or ():
                    names[alias or name] = module_symbol_name(imp.module, name)
                if imp.star:
                    names.update({name: module_symbol_name(imp.module, name) for name in ("HashMap", "Set")})

        specialized: dict[str, ClassDef] = {}

        def specialize(annotation: GenericClassType) -> TypeParam:
            name = names.get(annotation.name, annotation.name)
            alias, sep, member = name.partition("__")
            if sep and alias in modules:
                name = module_symbol_name(modules[alias], member)
            template = class_defs.get(name)
            if name not in templates or template is None or not template.type_params:
                raise MagicTypeError(f"unsupported generic class annotation: {annotation.name}")
            args = [resolve_type_annotation(arg, type_aliases=aliases) for arg in annotation.type_args]
            class_def = self._specialize_collection(template, args, class_defs)
            specialized[class_def.name] = class_def
            return TypeParam(class_def.name)

        lower_generic_class_annotations(program, specialize)
        program.classes[:0] = specialized.values()
        self.monomorphizations += len(specialized)

    def _class_name_for_type_arg(self, arg: Expr) -> str | None:
        if isinstance(arg, Name):
            if arg.id in self.instance_classes:
                return self.instance_classes[arg.id]
            ann = self.var_annotations.get(arg.id)
            if isinstance(ann, TypeParam) and ann.name in self.class_defs:
                return ann.name
        return None

    def _instantiate_generic_with_type_args(
        self,
        name: str,
        type_args: list[MagicType],
        args: list[Expr],
        *,
        expr: Call | GenericInstantiate,
    ) -> tuple[str, str]:
        if name in self.generic_functions:
            template = self.generic_functions[name]
            if len(template.type_params) != len(type_args):
                raise MagicTypeError("type argument count mismatch")
            class_names = [self._class_name_for_type_arg(arg) for arg in args] if args else [None] * len(type_args)
            self._check_type_param_bounds(template, type_args, class_names=class_names)
            specialized = instantiate_function(
                template,
                type_args,
                class_names=class_names,
                trait_assoc_defs=self.trait_assoc_defs,
                trait_assoc_impls=self.trait_assoc_impls,
            )
            mangled = self._ensure_function_instantiated(specialized)
            if isinstance(expr, Call):
                expr.func = mangled
            else:
                expr.name = mangled  # type: ignore[attr-defined]
            return "function", mangled
        if name in self.generic_classes:
            template = self.generic_classes[name]
            if len(template.type_params) != len(type_args):
                raise MagicTypeError("type argument count mismatch")
            if name in {"collections__HashMap", "collections__Set"}:
                class_name = generic_map_class_name(name, list(type_args))
                specialized = self.class_defs.get(class_name)
                if specialized is None:
                    specialized = self._specialize_collection(template, list(type_args), self.class_defs)
            else:
                specialized = instantiate_class(template, type_args)
            mangled = self._ensure_class_instantiated(specialized)
            if isinstance(expr, Call):
                expr.func = mangled
            else:
                expr.name = mangled  # type: ignore[attr-defined]
            return "class", mangled
        raise MagicTypeError(f"undefined generic: {name}")

    def _instantiate_generic_call(self, expr: Call) -> tuple[str, str]:
        if expr.func in self.generic_functions:
            template = self.generic_functions[expr.func]
            arg_types = [self._check_expr(arg) for arg in expr.args]
            try:
                type_args = infer_type_args_from_call(
                    template,
                    arg_types,
                    list_elements=self._list_elements_for_args(expr.args),
                )
            except ValueError as exc:
                raise MagicTypeError(str(exc)) from exc
            return self._instantiate_generic_with_type_args(
                expr.func,
                type_args,
                expr.args,
                expr=expr,
            )
        if expr.func in self.generic_classes:
            template = self.generic_classes[expr.func]
            arg_types = [self._check_expr(arg) for arg in expr.args]
            try:
                type_args = infer_type_args_from_class_init(
                    template,
                    arg_types,
                    list_elements=self._list_elements_for_args(expr.args),
                )
            except ValueError as exc:
                raise MagicTypeError(str(exc)) from exc
            return self._instantiate_generic_with_type_args(
                expr.func,
                type_args,
                expr.args,
                expr=expr,
            )
        return self._resolve_callable(expr.func)

    def _instantiate_generic_explicit(self, expr: GenericInstantiate) -> tuple[str, str]:
        base_name = expr.name
        if base_name in self.classes and self._collection_annotation_name(TypeParam(base_name)):
            return "class", base_name
        if base_name in self.imported_names:
            base_name = self.imported_names[base_name]
        prefix, sep, member = base_name.partition("__")
        if sep and prefix in self.modules:
            base_name = module_symbol_name(self.modules[prefix], member)
        if base_name not in self.generic_functions and base_name not in self.generic_classes:
            if expr.name in self.generic_functions or expr.name in self.generic_classes:
                base_name = expr.name
            else:
                raise MagicTypeError(f"undefined generic: {expr.name}")
        annotations = [self._resolve_annotation(arg) for arg in expr.type_args]
        try:
            type_args = [type_arg_to_magic_type(arg) for arg in annotations]
        except ValueError as exc:
            if base_name in {"collections__HashMap", "collections__Set"}:
                name = base_name.rsplit("__", 1)[-1]
                raise MagicTypeError(f"{name} type arguments must be built-in hash/equality types") from exc
            raise MagicTypeError(str(exc)) from exc
        for arg in expr.args:
            self._check_expr(arg)
        return self._instantiate_generic_with_type_args(
            base_name,
            type_args,
            expr.args,
            expr=expr,
        )


    def _is_exception_class(self, name: str) -> bool:
        return name in self.classes or name in self.generic_classes

    def _register_import(self, import_stmt: Import) -> None:
        alias = import_stmt.alias or import_stmt.module
        if alias in self.modules:
            raise MagicTypeError(f"module alias already defined: {alias}")
        self.modules[alias] = import_stmt.module

    def _register_import_from(self, import_stmt: Import) -> None:
        module = import_stmt.module
        if import_stmt.star:
            prefix = f"{module}__"
            for name in list(self.functions):
                if name.startswith(prefix):
                    if name in self.private_functions:
                        continue
                    local = name[len(prefix) :]
                    self._bind_import_name(local, name)
            for name in [*self.classes, *self.generic_classes]:
                if name.startswith(prefix):
                    local = name[len(prefix) :]
                    self._bind_import_name(local, name)
            return
        for name, alias in import_stmt.names or []:
            local = alias or name
            mangled = module_symbol_name(module, name)
            if mangled in self.private_functions:
                raise MagicTypeError(f"cannot import private symbol: {name}")
            if (
                mangled not in self.functions
                and mangled not in self.classes
                and mangled not in self.generic_classes
            ):
                raise MagicTypeError(f"module {module} has no export: {name}")
            self._bind_import_name(local, mangled)

    def _bind_import_name(self, local: str, mangled: str) -> None:
        if local in self.imported_names:
            raise MagicTypeError(f"import name already defined: {local}")
        if local in self.modules:
            raise MagicTypeError(f"import name conflicts with module alias: {local}")
        if local in self.functions or local in self.classes:
            raise MagicTypeError(f"import name conflicts with existing symbol: {local}")
        self.imported_names[local] = mangled

    def _flatten_fields(self, class_def: ClassDef) -> list[tuple[str, MagicType]]:
        field_orders = {
            name: info.field_order for name, info in self.classes.items()
        }
        try:
            return flatten_fields(
                class_def,
                self.class_defs,
                field_orders=field_orders,
            )
        except MagicCompileError as exc:
            raise MagicTypeError(str(exc)) from exc

    def _register_class(self, class_def: ClassDef) -> None:
        if class_def.name in self.classes:
            raise MagicTypeError(f"class already defined: {class_def.name}")
        for base in class_def.base_classes:
            if base not in self.class_defs:
                raise MagicTypeError(f"undefined base class: {base}")

        try:
            resolution_order = compute_mro(class_def.name, self.class_defs)
        except MagicCompileError as exc:
            raise MagicTypeError(str(exc)) from exc

        field_order = self._flatten_fields(class_def)
        fields = {name: ann for name, ann, _borrow in field_order}
        methods: dict[str, FunctionSig] = {}
        for base_name in reversed(resolution_order[1:]):
            methods.update(self.classes[base_name].methods)
        for method in class_def.methods:
            methods[method.name] = self._function_sig(method, class_def.name)
            if method.is_async:
                task_class = async_task_class_name(
                    function_async_key(method, class_def.name)
                )
                self.async_task_result[task_class] = method.return_type or MagicType.INT
                methods[method.name] = FunctionSig(
                    params=methods[method.name].params,
                    param_annotations=methods[method.name].param_annotations,
                    return_type=MagicType.CLASS,
                )

        self.classes[class_def.name] = ClassInfo(
            name=class_def.name,
            base_classes=class_def.base_classes,
            resolution_order=resolution_order,
            fields=fields,
            methods=methods,
            field_order=field_order,
        )

    def _register_constant(self, const_decl: ConstDecl) -> None:
        if const_decl.name in self.constants:
            raise MagicTypeError(f"constant already defined: {const_decl.name}")
        if const_decl.name in self.functions or const_decl.name in self.classes:
            raise MagicTypeError(f"constant name conflicts with existing symbol: {const_decl.name}")
        resolved = self._resolve_annotation(const_decl.type)
        value_type = self._eval_const_expr(const_decl.value)
        ann_type = self._annotation_to_magic_type(resolved)
        if ann_type != value_type and not (ann_type == MagicType.INT and value_type == MagicType.BOOL):
            if isinstance(resolved, TupleType):
                if value_type != MagicType.TUPLE or not isinstance(const_decl.value, TupleExpr):
                    raise MagicTypeError(
                        f"constant {const_decl.name} type mismatch: expected tuple, got {value_type.value}"
                    )
            else:
                raise MagicTypeError(
                    f"constant {const_decl.name} type mismatch: expected {ann_type.value}, got {value_type.value}"
                )
        self.constants[const_decl.name] = resolved
        self.const_values[const_decl.name] = const_decl.value

    def _register_static(self, static_decl: StaticDecl) -> None:
        name = static_decl.name
        if name in self.constants or name in self.statics:
            raise MagicTypeError(
                f"global already defined: {name}",
                line=static_decl.line,
                col=static_decl.col,
            )
        if name in self.functions or name in self.classes:
            raise MagicTypeError(
                f"static name conflicts with existing symbol: {name}",
                line=static_decl.line,
                col=static_decl.col,
            )
        resolved = self._resolve_annotation(static_decl.type)
        declared = self._annotation_to_magic_type(resolved)
        value_type = self._eval_const_expr(static_decl.value)
        if declared != value_type and not (
            declared == MagicType.INT and value_type == MagicType.BOOL
        ):
            raise MagicTypeError(
                f"static {name} type mismatch: expected {declared.value}, "
                f"got {value_type.value}",
                line=static_decl.line,
                col=static_decl.col,
            )
        if static_decl.is_mut and not is_sync_annotation(
            resolved,
            class_field_annotations=self._class_field_annotations(),
            type_aliases=self.type_aliases,
            unsafe_sync_types=self.unsafe_sync_types,
        ):
            raise MagicTypeError(
                f"`static mut {name}` requires a Sync type; {declared.value} may not "
                "be shared across threads",
                line=static_decl.line,
                col=static_decl.col,
            )
        self.statics[name] = resolved
        if static_decl.is_mut:
            self.mutable_statics.add(name)
        else:
            # An immutable static reads exactly like a const, so it can also take
            # part in later constant expressions.
            self.constants[name] = resolved
            self.const_values[name] = static_decl.value

    def _require_unsafe_for_static(self, name: str, *, action: str, node: Expr) -> None:
        if name in self.mutable_statics and self.unsafe_depth <= 0:
            raise MagicTypeError(
                f"{action} `static mut {name}` requires an unsafe: block",
                line=node.line,
                col=node.col,
            )

    def _eval_const_expr(self, expr: Expr) -> MagicType:
        if isinstance(expr, Constant):
            if isinstance(expr.value, str):
                return MagicType.STR
            if isinstance(expr.value, bool):
                return MagicType.BOOL
            if isinstance(expr.value, float):
                from magic.numeric import infer_float_literal
                return infer_float_literal(expr.value)
            from magic.numeric import infer_int_literal
            return infer_int_literal(expr.value)
        if isinstance(expr, TupleExpr):
            for element in expr.elements:
                self._eval_const_expr(element)
            return MagicType.TUPLE
        if isinstance(expr, Name):
            if expr.id not in self.constants:
                raise MagicTypeError(f"constant expression references non-const: {expr.id}")
            return self._annotation_to_magic_type(self.constants[expr.id])
        if isinstance(expr, BinOp) and expr.op in {"+", "-", "*", "/"}:
            left = self._eval_const_expr(expr.left)
            right = self._eval_const_expr(expr.right)
            if not is_numeric_type(left) or left != right:
                raise MagicTypeError("const arithmetic requires same numeric types")
            return left
        raise MagicTypeError("constant value must be a compile-time expression")

    def _check_generic_template(self, function: FunctionDef) -> None:
        saved_bounds = dict(self.current_type_param_bounds)
        saved_type_params = set(self.current_type_params)
        saved_locals = dict(self.locals)
        saved_instances = dict(self.instance_classes)
        saved_vars = dict(self.var_annotations)
        self.current_type_param_bounds = dict(function.type_param_bounds)
        self.current_type_params = set(function.type_params)
        for param_name in function.type_params:
            self.locals[param_name] = MagicType.CLASS
        try:
            for param in function.params:
                if param.type is not None:
                    self._resolve_trait_assoc_type(self._resolve_annotation(param.type))
            if function.return_type is not None:
                self._resolve_trait_assoc_type(self._resolve_annotation(function.return_type))
            for stmt in function.body:
                if isinstance(stmt, AnnAssign):
                    self._resolve_trait_assoc_type(self._resolve_annotation(stmt.type))
        finally:
            self.current_type_param_bounds = saved_bounds
            self.current_type_params = saved_type_params
            self.locals = saved_locals
            self.instance_classes = saved_instances
            self.var_annotations = saved_vars

    def _blanket_method_bound_error(self, class_name: str, method_name: str) -> str | None:
        if self.program is None:
            return None
        for template in self.program.blanket_impl_templates:
            if not any(method.name == method_name for method in template.methods):
                continue
            if (template.trait_name, class_name) in self.trait_impls:
                continue
            if blanket_applies_to_class(
                template,
                class_name,
                program=self.program,
                trait_impls=self.trait_impls,
            ):
                continue
            bounds = template.type_param_bounds.get(template.class_name, ())
            if bounds:
                bound_text = ", ".join(bounds)
                return (
                    f"type `{class_name}` does not satisfy blanket impl bounds "
                    f"for `{template.trait_name}` ({bound_text})"
                )
        return None

    def _register_function(self, function: FunctionDef) -> None:
        if function.type_params:
            if function.name in self.generic_functions:
                raise MagicTypeError(f"function already defined: {function.name}")
            self.generic_functions[function.name] = function
            self._check_generic_template(function)
            return
        if function.name in self.functions:
            raise MagicTypeError(f"function already defined: {function.name}")
        sig = self._function_sig(function, None)
        if function.is_async:
            self.async_functions.add(function.name)
            task_class = async_task_class_name(function_async_key(function, None))
            self.async_task_result[task_class] = function.return_type or MagicType.INT
            sig = FunctionSig(
                params=sig.params,
                param_annotations=sig.param_annotations,
                return_type=MagicType.CLASS,
            )
        self.functions[function.name] = sig
        self.function_return_annotations[function.name] = function.return_type
        self.function_fn_types[function.name] = function_def_to_fn_type(function)
        if function.is_private:
            self.private_functions.add(function.name)

    def _function_sig(self, function: FunctionDef, class_name: str | None) -> FunctionSig:
        params: list[MagicType] = []
        param_annotations: list[TypeAnnotation | None] = []
        param_items = list(function.params)
        if class_name is not None:
            params.append(MagicType.CLASS)
            param_annotations.append(None)
            if param_items and param_items[0].name == "self":
                param_items = param_items[1:]
        saved_instances = dict(self.instance_classes)
        saved_class = self.current_class
        if class_name is not None:
            self.instance_classes["self"] = class_name
            self.current_class = class_name
        for param in param_items:
            self._register_param_instance_class(param)
        try:
            for param in param_items:
                default_param = MagicType.CLASS if function.is_async else MagicType.INT
                params.append(self._annotation_to_magic_type(param.type or default_param))
                param_annotations.append(param.type)
            return_type = self._annotation_to_magic_type(function.return_type or MagicType.INT)
        finally:
            self.instance_classes = saved_instances
            self.current_class = saved_class
        if class_name is not None and function.name == "__init__":
            return_type = MagicType.VOID
        return FunctionSig(
            params=params,
            param_annotations=param_annotations,
            return_type=return_type,
        )

    def _resolve_method_class(self, class_name: str, method_name: str) -> str:
        class_info = self.classes[class_name]
        for current in class_info.resolution_order:
            class_def = self.class_defs[current]
            if any(method.name == method_name for method in class_def.methods):
                return current
        blanket_error = self._blanket_method_bound_error(class_name, method_name)
        if blanket_error is not None:
            raise MagicTypeError(blanket_error)
        raise MagicTypeError(f"undefined method: {class_name}.{method_name}")

    def _resolve_init_class(self, class_name: str) -> str:
        class_info = self.classes[class_name]
        for current in class_info.resolution_order:
            class_def = self.class_defs[current]
            if any(method.name == "__init__" for method in class_def.methods):
                return current
        raise MagicTypeError(f"class {class_name} has no __init__")

    def _resolve_super_method_class(self, class_name: str, method_name: str) -> str:
        past_current = False
        class_info = self.classes[class_name]
        for current in class_info.resolution_order:
            if not past_current:
                if current == class_name:
                    past_current = True
                continue
            class_def = self.class_defs[current]
            if any(method.name == method_name for method in class_def.methods):
                return current
        raise MagicTypeError(f"super(): parent has no method {method_name}")

    def _resolve_callable(self, name: str) -> tuple[str, str]:
        if name in self.imported_names:
            mangled = self.imported_names[name]
            if mangled in self.classes:
                return "class", mangled
            if mangled in self.functions:
                return "function", mangled
            raise MagicTypeError(f"undefined imported symbol: {name}")
        if name in self.generic_classes:
            return "generic_class", name
        if name in self.generic_functions:
            return "generic_function", name
        if name in self.classes:
            return "class", name
        if name in self.functions:
            return "function", name
        raise MagicTypeError(f"undefined function: {name}")

    def _resolve_callable_name(self, name: str) -> tuple[str, str]:
        return self._resolve_callable(name)

    def _check_top_level(self, stmts: list[Stmt]) -> None:
        saved_locals = dict(self.locals)
        saved_instances = dict(self.instance_classes)
        saved_list_elements = dict(self.list_element_types)
        saved_list_classes = dict(self.list_element_classes)
        self.locals = {}
        self.instance_classes = {}
        self.list_element_types = {}
        self.list_element_classes = {}
        self.let_bindings = set()
        for stmt in stmts:
            self._check_stmt_guarded(stmt)
        self.locals = saved_locals
        self.instance_classes = saved_instances
        self.list_element_types = saved_list_elements
        self.list_element_classes = saved_list_classes

    def _check_function(self, function: FunctionDef, class_name: str | None) -> None:
        if function.name.startswith("__dyn_box_"):
            return
        if function.native_body is not None:
            # Compiler-generated body emitted straight to LLVM; there is no Magic
            # body to walk, so the "must return" rule does not apply either.
            return
        self.locals = {}
        self.instance_classes = {}
        self.list_element_types = {}
        self.list_element_classes = {}
        self.var_annotations = {}
        self.fn_type_annotations = {}
        self.fn_send_errors = {}
        self.let_bindings = set()
        self.current_class = class_name
        self.current_function = self._function_sig(function, class_name)
        if function.is_async:
            inner_ann = function.return_type or MagicType.INT
            self.current_function = FunctionSig(
                params=self.current_function.params,
                param_annotations=self.current_function.param_annotations,
                return_type=self._annotation_to_magic_type(inner_ann),
            )
            task_class = async_task_class_name(function_async_key(function, class_name))
            self.async_task_result[task_class] = function.return_type or MagicType.INT
            if class_name is not None:
                self.async_functions.add(f"{class_name}.{function.name}")
        self.current_function_return_annotation = function.return_type
        self.in_async = function.is_async
        self.current_type_param_bounds = dict(function.type_param_bounds)
        self.current_type_params = set(function.type_params)

        if class_name is not None:
            self.locals["self"] = MagicType.CLASS
            self.instance_classes["self"] = class_name

        param_items = list(function.params)
        expected_params = list(self.current_function.params)
        if class_name is not None:
            expected_params = expected_params[1:]
            if param_items and param_items[0].name == "self":
                param_items = param_items[1:]

        for param in param_items:
            self._register_param_instance_class(param)
        for param, expected in zip(param_items, expected_params, strict=True):
            default_param = MagicType.CLASS if function.is_async else MagicType.INT
            actual = self._annotation_to_magic_type(param.type or default_param)
            if actual != expected:
                raise MagicTypeError(
                    f"parameter {param.name} annotated as {actual.value}, expected {expected.value}"
                )
            self.locals[param.name] = actual
            if isinstance(param.type, ListType):
                self._record_list_type_annotation(param.name, param.type)
            resolved_param = (
                self._resolve_trait_assoc_type(self._resolve_annotation(param.type))
                if param.type is not None
                else None
            )
            if isinstance(resolved_param, FnType):
                self._record_fn_type_annotation(param.name, resolved_param)
                self._record_callable_send(param.name, None)
            if isinstance(resolved_param, OptionType):
                self.var_annotations[param.name] = resolved_param
            if isinstance(resolved_param, ResultType):
                self.var_annotations[param.name] = resolved_param

        for stmt in function.body:
            self._check_stmt_guarded(stmt)

        if self.current_function.return_type != MagicType.VOID:
            if not self._stmt_list_always_returns(function.body):
                raise MagicTypeError(
                    f"function {function.name} must return {self.current_function.return_type.value}"
                )

    def _check_stmt_guarded(self, stmt: Stmt) -> None:
        if isinstance(stmt, ErrorStmt):
            if self.collector is not None:
                self.collector.report(
                    stmt.message,
                    code="syntax-error",
                    line=stmt.line,
                    col=stmt.col,
                    file=self._source_path(),
                )
            return
        if self.collector is None:
            self._check_stmt(stmt)
            return
        try:
            self._check_stmt(stmt)
        except MagicTypeError as exc:
            self._report_type_error(exc)

    def _check_stmt(self, stmt: Stmt) -> None:
        try:
            self._check_stmt_inner(stmt)
        except MagicTypeError as exc:
            if stmt.macro_generated and exc.line is None and stmt.line is not None:
                raise MagicTypeError(str(exc), line=stmt.line, col=stmt.col) from exc
            raise

    def _check_stmt_inner(self, stmt: Stmt) -> None:
        if isinstance(stmt, AnnAssign):
            if stmt.name in self.let_bindings and not stmt.is_let:
                raise MagicTypeError(
                    f"cannot rebind immutable `let` binding `{stmt.name}`",
                    line=stmt.line,
                    col=stmt.col,
                )
            resolved_ann = self._resolve_annotation(stmt.type)
            ann_type = self._annotation_to_magic_type(resolved_ann)
            element_type = list_element_type(resolved_ann) if ann_type == MagicType.LIST else None
            if stmt.value is not None:
                value_type = self._check_expr(stmt.value)
                if not self._assign_compatible(resolved_ann, value_type, stmt.value):
                    label = self._collection_annotation_name(resolved_ann) or (
                        stmt.type.inner.name
                        if isinstance(stmt.type, (RcType, WeakType)) and isinstance(stmt.type.inner, TypeParam)
                        else ann_type.value
                    )
                    raise MagicTypeError(
                        f"cannot assign {value_type.value} to {stmt.name}: {label}",
                        line=stmt.line,
                        col=stmt.col,
                    )
                if ann_type == MagicType.LIST and isinstance(stmt.value, ListLiteral):
                    if stmt.value.elements:
                        element_type = self._list_literal_element_type(stmt.value)
                if (
                    ann_type == MagicType.LIST
                    and isinstance(stmt.value, Call)
                    and stmt.value.func in BUILTIN_LIST_RETURN_ELEMENTS
                ):
                    builtin_list = BUILTIN_LIST_RETURN_ELEMENTS[stmt.value.func]
                    element_type = list_element_type(builtin_list)
                    self._record_list_type_annotation(stmt.name, builtin_list)
            self.locals[stmt.name] = ann_type
            if isinstance(stmt.type, (RcType, WeakType)):
                self.var_annotations[stmt.name] = stmt.type
                if isinstance(stmt.type, RcType):
                    class_name = rc_inner_class_name(stmt.type)
                    if class_name is not None:
                        self.instance_classes[stmt.name] = class_name
                elif isinstance(stmt.value, Name):
                    src_ann = self.var_annotations.get(stmt.value.id)
                    if isinstance(src_ann, RcType):
                        class_name = rc_inner_class_name(src_ann)
                        if class_name is not None:
                            self.instance_classes[stmt.name] = class_name
            if isinstance(stmt.type, ArcType):
                self.var_annotations[stmt.name] = stmt.type
                class_name = arc_inner_class_name(stmt.type)
                if class_name is not None:
                    self.instance_classes[stmt.name] = class_name
                elif isinstance(stmt.value, Name):
                    src_ann = self.var_annotations.get(stmt.value.id)
                    if isinstance(src_ann, ArcType):
                        inner_class = arc_inner_class_name(src_ann)
                        if inner_class is not None:
                            self.instance_classes[stmt.name] = inner_class
            if element_type is not None:
                self._record_list_element_type(stmt.name, element_type)
            if isinstance(resolved_ann, ListType):
                self._record_list_type_annotation(stmt.name, resolved_ann)
                if (
                    ann_type == MagicType.LIST
                    and stmt.value is not None
                    and isinstance(stmt.value, ListLiteral)
                    and element_type == MagicType.CLASS
                    and stmt.value.elements
                    and isinstance(stmt.value.elements[0], Call)
                ):
                    self._record_list_element_class(stmt.name, stmt.value.elements[0].func)
            if isinstance(resolved_ann, FnType):
                self._record_fn_type_annotation(stmt.name, resolved_ann)
                self._record_callable_send(stmt.name, stmt.value)
            if isinstance(resolved_ann, OptionType):
                self.var_annotations[stmt.name] = resolved_ann
            if isinstance(resolved_ann, ResultType):
                self.var_annotations[stmt.name] = resolved_ann
            if isinstance(resolved_ann, TupleType):
                self.var_annotations[stmt.name] = resolved_ann
            if isinstance(resolved_ann, EnumType) or (
                isinstance(resolved_ann, TypeParam) and resolved_ann.name.startswith("__enum_")
            ):
                if isinstance(resolved_ann, EnumType):
                    self.var_annotations[stmt.name] = resolved_ann
                else:
                    enum_name = resolved_ann.name[len("__enum_") :]
                    enum_type = self.enum_types.get(enum_name)
                    if enum_type is not None:
                        self.var_annotations[stmt.name] = enum_type
            if isinstance(resolved_ann, TypeParam) and resolved_ann.name.startswith("__dyn_"):
                self.instance_classes[stmt.name] = resolved_ann.name
            if isinstance(resolved_ann, TypeParam) and resolved_ann.name in self.classes:
                self.instance_classes[stmt.name] = resolved_ann.name
            if stmt.value is not None and isinstance(stmt.value, Call):
                task_class = self._async_task_class_for_call(stmt.value.func)
                if task_class is not None:
                    self.instance_classes[stmt.name] = task_class
                elif (
                    stmt.value.func in self.locals
                    and self.locals[stmt.value.func] == MagicType.FN
                ):
                    pass
                elif stmt.value.func in BUILTIN_LIST_RETURN_ELEMENTS:
                    pass
                elif stmt.value.func in {"Some", "None", "Ok", "Err"}:
                    pass
                elif stmt.value.func not in BUILTIN_FUNCTIONS and stmt.value.func not in {"len", "append"} and not is_cast_function(stmt.value.func):
                    kind, target = self._instantiate_generic_call(stmt.value)
                    if kind == "class":
                        self.instance_classes[stmt.name] = target
                    else:
                        return_class = self._function_return_class_name(stmt.value.func)
                        if return_class is not None:
                            self.instance_classes[stmt.name] = return_class
            elif stmt.value is not None and isinstance(stmt.value, GenericInstantiate):
                if stmt.value.name in self.classes:
                    self.instance_classes[stmt.name] = stmt.value.name
            elif stmt.value is not None and isinstance(stmt.value, SpawnExpr):
                self.instance_classes[stmt.name] = "JoinHandle"
            elif stmt.value is not None and isinstance(stmt.value, MethodCall):
                if isinstance(stmt.value.obj, Name) and stmt.value.obj.id in self.modules:
                    module_name = self.modules[stmt.value.obj.id]
                    class_name = module_symbol_name(module_name, stmt.value.method)
                    task_class = self._async_task_class_for_call(class_name)
                    if task_class is not None:
                        self.instance_classes[stmt.name] = task_class
                    elif class_name in self.classes:
                        self.instance_classes[stmt.name] = class_name
                    else:
                        return_class = self._function_return_class_name(class_name)
                        if return_class is not None:
                            self.instance_classes[stmt.name] = return_class
            self._register_symbol(
                symbol_from_node(
                    name=stmt.name,
                    kind=SymbolKind.VARIABLE,
                    node=stmt,
                    file=self._source_path(),
                    type_name=self._type_name(resolved_ann),
                )
            )
            if stmt.is_let:
                self.let_bindings.add(stmt.name)
        elif isinstance(stmt, TupleUnpack):
            value_type = self._check_expr(stmt.value)
            if value_type != MagicType.TUPLE:
                raise MagicTypeError(
                    f"cannot unpack non-tuple value",
                    line=stmt.line,
                    col=stmt.col,
                )
            src_ann = None
            if isinstance(stmt.value, Name):
                src_ann = self.var_annotations.get(stmt.value.id)
            elif isinstance(stmt.value, Call):
                func_key = stmt.value.func
                ret_ann = self.function_return_annotations.get(func_key)
                if ret_ann is None:
                    try:
                        _, target = self._resolve_callable(func_key)
                        ret_ann = self.function_return_annotations.get(target)
                    except MagicTypeError:
                        ret_ann = None
                if isinstance(ret_ann, TupleType):
                    src_ann = self._resolve_annotation(ret_ann)
            if not isinstance(src_ann, TupleType):
                raise MagicTypeError(
                    "tuple unpack requires a typed tuple source",
                    line=stmt.line,
                    col=stmt.col,
                )
            if len(stmt.names) != len(src_ann.elements):
                raise MagicTypeError(
                    f"tuple unpack arity mismatch: expected {len(src_ann.elements)}, got {len(stmt.names)}",
                    line=stmt.line,
                    col=stmt.col,
                )
            for name, element_ann in zip(stmt.names, src_ann.elements, strict=True):
                resolved = self._resolve_annotation(element_ann)
                ann_type = self._annotation_to_magic_type(resolved)
                self.locals[name] = ann_type
                if isinstance(resolved, (OptionType, ResultType, TupleType)):
                    self.var_annotations[name] = resolved
        elif isinstance(stmt, Assign):
            if stmt.name in self.statics and stmt.name not in self.locals:
                if stmt.name not in self.mutable_statics:
                    raise MagicTypeError(
                        f"cannot assign to immutable `static {stmt.name}`; declare it "
                        "`static mut` to make it writable",
                        line=stmt.line,
                        col=stmt.col,
                    )
                self._require_unsafe_for_static(
                    stmt.name, action="writing", node=stmt.value
                )
                declared = self._annotation_to_magic_type(self.statics[stmt.name])
                value_type = self._check_expr(stmt.value)
                if declared != value_type:
                    raise MagicTypeError(
                        f"cannot assign {value_type.value} to static {stmt.name}: "
                        f"{declared.value}",
                        line=stmt.line,
                        col=stmt.col,
                    )
                return
            if stmt.name in self.constants:
                raise MagicTypeError(
                    f"cannot assign to constant `{stmt.name}`",
                    line=stmt.line,
                    col=stmt.col,
                )
            if stmt.name in self.let_bindings:
                raise MagicTypeError(
                    f"cannot assign to immutable `let` binding `{stmt.name}`",
                    line=stmt.line,
                    col=stmt.col,
                )
            value_type = self._check_expr(stmt.value)
            if stmt.name in self.locals and self.locals[stmt.name] != value_type:
                if not (self.locals[stmt.name] == MagicType.CLASS and value_type == MagicType.CLASS):
                    raise MagicTypeError(
                        f"cannot assign {value_type.value} to {stmt.name}: "
                        f"{self.locals[stmt.name].value}"
                    )
            self.locals[stmt.name] = value_type
            if value_type == MagicType.FN:
                fn_ann = self._resolve_fn_value_type(stmt.value)
                if fn_ann is not None:
                    self._record_fn_type_annotation(stmt.name, fn_ann)
                    self._record_callable_send(stmt.name, stmt.value)
            if isinstance(stmt.value, Name):
                src_ann = self.var_annotations.get(stmt.value.id)
                if isinstance(src_ann, (OptionType, ResultType)):
                    self.var_annotations[stmt.name] = src_ann
            if isinstance(stmt.value, Call):
                ret_ann = self.function_return_annotations.get(stmt.value.func)
                if ret_ann is None:
                    try:
                        _, target = self._resolve_callable(stmt.value.func)
                        ret_ann = self.function_return_annotations.get(target)
                    except MagicTypeError:
                        ret_ann = None
                if isinstance(ret_ann, (OptionType, ResultType)):
                    self.var_annotations[stmt.name] = self._resolve_annotation(ret_ann)
                if isinstance(ret_ann, TupleType):
                    self.var_annotations[stmt.name] = self._resolve_annotation(ret_ann)
            if value_type == MagicType.LIST and isinstance(stmt.value, ListLiteral):
                self._record_list_element_type(
                    stmt.name, self._list_literal_element_type(stmt.value)
                )
            if isinstance(stmt.value, Call):
                task_class = self._async_task_class_for_call(stmt.value.func)
                if task_class is not None:
                    self.instance_classes[stmt.name] = task_class
                elif (
                    stmt.value.func in self.locals
                    and self.locals[stmt.value.func] == MagicType.FN
                ):
                    pass
                elif stmt.value.func in BUILTIN_LIST_RETURN_ELEMENTS:
                    builtin_list = BUILTIN_LIST_RETURN_ELEMENTS[stmt.value.func]
                    self._record_list_type_annotation(stmt.name, builtin_list)
                    self._record_list_element_type(stmt.name, list_element_type(builtin_list))
                elif stmt.value.func not in BUILTIN_FUNCTIONS and stmt.value.func not in {"len", "append"} and not is_cast_function(stmt.value.func):
                    kind, target = self._instantiate_generic_call(stmt.value)
                    if kind == "class":
                        self.instance_classes[stmt.name] = target
                    else:
                        return_class = self._function_return_class_name(stmt.value.func)
                        if return_class is not None:
                            self.instance_classes[stmt.name] = return_class
            elif isinstance(stmt.value, GenericInstantiate):
                if stmt.value.name in self.classes:
                    self.instance_classes[stmt.name] = stmt.value.name
            elif isinstance(stmt.value, SpawnExpr):
                self.instance_classes[stmt.name] = "JoinHandle"
            elif isinstance(stmt.value, MethodCall):
                if isinstance(stmt.value.obj, Name) and stmt.value.obj.id in self.modules:
                    module_name = self.modules[stmt.value.obj.id]
                    class_name = module_symbol_name(module_name, stmt.value.method)
                    task_class = self._async_task_class_for_call(class_name)
                    if task_class is not None:
                        self.instance_classes[stmt.name] = task_class
                    elif class_name in self.classes:
                        self.instance_classes[stmt.name] = class_name
                    else:
                        return_class = self._function_return_class_name(class_name)
                        if return_class is not None:
                            self.instance_classes[stmt.name] = return_class
                        return_list = self._function_return_list_type(class_name)
                        if return_list is not None:
                            self._record_list_type_annotation(stmt.name, return_list)
            elif stmt.name in self.instance_classes and value_type != MagicType.CLASS:
                del self.instance_classes[stmt.name]
            if stmt.name in self.list_element_types and value_type != MagicType.LIST:
                del self.list_element_types[stmt.name]
            self._register_symbol(
                symbol_from_node(
                    name=stmt.name,
                    kind=SymbolKind.VARIABLE,
                    node=stmt,
                    file=self._source_path(),
                    type_name=self._type_name(value_type),
                )
            )
        elif isinstance(stmt, SubscriptAssign):
            container_type = self._check_subscript_target(stmt.target)
            index_type = self._check_expr(stmt.index)
            if index_type != MagicType.INT:
                raise MagicTypeError("list index must be int")
            value_type = self._check_expr(stmt.value)
            expected = self._subscript_element_type(stmt.target, container_type)
            if value_type != expected:
                raise MagicTypeError(
                    f"cannot assign {value_type.value} to list element: {expected.value}"
                )
        elif isinstance(stmt, AttributeAssign):
            obj_type, class_name = self._check_attribute_target(stmt.obj)
            if obj_type != MagicType.CLASS or class_name is None:
                raise MagicTypeError("attribute assignment requires class instance")
            class_info = self.classes[class_name]
            if stmt.attr not in class_info.fields:
                raise MagicTypeError(f"undefined field: {class_name}.{stmt.attr}")
            value_type = self._check_expr(stmt.value)
            expected = class_info.fields[stmt.attr]
            if not self._assign_compatible(expected, value_type, stmt.value):
                expected_label = (
                    expected.element.value
                    if isinstance(expected, ListType)
                    else getattr(expected, "value", str(expected))
                )
                raise MagicTypeError(
                    f"cannot assign {value_type.value} to field {stmt.attr}: {expected_label}"
                )
        elif isinstance(stmt, Return):
            expected = self.current_function.return_type if self.current_function else MagicType.INT
            if stmt.value is None:
                if expected != MagicType.VOID:
                    raise MagicTypeError("return statement missing value")
            else:
                actual = self._check_expr(stmt.value)
                if expected == MagicType.VOID:
                    raise MagicTypeError("void function cannot return a value")
                ret_ann = self.current_function_return_annotation
                collection_name = self._collection_annotation_name(ret_ann)
                if collection_name is not None:
                    if not self._assign_compatible(TypeParam(collection_name), actual, stmt.value):
                        raise MagicTypeError(f"return type mismatch: expected {collection_name}")
                elif isinstance(ret_ann, FnType):
                    if not self._assign_compatible(ret_ann, actual, stmt.value):
                        raise MagicTypeError(
                            f"return type mismatch: expected fn type, got {actual.value}",
                            line=stmt.line,
                            col=stmt.col,
                        )
                elif isinstance(ret_ann, ResultType):
                    if not self._assign_compatible(ret_ann, actual, stmt.value):
                        raise MagicTypeError(
                            f"return type mismatch: expected Result, got {actual.value}",
                            line=stmt.line,
                            col=stmt.col,
                        )
                elif isinstance(ret_ann, TupleType):
                    if not self._assign_compatible(ret_ann, actual, stmt.value):
                        raise MagicTypeError(
                            f"return type mismatch: expected tuple, got {actual.value}",
                            line=stmt.line,
                            col=stmt.col,
                        )
                elif actual != expected and not (expected == MagicType.INT and actual == MagicType.BOOL):
                    raise MagicTypeError(
                        f"return type mismatch: expected {expected.value}, got {actual.value}",
                        line=stmt.line,
                        col=stmt.col,
                    )
        elif isinstance(stmt, If):
            cond_type = self._check_expr(stmt.test)
            if cond_type != MagicType.BOOL and not is_integer_type(cond_type):
                raise MagicTypeError("if condition must be int or bool")
            for body_stmt in stmt.body:
                self._check_stmt(body_stmt)
            for else_stmt in stmt.orelse:
                self._check_stmt(else_stmt)
        elif isinstance(stmt, While):
            cond_type = self._check_expr(stmt.test)
            if cond_type != MagicType.BOOL and not is_integer_type(cond_type):
                raise MagicTypeError("while condition must be int or bool")
            for body_stmt in stmt.body:
                self._check_stmt(body_stmt)
            for else_stmt in stmt.orelse:
                self._check_stmt(else_stmt)
        elif isinstance(stmt, For):
            self._check_for(stmt)
        elif isinstance(stmt, ParFor):
            self._check_par_for(stmt)
        elif isinstance(stmt, ParallelBlock):
            self._check_parallel_block(stmt)
        elif isinstance(stmt, Print):
            self._check_expr(stmt.value)
        elif isinstance(stmt, (Break, Continue)):
            return
        elif isinstance(stmt, Pass):
            return
        elif isinstance(stmt, ExprStmt):
            value_type = self._check_expr(stmt.expr)
            if value_type != MagicType.VOID:
                raise MagicTypeError("expression statement must be a void call")
        elif isinstance(stmt, Try):
            self._check_try(stmt)
        elif isinstance(stmt, Match):
            subject_ann = None
            if isinstance(stmt.subject, Name):
                subject_ann = self.var_annotations.get(stmt.subject.id)
            self._check_expr(stmt.subject)
            if isinstance(subject_ann, OptionType):
                msg = check_bootstrap_match_exhaustiveness(stmt, "Option")
                if msg:
                    raise MagicTypeError(msg[0])
            elif isinstance(subject_ann, ResultType):
                msg = check_bootstrap_match_exhaustiveness(stmt, "Result")
                if msg:
                    raise MagicTypeError(msg[0])
            for case in stmt.cases:
                saved = dict(self.locals)
                saved_ann = dict(self.var_annotations)
                parsed = parse_enum_pattern(case.pattern, self.enum_types)
                if parsed is None:
                    parsed = parse_bootstrap_adt_pattern(case.pattern)
                if isinstance(parsed, tuple):
                    _enum_name, variant_name, field_names = parsed
                    if _enum_name in {"Option", "Result"} and isinstance(
                        subject_ann, (OptionType, ResultType)
                    ):
                        payload_ann = None
                        if _enum_name == "Option" and variant_name == "Some":
                            payload_ann = subject_ann.inner  # type: ignore[union-attr]
                        elif _enum_name == "Result" and variant_name == "Ok":
                            payload_ann = subject_ann.ok_type  # type: ignore[union-attr]
                        elif _enum_name == "Result" and variant_name == "Err":
                            payload_ann = subject_ann.err_type  # type: ignore[union-attr]
                        if payload_ann is not None and field_names:
                            bind_name = field_names[0]
                            self.locals[bind_name] = self._annotation_to_magic_type(payload_ann)
                            self.var_annotations[bind_name] = payload_ann
                    else:
                        enum_type = self.enum_types.get(_enum_name)
                        if enum_type is not None:
                            variant = next(
                                (v for v in enum_type.variants if v.name == variant_name), None
                            )
                            if variant is not None:
                                for (field_name, field_ann), bind_name in zip(
                                    variant.fields, field_names, strict=False
                                ):
                                    self.locals[bind_name] = self._annotation_to_magic_type(field_ann)
                                    self.var_annotations[bind_name] = field_ann
                if case.guard is not None:
                    guard_type = self._check_expr(case.guard)
                    if guard_type != MagicType.BOOL:
                        raise MagicTypeError("match guard must be bool")
                for body_stmt in case.body:
                    self._check_stmt(body_stmt)
                self.locals = saved
                self.var_annotations = saved_ann
        elif isinstance(stmt, UnsafeBlock):
            self.unsafe_depth += 1
            try:
                for body_stmt in stmt.body:
                    self._check_stmt(body_stmt)
            finally:
                self.unsafe_depth -= 1
        elif isinstance(stmt, Raise):
            self._check_raise(stmt)

    def _check_subscript_target(self, target: Expr) -> MagicType:
        if isinstance(target, Name):
            if target.id not in self.locals:
                raise MagicTypeError(f"undefined variable: {target.id}")
            var_type = self.locals[target.id]
            if var_type != MagicType.LIST:
                raise MagicTypeError("subscript assignment requires list")
            return var_type
        raise MagicTypeError("invalid subscript assignment target")

    def _subscript_element_type(self, target: Expr, container_type: MagicType) -> MagicType:
        if container_type != MagicType.LIST:
            raise MagicTypeError("subscript requires list")
        if isinstance(target, Subscript):
            inner_ann = self._list_annotation_for_subscript(target)
            if inner_ann is not None:
                return list_element_type(inner_ann)
            raise MagicTypeError("invalid subscript target")
        if isinstance(target, Name):
            return self._list_element_for_var(target.id)
        if isinstance(target, Attribute):
            obj_type, class_name = self._check_attribute_target(target.obj)
            if obj_type != MagicType.CLASS or class_name is None:
                raise MagicTypeError("invalid subscript target")
            class_info = self.classes[class_name]
            if target.attr not in class_info.fields:
                raise MagicTypeError(f"undefined field: {class_name}.{target.attr}")
            field_ann = class_info.fields[target.attr]
            if isinstance(field_ann, ListType) or field_ann == MagicType.LIST:
                return list_element_type(field_ann)
            raise MagicTypeError("subscript requires list field")
        raise MagicTypeError("invalid subscript target")

    def _subscript_element_class(self, target: Expr) -> str | None:
        if isinstance(target, Subscript):
            inner_ann = self._list_annotation_for_subscript(target)
            if inner_ann is not None:
                return list_element_class_name(inner_ann)
            return None
        if isinstance(target, Name):
            return self.list_element_classes.get(target.id)
        if isinstance(target, Attribute):
            obj_type, class_name = self._check_attribute_target(target.obj)
            if obj_type != MagicType.CLASS or class_name is None:
                return None
            class_info = self.classes[class_name]
            if target.attr not in class_info.fields:
                return None
            field_ann = class_info.fields[target.attr]
            if isinstance(field_ann, ListType):
                return list_element_class_name(field_ann)
        return None

    def _check_raise(self, stmt: Raise) -> None:
        if stmt.value is None:
            return
        if isinstance(stmt.value, Call):
            kind, target = self._instantiate_generic_call(stmt.value)
            if kind not in {"class", "function"}:
                raise MagicTypeError("raise target must be an exception class")
            if target not in self.classes:
                raise MagicTypeError(f"undefined exception class: {target}")
            class_info = self.classes[target]
            init_sig = class_info.methods.get("__init__")
            if init_sig is None:
                if stmt.value.args:
                    if len(stmt.value.args) != 1:
                        raise MagicTypeError(
                            f"{target}() expects 0 or 1 arguments, got {len(stmt.value.args)}"
                        )
                    arg_type = self._check_expr(stmt.value.args[0])
                    if arg_type not in {MagicType.INT, MagicType.STR}:
                        raise MagicTypeError("exception argument must be int or str")
                return
            expected_args = len(init_sig.params) - 1
            if len(stmt.value.args) != expected_args:
                raise MagicTypeError(
                    f"{target}() expects {expected_args} arguments, got {len(stmt.value.args)}"
                )
            for arg, expected in zip(stmt.value.args, init_sig.params[1:], strict=True):
                arg_type = self._check_expr(arg)
                if arg_type != expected:
                    raise MagicTypeError(
                        f"argument type mismatch for {target}(): "
                        f"expected {expected.value}, got {arg_type.value}"
                    )
            return
        if isinstance(stmt.value, Name) and self._is_exception_class(stmt.value.id):
            return
        value_type = self._check_expr(stmt.value)
        if value_type not in {MagicType.INT, MagicType.STR}:
            raise MagicTypeError("raise value must be int, str, or exception class")

    def _check_try(self, stmt: Try) -> None:
        if not stmt.handlers:
            raise MagicTypeError("try statement requires at least one except clause")
        for body_stmt in stmt.body:
            self._check_stmt(body_stmt)
        for handler in stmt.handlers:
            if handler.exc_type is not None and handler.exc_type not in self.classes:
                raise MagicTypeError(f"undefined exception type: {handler.exc_type}")
            saved_locals = dict(self.locals)
            saved_instances = dict(self.instance_classes)
            saved_list_elements = dict(self.list_element_types)
            saved_list_classes = dict(self.list_element_classes)
            if handler.name is not None:
                self.locals[handler.name] = MagicType.CLASS
                self.instance_classes[handler.name] = "ActiveError"
            for handler_stmt in handler.body:
                self._check_stmt(handler_stmt)
            self.locals = saved_locals
            self.instance_classes = saved_instances
            self.list_element_types = saved_list_elements
            self.list_element_classes = saved_list_classes
        for final_stmt in stmt.finalbody:
            self._check_stmt(final_stmt)

    def _check_for(self, stmt: For) -> None:
        if isinstance(stmt.iter_expr, Call) and stmt.iter_expr.func == "range":
            if len(stmt.iter_expr.args) not in {1, 2}:
                raise MagicTypeError("range expects 1 or 2 arguments")
            for arg in stmt.iter_expr.args:
                arg_type = self._check_expr(arg)
                if arg_type != MagicType.INT:
                    raise MagicTypeError("range arguments must be int")
            self.locals[stmt.target] = MagicType.INT
            for body_stmt in stmt.body:
                self._check_stmt(body_stmt)
            return
        iter_type = self._check_expr(stmt.iter_expr)
        if iter_type != MagicType.LIST:
            raise MagicTypeError("for loops support range(...) or list iteration")
        if isinstance(stmt.iter_expr, Name):
            element_type = self._list_element_for_var(stmt.iter_expr.id)
            if element_type == MagicType.CLASS:
                class_name = self.list_element_classes.get(stmt.iter_expr.id)
                if class_name is not None:
                    self.instance_classes[stmt.target] = class_name
        elif isinstance(stmt.iter_expr, ListLiteral):
            element_type = self._list_literal_element_type(stmt.iter_expr)
        else:
            element_type = MagicType.INT
        self.locals[stmt.target] = element_type
        for body_stmt in stmt.body:
            self._check_stmt(body_stmt)

    def _check_par_for(self, stmt: ParFor) -> None:
        iter_type = self._check_expr(stmt.iter_expr)
        if iter_type != MagicType.LIST:
            raise MagicTypeError("par for requires list iteration")
        if isinstance(stmt.iter_expr, Name):
            element_type = self._list_element_for_var(stmt.iter_expr.id)
        elif isinstance(stmt.iter_expr, ListLiteral):
            element_type = self._list_literal_element_type(stmt.iter_expr)
        else:
            element_type = MagicType.INT
        if element_type != MagicType.INT:
            raise MagicTypeError("par for MVP requires list[int]")
        self.locals[stmt.target] = MagicType.INT
        if len(stmt.body) != 1 or not isinstance(stmt.body[0], Assign):
            raise MagicTypeError(
                "par for MVP requires a single assignment: acc = acc + <expr>"
            )
        assign = stmt.body[0]
        if assign.name not in self.locals or self.locals[assign.name] != MagicType.INT:
            raise MagicTypeError("par for reduction target must be an outer int variable")
        if not isinstance(assign.value, BinOp) or assign.value.op != "+":
            raise MagicTypeError("par for body must be acc = acc + <expr>")
        if not isinstance(assign.value.left, Name) or assign.value.left.id != assign.name:
            raise MagicTypeError("par for body must accumulate into the same variable")
        self._check_expr(assign.value.right)

    def _check_parallel_block(self, stmt: ParallelBlock) -> None:
        for body_stmt in stmt.body:
            self._check_stmt(body_stmt)

    def _check_await(self, expr: Expr) -> MagicType:
        if isinstance(expr, Call):
            if expr.func.startswith("__gather_new_"):
                if len(expr.args) != 2:
                    raise MagicTypeError(f"{expr.func}() expects 2 task arguments")
                self._check_expr(expr.args[0])
                self._check_expr(expr.args[1])
                return MagicType.LIST
            if expr.func in self.async_functions:
                for arg in expr.args:
                    self._check_expr(arg)
                ann = self.function_return_annotations.get(expr.func) or MagicType.INT
                return self._annotation_to_magic_type(ann)
        if isinstance(expr, MethodCall) and isinstance(expr.obj, Name) and expr.obj.id in self.modules:
            module_name = self.modules[expr.obj.id]
            func_name = module_symbol_name(module_name, expr.method)
            if func_name in self.async_functions:
                for arg in expr.args:
                    self._check_expr(arg)
                ann = self.function_return_annotations.get(func_name) or MagicType.INT
                return self._annotation_to_magic_type(ann)
            if expr.method == "sleep_ms_async":
                if len(expr.args) != 1:
                    raise MagicTypeError("sleep_ms_async() expects 1 argument")
                arg_type = self._check_expr(expr.args[0])
                if arg_type != MagicType.INT:
                    raise MagicTypeError("sleep_ms_async() requires int milliseconds")
                return MagicType.INT
            if expr.method in {"__gather_new", "gather"}:
                if len(expr.args) != 2:
                    raise MagicTypeError(f"{expr.method}() expects 2 task arguments")
                self._check_expr(expr.args[0])
                self._check_expr(expr.args[1])
                return MagicType.LIST
            if expr.method == "run_in_executor":
                if len(expr.args) != 2:
                    raise MagicTypeError("run_in_executor() expects 2 arguments")
                fn_type = self._check_expr(expr.args[0])
                if fn_type != MagicType.FN:
                    raise MagicTypeError("run_in_executor() first argument must be fn(int)->int")
                arg_type = self._check_expr(expr.args[1])
                if arg_type != MagicType.INT:
                    raise MagicTypeError("run_in_executor() second argument must be int")
                return MagicType.INT
            if expr.method == "connect_async":
                if len(expr.args) != 2:
                    raise MagicTypeError("connect_async() expects host and port")
                host_type = self._check_expr(expr.args[0])
                if host_type != MagicType.STR:
                    raise MagicTypeError("connect_async() host must be str")
                port_type = self._check_expr(expr.args[1])
                if port_type != MagicType.INT:
                    raise MagicTypeError("connect_async() port must be int")
                return MagicType.CLASS
            if expr.method == "write_async":
                if len(expr.args) != 2:
                    raise MagicTypeError("write_async() expects socket and data")
                self._check_expr(expr.args[0])
                data_type = self._check_expr(expr.args[1])
                if data_type != MagicType.STR:
                    raise MagicTypeError("write_async() data must be str")
                return MagicType.INT
            if expr.method == "read_async":
                if len(expr.args) != 2:
                    raise MagicTypeError("read_async() expects socket and max_bytes")
                self._check_expr(expr.args[0])
                size_type = self._check_expr(expr.args[1])
                if size_type != MagicType.INT:
                    raise MagicTypeError("read_async() max_bytes must be int")
                return MagicType.STR
            self._check_expr(expr)
            return MagicType.INT
        inner = self._check_expr(expr)
        if inner != MagicType.CLASS:
            raise MagicTypeError("await requires a Task")
        if isinstance(expr, Name):
            task_class = self.instance_classes.get(expr.id)
            if task_class is not None and task_class in self.async_task_result:
                return self._annotation_to_magic_type(self.async_task_result[task_class])
            if task_class is not None and task_class in self.awaitable_result:
                return self._annotation_to_magic_type(self.awaitable_result[task_class])
            if self.in_async and self.locals.get(expr.id) == MagicType.CLASS:
                return MagicType.INT
        raise MagicTypeError("await requires a Task with known result type")

    def _async_task_class_for_call(self, func_name: str) -> str | None:
        if func_name not in self.async_functions:
            return None
        fn_def = next(
            (f for f in (self.program.functions if self.program else []) if f.name == func_name and f.is_async),
            None,
        )
        if fn_def is not None:
            return async_task_class_name(function_async_key(fn_def, None))
        return async_task_class_name(func_name)

    def _check_spawn(self, expr: SpawnExpr) -> MagicType:
        if isinstance(expr.callee, LambdaExpr):
            self._check_lambda(expr.callee)
        fn_ann = self._resolve_fn_value_type(expr.callee)
        if fn_ann is None:
            raise MagicTypeError("spawn callee must be a function or fn(...) value")
        resolved = self._resolve_annotation(fn_ann)
        if len(expr.args) != len(resolved.params):
            raise MagicTypeError(
                f"spawn expects {len(resolved.params)} arguments, got {len(expr.args)}"
            )
        self._require_send(expr.callee, "spawn callee")
        for arg, param in zip(expr.args, resolved.params, strict=True):
            if param.borrow is not None:
                raise MagicTypeError("spawn cannot send a borrowed argument")
            if isinstance(arg, LambdaExpr):
                self._check_lambda(arg)
            self._require_send(arg, "spawn argument")
            ann = self._resolve_annotation(param.type)
            if not isinstance(ann, FnType):
                self._require_send_annotation(ann, "spawn argument")
        self._check_fn_call(resolved, expr.args)
        if self._annotation_to_magic_type(resolved.return_type) not in {
            MagicType.INT, MagicType.INT64, MagicType.VOID,
        }:
            raise MagicTypeError("spawn callee must return int, int64 or None")
        expr.fn_type = resolved
        return MagicType.CLASS

    def _check_lambda(self, expr: LambdaExpr) -> MagicType:
        annotate_lambda_captures(expr)
        expr.captures = [name for name in expr.captures if name in self.locals]
        expr.send_error = None
        for name in expr.captures:
            try:
                self._require_send(Name(id=name), "closure capture")
            except MagicTypeError as error:
                expr.send_error = str(error)
                break
        tables = (
            self.locals, self.instance_classes, self.var_annotations,
            self.fn_type_annotations, self.list_element_types,
            self.list_element_classes, self.list_type_annotations, self.fn_send_errors,
        )
        snapshots = [dict(table) for table in tables]
        try:
            fn_params: list[FnParam] = []
            for param in expr.params:
                param_ann = self._resolve_annotation(param.type or MagicType.INT)
                for table in tables:
                    table.pop(param.name, None)
                self.locals[param.name] = self._annotation_to_magic_type(param_ann)
                self.var_annotations[param.name] = param_ann
                self._register_param_instance_class(param)
                if isinstance(param_ann, ListType):
                    self._record_list_type_annotation(param.name, param_ann)
                if isinstance(param_ann, FnType):
                    self._record_fn_type_annotation(param.name, param_ann)
                fn_params.append(FnParam(type=param_ann, borrow=param.borrow))
            body_type = self._check_expr(expr.body)
            return_ann: TypeAnnotation = body_type
            if body_type == MagicType.FN:
                return_ann = self._resolve_fn_value_type(expr.body) or body_type
            elif body_type == MagicType.CLASS:
                class_name = self._expr_class_name(expr.body)
                if class_name is not None:
                    return_ann = TypeParam(class_name)
            elif body_type == MagicType.LIST:
                return_ann = self._list_annotation_for_expr(expr.body) or body_type
        finally:
            for table, snapshot in zip(tables, snapshots, strict=True):
                table.clear()
                table.update(snapshot)
        expr.fn_type = FnType(params=tuple(fn_params), return_type=return_ann)
        return MagicType.FN

    def _is_formattable(self, magic_type: MagicType) -> bool:
        """True when an f-string can render a value of this type."""
        return magic_type in {MagicType.STR, MagicType.BOOL} or is_numeric_type(magic_type)

    def _operator_method_call(
        self,
        *,
        trait_name: str,
        receiver: Expr,
        args: list[Expr],
        operator: str,
        span: Expr,
    ) -> MethodCall:
        """Build the trait method call an overloaded operator stands for."""
        class_name = self._expr_class_name(receiver)
        method_name = OPERATOR_TRAIT_METHODS[trait_name]
        if class_name is None:
            raise MagicTypeError(
                f"operator {operator} needs a known class on the left to look up "
                f"`impl {trait_name}`",
                line=span.line,
                col=span.col,
            )
        if (trait_name, class_name) not in self.trait_impls:
            raise MagicTypeError(
                f"operator {operator} is not defined for `{class_name}`; add "
                f"`impl {trait_name} for {class_name}` with a `{method_name}` method",
                line=span.line,
                col=span.col,
            )
        return MethodCall(
            obj=receiver,
            method=method_name,
            args=args,
            line=span.line,
            col=span.col,
        )

    def _check_binop_overload(self, expr: BinOp) -> MagicType | None:
        """Resolve `a + b` on class operands to its operator trait method."""
        trait_name = OPERATOR_BINOP_TRAITS.get(expr.op)
        if trait_name is None:
            return None
        # Unary minus reaches the checker as `0 - x`, so a literal-zero left side
        # with a class right side is a negation rather than a subtraction.
        if (
            expr.op == "-"
            and isinstance(expr.left, Constant)
            and expr.left.value == 0
            and self._check_expr(expr.right) == MagicType.CLASS
        ):
            call = self._operator_method_call(
                trait_name="Neg",
                receiver=expr.right,
                args=[],
                operator="unary -",
                span=expr,
            )
            expr.overload = call
            return self._check_expr(call)
        if self._check_expr(expr.left) != MagicType.CLASS:
            return None
        call = self._operator_method_call(
            trait_name=trait_name,
            receiver=expr.left,
            args=[expr.right],
            operator=expr.op,
            span=expr,
        )
        expr.overload = call
        return self._check_expr(call)

    def _check_compare_overload(self, expr: Compare) -> MagicType | None:
        """Resolve a class comparison to `Ord::cmp(...) <op> 0`."""
        if expr.op not in {"<", "<=", ">", ">=", "==", "!="}:
            return None
        if self._check_expr(expr.left) != MagicType.CLASS:
            return None
        call = self._operator_method_call(
            trait_name="Ord",
            receiver=expr.left,
            args=[expr.right],
            operator=expr.op,
            span=expr,
        )
        ordering = self._check_expr(call)
        if not is_integer_type(ordering):
            raise MagicTypeError(
                "`Ord::cmp` must return an integer ordering (negative, zero, positive)",
                line=expr.line,
                col=expr.col,
            )
        expr.overload = Compare(
            op=expr.op,
            left=call,
            right=Constant(value=0, line=expr.line, col=expr.col),
            line=expr.line,
            col=expr.col,
        )
        return MagicType.BOOL

    def _check_index_overload(self, expr: Subscript) -> MagicType:
        """Resolve `a[i]` on a class container to `Index::index`."""
        call = self._operator_method_call(
            trait_name="Index",
            receiver=expr.value,
            args=[expr.index],
            operator="[]",
            span=expr,
        )
        element_type = self._check_expr(call)
        expr.overload = call
        return element_type

    def _comprehension_element(self, iter_expr: Expr) -> tuple[MagicType, str | None]:
        if isinstance(iter_expr, ListLiteral):
            return self._list_literal_element_type(iter_expr), None
        if isinstance(iter_expr, Name):
            return (
                self._list_element_for_var(iter_expr.id),
                self.list_element_classes.get(iter_expr.id),
            )
        return MagicType.INT, None

    def _check_list_comp(self, expr: ListComp) -> MagicType:
        """Infer a comprehension's element type and record it for codegen."""
        if isinstance(expr.iter_expr, Call) and expr.iter_expr.func == "range":
            if len(expr.iter_expr.args) not in {1, 2}:
                raise MagicTypeError(
                    "range expects 1 or 2 arguments", line=expr.line, col=expr.col
                )
            for arg in expr.iter_expr.args:
                if self._check_expr(arg) != MagicType.INT:
                    raise MagicTypeError(
                        "range arguments must be int", line=expr.line, col=expr.col
                    )
            target_type: MagicType = MagicType.INT
            target_class: str | None = None
        else:
            if self._check_expr(expr.iter_expr) != MagicType.LIST:
                raise MagicTypeError(
                    "list comprehensions iterate over range(...) or a list",
                    line=expr.line,
                    col=expr.col,
                )
            target_type, target_class = self._comprehension_element(expr.iter_expr)

        saved_locals = dict(self.locals)
        saved_instances = dict(self.instance_classes)
        self.locals[expr.target] = target_type
        if target_class is not None:
            self.instance_classes[expr.target] = target_class
        try:
            element_type = self._check_expr(expr.element)
            element_class = (
                self._expr_class_name(expr.element)
                if element_type == MagicType.CLASS
                else None
            )
            if expr.condition is not None:
                self._check_expr(expr.condition)
        finally:
            self.locals = saved_locals
            self.instance_classes = saved_instances

        if element_type in {
            MagicType.VOID,
            MagicType.LIST,
            MagicType.OPTION,
            MagicType.RESULT,
            MagicType.TUPLE,
            MagicType.ENUM,
        }:
            raise MagicTypeError(
                f"list comprehensions cannot produce {element_type.value} elements yet",
                line=expr.line,
                col=expr.col,
            )
        expr.element_type = ListType(element=element_type, element_class=element_class)
        return MagicType.LIST

    def _check_slice(self, expr: SliceExpr) -> MagicType:
        container_type = self._check_expr(expr.value)
        if container_type not in {MagicType.LIST, MagicType.STR}:
            raise MagicTypeError(
                f"cannot slice {container_type.value}; slicing requires a list or a str",
                line=expr.line,
                col=expr.col,
            )
        for label, bound in (
            ("start", expr.lower),
            ("stop", expr.upper),
            ("step", expr.step),
        ):
            if bound is None:
                continue
            bound_type = self._check_expr(bound)
            if bound_type != MagicType.INT:
                raise MagicTypeError(
                    f"slice {label} must be int, got {bound_type.value}",
                    line=expr.line,
                    col=expr.col,
                )
        return container_type

    def _check_expr(self, expr: Expr) -> MagicType:
        try:
            return self._check_expr_inner(expr)
        except MagicTypeError as exc:
            if expr.macro_generated and exc.line is None and expr.line is not None:
                raise MagicTypeError(str(exc), line=expr.line, col=expr.col) from exc
            raise

    def _check_expr_inner(self, expr: Expr) -> MagicType:
        if isinstance(expr, Constant):
            if isinstance(expr.value, str):
                return MagicType.STR
            if isinstance(expr.value, bool):
                return MagicType.BOOL
            if isinstance(expr.value, float):
                return infer_float_literal(expr.value)
            return infer_int_literal(expr.value)
        if isinstance(expr, SpawnExpr):
            return self._check_spawn(expr)
        if isinstance(expr, LambdaExpr):
            return self._check_lambda(expr)
        if isinstance(expr, Await):
            if not self.in_async:
                raise MagicTypeError(
                    "await outside async function",
                    line=expr.line,
                    col=expr.col,
                )
            return self._check_await(expr.value)
        if isinstance(expr, Name):
            if expr.id in self.statics and expr.id not in self.locals:
                self._require_unsafe_for_static(expr.id, action="reading", node=expr)
                return self._annotation_to_magic_type(self.statics[expr.id])
            if expr.id in self.constants:
                return self._annotation_to_magic_type(self.constants[expr.id])
            if expr.id not in self.locals:
                if self._is_type_value_name(expr.id):
                    return MagicType.TYPE
                if expr.id in self.classes or expr.id in self.generic_classes:
                    return MagicType.TYPE
                if expr.id in self.modules:
                    return MagicType.CLASS
                if expr.id in self.imported_names:
                    mangled = self.imported_names[expr.id]
                    if mangled in self.classes:
                        return MagicType.TYPE
                    if mangled in self.functions:
                        return self.functions[mangled].return_type
                func_name = self._function_name_for_value(expr.id)
                if func_name is not None:
                    return MagicType.FN
                raise MagicTypeError(f"undefined variable: {expr.id}")
            if expr.id == "self":
                return MagicType.CLASS
            return self.locals[expr.id]
        if isinstance(expr, BinOp):
            overloaded = self._check_binop_overload(expr)
            if overloaded is not None:
                return overloaded
            left = self._check_expr(expr.left)
            right = self._check_expr(expr.right)
            if expr.op == "+":
                if left == MagicType.STR and right == MagicType.STR:
                    return MagicType.STR
                if is_numeric_type(left) and left == right:
                    return left
                raise MagicTypeError(f"operator {expr.op} not supported for these types")
            if expr.op in {"-", "*", "/", "%"}:
                if (
                    expr.op == "-"
                    and left == MagicType.INT
                    and isinstance(expr.left, Constant)
                    and expr.left.value == 0
                    and is_numeric_type(right)
                ):
                    return right
                if is_numeric_type(left) and left == right:
                    return left
                raise MagicTypeError(f"operator {expr.op} requires operands of the same numeric type")
            if expr.op == "//":
                if is_integer_type(left) and left == right:
                    return left
                if is_numeric_type(left) and left == right:
                    raise MagicTypeError(
                        "operator // requires integer operands; use / for floats"
                    )
                raise MagicTypeError("operator // requires operands of the same integer type")
            if expr.op == "**":
                if is_numeric_type(left) and left == right:
                    return left
                raise MagicTypeError("operator ** requires operands of the same numeric type")
            if expr.op in {"&", "|", "^", "<<", ">>"}:
                if left == MagicType.BOOL or right == MagicType.BOOL:
                    raise MagicTypeError(
                        f"operator {expr.op} does not accept bool; "
                        "use `and` / `or` / `not` for logic"
                    )
                if is_integer_type(left) and left == right:
                    return left
                raise MagicTypeError(
                    f"operator {expr.op} requires operands of the same integer type"
                )
            raise MagicTypeError(f"unsupported operator: {expr.op}")
        if isinstance(expr, BoolOp):
            left = self._check_expr(expr.left)
            right = self._check_expr(expr.right)
            for side, side_type in (("left", left), ("right", right)):
                if side_type != MagicType.BOOL:
                    raise MagicTypeError(
                        f"`{expr.op}` requires bool operands, got {side_type.value} "
                        f"on the {side}",
                        line=expr.line,
                        col=expr.col,
                    )
            return MagicType.BOOL
        if isinstance(expr, UnaryOp):
            operand = self._check_expr(expr.operand)
            if expr.op == "not":
                if operand != MagicType.BOOL:
                    raise MagicTypeError(
                        f"`not` requires a bool operand, got {operand.value}",
                        line=expr.line,
                        col=expr.col,
                    )
                return MagicType.BOOL
            if expr.op == "~":
                if operand == MagicType.BOOL or not is_integer_type(operand):
                    raise MagicTypeError(
                        f"`~` requires an integer operand, got {operand.value}",
                        line=expr.line,
                        col=expr.col,
                    )
                return operand
            raise MagicTypeError(f"unsupported unary operator: {expr.op}")
        if isinstance(expr, IfExpr):
            test = self._check_expr(expr.test)
            if test != MagicType.BOOL and not is_integer_type(test):
                raise MagicTypeError(
                    "conditional expression test must be int or bool",
                    line=expr.line,
                    col=expr.col,
                )
            body = self._check_expr(expr.body)
            orelse = self._check_expr(expr.orelse)
            if body != orelse:
                raise MagicTypeError(
                    "conditional expression branches must have the same type, got "
                    f"{body.value} and {orelse.value}",
                    line=expr.line,
                    col=expr.col,
                )
            return body
        if isinstance(expr, FormattedString):
            for part in expr.parts:
                if isinstance(part, str):
                    continue
                part_type = self._check_expr(part)
                if not self._is_formattable(part_type):
                    raise MagicTypeError(
                        f"cannot interpolate {part_type.value} into an f-string; "
                        "supported types are str, bool and the numeric types",
                        line=expr.line,
                        col=expr.col,
                    )
            return MagicType.STR
        if isinstance(expr, SliceExpr):
            return self._check_slice(expr)
        if isinstance(expr, ListComp):
            return self._check_list_comp(expr)
        if isinstance(expr, Compare):
            overloaded = self._check_compare_overload(expr)
            if overloaded is not None:
                return overloaded
            left = self._check_expr(expr.left)
            right = self._check_expr(expr.right)
            if left != right:
                if left == MagicType.TYPE and right == MagicType.TYPE:
                    if expr.op not in {"==", "!="}:
                        raise MagicTypeError("type values support only == and !=")
                    return MagicType.BOOL
                raise MagicTypeError("comparison requires operands of the same type")
            if left == MagicType.TYPE:
                if expr.op not in {"==", "!="}:
                    raise MagicTypeError("type values support only == and !=")
                return MagicType.BOOL
            if not is_numeric_type(left) and left != MagicType.BOOL:
                raise MagicTypeError("comparison requires numeric or bool operands")
            return MagicType.BOOL
        if isinstance(expr, GenericInstantiate):
            kind, target = self._instantiate_generic_explicit(expr)
            if kind == "class":
                class_info = self.classes[target]
                init_sig = class_info.methods["__init__"]
                expected_args = len(init_sig.params) - 1
                if len(expr.args) != expected_args:
                    raise MagicTypeError(
                        f"{expr.name}() expects {expected_args} arguments, got {len(expr.args)}"
                    )
                for arg, expected, ann in zip(
                    expr.args, init_sig.params[1:], init_sig.param_annotations[1:], strict=True
                ):
                    arg_type = self._check_expr(arg)
                    self._check_collection_argument(arg, arg_type, ann)
                    if arg_type != expected:
                        raise MagicTypeError(
                            f"argument type mismatch for {expr.name}(): "
                            f"expected {expected.value}, got {arg_type.value}"
                        )
                return MagicType.CLASS
            sig = self.functions[target]
            if target in self.unsafe_functions and self.unsafe_depth <= 0:
                raise MagicTypeError(f"call to unsafe fn `{target}` requires an unsafe: block")
            if len(expr.args) != len(sig.params):
                raise MagicTypeError(
                    f"{expr.name}() expects {len(sig.params)} arguments, got {len(expr.args)}"
                )
            for arg, expected, expected_ann in zip(
                expr.args, sig.params, sig.param_annotations, strict=True
            ):
                self._check_call_argument(arg, expected, expected_ann)
            return sig.return_type
        if isinstance(expr, Call):
            if expr.func == "type":
                if len(expr.args) != 1:
                    raise MagicTypeError("type() expects 1 argument")
                self._check_expr(expr.args[0])
                return MagicType.TYPE
            if expr.func == "isinstance":
                if len(expr.args) != 2:
                    raise MagicTypeError("isinstance() expects 2 arguments")
                self._check_expr(expr.args[0])
                self._check_type_value_expr(expr.args[1])
                return MagicType.BOOL
            if expr.func == "Some":
                if len(expr.args) != 1:
                    raise MagicTypeError("Some() expects 1 argument")
                self._check_expr(expr.args[0])
                return MagicType.OPTION
            if expr.func == "None":
                if len(expr.args) != 0:
                    raise MagicTypeError("None() expects 0 arguments")
                return MagicType.OPTION
            if expr.func == "Ok":
                if len(expr.args) != 1:
                    raise MagicTypeError("Ok() expects 1 argument")
                self._check_expr(expr.args[0])
                return MagicType.RESULT
            if expr.func == "Err":
                if len(expr.args) != 1:
                    raise MagicTypeError("Err() expects 1 argument")
                self._check_expr(expr.args[0])
                return MagicType.RESULT
            if expr.func == "typeid":
                if len(expr.args) != 1:
                    raise MagicTypeError("typeid() expects 1 argument")
                self._check_expr(expr.args[0])
                return MagicType.INT
            if is_cast_function(expr.func):
                target = cast_target_type(expr.func)
                assert target is not None
                if len(expr.args) != 1:
                    raise MagicTypeError(f"{expr.func}() expects 1 argument, got {len(expr.args)}")
                arg_type = self._check_expr(expr.args[0])
                if arg_type != MagicType.BOOL and not is_numeric_type(arg_type):
                    raise MagicTypeError(f"{expr.func}() requires a numeric or bool argument")
                return target
            if expr.func == "len":
                if len(expr.args) != 1:
                    raise MagicTypeError("len() expects 1 argument")
                arg_type = self._check_expr(expr.args[0])
                if arg_type == MagicType.LIST:
                    return MagicType.INT
                if arg_type == MagicType.STR:
                    return MagicType.INT
                raise MagicTypeError("len() requires list or str")
            if expr.func == "append":
                if len(expr.args) != 2:
                    raise MagicTypeError("append() expects 2 arguments")
                list_type = self._check_expr(expr.args[0])
                if list_type != MagicType.LIST:
                    raise MagicTypeError("append() first argument must be a list")
                value_type = self._check_expr(expr.args[1])
                if isinstance(expr.args[0], Name):
                    expected = self._list_element_for_var(expr.args[0].id)
                    if value_type != expected:
                        raise MagicTypeError(
                            f"append value must be {expected.value}, got {value_type.value}"
                        )
                return MagicType.VOID
            if expr.func == "__rc_upgrade":
                if len(expr.args) != 1:
                    raise MagicTypeError("__rc_upgrade() expects 1 argument")
                if not isinstance(expr.args[0], Name):
                    raise MagicTypeError("__rc_upgrade() requires a weak variable")
                weak_ann = self.var_annotations.get(expr.args[0].id)
                if not isinstance(weak_ann, WeakType):
                    raise MagicTypeError("__rc_upgrade() requires a weak variable")
                self._check_expr(expr.args[0])
                return MagicType.CLASS
            if expr.func == "__chan_send":
                if len(expr.args) != 2:
                    raise MagicTypeError("__chan_send() expects 2 arguments")
                self._check_expr(expr.args[0])
                self._require_send(expr.args[1], "channel send")
                value_type = self._check_expr(expr.args[1])
                if value_type not in {MagicType.INT, MagicType.INT64}:
                    raise MagicTypeError("channel send MVP requires int or int64 value")
                return MagicType.INT
            if expr.func == "__arc_obj_ptr":
                if len(expr.args) != 1:
                    raise MagicTypeError("__arc_obj_ptr() expects 1 argument")
                if not isinstance(expr.args[0], Name):
                    raise MagicTypeError("__arc_obj_ptr() requires an Arc variable")
                src_ann = self.var_annotations.get(expr.args[0].id)
                if not isinstance(src_ann, ArcType):
                    raise MagicTypeError("__arc_obj_ptr() requires an Arc variable")
                self._check_expr(expr.args[0])
                return MagicType.INT64
            if expr.func in self.locals and self.locals[expr.func] == MagicType.FN:
                fn_ann = self.fn_type_annotations.get(expr.func)
                if fn_ann is None:
                    raise MagicTypeError(f"undefined fn variable: {expr.func}")
                return self._check_fn_call(fn_ann, expr.args)
            kind, target = self._instantiate_generic_call(expr)
            if kind == "class":
                class_info = self.classes[target]
                init_class = self._resolve_init_class(target)
                init_sig = class_info.methods["__init__"]
                expected_args = len(init_sig.params) - 1
                if len(expr.args) != expected_args:
                    raise MagicTypeError(
                        f"{expr.func}() expects {expected_args} arguments, got {len(expr.args)}"
                    )
                for arg, expected, ann in zip(
                    expr.args, init_sig.params[1:], init_sig.param_annotations[1:], strict=True
                ):
                    arg_type = self._check_expr(arg)
                    self._check_collection_argument(arg, arg_type, ann)
                    if arg_type != expected:
                        raise MagicTypeError(
                            f"argument type mismatch for {expr.func}(): "
                            f"expected {expected.value}, got {arg_type.value}"
                        )
                return MagicType.CLASS
            sig = self.functions[target]
            if target in self.unsafe_functions and self.unsafe_depth <= 0:
                raise MagicTypeError(f"call to unsafe fn `{target}` requires an unsafe: block")
            if len(expr.args) != len(sig.params):
                raise MagicTypeError(
                    f"{expr.func}() expects {len(sig.params)} arguments, got {len(expr.args)}"
                )
            for arg, expected, expected_ann in zip(
                expr.args, sig.params, sig.param_annotations, strict=True
            ):
                self._check_call_argument(arg, expected, expected_ann)
            if target in self.async_functions:
                return MagicType.CLASS
            return sig.return_type
        if isinstance(expr, CallExpr):
            if isinstance(expr.callee, LambdaExpr):
                self._check_lambda(expr.callee)
            fn_ann = self._resolve_fn_value_type(expr.callee)
            if fn_ann is None:
                callee_type = self._check_expr(expr.callee)
                raise MagicTypeError(
                    f"indirect call requires fn(...) type, got {callee_type.value}"
                )
            return self._check_fn_call(fn_ann, expr.args)
        if isinstance(expr, Attribute):
            if isinstance(expr.obj, Name):
                enum_type = self._enum_type_for_name(expr.obj.id)
                if enum_type is not None:
                    return MagicType.ENUM
                adt_ann = self.var_annotations.get(expr.obj.id)
                if isinstance(adt_ann, OptionType):
                    if expr.attr == "tag":
                        return MagicType.INT
                    if expr.attr == "value":
                        return self._concrete_magic_type(adt_ann.inner)
                    raise MagicTypeError(f"Option has no field `{expr.attr}`")
                if isinstance(adt_ann, ResultType):
                    if expr.attr == "tag":
                        return MagicType.INT
                    if expr.attr == "value":
                        return self._concrete_magic_type(adt_ann.ok_type)
                    if expr.attr == "error":
                        return self._concrete_magic_type(adt_ann.err_type)
                    raise MagicTypeError(f"Result has no field `{expr.attr}`")
            if isinstance(expr.obj, Name) and expr.obj.id in self.modules:
                module_name = self.modules[expr.obj.id]
                symbol = module_symbol_name(module_name, expr.attr)
                if symbol in self.functions:
                    return MagicType.CLASS
                if symbol in self.classes:
                    return MagicType.CLASS
                raise MagicTypeError(f"module {module_name} has no export: {expr.attr}")
            obj_type, class_name = self._check_attribute_target(expr.obj)
            if obj_type != MagicType.CLASS or class_name is None:
                raise MagicTypeError("attribute access requires class instance")
            class_info = self.classes[class_name]
            if expr.attr not in class_info.fields:
                raise MagicTypeError(f"undefined field: {class_name}.{expr.attr}")
            return self._resolve_field_type(class_info.fields[expr.attr])
        if isinstance(expr, MethodCall):
            if isinstance(expr.obj, Name):
                enum_type = self._enum_type_for_name(expr.obj.id)
                if enum_type is not None:
                    return MagicType.ENUM
            if isinstance(expr.obj, Name) and expr.obj.id in self.modules:
                module_name = self.modules[expr.obj.id]
                class_name = module_symbol_name(module_name, expr.method)
                if class_name in self.classes:
                    class_info = self.classes[class_name]
                    init_sig = class_info.methods["__init__"]
                    expected_args = len(init_sig.params) - 1
                    if len(expr.args) != expected_args:
                        raise MagicTypeError(
                            f"{expr.method}() expects {expected_args} arguments, got {len(expr.args)}"
                        )
                    for arg, expected, ann in zip(
                        expr.args, init_sig.params[1:], init_sig.param_annotations[1:], strict=True
                    ):
                        arg_type = self._check_expr(arg)
                        self._check_collection_argument(arg, arg_type, ann)
                        if arg_type != expected:
                            raise MagicTypeError(
                                f"argument type mismatch for {expr.method}(): "
                                f"expected {expected.value}, got {arg_type.value}"
                            )
                    return MagicType.CLASS
                func_name = module_symbol_name(module_name, expr.method)
                if func_name in self.private_functions:
                    raise MagicTypeError(
                        f"cannot access private function `{expr.method}` from module `{module_name}`",
                        line=expr.line,
                        col=expr.col,
                    )
                if func_name not in self.functions:
                    raise MagicTypeError(f"undefined function: {module_name}.{expr.method}")
                sig = self.functions[func_name]
                if len(expr.args) != len(sig.params):
                    raise MagicTypeError(
                        f"{expr.method}() expects {len(sig.params)} arguments, got {len(expr.args)}"
                    )
                for arg, expected, expected_ann in zip(
                    expr.args, sig.params, sig.param_annotations, strict=True
                ):
                    self._check_call_argument(arg, expected, expected_ann)
                return sig.return_type
            obj_type, class_name = self._check_attribute_target(expr.obj)
            if obj_type != MagicType.CLASS or class_name is None:
                raise MagicTypeError("method call requires class instance")
            class_info = self.classes[class_name]
            if expr.method in class_info.fields:
                field_ann = class_info.fields[expr.method]
                resolved_field = self._resolve_annotation(field_ann)
                if isinstance(resolved_field, FnType):
                    return self._check_fn_call(resolved_field, expr.args)
            if expr.method not in class_info.methods:
                blanket_error = self._blanket_method_bound_error(class_name, expr.method)
                if blanket_error is not None:
                    raise MagicTypeError(blanket_error)
                raise MagicTypeError(f"undefined method: {class_name}.{expr.method}")
            sig = class_info.methods[expr.method]
            expected_args = len(sig.params) - 1
            if len(expr.args) != expected_args:
                raise MagicTypeError(
                    f"{expr.method}() expects {expected_args} arguments, got {len(expr.args)}"
                )
            for arg, expected, ann in zip(
                expr.args, sig.params[1:], sig.param_annotations[1:], strict=True
            ):
                arg_type = self._check_expr(arg)
                self._check_collection_argument(arg, arg_type, ann)
                if arg_type != expected:
                    raise MagicTypeError(
                        f"argument type mismatch for {expr.method}(): "
                        f"expected {expected.value}, got {arg_type.value}"
                    )
            return sig.return_type
        if isinstance(expr, TupleExpr):
            for element in expr.elements:
                self._check_expr(element)
            return MagicType.TUPLE
        if isinstance(expr, ListLiteral):
            self._check_list_literal(expr)
            return MagicType.LIST
        if isinstance(expr, Subscript):
            container_type = self._check_expr(expr.value)
            if container_type == MagicType.CLASS:
                return self._check_index_overload(expr)
            if container_type != MagicType.LIST:
                raise MagicTypeError("subscript requires list")
            index_type = self._check_expr(expr.index)
            if index_type != MagicType.INT:
                raise MagicTypeError("list index must be int")
            return self._subscript_element_type(expr.value, container_type)
        if isinstance(expr, SuperCall):
            if self.current_class is None:
                raise MagicTypeError("super() outside of class method")
            if expr.method is None:
                raise MagicTypeError("super() must be followed by a method call")
            parent_class = self._resolve_super_method_class(self.current_class, expr.method)
            parent_info = self.classes[parent_class]
            if expr.method not in parent_info.methods:
                raise MagicTypeError(f"undefined method: {parent_class}.{expr.method}")
            sig = parent_info.methods[expr.method]
            expected_args = len(sig.params) - 1
            if len(expr.args) != expected_args:
                raise MagicTypeError(
                    f"{expr.method}() expects {expected_args} arguments, got {len(expr.args)}"
                )
            for arg, expected, ann in zip(
                expr.args, sig.params[1:], sig.param_annotations[1:], strict=True
            ):
                arg_type = self._check_expr(arg)
                self._check_collection_argument(arg, arg_type, ann)
                if arg_type != expected:
                    raise MagicTypeError(
                        f"argument type mismatch for {expr.method}(): "
                        f"expected {expected.value}, got {arg_type.value}"
                    )
            return sig.return_type
        if isinstance(expr, Pass):
            return MagicType.VOID
        raise MagicTypeError(f"unsupported expression: {type(expr).__name__}")

    def _check_attribute_target(self, expr: Expr) -> tuple[MagicType, str | None]:
        if isinstance(expr, Attribute):
            obj_type, class_name = self._check_attribute_target(expr.obj)
            if obj_type != MagicType.CLASS or class_name is None:
                raise MagicTypeError("invalid attribute target")
            class_info = self.classes[class_name]
            if expr.attr not in class_info.fields:
                raise MagicTypeError(f"undefined field: {class_name}.{expr.attr}")
            field_ann = self._resolve_annotation(class_info.fields[expr.attr])
            nested_class: str | None = None
            if isinstance(field_ann, TypeParam) and field_ann.name in self.class_defs:
                nested_class = field_ann.name
            elif isinstance(field_ann, (RcType, WeakType)):
                inner = field_ann.inner
                if isinstance(inner, TypeParam):
                    nested_class = inner.name
            elif isinstance(field_ann, ListType):
                nested_class = list_element_class_name(field_ann)
            return self._resolve_field_type(field_ann), nested_class
        if isinstance(expr, Subscript):
            elem_type = self._subscript_element_type(expr.value, MagicType.LIST)
            return elem_type, self._subscript_element_class(expr.value)
        if isinstance(expr, Name):
            if expr.id == "self" and self.current_class is not None:
                return MagicType.CLASS, self.current_class
            if expr.id in self.modules:
                return MagicType.CLASS, None
            if expr.id not in self.locals:
                raise MagicTypeError(f"undefined variable: {expr.id}")
            var_type = self.locals[expr.id]
            if var_type == MagicType.CLASS:
                return MagicType.CLASS, self._class_name_for_var(expr.id)
            return var_type, None
        raise MagicTypeError("invalid attribute target")

    def _class_name_for_var(self, var_name: str) -> str | None:
        if var_name in self.instance_classes:
            return self.instance_classes[var_name]
        if var_name in self.imported_names:
            mangled = self.imported_names[var_name]
            if mangled in self.classes:
                return mangled
        if var_name == "self":
            return self.current_class
        return None

    def _stmt_list_always_raises(self, stmts: list[Stmt]) -> bool:
        if not stmts:
            return False
        for stmt in reversed(stmts):
            if isinstance(stmt, Raise):
                return True
            if isinstance(stmt, If):
                if self._stmt_list_always_raises(stmt.body) and self._stmt_list_always_raises(
                    stmt.orelse
                ):
                    return True
        return False

    def _stmt_list_always_returns(self, stmts: list[Stmt]) -> bool:
        if not stmts:
            return False
        for stmt in reversed(stmts):
            if isinstance(stmt, Return):
                return True
            if isinstance(stmt, Try):
                if stmt.handlers and all(
                    self._stmt_list_always_returns(handler.body) for handler in stmt.handlers
                ):
                    if self._stmt_list_always_returns(stmt.body):
                        return True
                    if self._stmt_list_always_raises(stmt.body):
                        return True
            if isinstance(stmt, If):
                if self._stmt_list_always_returns(stmt.body) and self._stmt_list_always_returns(
                    stmt.orelse
                ):
                    return True
            if isinstance(stmt, Match):
                if stmt.cases and all(
                    self._stmt_list_always_returns(case.body) for case in stmt.cases
                ):
                    return True
        return False


def typecheck(program: Program, *, checked_bodies: CheckedBodies | None = None) -> int:
    """Type-check a parsed program; return the number of unique specializations."""
    checker = TypeChecker()
    checker.check(program, checked_bodies=checked_bodies)
    return checker.monomorphizations


def typecheck_with_result(
    program: Program,
    *,
    source_file: str | None = None,
    collect: bool = True,
) -> TypeCheckResult:
    """Type-check a program and return diagnostics plus exported symbols."""
    if not collect:
        checker = TypeChecker(source_file=source_file or program.source_file)
        checker.check(program)
        return TypeCheckResult(diagnostics=[], symbols=checker.export_symbols())

    collector = DiagnosticCollector(file=source_file or program.source_file)
    checker = TypeChecker(collector=collector, source_file=source_file or program.source_file)
    checker.check(program)
    return TypeCheckResult(
        diagnostics=collector.diagnostics,
        symbols=checker.export_symbols(),
    )
