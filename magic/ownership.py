"""Static ownership and borrow checking for Magic programs.

This pass implements a Rust-inspired ownership model on top of the Magic AST.
It runs after type checking and before code generation (see compile.py).
"""

from __future__ import annotations

from dataclasses import dataclass

from magic.ast_nodes import (
    AnnAssign,
    Assign,
    Attribute,
    AttributeAssign,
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
    Print,
    Program,
    Param,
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
    UnsafeBlock,
    While,
)
from magic.async_transform import async_task_class_name
from magic.builtins import BUILTIN_FUNCTIONS, BUILTIN_LIST_RETURN_ELEMENTS
from magic.closure_analysis import annotate_lambda_captures
from magic.diagnostics import DiagnosticCollector, OwnershipCheckResult
from magic.adt_unify import parse_bootstrap_adt_pattern
from magic.enum_codegen import enum_type_for_name, parse_enum_pattern
from magic.errors import MagicCompileError
from magic.inheritance import compute_mro, flatten_fields
from magic.modules import module_symbol_name
from magic.numeric import is_numeric_type
from magic.thread_handles import inject_join_handle
from magic.trait_lower import DROP_METHOD
from magic.type_registry import is_known_type_name, resolve_type_annotation
from magic.types import (
    ArcType,
    FnType,
    ListType,
    MagicType,
    OptionType,
    ResultType,
    RcType,
    TupleType,
    TypeAnnotation,
    TypeParam,
    WeakType,
    arc_inner_class_name,
    arc_types_compatible,
    list_element_class_name,
    list_element_type,
    rc_inner_class_name,
    rc_types_compatible,
    weak_matches_rc,
)


class MagicOwnershipError(MagicCompileError):
    """Raised when static ownership / borrow checking fails."""


class UseMode:
    COPY = "copy"
    MOVE = "move"
    BORROW_SHARED = "borrow_shared"
    BORROW_MUT = "borrow_mut"


@dataclass
class VarOwnership:
    magic_type: MagicType
    state: str = "owned"
    borrow: str | None = None
    lender: str | None = None
    env_moved: bool = False


@dataclass
class FunctionSig:
    params: list[tuple[str, MagicType, str | None]]
    param_annotations: list[TypeAnnotation | None]
    return_type: MagicType


@dataclass
class ClassInfo:
    name: str
    fields: dict[str, MagicType]
    methods: dict[str, FunctionSig]
    resolution_order: list[str]


def is_copy_type(magic_type: MagicType) -> bool:
    return magic_type in {MagicType.BOOL, MagicType.TYPE, MagicType.FN} or is_numeric_type(magic_type)


def is_rc_copy_annotation(annotation: TypeAnnotation | None) -> bool:
    return isinstance(annotation, RcType)


def is_arc_copy_annotation(annotation: TypeAnnotation | None) -> bool:
    return isinstance(annotation, ArcType)


def is_move_type(magic_type: MagicType) -> bool:
    return magic_type in {MagicType.STR, MagicType.LIST, MagicType.CLASS}


def check_ownership(program: Program, *, allow_rc_cycles: bool = False) -> None:
    """Run ownership analysis on a parsed Magic program."""
    OwnershipChecker(allow_rc_cycles=allow_rc_cycles).check(program)


def check_ownership_with_result(
    program: Program,
    *,
    allow_rc_cycles: bool = False,
    source_file: str | None = None,
    collect: bool = True,
) -> OwnershipCheckResult:
    """Run ownership analysis and optionally collect multiple diagnostics."""
    if not collect:
        check_ownership(program, allow_rc_cycles=allow_rc_cycles)
        return OwnershipCheckResult(diagnostics=[])

    collector = DiagnosticCollector(file=source_file or program.source_file)
    OwnershipChecker(
        allow_rc_cycles=allow_rc_cycles,
        collector=collector,
        source_file=source_file or program.source_file,
    ).check(program)
    return OwnershipCheckResult(diagnostics=collector.diagnostics)


class OwnershipChecker:
    """Walk the AST and enforce move / borrow rules."""

    def __init__(
        self,
        *,
        allow_rc_cycles: bool = False,
        collector: DiagnosticCollector | None = None,
        source_file: str | None = None,
    ) -> None:
        self.allow_rc_cycles = allow_rc_cycles
        self.collector = collector
        self.source_file = source_file
        self.program: Program | None = None
        self.classes: dict[str, ClassInfo] = {}
        self.functions: dict[str, FunctionSig] = {}
        self.function_return_annotations: dict[str, TypeAnnotation | None] = {}
        self.class_defs: dict[str, ClassDef] = {}
        self.modules: dict[str, str] = {}
        self.imported_names: dict[str, str] = {}
        self.pending_import_from: list[Import] = []
        self.locals: dict[str, VarOwnership] = {}
        self.instance_classes: dict[str, str] = {}
        self.list_element_types: dict[str, MagicType] = {}
        self.list_element_classes: dict[str, str] = {}
        self.list_type_annotations: dict[str, ListType] = {}
        self.var_annotations: dict[str, TypeAnnotation] = {}
        self.fn_type_annotations: dict[str, FnType] = {}
        self.current_class: str | None = None
        self.current_function: str | None = None
        self.shared_borrows: set[str] = set()
        self.mut_borrows: set[str] = set()
        self.loop_borrowed: set[str] = set()
        self.active_borrows: dict[str, set[str]] = {}
        self.env_loop_bindings: list[set[str]] = []
        self.function_param_names: set[str] = set()
        self.class_field_borrows: dict[str, dict[str, str | None]] = {}
        self.type_aliases: dict[str, TypeAnnotation] = {}
        self.pending_join_handles: set[str] = set()
        self.parallel_spawn_scopes: list[list[str]] = []
        self.constants: set[str] = set()
        self.const_types: dict[str, MagicType] = {}
        self.statics: set[str] = set()
        self.static_types: dict[str, MagicType] = {}
        self.auto_joined_handles: set[str] = set()
        self.let_bindings: set[str] = set()

    def _is_type_value_name(self, name: str) -> bool:
        return is_known_type_name(
            name,
            class_names=set(self.classes.keys()) | set(self.class_defs.keys()),
            type_aliases=set(self.type_aliases),
        )

    def _reset_borrow_state(self) -> None:
        self.shared_borrows = set()
        self.mut_borrows = set()

    def check(self, program: Program) -> None:
        self.program = program
        self.copy_classes = {cls.name for cls in program.classes if cls.derive_copy}
        self._inject_builtin_classes()
        inject_join_handle(program)
        for alias in program.type_aliases:
            self.type_aliases[alias.name] = alias.target
        if "bytes" not in self.type_aliases:
            self.type_aliases["bytes"] = ListType(element=MagicType.BYTE)
        for const_decl in program.constants:
            self.constants.add(const_decl.name)
            resolved = resolve_type_annotation(const_decl.type, type_aliases=self.type_aliases)
            if isinstance(resolved, MagicType):
                self.const_types[const_decl.name] = resolved
            elif isinstance(resolved, TupleType):
                self.const_types[const_decl.name] = MagicType.TUPLE
            else:
                self.const_types[const_decl.name] = MagicType.INT
        for static_decl in program.statics:
            # Borrows of a `static mut` are deliberately not tracked; that is the
            # contract the required `unsafe:` block stands for. Registering them
            # here only stops name resolution from failing.
            self.statics.add(static_decl.name)
            resolved = resolve_type_annotation(
                static_decl.type, type_aliases=self.type_aliases
            )
            self.static_types[static_decl.name] = (
                resolved if isinstance(resolved, MagicType) else MagicType.INT
            )
        for import_stmt in program.imports:
            if import_stmt.names is not None or import_stmt.star:
                self.pending_import_from.append(import_stmt)
            else:
                self._register_import(import_stmt)
        for class_def in program.classes:
            self.class_defs[class_def.name] = class_def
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
                raise MagicOwnershipError(
                    f"undefined or cyclic base class(es) for ownership: {bases}"
                )
        from magic.cycle import check_rc_cycles

        check_rc_cycles(
            program,
            self.class_defs,
            allow_rc_cycles=self.allow_rc_cycles,
        )
        for function in program.functions:
            if not function.type_params:
                self._register_function(function, None)
        for extern in program.extern_functions:
            ret = extern.return_type or MagicType.INT
            self.functions[extern.name] = FunctionSig(
                params=[self._param_from_ast(param) for param in extern.params],
                param_annotations=[param.type for param in extern.params],
                return_type=self._annotation_to_magic_type(ret),
            )
            self.function_return_annotations[extern.name] = ret
        for import_stmt in self.pending_import_from:
            self._register_import_from(import_stmt)
        self._register_implicit_stdlib()
        for class_def in program.classes:
            if class_def.type_params:
                continue
            for method in class_def.methods:
                self._register_function(method, class_def.name)
                self._check_function(method, class_def.name)
        for function in program.functions:
            if function.type_params:
                continue
            self._check_function(function, None)
        if program.top_level:
            self._check_top_level(program.top_level)

    def _inject_builtin_classes(self) -> None:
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
            fields: list[tuple[str, MagicType, str | None]] = []
            if name == "ActiveError":
                fields = [("message", MagicType.STR, None), ("code", MagicType.INT, None)]
            injected.append(
                ClassDef(
                    name=name,
                    type_params=[],
                    base_classes=bases,
                    fields=fields,
                    methods=[],
                )
            )
        if injected:
            self.program.classes = injected + self.program.classes

    def _register_implicit_stdlib(self) -> None:
        if "str" not in self.modules:
            self.modules["str"] = "str"
        if "str__len" not in self.functions:
            self.functions["str__len"] = FunctionSig(
                params=[("arg", MagicType.STR, None)],
                param_annotations=[MagicType.STR],
                return_type=MagicType.INT,
            )

    def _register_import(self, import_stmt: Import) -> None:
        alias = import_stmt.alias or import_stmt.module
        if alias in self.modules:
            raise MagicOwnershipError(f"module alias already defined: {alias}")
        self.modules[alias] = import_stmt.module

    def _register_import_from(self, import_stmt: Import) -> None:
        module = import_stmt.module
        if import_stmt.star:
            prefix = f"{module}__"
            for name in list(self.functions):
                if name.startswith(prefix):
                    local = name[len(prefix) :]
                    self._bind_import_name(local, name)
            for name in list(self.classes):
                if name.startswith(prefix):
                    local = name[len(prefix) :]
                    self._bind_import_name(local, name)
            return
        for name, alias in import_stmt.names or []:
            local = alias or name
            mangled = module_symbol_name(module, name)
            if mangled not in self.functions and mangled not in self.classes:
                template = self.class_defs.get(mangled)
                if template is None or not template.type_params:
                    raise MagicOwnershipError(f"module {module} has no export: {name}")
            self._bind_import_name(local, mangled)

    def _bind_import_name(self, local: str, mangled: str) -> None:
        if local in self.imported_names:
            raise MagicOwnershipError(f"import name already defined: {local}")
        if local in self.modules:
            raise MagicOwnershipError(f"import name conflicts with module alias: {local}")
        self.imported_names[local] = mangled

    def _register_class(self, class_def: ClassDef) -> None:
        field_order = flatten_fields(class_def, self.class_defs)
        try:
            resolution_order = compute_mro(class_def.name, self.class_defs)
        except MagicCompileError as exc:
            raise MagicOwnershipError(str(exc)) from exc
        methods: dict[str, FunctionSig] = {}
        for base_name in reversed(resolution_order[1:]):
            methods.update(self.classes[base_name].methods)
        for method in class_def.methods:
            methods[method.name] = self._function_sig_from_def(method, class_def.name)
        self.classes[class_def.name] = ClassInfo(
            name=class_def.name,
            fields={name: self._resolve_annotation(ann) for name, ann, _borrow in field_order},
            methods=methods,
            resolution_order=resolution_order,
        )
        self.class_field_borrows[class_def.name] = {
            name: borrow for name, _ann, borrow in field_order
        }

    def _param_from_ast(self, param: Param) -> tuple[str, MagicType, str | None]:
        magic_type = self._annotation_to_magic_type(param.type or MagicType.INT)
        return param.name, magic_type, param.borrow

    def _resolve_annotation(self, annotation: TypeAnnotation) -> TypeAnnotation:
        return resolve_type_annotation(annotation, type_aliases=self.type_aliases)

    def _annotation_to_magic_type(self, annotation: TypeAnnotation) -> MagicType:
        resolved = self._resolve_annotation(annotation)
        if isinstance(resolved, FnType):
            return MagicType.FN
        if isinstance(resolved, TypeParam):
            if resolved.name in self.class_defs:
                return MagicType.CLASS
            return MagicType.INT
        if isinstance(resolved, ListType):
            return MagicType.LIST
        if isinstance(resolved, TupleType):
            return MagicType.TUPLE
        if isinstance(resolved, (RcType, WeakType)):
            return self._annotation_to_magic_type(resolved.inner)
        return resolved

    def _own_err(
        self,
        message: str,
        node: object | None = None,
    ) -> MagicOwnershipError:
        line = getattr(node, "line", None) if node is not None else None
        col = getattr(node, "col", None) if node is not None else None
        return MagicOwnershipError(message, line=line, col=col)

    def _source_path(self) -> str | None:
        if self.source_file is not None:
            return self.source_file
        if self.program is not None:
            return self.program.source_file
        return None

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
        except MagicOwnershipError as exc:
            if self.collector is None:
                raise
            self.collector.report_from_error(exc, code="ownership-error", file=self._source_path())

    def _function_sig_from_def(
        self, function: FunctionDef, class_name: str | None
    ) -> FunctionSig:
        params: list[tuple[str, MagicType, str | None]] = []
        param_annotations: list[TypeAnnotation | None] = []
        param_items = list(function.params)
        if class_name is not None:
            params.append(("self", MagicType.CLASS, "ref"))
            param_annotations.append(None)
            if param_items and param_items[0].name == "self":
                param_items = param_items[1:]
        for param in param_items:
            params.append(self._param_from_ast(param))
            param_annotations.append(param.type)
        return_type = self._annotation_to_magic_type(function.return_type or MagicType.INT)
        if class_name is not None and function.name == "__init__":
            return_type = MagicType.VOID
        return FunctionSig(
            params=params,
            param_annotations=param_annotations,
            return_type=return_type,
        )

    def _register_function(self, function: FunctionDef, class_name: str | None) -> None:
        key = self._function_key(function.name, class_name)
        self.functions[key] = self._function_sig_from_def(function, class_name)
        self.function_return_annotations[key] = function.return_type

    def _function_key(self, name: str, class_name: str | None) -> str:
        if class_name is None:
            return name
        return f"{class_name}_{name}"

    def _function_return_class_name(self, func_name: str) -> str | None:
        assert self.program is not None
        for function in self.program.functions:
            if function.name != func_name:
                continue
            ret = function.return_type
            if isinstance(ret, TypeParam) and ret.name in self.class_defs:
                return ret.name
        return None

    def _check_function(self, function: FunctionDef, class_name: str | None) -> None:
        self.locals = {}
        self.instance_classes = {}
        self.list_element_types = {}
        self.list_element_classes = {}
        self.list_type_annotations = {}
        self.var_annotations = {}
        self.fn_type_annotations = {}
        self.loop_borrowed = set()
        self.env_loop_bindings = []
        self.active_borrows = {}
        self.pending_join_handles = set()
        self.parallel_spawn_scopes = []
        self.auto_joined_handles = set()
        self.let_bindings = set()
        self.current_class = class_name
        self.current_function = self._function_key(function.name, class_name)
        sig = self.functions[self.current_function]
        self.function_param_names = {name for name, _, _ in sig.params if name != "self"}
        if class_name is not None:
            borrow = "mut" if function.name == DROP_METHOD else None
            self.locals["self"] = VarOwnership(MagicType.CLASS, "owned", borrow=borrow)
            self.instance_classes["self"] = class_name
        param_items = list(function.params)
        if class_name is not None and param_items and param_items[0].name == "self":
            param_items = param_items[1:]
        body_params = [p for p in sig.params if p[0] != "self"]
        for param, (_, magic_type, borrow) in zip(param_items, body_params, strict=True):
            self.locals[param.name] = VarOwnership(magic_type, "owned", borrow=borrow)
            if isinstance(param.type, (RcType, WeakType)):
                self.var_annotations[param.name] = param.type
                class_name = rc_inner_class_name(
                    param.type if isinstance(param.type, RcType) else RcType(inner=param.type.inner)
                )
                if class_name is not None:
                    self.instance_classes[param.name] = class_name
            elif isinstance(param.type, ArcType):
                self.var_annotations[param.name] = param.type
                arc_class = arc_inner_class_name(param.type)
                if arc_class is not None:
                    self.instance_classes[param.name] = arc_class
            elif isinstance(param.type, TypeParam) and param.type.name in self.class_defs:
                self.instance_classes[param.name] = param.type.name
            if isinstance(param.type, ListType):
                self.list_type_annotations[param.name] = param.type
                self.list_element_types[param.name] = list_element_type(param.type)
                list_class = list_element_class_name(param.type)
                if list_class is not None:
                    self.list_element_classes[param.name] = list_class
            resolved_param = self._resolve_annotation(param.type) if param.type is not None else None
            if isinstance(resolved_param, FnType):
                self.fn_type_annotations[param.name] = resolved_param
        for stmt in function.body:
            self._check_stmt_guarded(stmt)
        for handle_name in self.pending_join_handles:
            if handle_name not in self.auto_joined_handles:
                raise MagicOwnershipError(
                    f"JoinHandle `{handle_name}` must be joined before scope end"
                )
        self._drop_locals_at_end(set(self.locals))

    def _check_top_level(self, stmts: list[Stmt]) -> None:
        saved_locals = dict(self.locals)
        saved_instances = dict(self.instance_classes)
        saved_lists = dict(self.list_element_types)
        self.locals = {}
        self.instance_classes = {}
        self.list_element_types = {}
        self.list_element_classes = {}
        self.list_type_annotations = {}
        for stmt in stmts:
            self._check_stmt_guarded(stmt)
        self._drop_locals_at_end(set(self.locals))
        self.locals = saved_locals
        self.instance_classes = saved_instances
        self.list_element_types = saved_lists

    def _drop_locals_at_end(self, names: set[str]) -> None:
        for name in names:
            if name not in self.locals:
                continue
            state = self.locals[name]
            if state.borrow in {"ref", "mut"}:
                continue
            if state.state == "owned" and is_move_type(state.magic_type):
                state.state = "moved"

    def _check_stmt(self, stmt: Stmt) -> None:
        self._reset_borrow_state()
        if isinstance(stmt, AnnAssign):
            self._check_ann_assign(stmt)
        elif isinstance(stmt, Assign):
            self._check_assign(stmt)
        elif isinstance(stmt, AttributeAssign):
            self._check_attribute_assign(stmt)
        elif isinstance(stmt, SubscriptAssign):
            self._check_subscript_assign(stmt)
        elif isinstance(stmt, TupleUnpack):
            self._check_tuple_unpack(stmt)
        elif isinstance(stmt, Return):
            self._check_return(stmt)
        elif isinstance(stmt, If):
            self._check_if(stmt)
        elif isinstance(stmt, While):
            self._check_while(stmt)
        elif isinstance(stmt, For):
            self._check_for(stmt)
        elif isinstance(stmt, ParFor):
            self._check_par_for(stmt)
        elif isinstance(stmt, ParallelBlock):
            self._check_parallel_block(stmt)
        elif isinstance(stmt, Print):
            self._check_expr(stmt.value, UseMode.BORROW_SHARED)
        elif isinstance(stmt, (Break, Continue)):
            return
        elif isinstance(stmt, Pass):
            return
        elif isinstance(stmt, ExprStmt):
            value_type = self._check_expr(stmt.expr, UseMode.COPY)
            if value_type != MagicType.VOID:
                raise MagicOwnershipError("expression statement must be a void call")
        elif isinstance(stmt, Try):
            self._check_try(stmt)
        elif isinstance(stmt, Raise):
            self._check_raise(stmt)
        elif isinstance(stmt, Match):
            self._check_expr(stmt.subject, UseMode.MOVE)
            subject_ann = None
            if isinstance(stmt.subject, Name):
                subject_ann = self.var_annotations.get(stmt.subject.id)
            for case in stmt.cases:
                parsed = parse_enum_pattern(case.pattern, self.program.enum_types)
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
                            magic_t = self._annotation_to_magic_type(payload_ann)
                            self.locals[field_names[0]] = VarOwnership(magic_t, "owned")
                    else:
                        enum_type = self.program.enum_types.get(_enum_name)
                        if enum_type is not None:
                            variant = next(
                                (v for v in enum_type.variants if v.name == variant_name), None
                            )
                            if variant is not None:
                                for (field_name, field_ann), bind_name in zip(
                                    variant.fields, field_names, strict=False
                                ):
                                    magic_t = self._annotation_to_magic_type(field_ann)
                                    self.locals[bind_name] = VarOwnership(magic_t, "owned")
                if case.guard is not None:
                    self._check_expr(case.guard, UseMode.BORROW_SHARED)
                self._check_block_body(case.body)
        elif isinstance(stmt, UnsafeBlock):
            self._check_block_body(stmt.body)
        else:
            raise MagicOwnershipError(f"unsupported statement: {type(stmt).__name__}")

    def _check_ann_assign(self, stmt: AnnAssign) -> None:
        if stmt.name in self.locals and self.locals[stmt.name].borrow in {"ref", "mut"}:
            raise self._own_err(f"cannot reassign borrowed parameter `{stmt.name}`", stmt)
        if isinstance(stmt.type, RcType):
            self._check_rc_ann_assign(stmt)
            return
        if isinstance(stmt.type, ArcType):
            self._check_arc_ann_assign(stmt)
            return
        if isinstance(stmt.type, WeakType):
            self._check_weak_ann_assign(stmt)
            return
        resolved_ann = self._resolve_annotation(stmt.type)
        if isinstance(resolved_ann, FnType):
            if stmt.value is not None:
                self._check_expr(stmt.value, UseMode.COPY)
            self.locals[stmt.name] = VarOwnership(MagicType.FN, "owned")
            self.fn_type_annotations[stmt.name] = resolved_ann
            return
        magic_type = self._annotation_to_magic_type(stmt.type)
        if stmt.borrow:
            if stmt.value is None or not isinstance(stmt.value, Name):
                raise self._own_err("borrow binding requires `ref/mut y: T = x` with a name", stmt)
            lender = stmt.value.id
            use_mode = UseMode.BORROW_SHARED if stmt.borrow == "ref" else UseMode.BORROW_MUT
            self._use_name(lender, use_mode, context="borrow binding", node=stmt.value)
            if stmt.name in self.locals and is_move_type(magic_type):
                self._drop_binding(stmt.name)
            self.locals[stmt.name] = VarOwnership(
                magic_type,
                "owned",
                borrow=stmt.borrow,
                lender=lender,
            )
            self.active_borrows.setdefault(lender, set()).add(stmt.name)
            if isinstance(resolved_ann, TypeParam) and resolved_ann.name in self.classes:
                self.instance_classes[stmt.name] = resolved_ann.name
            if magic_type == MagicType.LIST and isinstance(resolved_ann, ListType):
                self.list_type_annotations[stmt.name] = resolved_ann
                self.list_element_types[stmt.name] = list_element_type(resolved_ann)
                class_name = list_element_class_name(resolved_ann)
                if class_name is not None:
                    self.list_element_classes[stmt.name] = class_name
            return
        if stmt.value is not None:
            self._check_expr(stmt.value, UseMode.MOVE)
        if stmt.name in self.locals and is_move_type(magic_type):
            self._drop_binding(stmt.name)
        self.locals[stmt.name] = VarOwnership(magic_type, "owned")
        if isinstance(resolved_ann, TypeParam) and resolved_ann.name in self.classes:
            self.instance_classes[stmt.name] = resolved_ann.name
        if isinstance(resolved_ann, TupleType):
            self.var_annotations[stmt.name] = resolved_ann
        if magic_type == MagicType.LIST:
            if isinstance(resolved_ann, ListType):
                self.list_type_annotations[stmt.name] = resolved_ann
                self.list_element_types[stmt.name] = list_element_type(resolved_ann)
                class_name = list_element_class_name(resolved_ann)
                if class_name is not None:
                    self.list_element_classes[stmt.name] = class_name
            elif isinstance(stmt.value, ListLiteral):
                self.list_element_types[stmt.name] = self._list_literal_element_type(stmt.value)
                if stmt.value.elements and isinstance(stmt.value.elements[0], Call):
                    self.list_element_classes[stmt.name] = stmt.value.elements[0].func
        if stmt.value is not None and isinstance(stmt.value, Call):
            task_class = async_task_class_name(stmt.value.func)
            if task_class in self.classes:
                self.instance_classes[stmt.name] = task_class
            elif stmt.value.func in self.classes:
                self.instance_classes[stmt.name] = stmt.value.func
            elif stmt.value.func in BUILTIN_LIST_RETURN_ELEMENTS:
                builtin_list = BUILTIN_LIST_RETURN_ELEMENTS[stmt.value.func]
                self.list_type_annotations[stmt.name] = builtin_list
                self.list_element_types[stmt.name] = list_element_type(builtin_list)
        elif isinstance(stmt.value, SpawnExpr):
            self.instance_classes[stmt.name] = "JoinHandle"
            self._register_join_handle(stmt.name)
        elif stmt.value is not None and isinstance(stmt.value, MethodCall):
            if isinstance(stmt.value.obj, Name) and stmt.value.obj.id in self.modules:
                module_name = self.modules[stmt.value.obj.id]
                class_name = module_symbol_name(module_name, stmt.value.method)
                if class_name in self.classes:
                    self.instance_classes[stmt.name] = class_name
                else:
                    return_class = self._function_return_class_name(class_name)
                    if return_class is not None:
                        self.instance_classes[stmt.name] = return_class
        if stmt.is_let:
            self.let_bindings.add(stmt.name)

    def _check_rc_ann_assign(self, stmt: AnnAssign) -> None:
        assert isinstance(stmt.type, RcType)
        class_name = rc_inner_class_name(stmt.type)
        if class_name is None or class_name not in self.classes:
            raise self._own_err(f"unknown class for Rc annotation", stmt)
        if stmt.value is None:
            if stmt.name in self.locals and is_move_type(MagicType.CLASS):
                self._drop_binding(stmt.name)
            self.locals[stmt.name] = VarOwnership(MagicType.CLASS, "owned")
            self.var_annotations[stmt.name] = stmt.type
            self.instance_classes[stmt.name] = class_name
            return
        if isinstance(stmt.value, Call) and stmt.value.func == class_name:
            self._check_expr(stmt.value, UseMode.MOVE)
        elif isinstance(stmt.value, Name):
            src_ann = self.var_annotations.get(stmt.value.id)
            if not isinstance(src_ann, RcType) or not rc_types_compatible(stmt.type, src_ann):
                raise self._own_err(
                    f"cannot assign `{stmt.value.id}` to Rc[{class_name}]",
                    stmt.value,
                )
            self._use_name(stmt.value.id, UseMode.COPY, context="Rc clone", node=stmt.value)
        elif isinstance(stmt.value, Call) and stmt.value.func == "__rc_upgrade":
            if len(stmt.value.args) != 1 or not isinstance(stmt.value.args[0], Name):
                raise self._own_err("__rc_upgrade() requires a weak variable", stmt.value)
            weak_ann = self.var_annotations.get(stmt.value.args[0].id)
            if not isinstance(weak_ann, WeakType) or not weak_matches_rc(weak_ann, stmt.type):
                raise self._own_err("__rc_upgrade() requires a matching weak variable", stmt.value)
            self._use_name(
                stmt.value.args[0].id,
                UseMode.COPY,
                context="upgrade",
                node=stmt.value.args[0],
            )
        else:
            raise self._own_err(f"cannot initialize Rc[{class_name}]", stmt)
        if stmt.name in self.locals:
            self._drop_binding(stmt.name)
        self.locals[stmt.name] = VarOwnership(MagicType.CLASS, "owned")
        self.var_annotations[stmt.name] = stmt.type
        self.instance_classes[stmt.name] = class_name

    def _check_arc_ann_assign(self, stmt: AnnAssign) -> None:
        assert isinstance(stmt.type, ArcType)
        class_name = arc_inner_class_name(stmt.type)
        if class_name is None or class_name not in self.classes:
            raise self._own_err("unknown class for Arc annotation", stmt)
        if stmt.value is None:
            if stmt.name in self.locals and is_move_type(MagicType.CLASS):
                self._drop_binding(stmt.name)
            self.locals[stmt.name] = VarOwnership(MagicType.CLASS, "owned")
            self.var_annotations[stmt.name] = stmt.type
            self.instance_classes[stmt.name] = class_name
            return
        if isinstance(stmt.value, Call) and stmt.value.func == class_name:
            self._check_expr(stmt.value, UseMode.MOVE)
        elif isinstance(stmt.value, Name):
            src_ann = self.var_annotations.get(stmt.value.id)
            if not isinstance(src_ann, ArcType) or not arc_types_compatible(stmt.type, src_ann):
                raise self._own_err(
                    f"cannot assign `{stmt.value.id}` to Arc[{class_name}]",
                    stmt.value,
                )
            self._use_name(stmt.value.id, UseMode.COPY, context="Arc clone", node=stmt.value)
        else:
            raise self._own_err(f"cannot initialize Arc[{class_name}]", stmt)
        if stmt.name in self.locals:
            self._drop_binding(stmt.name)
        self.locals[stmt.name] = VarOwnership(MagicType.CLASS, "owned")
        self.var_annotations[stmt.name] = stmt.type
        self.instance_classes[stmt.name] = class_name

    def _check_weak_ann_assign(self, stmt: AnnAssign) -> None:
        assert isinstance(stmt.type, WeakType)
        if stmt.value is None or not isinstance(stmt.value, Name):
            raise self._own_err("weak binding requires `weak[T] w = rc_var`", stmt)
        src_ann = self.var_annotations.get(stmt.value.id)
        if not isinstance(src_ann, RcType) or not weak_matches_rc(stmt.type, src_ann):
            raise self._own_err(
                f"weak binding requires an Rc source (`{stmt.value.id}`)",
                stmt.value,
            )
        self._use_name(stmt.value.id, UseMode.COPY, context="weak assign", node=stmt.value)
        if stmt.name in self.locals:
            self._drop_binding(stmt.name)
        self.locals[stmt.name] = VarOwnership(MagicType.CLASS, "owned")
        self.var_annotations[stmt.name] = stmt.type
        class_name = rc_inner_class_name(src_ann)
        if class_name is not None:
            self.instance_classes[stmt.name] = class_name

    def _check_assign(self, stmt: Assign) -> None:
        if stmt.name in self.statics and stmt.name not in self.locals:
            # Writes to a `static mut` are outside the ownership model on purpose.
            self._check_expr(stmt.value, UseMode.MOVE)
            return
        if stmt.name in self.let_bindings:
            raise MagicOwnershipError(
                f"cannot assign to immutable `let` binding `{stmt.name}`",
                line=stmt.line,
                col=stmt.col,
            )
        if stmt.name in self.locals and self.locals[stmt.name].borrow in {"ref", "mut"}:
            raise MagicOwnershipError(f"cannot reassign borrowed parameter `{stmt.name}`")
        if stmt.name in self.locals and is_move_type(self.locals[stmt.name].magic_type):
            self._drop_binding(stmt.name)
        if isinstance(stmt.value, Name) and isinstance(self.var_annotations.get(stmt.value.id), RcType):
            value_type = self._check_expr(stmt.value, UseMode.COPY)
        elif isinstance(stmt.value, Name) and isinstance(self.var_annotations.get(stmt.value.id), ArcType):
            value_type = self._check_expr(stmt.value, UseMode.COPY)
        else:
            value_type = self._check_expr(stmt.value, UseMode.MOVE)
        self.locals[stmt.name] = VarOwnership(value_type, "owned")
        if isinstance(stmt.value, ListLiteral):
            self.list_element_types[stmt.name] = self._list_literal_element_type(stmt.value)
            if stmt.value.elements and isinstance(stmt.value.elements[0], Call):
                self.list_element_classes[stmt.name] = stmt.value.elements[0].func
        elif isinstance(stmt.value, Subscript):
            class_name = self._list_element_class_for_subscript(stmt.value)
            if class_name is not None:
                self.instance_classes[stmt.name] = class_name
        if isinstance(stmt.value, Call):
            task_class = async_task_class_name(stmt.value.func)
            if task_class in self.classes:
                self.instance_classes[stmt.name] = task_class
            elif stmt.value.func in self.classes:
                self.instance_classes[stmt.name] = stmt.value.func
        elif isinstance(stmt.value, GenericInstantiate) and stmt.value.name in self.classes:
            self.instance_classes[stmt.name] = stmt.value.name
        elif isinstance(stmt.value, SpawnExpr):
            self.instance_classes[stmt.name] = "JoinHandle"
            self._register_join_handle(stmt.name)
        elif isinstance(stmt.value, MethodCall):
            if isinstance(stmt.value.obj, Name) and stmt.value.obj.id in self.modules:
                module_name = self.modules[stmt.value.obj.id]
                class_name = module_symbol_name(module_name, stmt.value.method)
                if class_name in self.classes:
                    self.instance_classes[stmt.name] = class_name
                else:
                    return_class = self._function_return_class_name(class_name)
                    if return_class is not None:
                        self.instance_classes[stmt.name] = return_class
        elif stmt.name in self.instance_classes and value_type != MagicType.CLASS:
            del self.instance_classes[stmt.name]
        if stmt.name in self.list_element_types and value_type != MagicType.LIST:
            del self.list_element_types[stmt.name]

    def _check_tuple_unpack(self, stmt: TupleUnpack) -> None:
        self._check_expr(stmt.value, UseMode.MOVE)
        src_ann = None
        if isinstance(stmt.value, Name):
            src_ann = self.var_annotations.get(stmt.value.id)
        elif isinstance(stmt.value, Call):
            ret_ann = self.function_return_annotations.get(stmt.value.func)
            if isinstance(ret_ann, TupleType):
                src_ann = self._resolve_annotation(ret_ann)
        if not isinstance(src_ann, TupleType):
            raise MagicOwnershipError(
                "tuple unpack requires a typed tuple source",
                line=stmt.line,
                col=stmt.col,
            )
        for name, element_ann in zip(stmt.names, src_ann.elements, strict=True):
            resolved = self._resolve_annotation(element_ann)
            if isinstance(resolved, MagicType):
                magic_type = resolved
            elif isinstance(resolved, TupleType):
                magic_type = MagicType.TUPLE
            else:
                magic_type = MagicType.INT
            self.locals[name] = VarOwnership(magic_type, "owned")
            if isinstance(resolved, (RcType, ArcType, WeakType, TupleType)):
                self.var_annotations[name] = resolved

    def _check_attribute_assign(self, stmt: AttributeAssign) -> None:
        self._check_expr(stmt.obj, UseMode.BORROW_SHARED)
        class_name = self._class_name_for_attribute(stmt.obj)
        if class_name is None:
            raise self._own_err("attribute assignment requires class instance", stmt)
        field_borrow = self.class_field_borrows.get(class_name, {}).get(stmt.attr)
        if field_borrow in {"ref", "mut"}:
            if self.current_class != class_name or not self.current_function.endswith("__init__"):
                raise self._own_err(
                    f"borrow field `{stmt.attr}` may only be initialized in `{class_name}.__init__`",
                    stmt,
                )
            if not isinstance(stmt.value, Name):
                raise self._own_err(
                    f"borrow field `{stmt.attr}` must be assigned from an owning parameter",
                    stmt,
                )
            if stmt.value.id not in self.function_param_names or stmt.value.id == "self":
                raise self._own_err(
                    f"borrow field `{stmt.attr}` cannot borrow from `{stmt.value.id}`",
                    stmt,
                )
            use_mode = UseMode.BORROW_SHARED if field_borrow == "ref" else UseMode.BORROW_MUT
            self._use_name(stmt.value.id, use_mode, context="field borrow", node=stmt.value)
            return
        self._check_expr(stmt.value, UseMode.MOVE)

    def _check_subscript_assign(self, stmt: SubscriptAssign) -> None:
        if self._has_user_drop(Subscript(value=stmt.target, index=stmt.index)):
            raise self._own_err("cannot replace a Drop value at a list index", stmt)
        # Index and value are evaluated before the element is written, so they are
        # checked first and their borrows are released before the container is
        # mutably borrowed. Overlapping the two made `a[i] = a[i] + 1` — and hence
        # `a[i] += 1` — fail with a spurious borrow conflict even though the read
        # strictly precedes the write.
        self._check_expr(stmt.index, UseMode.COPY)
        self._check_expr(stmt.value, UseMode.MOVE)
        self._reset_borrow_state()
        self._check_subscript_target(stmt.target, UseMode.BORROW_MUT)

    def _check_return(self, stmt: Return) -> None:
        if stmt.value is not None:
            if isinstance(stmt.value, Name):
                state = self.locals.get(stmt.value.id)
                if state is not None and state.borrow in {"ref", "mut"}:
                    raise self._own_err(
                        f"cannot return borrowed parameter `{stmt.value.id}`",
                        stmt,
                    )
                class_name = self.instance_classes.get(stmt.value.id)
                if class_name is not None:
                    borrows = self.class_field_borrows.get(class_name, {})
                    if any(mode in {"ref", "mut"} for mode in borrows.values()):
                        raise self._own_err(
                            f"cannot return `{stmt.value.id}`: object type `{class_name}` contains borrow fields",
                            stmt,
                        )
            elif isinstance(stmt.value, Call) and stmt.value.func in self.classes:
                class_name = stmt.value.func
                borrows = self.class_field_borrows.get(class_name, {})
                if any(mode in {"ref", "mut"} for mode in borrows.values()):
                    raise self._own_err(
                        f"cannot return `{class_name}` instance: type contains borrow fields",
                        stmt,
                    )
        if stmt.value is not None:
            if (
                isinstance(stmt.value, Name)
                and stmt.value.id in self.functions
                and stmt.value.id not in self.locals
            ):
                self._check_expr(stmt.value, UseMode.COPY)
            else:
                self._check_expr(stmt.value, UseMode.MOVE)

    def _clone_locals(self) -> dict[str, VarOwnership]:
        return {
            name: VarOwnership(
                state.magic_type,
                state.state,
                borrow=state.borrow,
                lender=state.lender,
                env_moved=state.env_moved,
            )
            for name, state in self.locals.items()
        }

    def _save_block_scope(self) -> dict[str, object]:
        return {
            "locals": self._clone_locals(),
            "instance_classes": dict(self.instance_classes),
            "list_element_types": dict(self.list_element_types),
            "list_element_classes": dict(self.list_element_classes),
            "list_type_annotations": dict(self.list_type_annotations),
            "active_borrows": {k: set(v) for k, v in self.active_borrows.items()},
            "shared_borrows": set(self.shared_borrows),
            "mut_borrows": set(self.mut_borrows),
        }

    def _restore_block_scope(self, saved: dict[str, object]) -> None:
        self.locals = saved["locals"]  # type: ignore[assignment]
        self.instance_classes = saved["instance_classes"]  # type: ignore[assignment]
        self.list_element_types = saved["list_element_types"]  # type: ignore[assignment]
        self.list_element_classes = saved["list_element_classes"]  # type: ignore[assignment]
        self.list_type_annotations = saved["list_type_annotations"]  # type: ignore[assignment]
        self.active_borrows = saved["active_borrows"]  # type: ignore[assignment]
        self.shared_borrows = saved["shared_borrows"]  # type: ignore[assignment]
        self.mut_borrows = saved["mut_borrows"]  # type: ignore[assignment]

    def _check_block_body(self, body: list[Stmt]) -> set[str]:
        saved = self._save_block_scope()
        outer = {name for name, state in self.locals.items() if not state.env_moved}
        for body_stmt in body:
            self._check_stmt(body_stmt)
        transferred = {
            name for name in outer
            if name in self.locals and self.locals[name].env_moved
        }
        self._restore_block_scope(saved)
        return set() if body and isinstance(body[-1], (Return, Raise)) else transferred

    def _check_if(self, stmt: If) -> None:
        self._check_expr(stmt.test, UseMode.COPY)
        transferred = self._check_block_body(stmt.body) | self._check_block_body(stmt.orelse)
        for name in transferred:
            self.locals[name].state = "moved"
            self.locals[name].env_moved = True

    def _check_while(self, stmt: While) -> None:
        self._check_expr(stmt.test, UseMode.COPY)
        self._check_env_loop_body(stmt.body)
        self._check_block_body(stmt.orelse)

    def _check_env_loop_body(self, body: list[Stmt]) -> None:
        self.env_loop_bindings.append(set(self.locals))
        try:
            self._check_block_body(body)
        finally:
            self.env_loop_bindings.pop()

    def _check_for(self, stmt: For) -> None:
        if isinstance(stmt.iter_expr, Call) and stmt.iter_expr.func == "range":
            for arg in stmt.iter_expr.args:
                self._check_expr(arg, UseMode.COPY)
            self.locals[stmt.target] = VarOwnership(MagicType.INT, "owned")
            self._check_env_loop_body(stmt.body)
            return
        iter_type = self._check_expr(stmt.iter_expr, UseMode.BORROW_SHARED)
        if iter_type != MagicType.LIST:
            raise MagicOwnershipError("for loops support range(...) or list iteration")
        if isinstance(stmt.iter_expr, ListLiteral):
            element_type = self._list_literal_element_type(stmt.iter_expr)
        elif isinstance(stmt.iter_expr, Name):
            element_type = self.list_element_types.get(stmt.iter_expr.id, MagicType.INT)
        else:
            element_type = MagicType.INT
        self.locals[stmt.target] = VarOwnership(element_type, "owned")
        if element_type == MagicType.CLASS and isinstance(stmt.iter_expr, Name):
            class_name = self.list_element_classes.get(stmt.iter_expr.id)
            if class_name is not None:
                self.instance_classes[stmt.target] = class_name
        if isinstance(stmt.iter_expr, Name):
            self.loop_borrowed.add(stmt.iter_expr.id)
        self._check_env_loop_body(stmt.body)
        if isinstance(stmt.iter_expr, Name):
            self.loop_borrowed.discard(stmt.iter_expr.id)

    def _check_list_comp(self, expr: ListComp) -> MagicType:
        """Treat a comprehension as a loop that borrows the iterable."""
        saved = self._save_block_scope()
        if isinstance(expr.iter_expr, Call) and expr.iter_expr.func == "range":
            for arg in expr.iter_expr.args:
                self._check_expr(arg, UseMode.COPY)
            element_type = MagicType.INT
        else:
            iter_type = self._check_expr(expr.iter_expr, UseMode.BORROW_SHARED)
            if iter_type != MagicType.LIST:
                raise MagicOwnershipError(
                    "list comprehensions iterate over range(...) or a list"
                )
            if isinstance(expr.iter_expr, ListLiteral):
                element_type = self._list_literal_element_type(expr.iter_expr)
            elif isinstance(expr.iter_expr, Name):
                element_type = self.list_element_types.get(
                    expr.iter_expr.id, MagicType.INT
                )
            else:
                element_type = MagicType.INT
        self.locals[expr.target] = VarOwnership(element_type, "owned")
        if element_type == MagicType.CLASS and isinstance(expr.iter_expr, Name):
            class_name = self.list_element_classes.get(expr.iter_expr.id)
            if class_name is not None:
                self.instance_classes[expr.target] = class_name
        if expr.condition is not None:
            self._check_expr(expr.condition, UseMode.COPY)
        self._check_expr(expr.element, UseMode.MOVE)
        self._restore_block_scope(saved)
        return MagicType.LIST

    def _register_join_handle(self, name: str) -> None:
        self.pending_join_handles.add(name)
        if self.parallel_spawn_scopes:
            self.parallel_spawn_scopes[-1].append(name)

    def _mark_join_handle_joined(self, name: str) -> None:
        self.pending_join_handles.discard(name)
        if name in self.locals:
            self.locals[name].state = "joined"

    def _check_parallel_block(self, stmt: ParallelBlock) -> None:
        scope_handles: list[str] = []
        self.parallel_spawn_scopes.append(scope_handles)
        for body_stmt in stmt.body:
            self._check_stmt(body_stmt)
        self.parallel_spawn_scopes.pop()
        for handle_name in scope_handles:
            self.auto_joined_handles.add(handle_name)
            self.pending_join_handles.discard(handle_name)

    def _check_par_for(self, stmt: ParFor) -> None:
        iter_type = self._check_expr(stmt.iter_expr, UseMode.BORROW_SHARED)
        if iter_type != MagicType.LIST:
            raise MagicOwnershipError("par for requires list iteration")
        self.locals[stmt.target] = VarOwnership(MagicType.INT, "owned")
        if isinstance(stmt.iter_expr, Name):
            self.loop_borrowed.add(stmt.iter_expr.id)
        for body_stmt in stmt.body:
            self._check_stmt(body_stmt)
        if isinstance(stmt.iter_expr, Name):
            self.loop_borrowed.discard(stmt.iter_expr.id)

    def _check_try(self, stmt: Try) -> None:
        for body_stmt in stmt.body:
            self._check_stmt(body_stmt)
        for handler in stmt.handlers:
            saved_locals = dict(self.locals)
            saved_instances = dict(self.instance_classes)
            saved_lists = dict(self.list_element_types)
            if handler.name is not None:
                self.locals[handler.name] = VarOwnership(MagicType.CLASS, "owned")
                self.instance_classes[handler.name] = "ActiveError"
            for handler_stmt in handler.body:
                self._check_stmt(handler_stmt)
            self.locals = saved_locals
            self.instance_classes = saved_instances
            self.list_element_types = saved_lists
        for final_stmt in stmt.finalbody:
            self._check_stmt(final_stmt)

    def _check_raise(self, stmt: Raise) -> None:
        if stmt.value is None:
            return
        if isinstance(stmt.value, Call):
            if stmt.value.func in self.classes:
                for arg in stmt.value.args:
                    self._check_expr(arg, UseMode.MOVE)
            else:
                self._check_expr(stmt.value, UseMode.COPY)
        elif isinstance(stmt.value, Constant) and isinstance(stmt.value.value, str):
            self._check_expr(stmt.value, UseMode.MOVE)
        else:
            self._check_expr(stmt.value, UseMode.COPY)

    def _drop_binding(self, name: str) -> None:
        if name not in self.locals:
            return
        state = self.locals[name]
        if state.state == "owned" and is_move_type(state.magic_type):
            state.state = "moved"

    def _resolve_super_method_class(self, class_name: str, method_name: str) -> str:
        past_current = False
        class_info = self.classes[class_name]
        for current in class_info.resolution_order:
            if not past_current:
                if current == class_name:
                    past_current = True
                continue
            if method_name in self.classes[current].methods:
                return current
        raise MagicOwnershipError(f"super(): parent has no method {method_name}")

    def _resolve_method_class(self, class_name: str, method_name: str) -> str:
        class_info = self.classes[class_name]
        for current in class_info.resolution_order:
            if method_name in self.classes[current].methods:
                return current
        raise MagicOwnershipError(f"undefined method: {class_name}.{method_name}")

    def _use_name(self, name: str, mode: str, *, context: str = "use", node: object | None = None) -> MagicType:
        if name not in self.locals:
            if name in self.functions:
                if mode == UseMode.MOVE:
                    raise self._own_err(f"cannot move function `{name}` ({context})", node)
                return MagicType.FN
            if self._is_type_value_name(name):
                return MagicType.TYPE
            if name == "self" and self.current_class is not None:
                return MagicType.CLASS
            if name in self.modules or name in self.imported_names:
                raise self._own_err(
                    f"module or import `{name}` must be used via attribute access ({context})",
                    node,
                )
            if name in self.constants:
                return self.const_types.get(name, MagicType.INT)
            if name in self.statics:
                return self.static_types.get(name, MagicType.INT)
            raise self._own_err(f"undefined variable: {name}", node)
        state = self.locals[name]
        if name in self.loop_borrowed and mode in {UseMode.MOVE, UseMode.BORROW_MUT}:
            raise self._own_err(
                f"cannot {mode} `{name}` while it is borrowed by for-loop",
                node,
            )
        if is_copy_type(state.magic_type):
            return state.magic_type
        var_ann = self.var_annotations.get(name)
        if isinstance(var_ann, RcType):
            if mode == UseMode.MOVE:
                raise self._own_err(
                    f"cannot move Rc `{name}`; use clone semantics ({context})",
                    node,
                )
            return state.magic_type
        if isinstance(var_ann, ArcType):
            if mode == UseMode.MOVE:
                raise self._own_err(
                    f"cannot move Arc `{name}`; use clone semantics ({context})",
                    node,
                )
            return state.magic_type
        if isinstance(var_ann, WeakType):
            if context not in {"upgrade", "weak assign", "weak drop"}:
                raise self._own_err(
                    f"weak reference `{name}` must be upgraded before use ({context})",
                    node,
                )
            return state.magic_type
        if self.instance_classes.get(name) in self.copy_classes and mode == UseMode.MOVE:
            return state.magic_type
        if state.borrow in {"ref", "capture"}:
            if mode == UseMode.MOVE:
                raise self._own_err(
                    f"cannot move shared-borrow parameter `{name}` ({context})",
                    node,
                )
            if mode == UseMode.BORROW_MUT:
                raise self._own_err(
                    f"cannot mutably borrow shared-borrow parameter `{name}` ({context})",
                    node,
                )
            return state.magic_type
        if state.borrow == "mut":
            if mode == UseMode.MOVE:
                raise self._own_err(
                    f"cannot move mut-borrow parameter `{name}` ({context})",
                    node,
                )
            return state.magic_type
        if state.state in {"moved", "joined"}:
            raise self._own_err(f"use-after-move: `{name}` ({context})", node)
        if mode == UseMode.MOVE:
            if name in self.shared_borrows or name in self.mut_borrows:
                raise self._own_err(
                    f"cannot move `{name}` while it is borrowed ({context})",
                    node,
                )
            if name in self.active_borrows and self.active_borrows[name]:
                raise self._own_err(
                    f"cannot move `{name}` while borrow bindings are active ({context})",
                    node,
                )
            state.state = "moved"
            return state.magic_type
        if mode == UseMode.BORROW_SHARED:
            if name in self.mut_borrows:
                raise MagicOwnershipError(
                    f"cannot shared-borrow `{name}` while it is mutably borrowed ({context})"
                )
            self.shared_borrows.add(name)
            return state.magic_type
        if mode == UseMode.BORROW_MUT:
            if name in self.shared_borrows or name in self.mut_borrows:
                raise MagicOwnershipError(
                    f"cannot mutably borrow `{name}` while another borrow is active ({context})"
                )
            self.mut_borrows.add(name)
            return state.magic_type
        return state.magic_type

    def _check_subscript_target(self, target: Expr, mode: str) -> MagicType:
        if isinstance(target, Subscript):
            container_type = self._check_subscript_target(target.value, mode)
            if container_type != MagicType.LIST:
                raise MagicOwnershipError("subscript requires list")
            return MagicType.LIST
        if isinstance(target, Name):
            var_type = self._use_name(target.id, mode, context="subscript")
            if var_type != MagicType.LIST:
                raise MagicOwnershipError("subscript requires list")
            return var_type
        if isinstance(target, Attribute):
            obj_type = self._check_expr(target.obj, UseMode.BORROW_SHARED)
            if obj_type != MagicType.CLASS:
                raise MagicOwnershipError("subscript requires list field")
            class_name = self._class_name_for_attribute(target.obj)
            if class_name is None:
                raise MagicOwnershipError("subscript requires list field")
            class_info = self.classes[class_name]
            if target.attr not in class_info.fields:
                raise MagicOwnershipError(f"undefined field: {class_name}.{target.attr}")
            field_ann = class_info.fields[target.attr]
            if isinstance(field_ann, ListType) or field_ann == MagicType.LIST:
                return MagicType.LIST
            raise MagicOwnershipError("subscript requires list field")
        raise MagicOwnershipError("invalid subscript target")

    def _peek_expr_type(self, expr: Expr) -> MagicType:
        if isinstance(expr, Constant):
            if isinstance(expr.value, str):
                return MagicType.STR
            return MagicType.INT
        if isinstance(expr, Name):
            if expr.id in self.locals:
                return self.locals[expr.id].magic_type
            if expr.id == "self":
                return MagicType.CLASS
            return MagicType.INT
        if isinstance(expr, ListLiteral):
            return MagicType.LIST
        if isinstance(expr, Call) and expr.func in self.classes:
            return MagicType.CLASS
        return MagicType.INT

    def _list_annotation_for_subscript(self, expr: Subscript) -> ListType | None:
        if isinstance(expr.value, Name):
            outer_ann = self.list_type_annotations.get(expr.value.id)
        elif isinstance(expr.value, Attribute):
            parent_class = self._class_name_for_attribute(expr.value.obj)
            if parent_class is None:
                return None
            field_ann = self.classes[parent_class].fields.get(expr.value.attr)
            outer_ann = field_ann if isinstance(field_ann, ListType) else None
        elif isinstance(expr.value, Subscript):
            outer_ann = self._list_annotation_for_subscript(expr.value)
        else:
            return None
        if outer_ann is None:
            return None
        inner = outer_ann.element
        if isinstance(inner, ListType):
            return inner
        if isinstance(inner, MagicType):
            return ListType(
                element=inner,
                element_class=outer_ann.element_class if inner == MagicType.CLASS else None,
            )
        return None

    def _list_element_class_for_subscript(self, expr: Subscript) -> str | None:
        if isinstance(expr.value, Name):
            return self.list_element_classes.get(expr.value.id)
        if isinstance(expr.value, Attribute):
            parent_class = self._class_name_for_attribute(expr.value.obj)
            if parent_class is None:
                return None
            field_ann = self.classes[parent_class].fields.get(expr.value.attr)
            if isinstance(field_ann, ListType):
                return list_element_class_name(field_ann)
        return None

    def _class_name_for_attribute(self, expr: Expr) -> str | None:
        if isinstance(expr, Attribute):
            parent_class = self._class_name_for_attribute(expr.obj)
            if parent_class is None:
                return None
            class_info = self.classes[parent_class]
            if expr.attr not in class_info.fields:
                return None
            field_ann = class_info.fields[expr.attr]
            if isinstance(field_ann, TypeParam) and field_ann.name in self.class_defs:
                return field_ann.name
            if isinstance(field_ann, ListType):
                return list_element_class_name(field_ann)
            return None
        if isinstance(expr, Subscript):
            if isinstance(expr.value, Attribute):
                parent_class = self._class_name_for_attribute(expr.value.obj)
                if parent_class is None:
                    return None
                class_info = self.classes[parent_class]
                field_ann = class_info.fields.get(expr.value.attr)
                if isinstance(field_ann, ListType):
                    return list_element_class_name(field_ann)
            if isinstance(expr.value, Name):
                return self.list_element_classes.get(expr.value.id)
            if isinstance(expr.value, Subscript):
                inner_ann = self._list_annotation_for_subscript(expr)
                if inner_ann is not None:
                    return list_element_class_name(inner_ann)
        if isinstance(expr, Name):
            if expr.id == "self":
                return self.current_class
            return self.instance_classes.get(expr.id)
        return None

    def _has_user_drop(self, expr: Expr) -> bool:
        info = self.classes.get(self._class_name_for_attribute(expr))
        return info is not None and DROP_METHOD in info.methods

    def _check_list_item(self, expr: Expr) -> None:
        if not self._has_user_drop(expr):
            self._check_expr(expr, UseMode.COPY)
            return
        if isinstance(expr, Attribute):
            obj = expr.obj
            owner = self.locals.get(obj.id) if isinstance(obj, Name) else None
            if (
                owner is None or owner.borrow
                or isinstance(self.var_annotations.get(obj.id), (RcType, ArcType, WeakType))
                or self.class_field_borrows.get(self._class_name_for_attribute(obj), {}).get(expr.attr)
            ):
                raise self._own_err("cannot move a Drop value out of a borrowed or nested field", expr)
        self._check_expr(expr, UseMode.MOVE)

    def _check_expr(self, expr: Expr, mode: str) -> MagicType:
        if isinstance(expr, Constant):
            if isinstance(expr.value, str):
                return MagicType.STR
            return MagicType.INT
        if isinstance(expr, Name):
            if mode == UseMode.MOVE:
                use_mode = UseMode.MOVE
            elif mode in {UseMode.BORROW_SHARED, UseMode.BORROW_MUT}:
                use_mode = mode
            else:
                use_mode = UseMode.COPY
            return self._use_name(expr.id, use_mode, context="expression", node=expr)
        if isinstance(expr, BinOp):
            if expr.overload is not None:
                return self._check_expr(expr.overload, mode)
            if expr.op == "+":
                left_hint = self._peek_expr_type(expr.left)
                right_hint = self._peek_expr_type(expr.right)
                if left_hint == MagicType.STR and right_hint == MagicType.STR:
                    self._check_expr(expr.left, UseMode.MOVE)
                    self._check_expr(expr.right, UseMode.MOVE)
                    return MagicType.STR
                self._check_expr(expr.left, UseMode.COPY)
                self._check_expr(expr.right, UseMode.COPY)
                return MagicType.INT
            self._check_expr(expr.left, UseMode.COPY)
            self._check_expr(expr.right, UseMode.COPY)
            return MagicType.INT
        if isinstance(expr, Compare):
            if expr.overload is not None:
                return self._check_expr(expr.overload, mode)
            self._check_expr(expr.left, UseMode.COPY)
            self._check_expr(expr.right, UseMode.COPY)
            return MagicType.BOOL
        if isinstance(expr, BoolOp):
            # `and`/`or` are bool-in/bool-out, so both operands are Copy and the
            # conditional evaluation of the right side cannot move anything.
            self._check_expr(expr.left, UseMode.COPY)
            self._check_expr(expr.right, UseMode.COPY)
            return MagicType.BOOL
        if isinstance(expr, UnaryOp):
            operand_type = self._check_expr(expr.operand, UseMode.COPY)
            return MagicType.BOOL if expr.op == "not" else operand_type
        if isinstance(expr, IfExpr):
            self._check_expr(expr.test, UseMode.COPY)
            # The branches are mutually exclusive but a move in either one has to
            # be treated as a move overall, matching how `If` statements are
            # handled: check both against the same incoming state.
            body_type = self._check_expr(expr.body, mode)
            self._check_expr(expr.orelse, mode)
            return body_type
        if isinstance(expr, FormattedString):
            for part in expr.parts:
                if not isinstance(part, str):
                    self._check_expr(part, UseMode.BORROW_SHARED)
            return MagicType.STR
        if isinstance(expr, SliceExpr):
            container_type = self._check_expr(expr.value, UseMode.BORROW_SHARED)
            for bound in (expr.lower, expr.upper, expr.step):
                if bound is not None:
                    self._check_expr(bound, UseMode.COPY)
            # A slice is a fresh copy, so it has the container's type but none of
            # its borrows.
            return MagicType.STR if container_type == MagicType.STR else MagicType.LIST
        if isinstance(expr, ListComp):
            return self._check_list_comp(expr)
        if isinstance(expr, SpawnExpr):
            if not (
                isinstance(expr.callee, Name) and expr.callee.id in self.imported_names
                and expr.callee.id not in self.locals
            ):
                self._check_expr(expr.callee, UseMode.COPY)
            if expr.fn_type is None:
                raise MagicOwnershipError("internal: spawn is missing its checked signature")
            self._check_fn_call_ownership(expr.fn_type, expr.args)
            for arg in expr.args:
                if isinstance(arg, Name) and arg.id in self.locals and self.locals[arg.id].state == "moved":
                    self._mark_env_move(arg.id, arg)
            return MagicType.CLASS
        if isinstance(expr, GenericInstantiate):
            return self._check_expr(Call(func=expr.name, args=expr.args), mode)
        if isinstance(expr, Call):
            return self._check_call(expr, mode)
        if isinstance(expr, CallExpr):
            fn_ann = self._resolve_fn_value_type(expr.callee)
            if fn_ann is None:
                self._check_expr(expr.callee, UseMode.COPY)
                raise MagicOwnershipError("indirect call requires fn(...) type")
            self._check_expr(expr.callee, UseMode.COPY)
            return self._check_fn_call_ownership(fn_ann, expr.args)
        if isinstance(expr, Attribute):
            if isinstance(expr.obj, Name) and expr.obj.id in self.modules:
                module_name = self.modules[expr.obj.id]
                symbol = module_symbol_name(module_name, expr.attr)
                if symbol in self.functions:
                    return MagicType.CLASS
                if symbol in self.classes:
                    return MagicType.CLASS
                raise MagicOwnershipError(
                    f"module {module_name} has no export: {expr.attr}"
                )
            self._check_expr(expr.obj, UseMode.BORROW_SHARED)
            class_name = self._class_name_for_attribute(expr.obj)
            if class_name is None:
                return MagicType.INT
            class_info = self.classes[class_name]
            if expr.attr not in class_info.fields:
                raise MagicOwnershipError(f"undefined field: {class_name}.{expr.attr}")
            field_ann = class_info.fields[expr.attr]
            if isinstance(field_ann, ListType):
                return MagicType.LIST
            if isinstance(field_ann, FnType):
                return MagicType.FN
            if isinstance(field_ann, TypeParam) or field_ann == MagicType.CLASS:
                return MagicType.CLASS
            return field_ann if isinstance(field_ann, MagicType) else MagicType.INT
        if isinstance(expr, MethodCall):
            if isinstance(expr.obj, Name) and self.program is not None:
                enum_type = enum_type_for_name(
                    self.program.enum_types, self.type_aliases, expr.obj.id
                )
                if enum_type is not None:
                    for arg in expr.args:
                        self._check_expr(arg, UseMode.COPY)
                    return MagicType.ENUM
            if isinstance(expr.obj, Name) and expr.obj.id in self.modules:
                return self._check_module_method_call(expr.obj.id, expr.method, expr.args)
            class_name = self._class_name_for_attribute(expr.obj)
            if class_name == "JoinHandle" and expr.method == "join_status" and isinstance(expr.obj, Name):
                state = self.locals.get(expr.obj.id)
                if state is not None and state.state == "joined":
                    # The native handle was consumed, but the wrapper still
                    # owns its immutable completion status until scope exit.
                    return MagicType.INT
            consumes_receiver = isinstance(expr.obj, Name) and (
                (class_name == "JoinHandle" and expr.method == "join")
                or (class_name == "arena__Arena" and expr.method == "free")
            )
            if consumes_receiver:
                self._use_name(expr.obj.id, UseMode.MOVE, context=f"{class_name}.{expr.method}", node=expr)
            else:
                self._check_expr(expr.obj, UseMode.BORROW_SHARED)
            if class_name is None:
                if isinstance(expr.obj, Attribute):
                    for arg in expr.args:
                        self._check_expr(arg, UseMode.COPY)
                    return MagicType.INT
                raise MagicOwnershipError("method call requires class instance")
            if class_name == "JoinHandle" and expr.method == "join" and isinstance(expr.obj, Name):
                self._mark_join_handle_joined(expr.obj.id)
            field_ann = self.classes[class_name].fields.get(expr.method)
            if isinstance(field_ann, FnType):
                resolved = self._resolve_annotation(field_ann)
                if isinstance(resolved, FnType):
                    self._check_expr(expr.obj, UseMode.BORROW_SHARED)
                    return self._check_fn_call_ownership(resolved, expr.args)
            defining_class = self._resolve_method_class(class_name, expr.method)
            sig = self.classes[defining_class].methods[expr.method]
            param_items = sig.params[1:] if sig.params and sig.params[0][0] == "self" else sig.params
            param_anns = sig.param_annotations[1:] if sig.param_annotations else []
            for arg, (param_name, param_type, borrow), ann in zip(
                expr.args, param_items, param_anns, strict=False
            ):
                arg_mode = self._param_use_mode(param_type, borrow, annotation=ann)
                self._check_call_argument(arg, arg_mode)
            return sig.return_type
        if isinstance(expr, SuperCall):
            if self.current_class is None:
                raise MagicOwnershipError("super() outside of class method")
            if expr.method is None:
                raise MagicOwnershipError("super() must be followed by a method call")
            parent_class = self._resolve_super_method_class(self.current_class, expr.method)
            sig = self.classes[parent_class].methods[expr.method]
            if "self" in self.locals:
                self._use_name("self", UseMode.BORROW_SHARED, context="super()")
            param_items = sig.params[1:] if sig.params and sig.params[0][0] == "self" else sig.params
            param_anns = sig.param_annotations[1:] if sig.param_annotations else []
            for arg, (param_name, param_type, borrow), ann in zip(
                expr.args, param_items, param_anns, strict=False
            ):
                arg_mode = self._param_use_mode(param_type, borrow, annotation=ann)
                self._check_call_argument(arg, arg_mode)
            if expr.method == "__init__":
                return MagicType.VOID
            return sig.return_type
        if isinstance(expr, ListLiteral):
            for element in expr.elements:
                self._check_list_item(element)
            return MagicType.LIST
        if isinstance(expr, TupleExpr):
            for element in expr.elements:
                self._check_expr(element, UseMode.MOVE)
            return MagicType.TUPLE
        if isinstance(expr, Subscript):
            if expr.overload is not None:
                return self._check_expr(expr.overload, mode)
            if mode == UseMode.MOVE and self._has_user_drop(expr):
                raise self._own_err("cannot move a Drop value out of a list index", expr)
            container_type = self._check_subscript_target(expr.value, UseMode.BORROW_SHARED)
            self._check_expr(expr.index, UseMode.COPY)
            if container_type == MagicType.LIST and isinstance(expr.value, Name):
                return self.list_element_types.get(expr.value.id, MagicType.INT)
            return MagicType.INT
        if isinstance(expr, LambdaExpr):
            annotate_lambda_captures(expr)
            expr.captures = [name for name in expr.captures if name in self.locals]
            affine = set()
            for name in expr.captures:
                state = self.locals[name]
                annotation = self.var_annotations.get(name)
                if isinstance(annotation, WeakType):
                    self._use_name(name, UseMode.COPY, context="weak assign", node=expr)
                elif state.magic_type == MagicType.STR or isinstance(annotation, (RcType, ArcType)):
                    self._use_name(name, UseMode.COPY, context="closure capture", node=expr)
                elif self.instance_classes.get(name) in self.copy_classes:
                    self._use_name(name, UseMode.COPY, context="closure capture", node=expr)
                elif not is_copy_type(state.magic_type):
                    if name == "self":
                        raise self._own_err("cannot capture borrowed `self`", expr)
                    mode = UseMode.COPY if state.borrow == "capture" else UseMode.MOVE
                    self._use_name(name, mode, context="closure capture", node=expr)
                    if mode == UseMode.MOVE:
                        self._mark_env_move(name, expr)
                    affine.add(name)
            saved = self._save_block_scope()
            saved_annotations = dict(self.var_annotations)
            saved_fn_types = dict(self.fn_type_annotations)
            try:
                for name in affine:
                    self.locals[name].state = "owned"
                    self.locals[name].borrow = "capture"
                    self.locals[name].env_moved = False
                for param in expr.params:
                    ann = self._resolve_annotation(param.type or MagicType.INT)
                    self.locals[param.name] = VarOwnership(
                        self._annotation_to_magic_type(ann), borrow=param.borrow
                    )
                    self.var_annotations[param.name] = ann
                    self.fn_type_annotations.pop(param.name, None)
                    self.instance_classes.pop(param.name, None)
                    self.list_type_annotations.pop(param.name, None)
                    self.list_element_types.pop(param.name, None)
                    self.list_element_classes.pop(param.name, None)
                    if isinstance(ann, FnType):
                        self.fn_type_annotations[param.name] = ann
                    elif isinstance(ann, ListType):
                        self.list_type_annotations[param.name] = ann
                        self.list_element_types[param.name] = list_element_type(ann)
                        list_class = list_element_class_name(ann)
                        if list_class is not None:
                            self.list_element_classes[param.name] = list_class
                    elif isinstance(ann, TypeParam):
                        self.instance_classes[param.name] = ann.name
                    elif isinstance(ann, (RcType, ArcType)):
                        class_name = (
                            rc_inner_class_name(ann) if isinstance(ann, RcType)
                            else arc_inner_class_name(ann)
                        )
                        if class_name is not None:
                            self.instance_classes[param.name] = class_name
                ret = expr.fn_type.return_type if expr.fn_type is not None else MagicType.INT
                self._check_expr(
                    expr.body, self._param_use_mode(self._annotation_to_magic_type(ret), None, annotation=ret)
                )
            finally:
                self._restore_block_scope(saved)
                self.var_annotations = saved_annotations
                self.fn_type_annotations = saved_fn_types
            return MagicType.FN
        raise MagicOwnershipError(f"unsupported expression: {type(expr).__name__}")

    def _mark_env_move(self, name: str, node: Expr) -> None:
        if any(name in bindings for bindings in self.env_loop_bindings):
            raise self._own_err(f"cannot move outer binding `{name}` into an environment inside a loop", node)
        self.locals[name].env_moved = True

    def _check_call_argument(self, arg: Expr, mode: str) -> MagicType:
        return self._check_expr(arg, mode)

    def _check_module_method_call(
        self, module_alias: str, method: str, args: list[Expr]
    ) -> MagicType:
        module_name = self.modules[module_alias]
        class_name = module_symbol_name(module_name, method)
        if class_name in self.classes:
            for arg in args:
                self._check_call_argument(arg, UseMode.MOVE)
            return MagicType.CLASS
        func_name = module_symbol_name(module_name, method)
        if func_name not in self.functions:
            raise MagicOwnershipError(f"undefined function: {module_name}.{method}")
        sig = self.functions[func_name]
        for arg, (param_name, param_type, borrow), ann in zip(
            args, sig.params, sig.param_annotations, strict=False
        ):
            if param_name == "self":
                self._check_call_argument(arg, UseMode.BORROW_SHARED)
                continue
            arg_mode = self._param_use_mode(param_type, borrow, annotation=ann)
            self._check_call_argument(arg, arg_mode)
        return sig.return_type

    def _check_call(self, expr: Call, mode: str) -> MagicType:
        func_name = expr.func
        if func_name in self.imported_names:
            func_name = self.imported_names[func_name]
            if func_name in self.classes:
                for arg in expr.args:
                    self._check_call_argument(arg, UseMode.MOVE)
                return MagicType.CLASS
            if func_name in self.functions:
                sig = self.functions[func_name]
                for arg, (param_name, param_type, borrow), ann in zip(
                    expr.args, sig.params, sig.param_annotations, strict=False
                ):
                    arg_mode = self._param_use_mode(param_type, borrow, annotation=ann)
                    self._check_call_argument(arg, arg_mode)
                return sig.return_type
        if expr.func == "len":
            if len(expr.args) != 1:
                raise MagicOwnershipError("len() expects 1 argument")
            arg_type = self._check_expr(expr.args[0], UseMode.BORROW_SHARED)
            if arg_type not in {MagicType.LIST, MagicType.STR}:
                raise MagicOwnershipError("len() requires list or str")
            return MagicType.INT
        if expr.func == "append":
            if len(expr.args) != 2:
                raise MagicOwnershipError("append() expects 2 arguments")
            list_type = self._check_expr(expr.args[0], UseMode.BORROW_MUT)
            if list_type != MagicType.LIST:
                raise MagicOwnershipError("append() first argument must be a list")
            self._check_list_item(expr.args[1])
            return MagicType.VOID
        if expr.func == "ref":
            if len(expr.args) != 1:
                raise MagicOwnershipError("ref() expects 1 argument")
            self._check_expr(expr.args[0], UseMode.BORROW_SHARED)
            return MagicType.INT
        if expr.func == "mut":
            if len(expr.args) != 1:
                raise MagicOwnershipError("mut() expects 1 argument")
            self._check_expr(expr.args[0], UseMode.BORROW_MUT)
            return MagicType.INT
        if expr.func == "__rc_upgrade":
            if len(expr.args) != 1 or not isinstance(expr.args[0], Name):
                raise MagicOwnershipError("__rc_upgrade() requires a weak variable")
            weak_ann = self.var_annotations.get(expr.args[0].id)
            if not isinstance(weak_ann, WeakType):
                raise MagicOwnershipError("__rc_upgrade() requires a weak variable")
            self._use_name(
                expr.args[0].id,
                UseMode.COPY,
                context="upgrade",
                node=expr.args[0],
            )
            return MagicType.CLASS
        if expr.func == "__arc_obj_ptr":
            if len(expr.args) != 1 or not isinstance(expr.args[0], Name):
                raise MagicOwnershipError("__arc_obj_ptr() requires an Arc variable")
            arc_ann = self.var_annotations.get(expr.args[0].id)
            if not isinstance(arc_ann, ArcType):
                raise MagicOwnershipError("__arc_obj_ptr() requires an Arc variable")
            self._use_name(
                expr.args[0].id,
                UseMode.COPY,
                context="__arc_obj_ptr",
                node=expr.args[0],
            )
            return MagicType.INT64
        if expr.func == "type":
            if len(expr.args) != 1:
                raise MagicOwnershipError("type() expects 1 argument")
            self._check_expr(expr.args[0], UseMode.COPY)
            return MagicType.TYPE
        if expr.func == "isinstance":
            if len(expr.args) != 2:
                raise MagicOwnershipError("isinstance() expects 2 arguments")
            self._check_expr(expr.args[0], UseMode.COPY)
            if not isinstance(expr.args[1], Name) or not self._is_type_value_name(expr.args[1].id):
                raise MagicOwnershipError("isinstance() type test must be a type name")
            return MagicType.BOOL
        if expr.func == "typeid":
            if len(expr.args) != 1:
                raise MagicOwnershipError("typeid() expects 1 argument")
            self._check_expr(expr.args[0], UseMode.COPY)
            return MagicType.INT
        if expr.func in self.classes:
            class_name = expr.func
            init_sig = self.classes[class_name].methods["__init__"]
            param_items = init_sig.params[1:] if init_sig.params and init_sig.params[0][0] == "self" else init_sig.params
            param_anns = init_sig.param_annotations[1:] if init_sig.param_annotations else []
            for arg, (param_name, param_type, borrow), ann in zip(
                expr.args, param_items, param_anns, strict=False
            ):
                arg_mode = self._param_use_mode(param_type, borrow, annotation=ann)
                self._check_call_argument(arg, arg_mode)
            return MagicType.CLASS
        if expr.func in BUILTIN_FUNCTIONS:
            params, ret = BUILTIN_FUNCTIONS[expr.func]
            borrow_modes = self._builtin_borrow_modes(expr.func, params)
            for arg, arg_mode in zip(expr.args, borrow_modes, strict=False):
                self._check_expr(arg, arg_mode)
            if expr.func in BUILTIN_LIST_RETURN_ELEMENTS:
                return MagicType.LIST
            return ret
        if expr.func in self.locals and self.locals[expr.func].magic_type == MagicType.FN:
            fn_ann = self.fn_type_annotations.get(expr.func)
            if fn_ann is None:
                raise MagicOwnershipError(f"undefined fn variable: {expr.func}")
            return self._check_fn_call_ownership(fn_ann, expr.args)
        if expr.func in self.functions:
            sig = self.functions[expr.func]
            for arg, (param_name, param_type, borrow), ann in zip(
                expr.args, sig.params, sig.param_annotations, strict=False
            ):
                if param_name == "self":
                    self._check_call_argument(arg, UseMode.BORROW_SHARED)
                    continue
                arg_mode = self._param_use_mode(param_type, borrow, annotation=ann)
                self._check_call_argument(arg, arg_mode)
            return sig.return_type
        for arg in expr.args:
            self._check_call_argument(arg, UseMode.MOVE)
        return MagicType.INT

    def _builtin_borrow_modes(self, name: str, params: list[MagicType]) -> list[str]:
        if name == "__strlen":
            return [UseMode.BORROW_SHARED]
        if name == "__getenv":
            return [UseMode.BORROW_SHARED]
        if name == "__strcmp" or name == "__streq":
            return [UseMode.BORROW_SHARED, UseMode.BORROW_SHARED]
        if name == "__str_to_int":
            return [UseMode.BORROW_SHARED]
        if name == "__char_at":
            return [UseMode.BORROW_SHARED, UseMode.COPY]
        if name in {"__grapheme_len", "__grapheme_at"}:
            return [UseMode.BORROW_SHARED] + ([UseMode.COPY] if name == "__grapheme_at" else [])
        if name == "__http_get":
            return [UseMode.BORROW_SHARED]
        if name == "__http_post":
            return [UseMode.BORROW_SHARED, UseMode.BORROW_SHARED]
        if name == "__http_get_ex":
            return [UseMode.BORROW_SHARED, UseMode.BORROW_SHARED, UseMode.COPY]
        if name in {"__hash_md5", "__hash_sha256", "__process_run", "__process_run_capture"}:
            return [UseMode.BORROW_SHARED]
        if name == "__process_run_timeout":
            return [UseMode.BORROW_SHARED, UseMode.COPY]
        if name == "__hash_str":
            return [UseMode.BORROW_SHARED]
        if name in {
            "__hash_str",
            "__map_has_str",
            "__map_get_str_int",
            "__map_get_str_str",
            "__map_set_str_int",
            "__map_set_str_str",
            "__map_remove_str",
            "__map_has_int",
            "__map_set_int_int",
            "__map_get_int_int",
            "__map_set_int_str",
            "__map_get_int_str",
            "__map_remove_int",
            "__set_contains_str",
            "__set_add_str",
            "__set_remove_str",
        }:
            if name == "__map_get_str_str":
                return [UseMode.COPY, UseMode.BORROW_SHARED, UseMode.BORROW_SHARED]
            if name == "__map_get_int_str":
                return [UseMode.COPY, UseMode.COPY, UseMode.BORROW_SHARED]
            if name == "__map_set_str_str":
                return [UseMode.COPY, UseMode.BORROW_SHARED, UseMode.BORROW_SHARED]
            if name == "__map_set_int_str":
                return [UseMode.COPY, UseMode.COPY, UseMode.BORROW_SHARED]
            if name in {"__map_has_str", "__map_get_str_int", "__map_set_str_int", "__map_remove_str"}:
                return [UseMode.COPY, UseMode.BORROW_SHARED]
            if name in {"__map_has_int", "__map_get_int_int", "__map_set_int_int", "__map_remove_int"}:
                return [UseMode.COPY, UseMode.COPY] + (
                    [UseMode.COPY] if name in {"__map_get_int_int", "__map_set_int_int"} else []
                )
            if name in {"__set_contains_str", "__set_add_str", "__set_remove_str"}:
                return [UseMode.COPY, UseMode.BORROW_SHARED]
            return [UseMode.COPY]
        if name == "__sock_connect" or name == "__sock_connect_begin":
            return [UseMode.BORROW_SHARED, UseMode.COPY]
        if name == "__sock_send":
            return [UseMode.COPY, UseMode.BORROW_SHARED]
        if name == "__sock_listen":
            return [UseMode.BORROW_SHARED, UseMode.COPY, UseMode.COPY]
        if name == "__sock_udp_open":
            return [UseMode.BORROW_SHARED, UseMode.COPY]
        if name == "__sock_udp_connect":
            return [UseMode.COPY, UseMode.BORROW_SHARED, UseMode.COPY]
        if name == "__sock_sendto":
            return [
                UseMode.COPY,
                UseMode.BORROW_SHARED,
                UseMode.COPY,
                UseMode.BORROW_SHARED,
            ]
        if name in {
            "__fs_open",
            "__fs_exists",
            "__fs_remove",
            "__fs_rmdir",
            "__fs_mkdir",
            "__fs_list_dir",
            "__fs_stat_size",
            "__fs_is_dir",
            "__fs_mtime",
            "__fs_rename",
        }:
            return [UseMode.BORROW_SHARED] * len(params)
        if name in {"__arena_alloc_str", "__arena_alloc_list"}:
            return [UseMode.COPY, UseMode.BORROW_SHARED]
        if name == "__fs_write":
            return [UseMode.COPY, UseMode.BORROW_SHARED]
        if name in {"__str_to_int64", "__str_to_float64"}:
            return [UseMode.BORROW_SHARED]
        if name == "__setenv":
            return [UseMode.BORROW_SHARED, UseMode.BORROW_SHARED]
        if name in {"__write_stderr", "__write_stdout"}:
            return [UseMode.BORROW_SHARED]
        if name == "__list_append":
            return [UseMode.BORROW_MUT, UseMode.COPY]
        if name == "__rc_upgrade":
            return [UseMode.COPY]
        return [UseMode.MOVE if is_move_type(param) else UseMode.COPY for param in params]

    def _resolve_fn_value_type(self, expr: Expr) -> FnType | None:
        if isinstance(expr, LambdaExpr):
            return expr.fn_type
        if isinstance(expr, Call):
            local = self.fn_type_annotations.get(expr.func)
            ann = (
                local.return_type if local else
                self.function_return_annotations.get(self.imported_names.get(expr.func, expr.func))
            )
            resolved = self._resolve_annotation(ann) if ann is not None else None
            return resolved if isinstance(resolved, FnType) else None
        if isinstance(expr, CallExpr):
            callee = self._resolve_fn_value_type(expr.callee)
            if callee is not None:
                ret = self._resolve_annotation(callee.return_type)
                return ret if isinstance(ret, FnType) else None
        if isinstance(expr, Name):
            if expr.id in self.fn_type_annotations:
                return self.fn_type_annotations[expr.id]
            if expr.id in self.functions and expr.id not in self.locals:
                return None
            return None
        if isinstance(expr, Attribute):
            class_name = self._class_name_for_attribute(expr.obj)
            if class_name is None:
                return None
            field_ann = self.classes[class_name].fields.get(expr.attr)
            if isinstance(field_ann, FnType):
                resolved = self._resolve_annotation(field_ann)
                return resolved if isinstance(resolved, FnType) else None
        return None

    def _check_fn_call_ownership(self, fn_ann: FnType, args: list[Expr]) -> MagicType:
        resolved = self._resolve_annotation(fn_ann)
        if not isinstance(resolved, FnType):
            raise MagicOwnershipError("indirect call requires fn(...) type")
        for arg, param in zip(args, resolved.params, strict=True):
            ann = self._resolve_annotation(param.type)
            self._check_expr(
                arg, self._param_use_mode(self._annotation_to_magic_type(ann), param.borrow, annotation=ann)
            )
        return self._annotation_to_magic_type(resolved.return_type)

    def _param_use_mode(
        self,
        magic_type: MagicType,
        borrow: str | None,
        *,
        annotation: TypeAnnotation | None = None,
    ) -> str:
        if borrow == "ref":
            return UseMode.BORROW_SHARED
        if borrow == "mut":
            return UseMode.BORROW_MUT
        if is_rc_copy_annotation(annotation) or is_arc_copy_annotation(annotation):
            return UseMode.COPY
        if is_copy_type(magic_type):
            return UseMode.COPY
        return UseMode.MOVE

    def _list_literal_element_type(self, expr: ListLiteral) -> MagicType:
        if not expr.elements:
            return MagicType.INT
        first = expr.elements[0]
        if isinstance(first, Constant) and isinstance(first.value, str):
            return MagicType.STR
        return MagicType.INT
