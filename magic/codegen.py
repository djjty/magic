"""LLVM IR code generation from Magic AST."""

from __future__ import annotations

from dataclasses import dataclass, replace

from llvmlite import ir

from magic.async_transform import async_task_class_name
from magic.ast_walk import uses_native_threads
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
    Expr,
    ErrorStmt,
    ExprStmt,
    For,
    FormattedString,
    FunctionDef,
    GenericInstantiate,
    If,
    IfExpr,
    ListComp,
    ListLiteral,
    LambdaExpr,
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
    Match,
    UnsafeBlock,
    While,
)
from magic.builtins import BUILTIN_FUNCTIONS, BUILTIN_LIST_RETURN_ELEMENTS
from magic.dyn_lower import box_function_name, dyn_class_name
from magic.adt_unify import bootstrap_variant_tag, parse_bootstrap_adt_pattern
from magic.enum_codegen import enum_type_for_name, max_payload_fields, parse_enum_pattern
from magic.debuginfo import DebugInfoEmitter
from magic.errors import MagicCompileError
from magic.inheritance import compute_mro, flatten_fields


def _class_type_param_deps(class_def: ClassDef, class_defs: dict[str, ClassDef]) -> set[str]:
    """Return class names referenced via TypeParam fields (for struct layout ordering)."""
    deps: set[str] = set()
    for _name, ann, _borrow in flatten_fields(class_def, class_defs):
        if isinstance(ann, TypeParam) and ann.name in class_defs:
            deps.add(ann.name)
    return deps


def _sort_classes_for_structs(classes: list[ClassDef], class_defs: dict[str, ClassDef]) -> list[ClassDef]:
    """Emit dependency classes before dependents so field pointer types resolve."""
    concrete = [c for c in classes if not c.type_params]
    ordered: list[ClassDef] = []
    remaining = list(concrete)
    while remaining:
        progressed = False
        for class_def in list(remaining):
            deps = _class_type_param_deps(class_def, class_defs)
            if all(dep in {c.name for c in ordered} or dep == class_def.name for dep in deps):
                ordered.append(class_def)
                remaining.remove(class_def)
                progressed = True
        if not progressed:
            ordered.extend(remaining)
            break
    return ordered
from magic.generics import generic_map_type_args
from magic.modules import module_symbol_name
from magic.runtime import (
    MAX_ALLOC_BYTES,
    RC_HEADER_SIZE,
    callable_header_fields,
    declare_builtin_functions,
    declare_drop_helpers,
    declare_exception_helpers,
    declare_list_helpers,
    declare_runtime,
    struct_abi_size,
)
from magic.runtime import _field_list_elem_kind, _list_elem_kind
from magic.adt import (
    OPTION_TAG_NONE,
    OPTION_TAG_SOME,
    RESULT_TAG_ERR,
    RESULT_TAG_OK,
    VARIANT_CONSTRUCTORS,
    option_type_key,
    result_type_key,
    tuple_type_key,
)
from magic.types import (
    ArcType,
    EnumType,
    FnParam,
    FnType,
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
    function_def_to_fn_type,
    list_drop_metadata,
    list_element_class_name,
    list_element_type,
    rc_inner_class_name,
)
from magic.numeric import (
    cast_target_type,
    infer_float_literal,
    infer_int_literal,
    is_cast_function,
    is_numeric_type,
    numeric_info,
)
from magic.type_registry import (
    OBJ_TYPE_ID_FIELD,
    declare_type_name_table,
    isinstance_matching_type_ids,
    merge_type_name_table,
    resolve_type_annotation,
    resolve_type_value_name,
    type_id_for_annotation,
    type_id_for_magic_type,
)
from magic.trait_check import resolve_trait_assoc_annotation, trait_assoc_path
from magic.trait_lower import DROP_METHOD
from magic.thread_handles import JOIN_PENDING, JOIN_START_FAILED, JOIN_STATUS, inject_join_handle


_HEAP_STR_INTRINSICS: frozenset[str] = frozenset(
    {
        "__arena_str_copy",
        "__int_to_str",
        "__chr",
        "__http_get",
        "__http_post",
        "__http_get_ex",
        "__hash_md5",
        "__hash_sha256",
        "__sock_recv",
        "__process_run_capture",
        "__read_stdin_line",
        "__fs_read_all",
        "__fs_list_dir",
        "__int64_to_str",
        "__float64_to_str",
        "__getcwd",
        "__platform",
        "__map_get_str_str",
    }
)
_BORROW_STR_BUILTIN_ARGS: dict[str, frozenset[int]] = {
    "__arena_alloc_str": frozenset({1}),
    "__arena_alloc_list": frozenset({1}),
    "__strlen": frozenset({0}),
    "__getenv": frozenset({0}),
    "__strcmp": frozenset({0, 1}),
    "__streq": frozenset({0, 1}),
    "__str_to_int": frozenset({0}),
    "__str_to_int64": frozenset({0}),
    "__str_to_float64": frozenset({0}),
    "__char_at": frozenset({0}),
    "__grapheme_len": frozenset({0}),
    "__grapheme_at": frozenset({0}),
    "__http_get": frozenset({0}),
    "__http_post": frozenset({0, 1}),
    "__http_get_ex": frozenset({0, 1}),
    "__hash_md5": frozenset({0}),
    "__hash_sha256": frozenset({0}),
    "__hash_str": frozenset({0}),
    "__map_has_str": frozenset({1}),
    "__map_get_str_int": frozenset({1}),
    "__map_get_str_str": frozenset({1, 2}),
    "__map_set_str_int": frozenset({1}),
    "__map_set_str_str": frozenset({1, 2}),
    "__map_remove_str": frozenset({1}),
    "__map_set_int_str": frozenset({2}),
    "__map_get_int_str": frozenset({2}),
    "__set_contains_str": frozenset({1}),
    "__set_add_str": frozenset({1}),
    "__set_remove_str": frozenset({1}),
    "__sock_connect": frozenset({0}),
    "__sock_connect_begin": frozenset({0}),
    "__sock_send": frozenset({1}),
    "__sock_listen": frozenset({0}),
    "__sock_udp_open": frozenset({0}),
    "__sock_udp_connect": frozenset({1}),
    "__sock_sendto": frozenset({1, 3}),
    "__process_run": frozenset({0}),
    "__process_run_capture": frozenset({0}),
    "__process_run_timeout": frozenset({0}),
    "__fs_open": frozenset({0, 1}),
    "__fs_write": frozenset({1}),
    "__fs_exists": frozenset({0}),
    "__fs_remove": frozenset({0}),
    "__fs_rmdir": frozenset({0}),
    "__fs_mkdir": frozenset({0}),
    "__fs_list_dir": frozenset({0}),
    "__fs_stat_size": frozenset({0}),
    "__fs_is_dir": frozenset({0}),
    "__fs_mtime": frozenset({0}),
    "__fs_rename": frozenset({0, 1}),
    "__setenv": frozenset({0, 1}),
    "__write_stderr": frozenset({0}),
    "__write_stdout": frozenset({0}),
}

#: Magic types whose values are tagged unions and may hold boxed nested payloads.
_ADT_MAGIC_TYPES = frozenset({MagicType.OPTION, MagicType.RESULT, MagicType.ENUM})

#: Symbol stamped into modules compiled without the borrow checker.
UNCHECKED_BUILD_MARKER = "magic.build.ownership_check_skipped"


@dataclass
class LoopFrame:
    """Branch targets for `break` / `continue` inside one loop.

    ``continue_target`` is the loop latch rather than the condition block: a
    desugared `for` puts its index increment in the latch, so branching straight
    to the condition would skip it and spin forever.
    """

    continue_target: ir.Block
    break_target: ir.Block
    scope_base: int


@dataclass
class CodeGenContext:
    builder: ir.IRBuilder
    symbol_table: dict[str, ir.Value]
    symbol_types: dict[str, MagicType]
    list_element_types: dict[str, MagicType]
    list_element_classes: dict[str, str]
    list_type_annotations: dict[str, ListType]
    fn_type_annotations: dict[str, FnType]
    instance_classes: dict[str, str]
    var_annotations: dict[str, TypeAnnotation]
    modules: dict[str, str]
    imported_names: dict[str, str]
    func: ir.Function
    return_magic_type: MagicType = MagicType.INT
    return_type_annotation: TypeAnnotation | None = None
    class_name: str | None = None
    except_target: ir.Block | None = None
    finally_target: ir.Block | None = None
    return_slot: ir.Value | None = None
    has_return_slot: ir.Value | None = None
    in_finally: bool = False
    var_moved: set[str] | None = None
    str_heap_owned: dict[str, bool] | None = None
    borrow_params: set[str] | None = None
    borrow_locals: set[str] | None = None
    scope_owned: list[str] | None = None
    unwind_drop_base: int | None = None
    parallel_handle_scopes: list[list[str]] | None = None
    joined_handles: set[str] | None = None
    loop_stack: list[LoopFrame] | None = None
    closure_env: ir.Value | None = None
    closure_affine: frozenset[str] = frozenset()


class LLVMCodeGen:
    def __init__(self) -> None:
        # A private context, not the llvmlite global one: enum layouts are
        # emitted as named struct types, and the global context would keep them
        # alive across compilations and reject the second definition.
        self.module = ir.Module(name="magic_program", context=ir.Context())
        self.int_type = ir.IntType(32)
        self.i64_type = ir.IntType(64)
        self.bool_type = ir.IntType(1)
        self.float_type = ir.FloatType()
        self.double_type = ir.DoubleType()
        self.void_type = ir.VoidType()
        self.char_type = ir.IntType(8)
        self.char_ptr_type = self.char_type.as_pointer()
        self.ptr_type = self.int_type.as_pointer()
        self.runtime: dict[str, ir.Function | ir.GlobalVariable] = {}
        self.functions: dict[str, ir.Function] = {}
        self.foreign_functions: set[str] = set()
        self.class_structs: dict[str, ir.LiteralStructType] = {}
        self.class_defs: dict[str, ClassDef] = {}
        self.class_field_orders: dict[str, list[tuple[str, MagicType]]] = {}
        self.class_field_annotations: dict[str, list[tuple[str, TypeAnnotation]]] = {}
        self.class_field_borrows: dict[str, dict[str, str | None]] = {}
        self.class_mros: dict[str, list[str]] = {}
        self.user_drop_classes: set[str] = set()
        self.imported_modules: dict[str, str] = {}
        self.imported_names: dict[str, str] = {}
        self.string_counter = 0
        self.context: CodeGenContext | None = None
        self.exception_helpers: dict[str, ir.Function] = {}
        self.list_helpers: dict[str, ir.Function | ir.LiteralStructType] = {}
        self.class_type_ids: dict[str, int] = {}
        self.type_id_to_class: dict[int, str] = {}
        self.type_id_to_name: dict[int, str] = {}
        self.type_name_table: ir.GlobalVariable | None = None
        self.type_aliases: dict[str, TypeAnnotation] = {}
        self.drop_helpers: dict[str, ir.Function] = {}
        self.function_params: dict[str, list[tuple[str, MagicType, str | None]]] = {}
        self.function_param_annotations: dict[str, list[TypeAnnotation | None]] = {}
        self.function_return_types: dict[str, MagicType] = {}
        self.function_return_annotations: dict[str, TypeAnnotation] = {}
        self.function_fn_types: dict[str, FnType] = {}
        self.option_structs: dict[str, ir.LiteralStructType] = {}
        self.result_structs: dict[str, ir.LiteralStructType] = {}
        self.tuple_structs: dict[str, ir.LiteralStructType] = {}
        self.enum_structs: dict[str, ir.Type] = {}
        self.adt_drop_functions: dict[str, ir.Function] = {}
        self.module_constants: dict[str, ir.GlobalVariable] = {}
        self.module_statics: dict[str, ir.GlobalVariable] = {}
        self.static_magic_types: dict[str, MagicType] = {}
        self.closure_counter = 0
        self.comprehension_counter = 0
        self.emit_executable: bool = False
        self.emit_debug_info: bool = False
        self.debug_info: DebugInfoEmitter | None = None
        self.trait_impls: set[tuple[str, str]] = set()
        self.trait_assoc_defs: dict[str, tuple[str, ...]] = {}
        self.trait_assoc_impls: dict[tuple[str, str], dict[str, TypeAnnotation]] = {}
        self._codegen_instance_classes: dict[str, str] = {}
        self._codegen_current_class: str | None = None
        for name, (_params, return_type) in BUILTIN_FUNCTIONS.items():
            self.function_return_types[name] = return_type

    def _alloca_var(self, ir_type: ir.Type, name: str, *, null_init: bool = False) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        entry_block = self.context.func.entry_basic_block
        with builder.goto_block(entry_block):
            ptr = builder.alloca(ir_type, name=name)
            # A throwing initializer can branch to the unwind cleanup before
            # storing its result. A pointer slot is then a harmless null, not
            # an undefined value that the drop glue could dereference.
            if null_init or isinstance(ir_type, ir.PointerType):
                builder.store(ir.Constant(ir_type, None), ptr)
            return ptr

    def emit(self, program: Program) -> str:
        return self.emit_module(program)

    def _emit_unchecked_build_marker(self) -> None:
        """Record in the object file that the borrow checker did not run.

        Keeps the provenance with the artifact rather than only in the console
        output that produced it.
        """
        note = b"magic: this build skipped the borrow checker\0"
        marker = ir.GlobalVariable(
            self.module,
            ir.ArrayType(self.char_type, len(note)),
            name=UNCHECKED_BUILD_MARKER,
        )
        marker.linkage = "internal"
        marker.global_constant = True
        marker.initializer = ir.Constant(
            ir.ArrayType(self.char_type, len(note)), bytearray(note)
        )

    def emit_module(
        self,
        program: Program,
        *,
        emit_executable: bool = False,
        emit_debug_info: bool = False,
        ownership_checked: bool = True,
    ) -> str:
        self.program = program
        self.emit_executable = emit_executable
        self.emit_debug_info = emit_debug_info
        self.debug_info = None
        if not ownership_checked:
            self._emit_unchecked_build_marker()
        if emit_debug_info:
            self.debug_info = DebugInfoEmitter(self.module, program.source_file)
        self._inject_builtin_exceptions(program)
        inject_join_handle(program)
        self.runtime = declare_runtime(self.module)
        self.exception_helpers = declare_exception_helpers(
            self.module, self.runtime, threaded=uses_native_threads(program)
        )
        pending_from = self._register_module_imports(program.imports)
        for alias in program.type_aliases:
            self.type_aliases[alias.name] = alias.target
        for extern in program.extern_functions:
            self._declare_extern_function(extern)
        for name, enum_type in program.enum_types.items():
            if name in {"Option", "Result"}:
                continue
            self._enum_struct(enum_type)
        if "bytes" not in self.type_aliases:
            self.type_aliases["bytes"] = ListType(element=MagicType.BYTE)
        for const_decl in program.constants:
            self._emit_module_constant(const_decl)
        for static_decl in program.statics:
            self._emit_module_static(static_decl)
        for class_def in program.classes:
            self.class_defs[class_def.name] = class_def
        self.trait_impls = set(program.trait_impls)
        self.trait_assoc_defs = dict(program.trait_assoc_defs)
        self.trait_assoc_impls = dict(program.trait_assoc_impls)
        next_type_id = 1
        for class_def in program.classes:
            if class_def.type_params:
                continue
            self.class_type_ids[class_def.name] = next_type_id
            self.type_id_to_class[next_type_id] = class_def.name
            next_type_id += 1
        self.type_id_to_name = merge_type_name_table(
            self.class_type_ids,
            id_to_class=self.type_id_to_class,
        )
        self.type_name_table = declare_type_name_table(self.module, self.type_id_to_name)
        self.list_helpers = declare_list_helpers(
            self.module,
            self.runtime,
            self.exception_helpers,
            index_error_type_id=self.class_type_ids.get("IndexError", 0),
            memory_error_type_id=self.class_type_ids.get("MemoryError", 0),
        )
        builtin_functions = declare_builtin_functions(self.module, self.runtime, self.list_helpers)
        self.functions.update(builtin_functions)
        self.functions["__list_len"] = self.list_helpers["__list_len_impl"]  # type: ignore[assignment]
        self.functions["__list_append"] = self.list_helpers["__list_append_impl"]  # type: ignore[assignment]
        self.functions["str__len"] = self.functions["__strlen"]
        self.imported_modules.setdefault("str", "str")
        for class_def in program.classes:
            if class_def.type_params:
                continue
            self.class_mros[class_def.name] = compute_mro(class_def.name, self.class_defs)
            raw_fields = flatten_fields(
                class_def,
                self.class_defs,
                field_orders=self.class_field_orders,
            )
            self.class_field_annotations[class_def.name] = [
                (name, resolve_type_annotation(ann, type_aliases=self.type_aliases))
                for name, ann, _borrow in raw_fields
            ]
            self.class_field_orders[class_def.name] = [
                (name, self._annotation_to_magic_type(ann)) for name, ann, _borrow in raw_fields
            ]
            self.class_field_borrows[class_def.name] = {
                name: borrow for name, _ann, borrow in raw_fields
            }

        for class_def in _sort_classes_for_structs(program.classes, self.class_defs):
            if class_def.type_params:
                continue
            field_order = self.class_field_orders[class_def.name]
            raw_fields = self.class_field_annotations[class_def.name]
            field_types = [self.int_type] + [self._field_ir_type(ann) for _, ann in raw_fields]
            struct_type = ir.LiteralStructType(field_types, packed=False)
            struct_type.name = class_def.name
            self.class_structs[class_def.name] = struct_type

        for class_def in program.classes:
            if class_def.type_params:
                continue
            for method in class_def.methods:
                key = self._function_key(method.name, class_def.name)
                if method.return_type is not None:
                    self.function_return_annotations[key] = resolve_type_annotation(
                        method.return_type, type_aliases=self.type_aliases
                    )
            for method in class_def.methods:
                self._declare_function(method, class_def.name)
        user_drops = {
            name: hooks
            for name, bases in self.class_mros.items()
            if (hooks := tuple(
                self.functions[key] for base in bases
                if (key := self._function_key(DROP_METHOD, base)) in self.functions
            ))
        }
        self.user_drop_classes = set(user_drops)
        self.drop_helpers = declare_drop_helpers(
            self.module,
            self.runtime,
            self.list_helpers,
            class_field_annotations=self.class_field_annotations,
            class_field_borrows=self.class_field_borrows,
            class_structs=self.class_structs,
            class_type_ids=self.class_type_ids,
            gmap_classes={
                cls.name for cls in program.classes if generic_map_type_args(cls) is not None
            },
            user_drops=user_drops,
            exception_helpers=self.exception_helpers,
        )
        for function in program.functions:
            if function.type_params:
                continue
            key = self._function_key(function.name, None)
            if function.return_type is not None:
                self.function_return_annotations[key] = resolve_type_annotation(
                    function.return_type, type_aliases=self.type_aliases
                )
            self._declare_function(function, None)
        self._register_from_imports(pending_from)
        if program.top_level:
            self._declare_script_function()

        for class_def in program.classes:
            if class_def.type_params:
                continue
            for method in class_def.methods:
                self._emit_function_body(method, class_def.name)
        for function in program.functions:
            if function.type_params:
                continue
            self._emit_function_body(function, None)
        if program.top_level:
            self._emit_script_function(program.top_level)

        if emit_executable:
            self._emit_executable_entry(program)

        if self.debug_info is not None:
            self.debug_info.finalize()

        return str(self.module)

    def _inject_builtin_exceptions(self, program: Program) -> None:
        builtins = [
            ("Exception", []),
            ("ZeroDivisionError", ["Exception"]),
            ("ValueError", ["Exception"]),
            ("IndexError", ["Exception"]),
            ("MemoryError", ["Exception"]),
            ("ActiveError", []),
        ]
        existing = {class_def.name for class_def in program.classes}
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
            program.classes = injected + program.classes

    def _class_type_id_constant(self, class_name: str) -> ir.Constant:
        type_id = self.class_type_ids.get(class_name, 0)
        return ir.Constant(self.int_type, type_id)

    def _type_id_constant(self, type_id: int) -> ir.Constant:
        return ir.Constant(self.int_type, type_id)

    def _type_id_for_annotation(self, annotation: TypeAnnotation) -> int:
        resolved = resolve_type_annotation(annotation, type_aliases=self.type_aliases)
        return type_id_for_annotation(resolved, class_type_ids=self.class_type_ids)

    def _type_id_for_type_value_name(self, name: str) -> int:
        resolved = resolve_type_value_name(
            name,
            class_names=set(self.class_defs.keys()),
            type_aliases=self.type_aliases,
        )
        if resolved is None:
            raise MagicCompileError(f"unknown type value: {name}")
        if isinstance(resolved, str):
            return self.class_type_ids.get(resolved, 0)
        return type_id_for_annotation(
            resolve_type_annotation(resolved, type_aliases=self.type_aliases),
            class_type_ids=self.class_type_ids,
        )

    def _emit_type_value(self, name: str) -> ir.Value:
        return self._type_id_constant(self._type_id_for_type_value_name(name))

    def _emit_store_obj_type_id(self, obj_ptr: ir.Value, class_name: str) -> None:
        assert self.context is not None
        builder = self.context.builder
        type_id_ptr = builder.gep(
            obj_ptr,
            [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, OBJ_TYPE_ID_FIELD)],
            name="obj_type_id_ptr",
        )
        builder.store(self._class_type_id_constant(class_name), type_id_ptr)

    def _emit_load_obj_type_id(self, obj_ptr: ir.Value) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        type_id_ptr = builder.gep(
            obj_ptr,
            [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, OBJ_TYPE_ID_FIELD)],
            name="obj_type_id_ptr",
        )
        return builder.load(type_id_ptr, name="obj_type_id")

    def _emit_type_of(self, expr: Expr) -> ir.Value:
        if isinstance(expr, Name) and self._is_type_value_name(expr.id):
            return self._emit_type_value(expr.id)
        expr_type = self._expr_magic_type(expr)
        if expr_type == MagicType.CLASS:
            obj_ptr = self._emit_object_ptr(expr)
            return self._emit_load_obj_type_id(obj_ptr)
        type_id = type_id_for_magic_type(
            expr_type,
            class_type_ids=self.class_type_ids,
            class_name=self._class_name_for_expr(expr),
        )
        return self._type_id_constant(type_id)

    def _emit_typeid(self, expr: Expr) -> ir.Value:
        return self._emit_expr(expr)

    def _static_isinstance(
        self,
        obj_expr: Expr,
        target_name: str,
    ) -> bool | None:
        obj_type = self._expr_magic_type(obj_expr)
        target = self._resolve_type_value_name(target_name)
        if obj_type != MagicType.CLASS:
            if isinstance(target, str):
                return False
            if isinstance(target, MagicType):
                return obj_type == target
            if isinstance(target, ListType):
                return obj_type == MagicType.LIST
            return False
        if isinstance(target, MagicType) or isinstance(target, ListType):
            return False
        if not isinstance(target, str):
            return None
        obj_class = self._class_name_for_expr(obj_expr)
        if obj_class is None:
            return None
        mro = self.class_mros.get(obj_class, [obj_class])
        return target in mro

    def _resolve_type_value_name(self, name: str) -> TypeAnnotation | str:
        resolved = resolve_type_value_name(
            name,
            class_names=set(self.class_defs.keys()),
            type_aliases=self.type_aliases,
        )
        if resolved is None:
            raise MagicCompileError(f"unknown type value: {name}")
        return resolve_type_annotation(resolved, type_aliases=self.type_aliases)

    def _emit_isinstance(self, obj_expr: Expr, target_expr: Expr) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        if not isinstance(target_expr, Name):
            raise MagicCompileError("isinstance() type test must be a type name")
        target_name = target_expr.id
        target_resolved = self._resolve_type_value_name(target_name)
        static_result = self._static_isinstance(obj_expr, target_name)
        if static_result is not None:
            return ir.Constant(self.bool_type, int(static_result))

        obj_type = self._expr_magic_type(obj_expr)
        if obj_type != MagicType.CLASS:
            return ir.Constant(self.bool_type, 0)

        if isinstance(target_resolved, str):
            matching_ids = isinstance_matching_type_ids(
                target_resolved,
                class_type_ids=self.class_type_ids,
                class_mros=self.class_mros,
            )
            obj_ptr = self._emit_object_ptr(obj_expr)
            obj_type_id = self._emit_load_obj_type_id(obj_ptr)
            if not matching_ids:
                return ir.Constant(self.bool_type, 0)
            if len(matching_ids) == 1:
                return builder.icmp_signed(
                    "==",
                    obj_type_id,
                    ir.Constant(self.int_type, matching_ids[0]),
                    name="isinstance",
                )
            result = builder.icmp_signed(
                "==",
                obj_type_id,
                ir.Constant(self.int_type, matching_ids[0]),
                name="isinstance_0",
            )
            for index, type_id in enumerate(matching_ids[1:], start=1):
                next_match = builder.icmp_signed(
                    "==",
                    obj_type_id,
                    ir.Constant(self.int_type, type_id),
                    name=f"isinstance_{index}",
                )
                result = builder.or_(result, next_match, name=f"isinstance_or_{index}")
            return result

        return ir.Constant(self.bool_type, 0)

    def _emit_type_name_ptr(self, type_id: ir.Value) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        assert self.type_name_table is not None
        name_ptr = builder.gep(
            self.type_name_table,
            [ir.Constant(self.int_type, 0), type_id],
            inbounds=True,
            name="type_name_ptr",
        )
        return builder.load(name_ptr, name="type_name")

    def _handler_matching_type_ids(self, handler_class: str) -> list[int]:
        matching: list[int] = []
        for class_name, type_id in self.class_type_ids.items():
            mro = self.class_mros.get(class_name, [class_name])
            if handler_class in mro:
                matching.append(type_id)
        return matching

    def _is_type_value_name(self, name: str) -> bool:
        from magic.type_registry import is_known_type_name

        return is_known_type_name(
            name,
            class_names=set(self.class_defs.keys()),
            type_aliases=set(self.type_aliases),
        )

    def _is_class_name(self, name: str) -> bool:
        return name in self.class_defs

    def _current_return_ir_type(self) -> ir.Type:
        assert self.context is not None
        func = self.context.func
        if isinstance(func.function_type.return_type, ir.VoidType):
            return self.void_type
        return func.function_type.return_type

    def _register_module_imports(self, imports: list) -> list:
        pending_from: list = []
        for import_stmt in imports:
            if import_stmt.names is not None or import_stmt.star:
                pending_from.append(import_stmt)
            else:
                alias = import_stmt.alias or import_stmt.module
                self.imported_modules[alias] = import_stmt.module
        return pending_from

    def _register_from_imports(self, pending_from: list) -> None:
        for import_stmt in pending_from:
            module = import_stmt.module
            if import_stmt.star:
                prefix = f"{module}__"
                for key in self.functions:
                    if key.startswith(prefix):
                        local = key[len(prefix) :]
                        self.imported_names[local] = key
                for class_name in self.class_defs:
                    if class_name.startswith(prefix):
                        local = class_name[len(prefix) :]
                        self.imported_names[local] = class_name
                continue
            for name, alias in import_stmt.names or []:
                local = alias or name
                self.imported_names[local] = module_symbol_name(module, name)

    def _flatten_fields(self, class_def: ClassDef) -> list[tuple[str, MagicType]]:
        if class_def.name in self.class_field_orders:
            return self.class_field_orders[class_def.name]
        raw = flatten_fields(
            class_def,
            self.class_defs,
            field_orders=self.class_field_orders,
        )
        return [(name, self._annotation_to_magic_type(ann)) for name, ann in raw]

    def _codegen_impl_classes_for_trait(self, trait_name: str) -> list[str]:
        if self.context is not None:
            instance_classes = self.context.instance_classes
            current_class = self.context.class_name
        else:
            instance_classes = self._codegen_instance_classes
            current_class = self._codegen_current_class
        candidates: list[str] = []
        if current_class is not None and (trait_name, current_class) in self.trait_impls:
            candidates.append(current_class)
        for class_name in instance_classes.values():
            if (trait_name, class_name) in self.trait_impls and class_name not in candidates:
                candidates.append(class_name)
        return candidates

    def _codegen_register_param_class(self, param: Param) -> None:
        if param.type is None:
            return
        resolved = resolve_type_annotation(param.type, type_aliases=self.type_aliases)
        if isinstance(resolved, TypeParam) and resolved.name in self.class_defs:
            self._codegen_instance_classes[param.name] = resolved.name
        if isinstance(resolved, (RcType, WeakType)):
            rc_class = rc_inner_class_name(
                resolved if isinstance(resolved, RcType) else RcType(inner=resolved.inner)
            )
            if rc_class is not None:
                self._codegen_instance_classes[param.name] = rc_class
        if isinstance(resolved, ArcType):
            arc_class = arc_inner_class_name(resolved)
            if arc_class is not None:
                self._codegen_instance_classes[param.name] = arc_class

    def _resolve_codegen_assoc_type(self, annotation: TypeAnnotation) -> TypeAnnotation:
        if not self.trait_assoc_defs:
            return annotation
        resolved = resolve_type_annotation(annotation, type_aliases=self.type_aliases)
        impl_classes: list[str] = []
        current_class = (
            self.context.class_name if self.context is not None else self._codegen_current_class
        )
        if isinstance(resolved, TypeParam) and "__" in resolved.name:
            prefix, _assoc = resolved.name.split("__", 1)
            if prefix == "Self":
                if current_class is not None:
                    impl_classes = [current_class]
            elif prefix in self.trait_assoc_defs:
                impl_classes = self._codegen_impl_classes_for_trait(prefix)
        else:
            path = trait_assoc_path(annotation, self.trait_assoc_defs, type_aliases=self.type_aliases)
            if path is None:
                return annotation
            trait_name, _assoc_name = path
            impl_classes = self._codegen_impl_classes_for_trait(trait_name)
        return resolve_trait_assoc_annotation(
            annotation,
            trait_assoc_defs=self.trait_assoc_defs,
            trait_assoc_impls=self.trait_assoc_impls,
            trait_impls=self.trait_impls,
            impl_classes=impl_classes,
            type_aliases=self.type_aliases,
            error_type=MagicCompileError,
            self_class=current_class,
        )

    def _annotation_to_magic_type(self, annotation: TypeAnnotation) -> MagicType:
        annotation = resolve_type_annotation(annotation, type_aliases=self.type_aliases)
        annotation = self._resolve_codegen_assoc_type(annotation)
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
        if isinstance(annotation, EnumType):
            return MagicType.ENUM
        if isinstance(annotation, (RcType, WeakType)):
            return self._annotation_to_magic_type(annotation.inner)
        if isinstance(annotation, ArcType):
            return self._annotation_to_magic_type(annotation.inner)
        if isinstance(annotation, TypeParam):
            if annotation.name.startswith("__enum_"):
                return MagicType.ENUM
            if annotation.name in self.class_defs:
                return MagicType.CLASS
            raise MagicCompileError(f"unknown type: {annotation.name}")
        return annotation

    def _magic_type_to_annotation(self, magic_type: MagicType) -> TypeAnnotation:
        return magic_type

    def _fn_param_ir_type(self, param: FnParam) -> ir.Type:
        base = self._param_ir_type(param.type)
        if param.borrow in {"ref", "mut"}:
            if isinstance(base, ir.PointerType):
                return base
            return base.as_pointer()
        return base

    def _fn_type_to_ir_function_type(self, fn_type: FnType) -> ir.FunctionType:
        resolved = resolve_type_annotation(fn_type, type_aliases=self.type_aliases)
        if not isinstance(resolved, FnType):
            raise MagicCompileError("expected fn(...) type")
        param_types = [self._fn_param_ir_type(param) for param in resolved.params]
        ret_type = self._param_ir_type(resolved.return_type)
        return ir.FunctionType(ret_type, param_types)

    def _function_key_for_name(self, name: str) -> str | None:
        imported = self.context.imported_names if self.context is not None else self.imported_names
        if name in imported:
            mangled = imported[name]
            if mangled in self.functions:
                return mangled
        if name in self.functions:
            return name
        return None

    def _emit_function_address(self, func_key: str) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        func = self.functions[func_key]
        return builder.bitcast(func, self.char_ptr_type, name=f"{func_key}_fn_ptr")

    def _static_callable(self, func: ir.Function) -> ir.Value:
        """Adapt a plain function to the Magic callable ABI without allocating."""
        name = f"__callable_{func.name}"
        header = self.module.globals.get(name)
        if header is None:
            sig = func.function_type
            entry_type = ir.FunctionType(sig.return_type, [self.char_ptr_type, *sig.args])
            entry = ir.Function(self.module, entry_type, name=f"{name}_entry")
            entry.linkage = "internal"
            builder = ir.IRBuilder(entry.append_basic_block("entry"))
            result = builder.call(func, entry.args[1:])
            if isinstance(result.type, ir.VoidType):
                builder.ret_void()
            else:
                builder.ret(result)
            layout = ir.LiteralStructType(callable_header_fields())
            header = ir.GlobalVariable(self.module, layout, name=name)
            header.linkage = "internal"
            header.global_constant = True
            header.initializer = ir.Constant(layout, [
                ir.Constant(self.int_type, 0), entry.bitcast(self.char_ptr_type),
                ir.Constant(self.char_ptr_type, None), func.bitcast(self.char_ptr_type),
                ir.Constant(self.bool_type, 1),
            ])
        return header.bitcast(self.char_ptr_type)

    def _env_field(self, builder: ir.IRBuilder, env: ir.Value, index: int) -> ir.Value:
        return builder.gep(env, [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, index)])

    def _allocate_env(
        self, layout: ir.LiteralStructType, values: list[ir.Value], name: str,
        *, builder: ir.IRBuilder | None = None,
    ) -> tuple[ir.Value, ir.Value]:
        if builder is None:
            assert self.context is not None
            builder = self.context.builder
        raw = builder.call(
            self.runtime["malloc"], [self._sizeof(layout)],
            name=f"{name}_raw",
        )
        env = builder.bitcast(raw, layout.as_pointer())
        for index, value in enumerate(values):
            builder.store(value, self._env_field(builder, env, index))
        return raw, env

    def _callable_slot(self, builder: ir.IRBuilder, value: ir.Value, index: int) -> ir.Value:
        header = builder.bitcast(value, ir.LiteralStructType(callable_header_fields()).as_pointer())
        return builder.load(self._env_field(builder, header, index))

    def _declare_extern_function(self, extern) -> None:
        param_types: list[ir.Type] = []
        for param in extern.params:
            param_types.append(self._param_ir_type(param.type or MagicType.INT))
        return_ann = extern.return_type or MagicType.INT
        resolved_return = resolve_type_annotation(return_ann, type_aliases=self.type_aliases)
        ir_return = self._param_ir_type(resolved_return)
        link_name = extern.link_name or extern.name
        fnty = ir.FunctionType(ir_return, param_types)
        func = self.module.globals.get(link_name)
        if func is None:
            func = ir.Function(self.module, fnty, name=link_name)
            func.linkage = "external"
        elif not isinstance(func, ir.Function) or func.function_type != fnty:
            raise MagicCompileError(f"extern function `{extern.name}` conflicts with symbol `{link_name}`")
        self.functions[extern.name] = func
        self.function_return_types[extern.name] = self._annotation_to_magic_type(resolved_return)
        self.function_return_annotations[extern.name] = resolved_return
        self.function_param_annotations[extern.name] = [param.type for param in extern.params]
        self.foreign_functions.add(extern.name)

    def _wrap_foreign_callable(
        self, raw: ir.Value, ann: FnType, builder: ir.IRBuilder,
    ) -> ir.Value:
        """A C-returned function pointer gets a Magic callable descriptor."""
        self.closure_counter += 1
        name = f"__foreign_callback_{self.closure_counter}"
        layout = ir.LiteralStructType(callable_header_fields())
        sig = self._fn_type_to_ir_function_type(ann)
        entry = ir.Function(
            self.module, ir.FunctionType(sig.return_type, [self.char_ptr_type, *sig.args]),
            name=f"{name}_entry",
        )
        entry.linkage = "internal"
        bridge = ir.IRBuilder(entry.append_basic_block("entry"))
        pointer = self._callable_slot(bridge, entry.args[0], 3)
        with bridge.if_then(bridge.icmp_unsigned("==", pointer, ir.Constant(self.char_ptr_type, None))):
            for param, value in zip(ann.params, entry.args[1:], strict=True):
                if isinstance(param.type, FnType) and param.borrow is None:
                    bridge.call(self.drop_helpers["magic_callable_release"], [value])
            if isinstance(sig.return_type, ir.VoidType):
                bridge.ret_void()
            else:
                bridge.ret(self._default_ir_constant(sig.return_type))
        args = []
        for param, value in zip(ann.params, entry.args[1:], strict=True):
            args.append(self._callable_slot(bridge, value, 3) if isinstance(param.type, FnType) else value)
        result = bridge.call(bridge.bitcast(pointer, sig.as_pointer()), args)
        for param, value in zip(ann.params, entry.args[1:], strict=True):
            if isinstance(param.type, FnType) and param.borrow is None:
                bridge.call(self.drop_helpers["magic_callable_release"], [value])
        if isinstance(sig.return_type, ir.VoidType):
            bridge.ret_void()
        else:
            if isinstance(ann.return_type, FnType):
                result = self._wrap_foreign_callable(result, ann.return_type, bridge)
            bridge.ret(result)

        destructor_name = "__foreign_callable_drop"
        destructor = self.module.globals.get(destructor_name)
        if destructor is None:
            destructor = ir.Function(
                self.module, ir.FunctionType(ir.VoidType(), [self.char_ptr_type]), name=destructor_name,
            )
            destructor.linkage = "internal"
            ir.IRBuilder(destructor.append_basic_block("entry")).ret_void()
        value, _env = self._allocate_env(
            layout, [
                ir.Constant(self.int_type, 1), entry.bitcast(self.char_ptr_type),
                destructor.bitcast(self.char_ptr_type), raw, ir.Constant(self.bool_type, 1),
            ], name, builder=builder,
        )
        return value

    def _emit_foreign_call(self, name: str, args: list[ir.Value]) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        callee = self.functions[name]
        signature = self.function_param_annotations[name]
        callbacks = [
            arg for arg, ann in zip(args, signature, strict=True)
            if ann is not None and isinstance(resolve_type_annotation(ann, type_aliases=self.type_aliases), FnType)
        ]
        if not callbacks:
            result = builder.call(callee, args, name=f"{name}_call")
        else:
            null = ir.Constant(self.char_ptr_type, None)
            valid = builder.icmp_unsigned("!=", callbacks[0], null)
            for callback in callbacks[1:]:
                valid = builder.and_(valid, builder.icmp_unsigned("!=", callback, null))
            with builder.if_else(valid) as (success, failure):
                with success:
                    result = builder.call(callee, args, name=f"{name}_call")
                    ok_block = builder.block
                with failure:
                    # A capturing Magic function has no raw C entry point.
                    code = ir.Constant(self.int_type, 1)
                    msg = self._emit_string_literal("C callback requires a function without captures")
                    self._emit_raise_call(code, self._class_type_id_constant("ValueError"), msg)
                    bad_block = builder.block
            if not isinstance(result.type, ir.VoidType):
                merged = builder.phi(result.type, name="ffi_result")
                merged.add_incoming(result, ok_block)
                if bad_block.terminator.opname == "br" and builder.block in bad_block.terminator.operands:
                    merged.add_incoming(self._default_ir_constant(result.type), bad_block)
                result = merged
        ret = self.function_return_annotations[name]
        if isinstance(ret, FnType):
            return self._wrap_foreign_callable(result, ret, builder)
        return result

    def _emit_lambda(self, expr: LambdaExpr) -> ir.Value:
        assert self.context is not None
        if expr.fn_type is None:
            raise MagicCompileError("internal: untyped lambda")
        resolved = resolve_type_annotation(expr.fn_type, type_aliases=self.type_aliases)
        if not isinstance(resolved, FnType):
            raise MagicCompileError("internal: lambda requires fn(...) type")

        self.closure_counter += 1
        lambda_name = f"__lambda_{self.closure_counter}"
        old_context = self.context
        outer_builder = old_context.builder
        header = callable_header_fields()
        captures = [name for name in expr.captures if name in old_context.symbol_table]
        fields = [old_context.symbol_table[name].type.pointee for name in captures]
        shared_captures = old_context.closure_affine.intersection(captures)
        if shared_captures:
            fields.append(self.char_ptr_type)
        layout = ir.LiteralStructType([*header, *fields])
        slots = {name: index for index, name in enumerate(captures, start=len(header))}
        sig = self._fn_type_to_ir_function_type(resolved)
        fnty = (
            ir.FunctionType(sig.return_type, [self.char_ptr_type, *sig.args])
            if captures else sig
        )
        func = ir.Function(self.module, fnty, name=lambda_name)
        func.linkage = "internal"

        entry_block = func.append_basic_block(name="entry")
        lam_builder = ir.IRBuilder(entry_block)
        symbol_table: dict[str, ir.Value] = {}
        symbol_types: dict[str, MagicType] = {}
        offset = 1 if captures else 0
        param_borrows: set[str] = set()
        for index, param in enumerate(expr.params):
            arg = func.args[index + offset]
            arg.name = param.name
            resolved_param = resolved.params[index]
            magic_type = self._annotation_to_magic_type(resolved_param.type)
            if param.borrow in {"ref", "mut"}:
                param_borrows.add(param.name)
            if self._param_ir_type(resolved_param.type) != arg.type:
                ptr = arg
            else:
                ptr = lam_builder.alloca(arg.type, name=f"{param.name}_ptr")
                lam_builder.store(arg, ptr)
            symbol_table[param.name] = ptr
            symbol_types[param.name] = magic_type

        if captures:
            env = lam_builder.bitcast(func.args[0], layout.as_pointer())
            for name in captures:
                symbol_table[name] = self._env_field(lam_builder, env, slots[name])
                symbol_types[name] = old_context.symbol_types[name]

        self.context = CodeGenContext(
            builder=lam_builder,
            symbol_table=symbol_table,
            symbol_types=symbol_types,
            list_element_types={n: old_context.list_element_types[n] for n in captures if n in old_context.list_element_types},
            list_element_classes={n: old_context.list_element_classes[n] for n in captures if n in old_context.list_element_classes},
            list_type_annotations={n: old_context.list_type_annotations[n] for n in captures if n in old_context.list_type_annotations},
            fn_type_annotations={n: old_context.fn_type_annotations[n] for n in captures if n in old_context.fn_type_annotations},
            instance_classes={n: old_context.instance_classes[n] for n in captures if n in old_context.instance_classes},
            var_annotations={n: old_context.var_annotations[n] for n in captures if n in old_context.var_annotations},
            modules=dict(old_context.modules),
            imported_names=dict(old_context.imported_names),
            func=func,
            return_magic_type=self._annotation_to_magic_type(resolved.return_type),
            return_type_annotation=resolved.return_type,
            class_name=None,
            var_moved=set(),
            str_heap_owned={},
            borrow_params=param_borrows,
            borrow_locals=set(captures),
            scope_owned=[],
            parallel_handle_scopes=[],
            joined_handles=set(),
            closure_env=func.args[0] if captures else None,
            closure_affine=frozenset(
                name for name in captures
                if symbol_types[name] in {MagicType.LIST, MagicType.CLASS} | _ADT_MAGIC_TYPES
                and not isinstance(old_context.var_annotations.get(name), (RcType, ArcType, WeakType))
                and not (
                    (class_name := old_context.instance_classes.get(name)) in self.class_defs
                    and self.class_defs[class_name].derive_copy
                )
            ),
        )
        try:
            for param, spec in zip(expr.params, resolved.params, strict=True):
                ann = spec.type
                self._record_var_annotation(param.name, ann)
                if isinstance(ann, TypeParam) and ann.name in self.class_defs:
                    self.context.instance_classes[param.name] = ann.name
                if isinstance(ann, ListType):
                    self._record_list_type_annotation(param.name, ann)
                if isinstance(ann, FnType):
                    self._record_fn_type_annotation(param.name, ann)
                self._record_local(param.name, symbol_types[param.name])
            for name in captures:
                if symbol_types[name] == MagicType.STR:
                    # The immutable environment snapshot survives every invocation.
                    value = lam_builder.load(symbol_table[name])
                    ptr = lam_builder.alloca(value.type, name=f"{name}_snapshot")
                    lam_builder.store(self._emit_heap_str_copy(value, name), ptr)
                    symbol_table[name] = ptr
                    self.context.borrow_locals.discard(name)
                    self._record_local(name, MagicType.STR, str_heap=True)
            if isinstance(sig.return_type, ir.VoidType):
                self._emit_expr(expr.body)
                self._emit_drop_scope()
                lam_builder.ret_void()
            else:
                self._emit_return(Return(value=expr.body))
        finally:
            self.context = old_context
        if not captures:
            return self._static_callable(func)

        dtor = ir.Function(
            self.module, ir.FunctionType(ir.VoidType(), [self.char_ptr_type]),
            name=f"{lambda_name}_drop",
        )
        dtor.linkage = "internal"
        drop_builder = ir.IRBuilder(dtor.append_basic_block("entry"))
        drop_env = drop_builder.bitcast(dtor.args[0], layout.as_pointer())
        self.context = replace(
            old_context, builder=drop_builder, func=dtor,
            symbol_table={n: self._env_field(drop_builder, drop_env, i) for n, i in slots.items()},
            var_moved=set(), str_heap_owned={n: True for n in captures},
            borrow_params=set(), borrow_locals=set(),
        )
        try:
            for name in reversed(captures):
                if name not in shared_captures:
                    self._emit_drop_local(name)
            if shared_captures:
                parent = drop_builder.load(self._env_field(drop_builder, drop_env, len(layout.elements) - 1))
                self._emit_callable_ref("release", parent)
        finally:
            self.context = old_context
        drop_builder.ret_void()

        values: list[ir.Value] = [
            ir.Constant(self.int_type, 1), func.bitcast(self.char_ptr_type),
            dtor.bitcast(self.char_ptr_type), ir.Constant(self.char_ptr_type, None),
            ir.Constant(self.bool_type, expr.send_error is None),
        ]
        for name in captures:
            value = outer_builder.load(old_context.symbol_table[name], name=f"{name}_capture")
            mtype = symbol_types[name]
            if mtype == MagicType.STR:
                value = self._emit_heap_str_copy(value, name)
            elif mtype == MagicType.FN:
                self._emit_callable_ref("retain", value)
            elif self._is_rc_var(name):
                value = self._emit_rc_retain(value, self._rc_class_name_for_var(name))
            elif self._is_arc_var(name):
                value = self._emit_arc_retain(value, self._arc_class_name_for_var(name))
            elif self._is_weak_var(name):
                self._emit_weak_increment(value)
            elif self._copy_class_name(Name(id=name)) is not None:
                value = self._emit_copy_object(value)
            elif name not in shared_captures and (
                self._is_move_magic_type(mtype) or mtype in _ADT_MAGIC_TYPES
            ):
                self._clear_transferred_binding(Name(id=name))
            values.append(value)
        if shared_captures:
            assert old_context.closure_env is not None
            self._emit_callable_ref("retain", old_context.closure_env)
            values.append(old_context.closure_env)
        raw, _env = self._allocate_env(layout, values, lambda_name)
        return raw

    def _emit_dyn_method_call(self, dyn_class: str, expr: MethodCall) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        trait_name = dyn_class[len("__dyn_") :]
        impl_classes = self.program.dyn_impl_map.get(trait_name, [])
        if not impl_classes:
            raise MagicCompileError(f"no impl registered for dyn trait: {trait_name}")
        data_class = impl_classes[0]
        obj_ptr = self._emit_object_ptr(expr.obj)
        vtable_index = self._struct_field_index(dyn_class, f"vt_{expr.method}")
        data_index = self._struct_field_index(dyn_class, "data")
        vtable_ptr = builder.gep(
            obj_ptr,
            [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, vtable_index)],
            name="dyn_vtable_ptr",
        )
        data_ptr = builder.gep(
            obj_ptr,
            [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, data_index)],
            name="dyn_data_ptr",
        )
        vtable_val = builder.load(vtable_ptr, name="dyn_vtable_val")
        data_val = builder.load(data_ptr, name="dyn_data_val")
        data_obj = builder.inttoptr(
            data_val,
            self.class_structs[data_class].as_pointer(),
            name="dyn_data_obj",
        )
        defining_class = self._resolve_method_class(data_class, expr.method)
        method_key = self._function_key(expr.method, defining_class)
        method_fn = self.functions[method_key]
        fn_type = ir.FunctionType(
            self.int_type,
            [self.class_structs[data_class].as_pointer()],
        )
        typed_fn = builder.bitcast(method_fn, fn_type.as_pointer(), name="dyn_method_typed")
        return builder.call(typed_fn, [data_obj], name="dyn_method_call")

    def _maybe_box_dyn_value(self, value_expr: Expr, expected: TypeAnnotation) -> Expr:
        resolved = resolve_type_annotation(expected, type_aliases=self.type_aliases)
        if not isinstance(resolved, TypeParam) or not resolved.name.startswith("__dyn_"):
            return value_expr
        trait_name = resolved.name[len("__dyn_") :]
        if isinstance(value_expr, Name):
            class_name = self.context.instance_classes.get(value_expr.id) if self.context else None
            if class_name is None:
                return value_expr
            box_name = box_function_name(trait_name, class_name)
            if box_name in self.functions:
                return Call(func=box_name, args=[value_expr])
        return value_expr

    def _resolve_fn_type_for_expr(self, expr: Expr) -> FnType | None:
        assert self.context is not None
        if isinstance(expr, LambdaExpr):
            return expr.fn_type
        if isinstance(expr, Call):
            callee = self.context.fn_type_annotations.get(expr.func)
            key = self._function_key_for_name(expr.func)
            ret = callee.return_type if callee else self.function_return_annotations.get(key)
            if ret is not None:
                ret = resolve_type_annotation(ret, type_aliases=self.type_aliases)
                return ret if isinstance(ret, FnType) else None
        if isinstance(expr, CallExpr):
            callee = self._resolve_fn_type_for_expr(expr.callee)
            if callee is not None:
                ret = resolve_type_annotation(callee.return_type, type_aliases=self.type_aliases)
                return ret if isinstance(ret, FnType) else None
        if isinstance(expr, IfExpr):
            return self._resolve_fn_type_for_expr(expr.body)
        if isinstance(expr, Name):
            if expr.id in self.context.fn_type_annotations:
                return self.context.fn_type_annotations[expr.id]
            func_key = self._function_key_for_name(expr.id)
            if func_key is not None and expr.id not in self.context.symbol_types:
                return self.function_fn_types.get(func_key)
            return None
        if isinstance(expr, Attribute):
            class_name = self._class_name_for_expr(expr.obj)
            if class_name is None:
                return None
            for name, ann in self.class_field_annotations.get(class_name, []):
                if name == expr.attr:
                    resolved = resolve_type_annotation(ann, type_aliases=self.type_aliases)
                    if isinstance(resolved, FnType):
                        return resolved
            return None
        if isinstance(expr, Subscript):
            list_ann = self._list_annotation_for_subscript(expr)
            if list_ann is None:
                return None
            inner = list_ann.element
            if isinstance(inner, FnType):
                return resolve_type_annotation(inner, type_aliases=self.type_aliases)
            return None
        return None

    def _emit_indirect_call(self, callee: Expr, fn_type: FnType, args: list[Expr]) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        fn_val = self._emit_owned_callable(callee)
        resolved = resolve_type_annotation(fn_type, type_aliases=self.type_aliases)
        if not isinstance(resolved, FnType):
            raise MagicCompileError("indirect call requires fn(...) type")
        fnty = self._fn_type_to_ir_function_type(resolved)
        arg_values: list[ir.Value] = []
        for arg, param, expected in zip(args, resolved.params, fnty.args, strict=True):
            ann = param.type
            if param.borrow in {"ref", "mut"}:
                if isinstance(arg, Name) and arg.id in self.context.symbol_table:
                    ptr = self.context.symbol_table[arg.id]
                    value = ptr if expected == ptr.type else builder.load(ptr)
                else:
                    raise MagicCompileError("fn ref/mut argument requires a variable")
            elif isinstance(ann, FnType):
                value = self._emit_owned_callable(arg)
            elif isinstance(ann, ArcType) and isinstance(arg, Name):
                value = self._emit_arc_retain(self._emit_expr(arg), arc_inner_class_name(ann))
            elif isinstance(ann, RcType) and isinstance(arg, Name):
                value = self._emit_rc_retain(self._emit_expr(arg), rc_inner_class_name(ann))
            else:
                mtype = self._annotation_to_magic_type(ann)
                value = self._emit_expr_move_out(arg) if self._is_move_magic_type(mtype) else self._emit_expr(arg)
                if self._is_move_magic_type(mtype):
                    self._mark_expr_moved(arg)
            arg_values.append(self._coerce_ir_value(value, expected))
        value = self._emit_callable_call(builder, fn_val, fnty, arg_values)
        self._emit_callable_ref("release", fn_val)
        return value

    def _emit_callable_call(
        self, builder: ir.IRBuilder, callee: ir.Value, sig: ir.FunctionType, args: list[ir.Value],
    ) -> ir.Value:
        entry = self._callable_slot(builder, callee, 1)
        abi = ir.FunctionType(sig.return_type, [self.char_ptr_type, *sig.args])
        fn_ptr = builder.bitcast(entry, abi.as_pointer(), name="fn_ptr_typed")
        return builder.call(fn_ptr, [callee, *args], name="fn_indirect_call")

    def _emit_callable_ref(self, action: str, value: ir.Value) -> None:
        assert self.context is not None
        self.context.builder.call(self.drop_helpers[f"magic_callable_{action}"], [value])

    def _emit_owned_callable(self, expr: Expr) -> ir.Value:
        value = self._emit_expr(expr)
        if isinstance(expr, (Name, Attribute, Subscript)):
            self._emit_callable_ref("retain", value)
        return value

    def _record_fn_type_annotation(self, name: str, annotation: FnType) -> None:
        assert self.context is not None
        resolved = resolve_type_annotation(annotation, type_aliases=self.type_aliases)
        if not isinstance(resolved, FnType):
            raise MagicCompileError(f"expected fn type annotation for {name}")
        self.context.fn_type_annotations[name] = resolved

    def _function_return_class_name(self, func_name: str) -> str | None:
        for function in self.program.functions:
            if function.name != func_name:
                continue
            ret = function.return_type
            if isinstance(ret, TypeParam) and ret.name in self.class_defs:
                return ret.name
        return None

    def _is_rc_annotation(self, annotation: TypeAnnotation | None) -> bool:
        return isinstance(annotation, RcType)

    def _is_arc_annotation(self, annotation: TypeAnnotation | None) -> bool:
        return isinstance(annotation, ArcType)

    def _is_weak_annotation(self, annotation: TypeAnnotation | None) -> bool:
        return isinstance(annotation, WeakType)

    def _var_annotation(self, name: str) -> TypeAnnotation | None:
        assert self.context is not None
        return self.context.var_annotations.get(name)

    def _is_rc_var(self, name: str) -> bool:
        return self._is_rc_annotation(self._var_annotation(name))

    def _is_arc_var(self, name: str) -> bool:
        return self._is_arc_annotation(self._var_annotation(name))

    def _is_weak_var(self, name: str) -> bool:
        return self._is_weak_annotation(self._var_annotation(name))

    def _record_var_annotation(self, name: str, annotation: TypeAnnotation) -> None:
        assert self.context is not None
        self.context.var_annotations[name] = annotation
        if isinstance(annotation, RcType):
            class_name = rc_inner_class_name(annotation)
            if class_name is not None:
                self.context.instance_classes[name] = class_name
        elif isinstance(annotation, ArcType):
            class_name = arc_inner_class_name(annotation)
            if class_name is not None:
                self.context.instance_classes[name] = class_name
        elif isinstance(annotation, WeakType):
            class_name = rc_inner_class_name(RcType(inner=annotation.inner))
            if class_name is not None:
                self.context.instance_classes[name] = class_name

    def _rc_class_name_for_var(self, name: str) -> str | None:
        ann = self._var_annotation(name)
        if isinstance(ann, RcType):
            return rc_inner_class_name(ann)
        if isinstance(ann, WeakType):
            return rc_inner_class_name(RcType(inner=ann.inner))
        return self.context.instance_classes.get(name) if self.context else None

    def _arc_class_name_for_var(self, name: str) -> str | None:
        ann = self._var_annotation(name)
        if isinstance(ann, ArcType):
            return arc_inner_class_name(ann)
        return None

    def _class_name_for_ir_value(self, value: ir.Value) -> str | None:
        if not isinstance(value.type, ir.PointerType):
            return None
        pointee = value.type.pointee
        for name, struct in self.class_structs.items():
            if struct == pointee:
                return name
        return None

    def _emit_asyncio_run_inline(self, task_expr: Expr) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        task_val = self._emit_expr(task_expr)
        if isinstance(task_expr, Name):
            self._mark_expr_moved(task_expr)
        class_name = self._class_name_for_ir_value(task_val) or self._class_name_for_expr(task_expr)
        if class_name is None:
            raise MagicCompileError("asyncio.run requires a pollable task")
        poll_key = self._function_key("poll", class_name)
        get_key = self._function_key("get", class_name)
        poll_fn = self.functions[poll_key]
        get_fn = self.functions[get_key]

        check_bb = self.context.func.append_basic_block("asyncio_run.check")
        wait_bb = self.context.func.append_basic_block("asyncio_run.wait")
        done_bb = self.context.func.append_basic_block("asyncio_run.done")
        builder.branch(check_bb)

        builder.position_at_end(check_bb)
        poll_result = builder.call(poll_fn, [task_val], name="asyncio_poll")
        is_pending = builder.icmp_signed(
            "==",
            poll_result,
            ir.Constant(self.int_type, 0),
            name="asyncio_pending",
        )
        builder.cbranch(is_pending, wait_bb, done_bb)

        builder.position_at_end(wait_bb)
        builder.call(self.functions["__poll_wait_ms"], [ir.Constant(self.int_type, 1)], name="asyncio_poll_wait")
        builder.branch(check_bb)

        builder.position_at_end(done_bb)
        return builder.call(get_fn, [task_val], name="asyncio_get")

    def _as_rc_payload_i8(self, payload: ir.Value) -> ir.Value:
        assert self.context is not None
        if payload.type == self.char_ptr_type:
            return payload
        return self.context.builder.bitcast(payload, self.char_ptr_type, name="rc_payload_i8")

    def _emit_rc_retain(self, payload: ir.Value, class_name: str) -> ir.Value:
        assert self.context is not None
        type_id = self._class_type_id_constant(class_name)
        retained = self.context.builder.call(
            self.drop_helpers["magic_rc_retain"],
            [self._as_rc_payload_i8(payload), type_id],
            name="rc_retain",
        )
        if payload.type != self.char_ptr_type:
            return self.context.builder.bitcast(retained, payload.type, name="rc_retain_cast")
        return retained

    def _emit_rc_release(self, payload: ir.Value, class_name: str) -> None:
        assert self.context is not None
        type_id = self._class_type_id_constant(class_name)
        self.context.builder.call(
            self.drop_helpers["magic_rc_release"],
            [self._as_rc_payload_i8(payload), type_id],
        )

    def _emit_arc_retain(self, payload: ir.Value, class_name: str) -> ir.Value:
        assert self.context is not None
        type_id = self._class_type_id_constant(class_name)
        retained = self.context.builder.call(
            self.drop_helpers["magic_arc_retain"],
            [self._as_rc_payload_i8(payload), type_id],
            name="arc_retain",
        )
        if payload.type != self.char_ptr_type:
            return self.context.builder.bitcast(retained, payload.type, name="arc_retain_cast")
        return retained

    def _emit_arc_release(self, payload: ir.Value, class_name: str) -> None:
        assert self.context is not None
        type_id = self._class_type_id_constant(class_name)
        self.context.builder.call(
            self.drop_helpers["magic_arc_release"],
            [self._as_rc_payload_i8(payload), type_id],
        )

    def _emit_weak_drop(self, payload: ir.Value) -> None:
        assert self.context is not None
        self.context.builder.call(
            self.drop_helpers["magic_weak_drop"],
            [self._as_rc_payload_i8(payload)],
        )

    def _emit_weak_increment(self, payload: ir.Value) -> None:
        assert self.context is not None
        self.context.builder.call(
            self.drop_helpers["magic_weak_increment"],
            [self._as_rc_payload_i8(payload)],
        )

    def _init_rc_header(self, header_ptr: ir.Value) -> None:
        assert self.context is not None
        builder = self.context.builder
        header_i32 = builder.bitcast(header_ptr, self.int_type.as_pointer(), name="rc_hdr_i32")
        builder.store(ir.Constant(self.int_type, 1), builder.gep(header_i32, [ir.Constant(self.int_type, 0)]))
        builder.store(ir.Constant(self.int_type, 0), builder.gep(header_i32, [ir.Constant(self.int_type, 1)]))

    def _payload_ptr_from_block(self, raw_ptr: ir.Value, struct_type: ir.LiteralStructType) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        payload_raw = builder.gep(
            raw_ptr,
            [ir.Constant(self.int_type, RC_HEADER_SIZE)],
            inbounds=True,
            name="rc_payload_raw",
        )
        return builder.bitcast(payload_raw, struct_type.as_pointer(), name="rc_payload_ptr")

    def _field_ir_type(self, annotation: TypeAnnotation) -> ir.Type:
        annotation = resolve_type_annotation(annotation, type_aliases=self.type_aliases)
        if isinstance(annotation, FnType):
            return self.char_ptr_type
        if isinstance(annotation, TypeParam) and annotation.name in self.class_structs:
            return self.class_structs[annotation.name].as_pointer()
        if isinstance(annotation, OptionType):
            return self._option_struct(annotation)
        if isinstance(annotation, ResultType):
            return self._result_struct(annotation)
        if isinstance(annotation, TupleType):
            return self._tuple_struct(annotation)
        if isinstance(annotation, EnumType):
            return self._enum_struct(annotation)
        if isinstance(annotation, TypeParam) and annotation.name.startswith("__enum_"):
            enum_name = annotation.name[len("__enum_") :]
            enum_type = self.program.enum_types.get(enum_name)
            if enum_type is not None:
                return self._enum_struct(enum_type)
        return self._magic_type_to_ir(self._annotation_to_magic_type(annotation))

    def _param_ir_type(self, annotation: TypeAnnotation | None) -> ir.Type:
        if annotation is None:
            return self.int_type
        annotation = self._resolve_codegen_assoc_type(
            resolve_type_annotation(annotation, type_aliases=self.type_aliases)
        )
        if isinstance(annotation, FnType):
            return self.char_ptr_type
        if isinstance(annotation, TypeParam) and annotation.name in self.class_structs:
            return self.class_structs[annotation.name].as_pointer()
        if isinstance(annotation, RcType):
            inner = annotation.inner
            if isinstance(inner, TypeParam) and inner.name in self.class_structs:
                return self.class_structs[inner.name].as_pointer()
        if isinstance(annotation, ArcType):
            inner = annotation.inner
            if isinstance(inner, TypeParam) and inner.name in self.class_structs:
                return self.class_structs[inner.name].as_pointer()
        if isinstance(annotation, WeakType):
            inner = annotation.inner
            if isinstance(inner, TypeParam) and inner.name in self.class_structs:
                return self.class_structs[inner.name].as_pointer()
        if isinstance(annotation, OptionType):
            return self._option_struct(annotation)
        if isinstance(annotation, ResultType):
            return self._result_struct(annotation)
        if isinstance(annotation, TupleType):
            return self._tuple_struct(annotation)
        if isinstance(annotation, EnumType):
            return self._enum_struct(annotation)
        if isinstance(annotation, TypeParam) and annotation.name.startswith("__enum_"):
            enum_name = annotation.name[len("__enum_") :]
            enum_type = self.program.enum_types.get(enum_name)
            if enum_type is not None:
                return self._enum_struct(enum_type)
        return self._magic_type_to_ir(self._annotation_to_magic_type(annotation))

    def _payload_ir_type(self, annotation: TypeAnnotation) -> ir.Type:
        boxed = self._boxed_payload_struct(annotation)
        if boxed is not None:
            return boxed.as_pointer()
        annotation = resolve_type_annotation(annotation, type_aliases=self.type_aliases)
        if isinstance(annotation, TupleType):
            return self._tuple_struct(annotation)
        return self._param_ir_type(annotation)

    def _enum_type_from_annotation(self, annotation: TypeAnnotation) -> EnumType | None:
        """Return the EnumType an annotation denotes, or None."""
        if isinstance(annotation, EnumType):
            return annotation
        if isinstance(annotation, TypeParam) and annotation.name.startswith("__enum_"):
            return self.program.enum_types.get(annotation.name[len("__enum_") :])
        return None

    def _boxed_payload_struct(self, annotation: TypeAnnotation) -> ir.Type | None:
        """Struct type behind a boxed payload slot, or None when it stays inline.

        An ADT nested inside another ADT is stored as a pointer to a heap copy.
        Inlining it would give a recursive enum an infinite size and would widen
        every outer value to the size of its deepest payload.
        """
        resolved = self._resolve_codegen_assoc_type(
            resolve_type_annotation(annotation, type_aliases=self.type_aliases)
        )
        if isinstance(resolved, OptionType):
            return self._option_struct(resolved)
        if isinstance(resolved, ResultType):
            return self._result_struct(resolved)
        enum_type = self._enum_type_from_annotation(resolved)
        if enum_type is not None:
            return self._enum_struct(enum_type)
        return None

    def _option_struct(self, annotation: OptionType) -> ir.LiteralStructType:
        key = option_type_key(annotation)
        if key not in self.option_structs:
            payload = self._payload_ir_type(annotation.inner)
            self.option_structs[key] = ir.LiteralStructType([self.int_type, payload])
        return self.option_structs[key]

    def _result_struct(self, annotation: ResultType) -> ir.LiteralStructType:
        key = result_type_key(annotation)
        if key not in self.result_structs:
            ok_ty = self._payload_ir_type(annotation.ok_type)
            err_ty = self._payload_ir_type(annotation.err_type)
            self.result_structs[key] = ir.LiteralStructType(
                [self.int_type, ok_ty, err_ty]
            )
        return self.result_structs[key]

    def _enum_struct(self, enum_type: EnumType) -> ir.Type:
        existing = self.enum_structs.get(enum_type.name)
        if existing is not None:
            return existing
        # Register the named type before computing payload slots: a recursive
        # enum's own boxed payload has to resolve back to this same type.
        struct = self.module.context.get_identified_type(f"magic.enum.{enum_type.name}")
        self.enum_structs[enum_type.name] = struct
        element_types: list[ir.Type] = [self.int_type]
        element_types.extend(self._enum_slot_ir_types(enum_type))
        struct.set_body(*element_types)
        return struct

    def _enum_slot_ir_types(self, enum_type: EnumType) -> list[ir.Type]:
        """One IR type per payload slot, shared by every variant at that index.

        Slots overlap in the flattened layout, so variants that disagree about a
        slot's type share an i64 bit bucket; only the active tag says how to read
        it back.
        """
        slot_count = len(max_payload_fields(enum_type))
        slots: list[ir.Type] = []
        for index in range(slot_count):
            candidates: list[ir.Type] = []
            for variant in enum_type.variants:
                if index >= len(variant.fields):
                    continue
                slot_type = self._payload_ir_type(variant.fields[index][1])
                if slot_type not in candidates:
                    candidates.append(slot_type)
            if len(candidates) == 1:
                slots.append(candidates[0])
                continue
            for candidate in candidates:
                if not isinstance(
                    candidate,
                    (ir.IntType, ir.PointerType, ir.FloatType, ir.DoubleType),
                ):
                    raise MagicCompileError(
                        f"enum {enum_type.name} payload slot {index + 1} mixes an "
                        "aggregate field with a field of another type; reorder the "
                        "variant fields so that overlapping slots agree"
                    )
            slots.append(self.i64_type)
        return slots

    def _ir_type_layout(self, ir_type: ir.Type) -> tuple[int, int]:
        """Return (size, alignment) in bytes for an IR type."""
        if isinstance(ir_type, ir.PointerType):
            return 8, 8
        if isinstance(ir_type, ir.IntType):
            width = max(1, (ir_type.width + 7) // 8)
            return width, width
        if isinstance(ir_type, ir.FloatType):
            return 4, 4
        if isinstance(ir_type, ir.DoubleType):
            return 8, 8
        if isinstance(ir_type, ir.ArrayType):
            element_size, element_align = self._ir_type_layout(ir_type.element)
            return element_size * ir_type.count, element_align
        if isinstance(ir_type, (ir.LiteralStructType, ir.IdentifiedStructType)):
            size = 0
            alignment = 1
            for element in ir_type.elements:
                element_size, element_align = self._ir_type_layout(element)
                size = (size + element_align - 1) // element_align * element_align
                size += element_size
                alignment = max(alignment, element_align)
            return (size + alignment - 1) // alignment * alignment, alignment
        return 8, 8

    def _pack_into_slot(
        self, value: ir.Value, slot_type: ir.Type, *, name: str
    ) -> ir.Value:
        """Reinterpret a payload value as the shared slot representation."""
        assert self.context is not None
        builder = self.context.builder
        if value.type == slot_type:
            return value
        if isinstance(slot_type, ir.IntType):
            if isinstance(value.type, ir.PointerType):
                return builder.ptrtoint(value, slot_type, name=f"{name}_slot")
            if isinstance(value.type, (ir.FloatType, ir.DoubleType)):
                bits = 32 if isinstance(value.type, ir.FloatType) else 64
                raw = builder.bitcast(value, ir.IntType(bits), name=f"{name}_bits")
                return self._widen_or_narrow_int(raw, slot_type, name=f"{name}_slot")
            if isinstance(value.type, ir.IntType):
                return self._widen_or_narrow_int(value, slot_type, name=f"{name}_slot")
        return self._coerce_ir_value(value, slot_type)

    def _unpack_from_slot(
        self, value: ir.Value, target_type: ir.Type, *, name: str
    ) -> ir.Value:
        """Undo `_pack_into_slot` for the variant the tag selected."""
        assert self.context is not None
        builder = self.context.builder
        if value.type == target_type:
            return value
        if isinstance(value.type, ir.IntType):
            if isinstance(target_type, ir.PointerType):
                return builder.inttoptr(value, target_type, name=f"{name}_ptr")
            if isinstance(target_type, (ir.FloatType, ir.DoubleType)):
                bits = 32 if isinstance(target_type, ir.FloatType) else 64
                raw = self._widen_or_narrow_int(
                    value, ir.IntType(bits), name=f"{name}_bits"
                )
                return builder.bitcast(raw, target_type, name=name)
            if isinstance(target_type, ir.IntType):
                return self._widen_or_narrow_int(value, target_type, name=name)
        return self._coerce_ir_value(value, target_type)

    def _widen_or_narrow_int(
        self, value: ir.Value, target_type: ir.IntType, *, name: str
    ) -> ir.Value:
        # Zero-extend rather than sign-extend so that a later truncation back to
        # the original width is exact for every input, signed or not.
        assert self.context is not None
        builder = self.context.builder
        if value.type.width == target_type.width:
            return value
        if value.type.width > target_type.width:
            return builder.trunc(value, target_type, name=name)
        return builder.zext(value, target_type, name=name)

    def _emit_payload_expr(self, expr: Expr, annotation: TypeAnnotation) -> ir.Value:
        """Emit an ADT payload argument.

        `Some(...)` / `Ok(...)` / `Err(...)` carry no type of their own, so a
        nested constructor has to be built against the declared payload type
        rather than guessed from its argument.
        """
        resolved = self._resolve_codegen_assoc_type(
            resolve_type_annotation(annotation, type_aliases=self.type_aliases)
        )
        if (
            isinstance(resolved, (OptionType, ResultType))
            and isinstance(expr, Call)
            and expr.func in VARIANT_CONSTRUCTORS
        ):
            return self._emit_adt_value(resolved, expr)
        return self._emit_expr_move_out(expr)

    def _box_payload(
        self, value: ir.Value, annotation: TypeAnnotation, *, name: str
    ) -> ir.Value:
        """Move a nested ADT value onto the heap and yield the box pointer."""
        inner = self._boxed_payload_struct(annotation)
        if inner is None:
            return value
        assert self.context is not None
        builder = self.context.builder
        box_ptr_type = inner.as_pointer()
        if value.type == box_ptr_type:
            return value
        size = ir.Constant(self.int_type, self._ir_type_layout(inner)[0])
        raw = builder.call(self.runtime["malloc"], [size], name=f"{name}_box_raw")
        box = builder.bitcast(raw, box_ptr_type, name=f"{name}_box")
        builder.store(value, box)
        return box

    def _unbox_payload(
        self, value: ir.Value, annotation: TypeAnnotation, *, name: str
    ) -> ir.Value:
        """Read a nested ADT value back out of its box."""
        inner = self._boxed_payload_struct(annotation)
        if inner is None:
            return value
        assert self.context is not None
        builder = self.context.builder
        box_ptr_type = inner.as_pointer()
        if value.type != box_ptr_type:
            value = self._unpack_from_slot(value, box_ptr_type, name=f"{name}_box")
        return builder.load(value, name=name)

    def _adt_variant_layout(
        self, annotation: TypeAnnotation
    ) -> list[tuple[int, list[tuple[int, TypeAnnotation]]]]:
        """Return [(tag, [(slot index, field annotation), ...]), ...] for an ADT."""
        if isinstance(annotation, OptionType):
            return [
                (OPTION_TAG_NONE, []),
                (OPTION_TAG_SOME, [(1, annotation.inner)]),
            ]
        if isinstance(annotation, ResultType):
            return [
                (RESULT_TAG_OK, [(1, annotation.ok_type)]),
                (RESULT_TAG_ERR, [(2, annotation.err_type)]),
            ]
        enum_type = self._enum_type_from_annotation(annotation)
        if enum_type is None:
            return []
        layout: list[tuple[int, list[tuple[int, TypeAnnotation]]]] = []
        for tag, variant in enumerate(enum_type.variants):
            layout.append(
                (tag, [(index + 1, ann) for index, (_n, ann) in enumerate(variant.fields)])
            )
        return layout

    def _adt_symbol_key(self, annotation: TypeAnnotation) -> str:
        if isinstance(annotation, OptionType):
            return f"opt_{self._adt_symbol_key(annotation.inner)}"
        if isinstance(annotation, ResultType):
            return (
                f"res_{self._adt_symbol_key(annotation.ok_type)}"
                f"_{self._adt_symbol_key(annotation.err_type)}"
            )
        enum_type = self._enum_type_from_annotation(annotation)
        if enum_type is not None:
            return f"enum_{enum_type.name}"
        if isinstance(annotation, MagicType):
            return annotation.value
        if isinstance(annotation, TypeParam):
            return annotation.name
        if isinstance(annotation, TupleType):
            return "tuple" + str(len(annotation.elements))
        if isinstance(annotation, ListType):
            return "list"
        return "value"

    def _annotation_owns_box(self, annotation: TypeAnnotation) -> bool:
        """True when values of this ADT own heap boxes that drop glue must free."""
        resolved = self._resolve_codegen_assoc_type(
            resolve_type_annotation(annotation, type_aliases=self.type_aliases)
        )
        for _tag, fields in self._adt_variant_layout(resolved):
            for _slot, field_ann in fields:
                if self._boxed_payload_struct(field_ann) is not None:
                    return True
        return False

    def _adt_drop_function(self, annotation: TypeAnnotation) -> ir.Function | None:
        """Return the generated glue that frees the boxes an ADT value owns."""
        resolved = self._resolve_codegen_assoc_type(
            resolve_type_annotation(annotation, type_aliases=self.type_aliases)
        )
        if not self._annotation_owns_box(resolved):
            return None
        key = self._adt_symbol_key(resolved)
        existing = self.adt_drop_functions.get(key)
        if existing is not None:
            return existing
        struct_ty = self._param_ir_type(resolved)
        fn = ir.Function(
            self.module,
            ir.FunctionType(self.void_type, [struct_ty]),
            name=f"__adt_drop_{key}",
        )
        fn.linkage = "internal"
        # Register before emitting so that a recursive ADT reuses this function
        # instead of recursing forever through _adt_drop_function.
        self.adt_drop_functions[key] = fn
        self._emit_adt_drop_body(fn, resolved)
        return fn

    def _emit_adt_drop_body(self, fn: ir.Function, annotation: TypeAnnotation) -> None:
        builder = ir.IRBuilder(fn.append_basic_block("entry"))
        value = fn.args[0]
        value.name = "adt"
        done_block = fn.append_basic_block("drop.done")
        tag = builder.extract_value(value, [0], name="tag")
        for tag_value, fields in self._adt_variant_layout(annotation):
            boxed = [
                (slot, field_ann)
                for slot, field_ann in fields
                if self._boxed_payload_struct(field_ann) is not None
            ]
            if not boxed:
                continue
            hit_block = fn.append_basic_block(f"drop.tag{tag_value}")
            next_block = fn.append_basic_block(f"drop.next{tag_value}")
            builder.cbranch(
                builder.icmp_signed(
                    "==",
                    tag,
                    ir.Constant(self.int_type, tag_value),
                    name=f"drop_is_tag{tag_value}",
                ),
                hit_block,
                next_block,
            )
            builder.position_at_end(hit_block)
            for slot, field_ann in boxed:
                inner = self._boxed_payload_struct(field_ann)
                assert inner is not None
                box_ptr_type = inner.as_pointer()
                raw_slot = builder.extract_value(value, [slot], name=f"drop_slot{slot}")
                if raw_slot.type != box_ptr_type:
                    if isinstance(raw_slot.type, ir.IntType):
                        box = builder.inttoptr(
                            raw_slot, box_ptr_type, name=f"drop_box{slot}"
                        )
                    else:
                        box = builder.bitcast(
                            raw_slot, box_ptr_type, name=f"drop_box{slot}"
                        )
                else:
                    box = raw_slot
                free_block = fn.append_basic_block(f"drop.free{tag_value}.{slot}")
                skip_block = fn.append_basic_block(f"drop.skip{tag_value}.{slot}")
                builder.cbranch(
                    builder.icmp_unsigned(
                        "==",
                        box,
                        ir.Constant(box_ptr_type, None),
                        name=f"drop_null{slot}",
                    ),
                    skip_block,
                    free_block,
                )
                builder.position_at_end(free_block)
                inner_drop = self._adt_drop_function(field_ann)
                if inner_drop is not None:
                    builder.call(
                        inner_drop,
                        [builder.load(box, name=f"drop_inner{slot}")],
                    )
                builder.call(
                    self.drop_helpers["free"],
                    [builder.bitcast(box, self.char_ptr_type, name=f"drop_raw{slot}")],
                )
                builder.branch(skip_block)
                builder.position_at_end(skip_block)
            builder.branch(done_block)
            builder.position_at_end(next_block)
        builder.branch(done_block)
        builder.position_at_end(done_block)
        builder.ret_void()

    def _emit_enum_constructor(
        self,
        enum_type: EnumType,
        variant_name: str,
        args: list[Expr],
    ) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        struct_ty = self._enum_struct(enum_type)
        value = ir.Constant(struct_ty, ir.Undefined)
        tag = ir.Constant(self.int_type, enum_type.tag_of(variant_name))
        value = builder.insert_value(value, tag, 0, name="enum_tag")
        variant = next(v for v in enum_type.variants if v.name == variant_name)
        for index, (field_name, field_ann) in enumerate(variant.fields):
            if index >= len(args):
                raise MagicCompileError(f"enum {enum_type.name}.{variant_name} missing argument")
            payload = self._emit_payload_expr(args[index], field_ann)
            payload = self._box_payload(payload, field_ann, name=f"enum_{field_name}")
            payload = self._pack_into_slot(
                payload, struct_ty.elements[index + 1], name=f"enum_{field_name}"
            )
            value = builder.insert_value(value, payload, index + 1, name=f"enum_{field_name}")
        for slot in range(len(variant.fields), len(struct_ty.elements) - 1):
            # Slots the active variant does not use still have to hold something
            # the drop glue can safely look at, so zero them instead of leaving
            # undef behind.
            value = builder.insert_value(
                value,
                self._default_ir_constant(struct_ty.elements[slot + 1]),
                slot + 1,
                name=f"enum_slot{slot + 1}_unused",
            )
        return value

    def _emit_match(self, stmt: Match) -> None:
        assert self.context is not None
        builder = self.context.builder
        func = self.context.func
        if isinstance(stmt.subject, Name) and stmt.subject.id in self.context.symbol_table:
            subject_val = builder.load(
                self.context.symbol_table[stmt.subject.id], name="match_subject"
            )
        else:
            subject_val = self._emit_expr_move_out(stmt.subject)
        tag_val = builder.extract_value(subject_val, [0], name="match_tag")
        merge_block = func.append_basic_block("match.merge")
        test_block = builder.block

        for index, case in enumerate(stmt.cases):
            case_body_block = func.append_basic_block(f"match.body.{index}")
            next_test_block = (
                func.append_basic_block(f"match.test.{index + 1}")
                if index + 1 < len(stmt.cases)
                else merge_block
            )
            parsed = parse_enum_pattern(case.pattern, self.program.enum_types)
            if parsed is None:
                parsed = parse_bootstrap_adt_pattern(case.pattern)
            if parsed == "_":
                builder.branch(case_body_block)
            elif isinstance(parsed, tuple):
                enum_name, variant_name, field_names = parsed
                if enum_name in {"Option", "Result"}:
                    tag_const = ir.Constant(
                        self.int_type, bootstrap_variant_tag(enum_name, variant_name)
                    )
                else:
                    enum_type = self.program.enum_types.get(enum_name)
                    if enum_type is None:
                        raise MagicCompileError(f"unknown enum in match: {enum_name}")
                    tag_const = ir.Constant(self.int_type, enum_type.tag_of(variant_name))
                is_tag = builder.icmp_signed(
                    "==", tag_val, tag_const, name=f"tag_is_{variant_name}"
                )
                builder.cbranch(is_tag, case_body_block, next_test_block)
            else:
                raise MagicCompileError("match pattern must be enum variant or _")

            builder.position_at_end(case_body_block)
            if isinstance(parsed, tuple):
                enum_name, variant_name, field_names = parsed
                if enum_name in {"Option", "Result"} and field_names:
                    subject_ann = None
                    if isinstance(stmt.subject, Name):
                        subject_ann = self.context.var_annotations.get(stmt.subject.id)
                    payload_ann = None
                    if enum_name == "Option" and variant_name == "Some" and isinstance(
                        subject_ann, OptionType
                    ):
                        payload_ann = subject_ann.inner
                    elif enum_name == "Result" and variant_name == "Ok" and isinstance(
                        subject_ann, ResultType
                    ):
                        payload_ann = subject_ann.ok_type
                    elif enum_name == "Result" and variant_name == "Err" and isinstance(
                        subject_ann, ResultType
                    ):
                        payload_ann = subject_ann.err_type
                    if payload_ann is not None and field_names:
                        payload_index = 2 if enum_name == "Result" and variant_name == "Err" else 1
                        field_val = builder.extract_value(
                            subject_val, [payload_index], name=field_names[0]
                        )
                        field_val = self._unbox_payload(
                            field_val, payload_ann, name=field_names[0]
                        )
                        ir_type = field_val.type
                        ptr = self._alloca_var(ir_type, name=f"{field_names[0]}_bind_ptr")
                        builder.store(field_val, ptr)
                        self.context.symbol_table[field_names[0]] = ptr
                        self.context.symbol_types[field_names[0]] = self._annotation_to_magic_type(
                            payload_ann
                        )
                        self._record_var_annotation(field_names[0], payload_ann)
                elif enum_name not in {"Option", "Result"}:
                    enum_type = self.program.enum_types[enum_name]
                    variant = next(v for v in enum_type.variants if v.name == variant_name)
                    for vindex, (declared_name, field_ann) in enumerate(variant.fields):
                        # The pattern chooses the binding names positionally; the
                        # declared field name is only a fallback for `case E.V:`
                        # patterns that bind nothing.
                        bind_name = (
                            field_names[vindex]
                            if vindex < len(field_names)
                            else declared_name
                        )
                        field_val = builder.extract_value(
                            subject_val, [vindex + 1], name=bind_name
                        )
                        field_val = self._unpack_from_slot(
                            field_val, self._payload_ir_type(field_ann), name=bind_name
                        )
                        field_val = self._unbox_payload(
                            field_val, field_ann, name=bind_name
                        )
                        ir_type = field_val.type
                        ptr = self._alloca_var(ir_type, name=f"{bind_name}_bind_ptr")
                        builder.store(field_val, ptr)
                        self.context.symbol_table[bind_name] = ptr
                        self.context.symbol_types[bind_name] = self._annotation_to_magic_type(
                            field_ann
                        )
                        self._record_var_annotation(bind_name, field_ann)
            if case.guard is not None:
                guard_val = self._emit_expr(case.guard)
                guard_ok = func.append_basic_block(f"match.guard.ok.{index}")
                guard_fail = next_test_block
                guard_bool = self._coerce_ir_value(guard_val, self.bool_type)
                builder.cbranch(guard_bool, guard_ok, guard_fail)
                builder.position_at_end(guard_ok)
            for inner in case.body:
                self._emit_stmt(inner)
            if not self._block_is_terminated():
                builder.branch(merge_block)
            builder.position_at_end(next_test_block)

        builder.position_at_end(merge_block)

    def _emit_unsafe_block(self, stmt: UnsafeBlock) -> None:
        for inner in stmt.body:
            self._emit_stmt(inner)

    def _tuple_struct(self, annotation: TupleType) -> ir.LiteralStructType:
        key = tuple_type_key(annotation)
        if key not in self.tuple_structs:
            element_types = [
                self._payload_ir_type(element) for element in annotation.elements
            ]
            self.tuple_structs[key] = ir.LiteralStructType(element_types)
        return self.tuple_structs[key]

    def _default_payload(self, annotation: TypeAnnotation) -> ir.Constant:
        boxed = self._boxed_payload_struct(annotation)
        if boxed is not None:
            # A null box marks the inactive arm; drop glue skips null slots.
            return ir.Constant(boxed.as_pointer(), None)
        magic_type = self._annotation_to_magic_type(annotation)
        if magic_type == MagicType.STR:
            return self._empty_str_ptr("adt_empty_str")
        return self._default_constant(magic_type)

    def _emit_adt_value(self, annotation: OptionType | ResultType, expr: Expr) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        if isinstance(annotation, OptionType):
            struct_ty = self._option_struct(annotation)
            base = ir.Constant(struct_ty, ir.Undefined)
            if isinstance(expr, Call) and expr.func == "None":
                base = builder.insert_value(
                    base, ir.Constant(self.int_type, OPTION_TAG_NONE), 0, name="opt_tag"
                )
                return builder.insert_value(
                    base,
                    self._default_payload(annotation.inner),
                    1,
                    name="opt_val",
                )
            if isinstance(expr, Call) and expr.func == "Some" and len(expr.args) == 1:
                payload = self._emit_payload_expr(expr.args[0], annotation.inner)
                payload = self._box_payload(payload, annotation.inner, name="opt_val")
                payload = self._pack_into_slot(
                    payload, struct_ty.elements[1], name="opt_val"
                )
                base = builder.insert_value(
                    base, ir.Constant(self.int_type, OPTION_TAG_SOME), 0, name="opt_tag"
                )
                return builder.insert_value(base, payload, 1, name="opt_val")
            if isinstance(expr, Name) and expr.id in self.context.symbol_table:
                ptr = self.context.symbol_table[expr.id]
                self._mark_adt_alias_moved(expr, annotation)
                return builder.load(ptr, name=expr.id)
            if isinstance(expr, Call):
                return self._emit_expr(expr)
            raise MagicCompileError("expected Option constructor or variable")
        struct_ty = self._result_struct(annotation)
        base = ir.Constant(struct_ty, ir.Undefined)
        if isinstance(expr, Call) and expr.func == "Ok" and len(expr.args) == 1:
            payload = self._emit_payload_expr(expr.args[0], annotation.ok_type)
            payload = self._box_payload(payload, annotation.ok_type, name="res_ok")
            payload = self._pack_into_slot(payload, struct_ty.elements[1], name="res_ok")
            base = builder.insert_value(
                base, ir.Constant(self.int_type, RESULT_TAG_OK), 0, name="res_tag"
            )
            base = builder.insert_value(base, payload, 1, name="res_ok")
            return builder.insert_value(
                base, self._default_payload(annotation.err_type), 2, name="res_err"
            )
        if isinstance(expr, Call) and expr.func == "Err" and len(expr.args) == 1:
            payload = self._emit_payload_expr(expr.args[0], annotation.err_type)
            payload = self._box_payload(payload, annotation.err_type, name="res_err")
            payload = self._pack_into_slot(payload, struct_ty.elements[2], name="res_err")
            base = builder.insert_value(
                base, ir.Constant(self.int_type, RESULT_TAG_ERR), 0, name="res_tag"
            )
            base = builder.insert_value(
                base, self._default_payload(annotation.ok_type), 1, name="res_ok"
            )
            return builder.insert_value(base, payload, 2, name="res_err")
        if isinstance(expr, Name) and expr.id in self.context.symbol_table:
            ptr = self.context.symbol_table[expr.id]
            self._mark_adt_alias_moved(expr, annotation)
            return builder.load(ptr, name=expr.id)
        if isinstance(expr, Call):
            return self._emit_expr(expr)
        raise MagicCompileError("expected Result constructor or variable")

    def _emit_tuple_value(self, annotation: TupleType, expr: Expr) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        struct_ty = self._tuple_struct(annotation)
        if isinstance(expr, TupleExpr):
            if len(expr.elements) != len(annotation.elements):
                raise MagicCompileError("tuple literal arity mismatch")
            base = ir.Constant(struct_ty, ir.Undefined)
            for index, (element_expr, element_ann) in enumerate(
                zip(expr.elements, annotation.elements, strict=True)
            ):
                payload = self._emit_payload_expr(element_expr, element_ann)
                payload = self._box_payload(payload, element_ann, name=f"tuple_{index}")
                expected_ty = self._payload_ir_type(element_ann)
                if payload.type != expected_ty:
                    payload = self._coerce_ir_value(payload, expected_ty)
                base = builder.insert_value(base, payload, index, name=f"tuple_{index}")
            return base
        if isinstance(expr, Name) and expr.id in self.context.symbol_table:
            ptr = self.context.symbol_table[expr.id]
            return builder.load(ptr, name=expr.id)
        if isinstance(expr, Call):
            return self._emit_expr(expr)
        raise MagicCompileError("expected tuple literal or variable")

    def _emit_tuple_unpack(self, stmt: TupleUnpack) -> None:
        assert self.context is not None
        builder = self.context.builder
        if isinstance(stmt.value, Name):
            self._mark_expr_moved(stmt.value)
        tuple_val = self._emit_expr_move_out(stmt.value)
        src_ann = None
        if isinstance(stmt.value, Name):
            src_ann = self.context.var_annotations.get(stmt.value.id)
        elif isinstance(stmt.value, Call):
            func_key = stmt.value.func
            ret_ann = self.function_return_annotations.get(func_key)
            if ret_ann is None:
                kind, target = self._resolve_callable(func_key)
                if kind == "function":
                    ret_ann = self.function_return_annotations.get(target)
            src_ann = ret_ann
        if not isinstance(src_ann, TupleType):
            raise MagicCompileError("tuple unpack requires typed tuple source")
        for index, (name, element_ann) in enumerate(
            zip(stmt.names, src_ann.elements, strict=True)
        ):
            resolved = resolve_type_annotation(element_ann, type_aliases=self.type_aliases)
            element_val = builder.extract_value(tuple_val, index, name=f"{name}_elem")
            ir_type = self._param_ir_type(resolved)
            ptr = self._alloca_var(ir_type, name=f"{name}_ptr")
            builder.store(element_val, ptr)
            self.context.symbol_table[name] = ptr
            magic_type = self._annotation_to_magic_type(resolved)
            self.context.symbol_types[name] = magic_type
            if isinstance(resolved, (OptionType, ResultType, TupleType)):
                self._record_var_annotation(name, resolved)
            self._record_local(name, magic_type, str_heap=False)

    def _emit_module_constant(self, const_decl) -> None:
        from magic.ast_nodes import ConstDecl, TupleExpr as TupleExprNode

        if not isinstance(const_decl, ConstDecl):
            return
        resolved = resolve_type_annotation(const_decl.type, type_aliases=self.type_aliases)
        if isinstance(resolved, TupleType):
            if not isinstance(const_decl.value, TupleExprNode):
                raise MagicCompileError("tuple constant requires tuple literal")
            value = self._emit_const_expr(resolved, const_decl.value)
        else:
            value = self._emit_const_expr(resolved, const_decl.value)
        global_name = f"__const_{const_decl.name}"
        global_var = ir.GlobalVariable(self.module, value.type, name=global_name)
        global_var.linkage = "private"
        global_var.global_constant = True
        global_var.initializer = value
        self.module_constants[const_decl.name] = global_var

    def _emit_module_static(self, static_decl) -> None:
        """Emit a module-level global for `static` / `static mut`."""
        resolved = resolve_type_annotation(
            static_decl.type, type_aliases=self.type_aliases
        )
        value = self._emit_const_expr(resolved, static_decl.value)
        global_var = ir.GlobalVariable(
            self.module, value.type, name=f"__static_{static_decl.name}"
        )
        global_var.linkage = "internal"
        global_var.global_constant = not static_decl.is_mut
        global_var.initializer = value
        self.module_statics[static_decl.name] = global_var
        self.static_magic_types[static_decl.name] = self._annotation_to_magic_type(
            resolved
        )

    def _emit_const_expr(self, annotation: TypeAnnotation, expr: Expr) -> ir.Constant:
        if isinstance(expr, Constant):
            magic_type = self._annotation_to_magic_type(annotation)
            if magic_type == MagicType.STR:
                return self._const_str(expr.value)
            if magic_type == MagicType.BOOL:
                return ir.Constant(self.bool_type, 1 if expr.value else 0)
            if isinstance(expr.value, float):
                return ir.Constant(self._magic_type_to_ir(magic_type), expr.value)
            return ir.Constant(self._magic_type_to_ir(magic_type), int(expr.value))
        if isinstance(expr, TupleExpr):
            if not isinstance(annotation, TupleType):
                raise MagicCompileError("tuple constant type mismatch")
            struct_ty = self._tuple_struct(annotation)
            base = ir.Constant(struct_ty, ir.Undefined)
            for index, (element_expr, element_ann) in enumerate(
                zip(expr.elements, annotation.elements, strict=True)
            ):
                element_const = self._emit_const_expr(element_ann, element_expr)
                base = base.const_insert(element_const, index)
            return base
        if isinstance(expr, Name):
            if expr.id not in self.module_constants:
                raise MagicCompileError(f"undefined const: {expr.id}")
            const_global = self.module_constants[expr.id]
            if isinstance(const_global.initializer.type, ir.ArrayType):
                zero = ir.Constant(ir.IntType(32), 0)
                indices = [zero, zero]
                return const_global.initializer  # type: ignore[return-value]
            return const_global.initializer
        if isinstance(expr, BinOp) and expr.op in {"+", "-", "*", "/"}:
            left = self._emit_const_expr(MagicType.INT, expr.left)
            right = self._emit_const_expr(MagicType.INT, expr.right)
            if expr.op == "+":
                return ir.Constant(left.type, left.constant + right.constant)
            if expr.op == "-":
                return ir.Constant(left.type, left.constant - right.constant)
            if expr.op == "*":
                return ir.Constant(left.type, left.constant * right.constant)
            if expr.op == "/":
                return ir.Constant(left.type, left.constant // right.constant)
        raise MagicCompileError("unsupported constant expression")

    def _const_str(self, value: str) -> ir.Constant:
        data = value.encode("utf-8") + b"\0"
        str_type = ir.ArrayType(self.char_type, len(data))
        return ir.Constant(str_type, bytearray(data))

    def _emit_adt_field(self, annotation: OptionType | ResultType, obj: Expr, field: str) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        if isinstance(obj, Name) and obj.id in self.context.symbol_table:
            ptr = self.context.symbol_table[obj.id]
            struct_ty = ptr.type.pointee
        else:
            value = self._emit_expr(obj)
            struct_ty = value.type
            ptr = builder.alloca(struct_ty, name="adt_field_tmp")
            builder.store(value, ptr)
        if isinstance(annotation, OptionType):
            if field == "tag":
                field_ptr = builder.gep(
                    ptr,
                    [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, 0)],
                    name="opt_tag_ptr",
                )
                return builder.load(field_ptr, name="tag")
            if field == "value":
                field_ptr = builder.gep(
                    ptr,
                    [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, 1)],
                    name="opt_val_ptr",
                )
                return self._unbox_payload(
                    builder.load(field_ptr, name="value"),
                    annotation.inner,
                    name="value",
                )
            raise MagicCompileError(f"Option has no field `{field}`")
        if field == "tag":
            field_ptr = builder.gep(
                ptr,
                [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, 0)],
                name="res_tag_ptr",
            )
            return builder.load(field_ptr, name="tag")
        if field == "value":
            field_ptr = builder.gep(
                ptr,
                [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, 1)],
                name="res_ok_ptr",
            )
            return self._unbox_payload(
                builder.load(field_ptr, name="value"), annotation.ok_type, name="value"
            )
        if field == "error":
            field_ptr = builder.gep(
                ptr,
                [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, 2)],
                name="res_err_ptr",
            )
            return self._unbox_payload(
                builder.load(field_ptr, name="error"), annotation.err_type, name="error"
            )
        raise MagicCompileError(f"Result has no field `{field}`")

    def _result_annotation_for_call(self, expr: Call) -> ResultType:
        assert self.context is not None
        ret = self.context.return_type_annotation
        if isinstance(ret, ResultType):
            return ret
        frame_class = self.context.instance_classes.get("frame")
        if frame_class is not None:
            for name, ann in self.class_field_annotations.get(frame_class, []):
                if name == "__result" and isinstance(ann, ResultType):
                    return ann
        if expr.func == "Err" and expr.args:
            err_type = self._expr_magic_type(expr.args[0])
            return ResultType(ok_type=MagicType.INT, err_type=err_type)
        ok_type = MagicType.INT
        if expr.args:
            ok_type = self._expr_magic_type(expr.args[0])
        return ResultType(ok_type=ok_type, err_type=MagicType.STR)

    def _option_annotation_for_call(self, expr: Call) -> OptionType:
        assert self.context is not None
        ret = self.context.return_type_annotation
        if isinstance(ret, OptionType):
            return ret
        inner = MagicType.INT
        if expr.func == "Some" and expr.args:
            inner = self._expr_magic_type(expr.args[0])
        return OptionType(inner=inner)

    def _resolve_list_element_type(self, expr: Expr) -> MagicType:
        assert self.context is not None
        if isinstance(expr, Name):
            if expr.id in self.context.list_type_annotations:
                return list_element_type(self.context.list_type_annotations[expr.id])
            return self.context.list_element_types.get(expr.id, MagicType.INT)
        if isinstance(expr, Attribute):
            class_name = self._class_name_for_expr(expr.obj)
            if class_name is None:
                return MagicType.INT
            for name, ann in self.class_field_annotations.get(class_name, []):
                if name == expr.attr and (isinstance(ann, ListType) or ann == MagicType.LIST):
                    return list_element_type(ann)
            return MagicType.INT
        if isinstance(expr, Subscript):
            if expr.overload is not None:
                return self._expr_magic_type(expr.overload)
            inner_ann = self._list_annotation_for_subscript(expr)
            if inner_ann is not None:
                return list_element_type(inner_ann)
            return MagicType.INT
        if isinstance(expr, ListLiteral):
            if not expr.elements:
                return MagicType.INT
            first = expr.elements[0]
            if isinstance(first, Constant) and isinstance(first.value, str):
                return MagicType.STR
            if isinstance(first, Call):
                if is_cast_function(first.func):
                    target = cast_target_type(first.func)
                    assert target is not None
                    return target
                return MagicType.CLASS
            if isinstance(first, ListLiteral):
                return MagicType.LIST
            if isinstance(first, Name):
                if first.id in self.context.symbol_types:
                    return self.context.symbol_types[first.id]
                if self._function_key_for_name(first.id) is not None:
                    return MagicType.FN
            return self._expr_magic_type(first)
        return MagicType.INT

    def _encode_list_element(
        self,
        value: ir.Value,
        element_type: MagicType,
        *,
        name: str = "list_elem",
    ) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        if element_type == MagicType.STR:
            value = self._emit_heap_str_copy(value, name)
            return builder.ptrtoint(value, self.i64_type, name="list_elem_enc")
        if element_type in {MagicType.LIST, MagicType.CLASS, MagicType.FN}:
            if element_type == MagicType.CLASS and isinstance(value.type, ir.PointerType):
                if value.type.pointee != self.char_type:
                    value = builder.bitcast(value, self.char_ptr_type, name="list_elem_class_raw")
            if element_type == MagicType.FN and isinstance(value.type, ir.PointerType):
                if value.type.pointee != self.char_type:
                    value = builder.bitcast(value, self.char_ptr_type, name="list_elem_fn_raw")
            return builder.ptrtoint(value, self.i64_type, name="list_elem_enc")
        if element_type == MagicType.BOOL:
            return builder.zext(value, self.i64_type, name="list_elem_enc")
        info = numeric_info(element_type)
        if info is not None:
            if info.is_float:
                if info.bit_width == 64:
                    return builder.bitcast(value, self.i64_type, name="list_elem_enc")
                f32_bits = builder.bitcast(value, self.int_type, name="list_elem_f32_bits")
                return builder.zext(f32_bits, self.i64_type, name="list_elem_enc")
            if info.is_signed:
                return builder.sext(value, self.i64_type, name="list_elem_enc")
            return builder.zext(value, self.i64_type, name="list_elem_enc")
        return builder.sext(value, self.i64_type, name="list_elem_enc")

    def _decode_list_element(self, encoded: ir.Value, element_type: MagicType) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        if element_type == MagicType.STR:
            return builder.inttoptr(encoded, self.char_ptr_type, name="list_elem_dec")
        if element_type == MagicType.LIST:
            list_ptr = self.list_helpers["list_ptr_type"]
            raw = builder.inttoptr(encoded, self.char_ptr_type, name="list_elem_list_raw")
            return builder.bitcast(raw, list_ptr, name="list_elem_dec")  # type: ignore[arg-type]
        if element_type == MagicType.CLASS:
            return builder.inttoptr(encoded, self.char_ptr_type, name="list_elem_dec")
        if element_type == MagicType.FN:
            return builder.inttoptr(encoded, self.char_ptr_type, name="list_elem_fn_dec")
        if element_type == MagicType.BOOL:
            return builder.trunc(encoded, self.bool_type, name="list_elem_dec")
        info = numeric_info(element_type)
        if info is not None:
            if info.is_float:
                if info.bit_width == 64:
                    return builder.bitcast(encoded, self.double_type, name="list_elem_dec")
                f32_bits = builder.trunc(encoded, self.int_type, name="list_elem_f32_bits")
                return builder.bitcast(f32_bits, self.float_type, name="list_elem_dec")
            ir_ty = self._magic_type_to_ir(element_type)
            if info.bit_width == 64:
                return encoded
            return builder.trunc(encoded, ir_ty, name="list_elem_dec")
        return builder.trunc(encoded, self.int_type, name="list_elem_dec")

    def _list_drop_args(self, name: str, value: ir.Value) -> list[ir.Value]:
        assert self.context is not None
        if name in self.context.list_type_annotations:
            elem_kind, elem_type_id, nested_elem_kind = list_drop_metadata(
                self.context.list_type_annotations[name],
                self.class_type_ids,
            )
        else:
            elem_type = self.context.list_element_types.get(name, MagicType.INT)
            elem_kind = _list_elem_kind(elem_type)
            elem_type_id = 0
            nested_elem_kind = 0
            if elem_type == MagicType.CLASS:
                class_name = self.context.list_element_classes.get(name)
                if class_name is not None:
                    elem_type_id = self.class_type_ids.get(class_name, 0)
        return [
            value,
            ir.Constant(self.int_type, elem_kind),
            ir.Constant(self.int_type, elem_type_id),
            ir.Constant(self.int_type, nested_elem_kind),
        ]

    def _list_annotation_for_subscript(self, expr: Subscript) -> ListType | None:
        assert self.context is not None
        if isinstance(expr.value, Name):
            return self.context.list_type_annotations.get(expr.value.id)
        if isinstance(expr.value, Attribute):
            parent_class = self._class_name_for_expr(expr.value.obj)
            if parent_class is None:
                return None
            for name, ann in self.class_field_annotations.get(parent_class, []):
                if name == expr.value.attr and isinstance(ann, ListType):
                    return ann
        if isinstance(expr.value, Subscript):
            outer_ann = self._list_annotation_for_subscript(expr.value)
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

    def _list_element_class_for_expr(self, expr: Expr) -> str | None:
        assert self.context is not None
        if isinstance(expr, Name):
            return self.context.list_element_classes.get(expr.id)
        if isinstance(expr, Attribute):
            parent_class = self._class_name_for_expr(expr.obj)
            if parent_class is None:
                return None
            for name, ann in self.class_field_annotations.get(parent_class, []):
                if name == expr.attr and isinstance(ann, ListType):
                    return list_element_class_name(ann)
        if isinstance(expr, Subscript):
            inner_ann = self._list_annotation_for_subscript(expr)
            if inner_ann is not None:
                return list_element_class_name(inner_ann)
        return None

    def _record_subscript_class_assignment(self, name: str, target: Expr) -> None:
        assert self.context is not None
        class_name = self._list_element_class_for_expr(target)
        if class_name is not None:
            self.context.instance_classes[name] = class_name
            self.context.list_element_classes[name] = class_name

    def _record_list_type_annotation(self, name: str, annotation: ListType) -> None:
        assert self.context is not None
        self.context.list_type_annotations[name] = annotation
        self.context.list_element_types[name] = list_element_type(annotation)
        class_name = list_element_class_name(annotation)
        if class_name is not None:
            self.context.list_element_classes[name] = class_name

    def _magic_type_to_ir(self, magic_type: MagicType | TypeParam | ListType) -> ir.Type:
        if isinstance(magic_type, ListType):
            return self.list_helpers["list_ptr_type"]  # type: ignore[return-value]
        if isinstance(magic_type, TypeParam):
            if magic_type.name in self.class_structs:
                return self.class_structs[magic_type.name].as_pointer()
            return self.ptr_type
        if magic_type == MagicType.VOID:
            return self.void_type
        if magic_type == MagicType.STR:
            return self.char_ptr_type
        if magic_type == MagicType.LIST:
            return self.list_helpers["list_ptr_type"]  # type: ignore[return-value]
        if magic_type == MagicType.CLASS:
            return self.ptr_type
        if magic_type == MagicType.FN:
            return self.char_ptr_type
        if magic_type == MagicType.BOOL:
            return self.bool_type
        if magic_type == MagicType.TYPE:
            return self.int_type
        info = numeric_info(magic_type)
        if info is not None:
            if info.is_float:
                return self.float_type if info.bit_width == 32 else self.double_type
            return ir.IntType(info.bit_width)
        return self.int_type

    def _default_constant(self, magic_type: MagicType) -> ir.Constant:
        if magic_type == MagicType.BOOL:
            return ir.Constant(self.bool_type, 0)
        info = numeric_info(magic_type)
        if info is None:
            return ir.Constant(self.int_type, 0)
        ir_ty = self._magic_type_to_ir(magic_type)
        if info.is_float:
            return ir.Constant(ir_ty, 0.0)
        return ir.Constant(ir_ty, 0)

    def _default_ir_constant(self, ir_type: ir.Type) -> ir.Constant:
        """Build a zero value for any LLVM type, including aggregates."""
        if isinstance(ir_type, (ir.LiteralStructType, ir.IdentifiedStructType)):
            return ir.Constant(
                ir_type,
                [self._default_ir_constant(element) for element in ir_type.elements],
            )
        if isinstance(ir_type, ir.ArrayType):
            return ir.Constant(
                ir_type, [self._default_ir_constant(ir_type.element)] * ir_type.count
            )
        if isinstance(ir_type, ir.PointerType):
            return ir.Constant(ir_type, None)
        if isinstance(ir_type, (ir.FloatType, ir.DoubleType)):
            return ir.Constant(ir_type, 0.0)
        return ir.Constant(ir_type, 0)

    def _expr_magic_type(self, expr: Expr) -> MagicType:
        assert self.context is not None
        if isinstance(expr, Constant):
            if isinstance(expr.value, str):
                return MagicType.STR
            if isinstance(expr.value, bool):
                return MagicType.BOOL
            if isinstance(expr.value, float):
                return MagicType.FLOAT64
            return infer_int_literal(expr.value)
        if isinstance(expr, Name):
            if expr.id in self.module_constants:
                const_global = self.module_constants[expr.id]
                if isinstance(const_global.type, ir.ArrayType):
                    return MagicType.STR
                if isinstance(const_global.type, ir.DoubleType):
                    return MagicType.FLOAT64
                if isinstance(const_global.type, ir.IntType):
                    return MagicType.INT
                return MagicType.INT
            if (
                expr.id in self.static_magic_types
                and expr.id not in self.context.symbol_types
            ):
                return self.static_magic_types[expr.id]
            if expr.id in self.context.symbol_types:
                return self.context.symbol_types[expr.id]
            if self._is_type_value_name(expr.id):
                return MagicType.TYPE
            if expr.id in self.class_defs:
                return MagicType.TYPE
            if expr.id in self.context.imported_names:
                mangled = self.context.imported_names[expr.id]
                if mangled in self.function_return_types:
                    return self.function_return_types[mangled]
            func_key = self._function_key_for_name(expr.id)
            if func_key is not None:
                return MagicType.FN
            raise MagicCompileError(f"undefined variable: {expr.id}")
        if isinstance(expr, BinOp):
            if expr.overload is not None:
                return self._expr_magic_type(expr.overload)
            if (
                expr.op == "+"
                and isinstance(expr.left, Constant)
                and isinstance(expr.left.value, str)
            ):
                return MagicType.STR
            left_type = self._expr_magic_type(expr.left)
            if (
                expr.op == "-"
                and left_type == MagicType.INT
                and isinstance(expr.left, Constant)
                and expr.left.value == 0
            ):
                return self._expr_magic_type(expr.right)
            return left_type
        if isinstance(expr, Compare):
            return MagicType.BOOL
        if isinstance(expr, BoolOp):
            return MagicType.BOOL
        if isinstance(expr, UnaryOp):
            if expr.op == "not":
                return MagicType.BOOL
            return self._expr_magic_type(expr.operand)
        if isinstance(expr, IfExpr):
            return self._expr_magic_type(expr.body)
        if isinstance(expr, FormattedString):
            return MagicType.STR
        if isinstance(expr, SliceExpr):
            container_type = self._expr_magic_type(expr.value)
            return MagicType.STR if container_type == MagicType.STR else MagicType.LIST
        if isinstance(expr, ListComp):
            return MagicType.LIST
        if isinstance(expr, Call):
            if is_cast_function(expr.func):
                target = cast_target_type(expr.func)
                assert target is not None
                return target
            if expr.func == "len":
                return MagicType.INT
            if expr.func == "append":
                return MagicType.VOID
            if expr.func == "__rc_upgrade":
                return MagicType.CLASS
            if expr.func == "type":
                return MagicType.TYPE
            if expr.func == "isinstance":
                return MagicType.BOOL
            if expr.func == "typeid":
                return MagicType.INT
            if expr.func in {"Ok", "Err"}:
                return MagicType.RESULT
            if expr.func in {"Some", "None"}:
                return MagicType.OPTION
            if (
                expr.func in self.context.symbol_types
                and self.context.symbol_types[expr.func] == MagicType.FN
            ):
                fn_ann = self.context.fn_type_annotations.get(expr.func)
                if fn_ann is None:
                    raise MagicCompileError(f"undefined fn variable: {expr.func}")
                return self._annotation_to_magic_type(fn_ann.return_type)
            kind, target = self._resolve_callable(expr.func)
            if kind == "class":
                return MagicType.CLASS
            if target in self.function_return_types:
                return self.function_return_types[target]
            raise MagicCompileError(f"undefined function: {expr.func}")
        if isinstance(expr, Attribute):
            if isinstance(expr.obj, Name):
                adt_ann = self.context.var_annotations.get(expr.obj.id)
                if isinstance(adt_ann, OptionType):
                    if expr.attr == "tag":
                        return MagicType.INT
                    if expr.attr == "value":
                        return self._annotation_to_magic_type(adt_ann.inner)
                    raise MagicCompileError(f"Option has no field `{expr.attr}`")
                if isinstance(adt_ann, ResultType):
                    if expr.attr == "tag":
                        return MagicType.INT
                    if expr.attr == "value":
                        return self._annotation_to_magic_type(adt_ann.ok_type)
                    if expr.attr == "error":
                        return self._annotation_to_magic_type(adt_ann.err_type)
                    raise MagicCompileError(f"Result has no field `{expr.attr}`")
            if isinstance(expr.obj, Attribute) and isinstance(expr.obj.obj, Name):
                base_name = expr.obj.obj.id
                if base_name in self.context.instance_classes:
                    class_name = self.context.instance_classes[base_name]
                    mid_field = expr.obj.attr
                    for name, ann in self.class_field_annotations.get(class_name, []):
                        if name == mid_field and isinstance(ann, (OptionType, ResultType)):
                            if expr.attr == "tag":
                                return MagicType.INT
                            if expr.attr == "value" and isinstance(ann, ResultType):
                                return self._annotation_to_magic_type(ann.ok_type)
                            if expr.attr == "value" and isinstance(ann, OptionType):
                                return self._annotation_to_magic_type(ann.inner)
                            if expr.attr == "error" and isinstance(ann, ResultType):
                                return self._annotation_to_magic_type(ann.err_type)
                            raise MagicCompileError(f"Result has no field `{expr.attr}`")
            obj_type = self._expr_magic_type(expr.obj)
            if (
                obj_type == MagicType.CLASS
                and isinstance(expr.obj, Name)
                and expr.obj.id in self.context.modules
            ):
                return MagicType.CLASS
            class_name = self._class_name_for_expr(expr.obj)
            if class_name is None:
                raise MagicCompileError("attribute access requires class instance")
            for name, ann in self.class_field_annotations.get(class_name, []):
                if name == expr.attr:
                    return self._annotation_to_magic_type(ann)
            raise MagicCompileError(f"undefined field: {class_name}.{expr.attr}")
        if isinstance(expr, MethodCall):
            if isinstance(expr.obj, Name) and expr.obj.id in self.context.modules:
                module_name = self.context.modules[expr.obj.id]
                class_name = module_symbol_name(module_name, expr.method)
                if class_name in self.class_defs:
                    return MagicType.CLASS
                func_name = module_symbol_name(module_name, expr.method)
                return self.function_return_types.get(func_name, MagicType.INT)
            class_name = self._class_name_for_expr(expr.obj)
            if class_name is None:
                raise MagicCompileError("method call requires class instance")
            for field_name, field_ann in self.class_field_annotations.get(class_name, []):
                if field_name == expr.method:
                    resolved = resolve_type_annotation(field_ann, type_aliases=self.type_aliases)
                    if isinstance(resolved, FnType):
                        return self._annotation_to_magic_type(resolved.return_type)
            defining_class = self._resolve_method_class(class_name, expr.method)
            method_key = self._function_key(expr.method, defining_class)
            return self.function_return_types.get(method_key, MagicType.INT)
        if isinstance(expr, ListLiteral):
            return MagicType.LIST
        if isinstance(expr, TupleExpr):
            return MagicType.TUPLE
        if isinstance(expr, Subscript):
            return self._resolve_list_element_type(expr.value)
        if isinstance(expr, CallExpr):
            fn_ann = self._resolve_fn_type_for_expr(expr.callee)
            if fn_ann is None:
                raise MagicCompileError("indirect call requires fn(...) type")
            return self._annotation_to_magic_type(fn_ann.return_type)
        if isinstance(expr, LambdaExpr):
            return MagicType.FN
        if isinstance(expr, SpawnExpr):
            return MagicType.CLASS
        if isinstance(expr, SuperCall):
            if self.context.class_name is None:
                raise MagicCompileError("super() outside of class method")
            if expr.method is None:
                raise MagicCompileError("super() must be followed by a method call")
            parent_class = self._resolve_super_method_class(self.context.class_name, expr.method)
            method_key = self._function_key(expr.method, parent_class)
            return self.function_return_types.get(method_key, MagicType.INT)
        raise MagicCompileError(f"unsupported expression: {type(expr).__name__}")

    def _coerce_to_type(
        self,
        value: ir.Value,
        from_type: MagicType,
        to_type: MagicType,
        *,
        name: str = "coerce",
    ) -> ir.Value:
        if from_type == to_type:
            return value
        if from_type == MagicType.BOOL and to_type == MagicType.INT:
            assert self.context is not None
            return self.context.builder.zext(value, self.int_type, name=name)
        if is_numeric_type(from_type) and is_numeric_type(to_type):
            return self._emit_cast(value, from_type, to_type, name=name)
        return value

    def _emit_cast(
        self,
        value: ir.Value,
        from_type: MagicType,
        to_type: MagicType,
        *,
        name: str = "cast",
    ) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        if from_type == to_type:
            return value

        if to_type == MagicType.BOOL:
            from_info = numeric_info(from_type)
            if from_info is not None and from_info.is_float:
                zero = ir.Constant(self._magic_type_to_ir(from_type), 0.0)
                return builder.fcmp_ordered("!=", value, zero, name=name)
            if from_info is not None:
                ir_ty = self._magic_type_to_ir(from_type)
                zero = ir.Constant(ir_ty, 0)
                if from_info.is_signed:
                    return builder.icmp_signed("!=", value, zero, name=name)
                return builder.icmp_unsigned("!=", value, zero, name=name)
            return value

        if from_type == MagicType.BOOL:
            to_ir = self._magic_type_to_ir(to_type)
            to_info = numeric_info(to_type)
            if to_info is not None and to_info.is_float:
                extended = builder.zext(value, self.int_type, name=f"{name}_i32")
                return builder.sitofp(extended, to_ir, name=name)
            return builder.zext(value, to_ir, name=name)

        from_info = numeric_info(from_type)
        to_info = numeric_info(to_type)
        if from_info is None or to_info is None:
            raise MagicCompileError(f"invalid cast from {from_type.value} to {to_type.value}")

        to_ir = self._magic_type_to_ir(to_type)

        if from_info.is_float and to_info.is_float:
            if to_info.bit_width > from_info.bit_width:
                return builder.fpext(value, to_ir, name=name)
            return builder.fptrunc(value, to_ir, name=name)

        if from_info.is_float and not to_info.is_float:
            if to_info.is_signed:
                return builder.fptosi(value, to_ir, name=name)
            return builder.fptoui(value, to_ir, name=name)

        if not from_info.is_float and to_info.is_float:
            if from_info.is_signed:
                return builder.sitofp(value, to_ir, name=name)
            return builder.uitofp(value, to_ir, name=name)

        if from_info.bit_width > to_info.bit_width:
            return builder.trunc(value, to_ir, name=name)
        if from_info.is_signed:
            return builder.sext(value, to_ir, name=name)
        return builder.zext(value, to_ir, name=name)

    def _printf_arg_and_fmt(
        self,
        value: ir.Value,
        magic_type: MagicType,
        *,
        name: str = "print_val",
    ) -> tuple[ir.Value, ir.GlobalVariable]:
        assert self.context is not None
        builder = self.context.builder
        if magic_type == MagicType.BOOL:
            promoted = builder.zext(value, self.int_type, name=name)
            return promoted, self.runtime["print_fmt"]  # type: ignore[return-value]

        info = numeric_info(magic_type)
        if info is not None:
            if info.is_float:
                if info.bit_width == 32:
                    promoted = builder.fpext(value, self.double_type, name=name)
                else:
                    promoted = value
                return promoted, self.runtime["print_float_fmt"]  # type: ignore[return-value]

            if info.bit_width == 64:
                ir_ty = self._magic_type_to_ir(magic_type)
                if value.type != ir_ty:
                    if info.is_signed:
                        value = builder.sext(value, self.i64_type, name=name)
                    else:
                        value = builder.zext(value, self.i64_type, name=name)
                fmt_key = "print_i64_fmt" if info.is_signed else "print_uint64_fmt"
                return value, self.runtime[fmt_key]  # type: ignore[return-value]

            if not info.is_signed:
                if info.bit_width < 32:
                    value = builder.zext(value, self.int_type, name=name)
                return value, self.runtime["print_uint_fmt"]  # type: ignore[return-value]

            if info.bit_width < 32:
                value = builder.sext(value, self.int_type, name=name)
            return value, self.runtime["print_fmt"]  # type: ignore[return-value]

        if value.type != self.int_type:
            value = builder.trunc(value, self.int_type, name=name)
        return value, self.runtime["print_fmt"]  # type: ignore[return-value]

    def _condition_to_bool(self, value: ir.Value, cond_type: MagicType, *, name: str) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        if cond_type == MagicType.BOOL:
            return value
        info = numeric_info(cond_type)
        if info is None:
            return value
        ir_ty = self._magic_type_to_ir(cond_type)
        zero = ir.Constant(ir_ty, 0)
        if info.is_signed:
            return builder.icmp_signed("!=", value, zero, name=name)
        return builder.icmp_unsigned("!=", value, zero, name=name)

    def _function_key(self, name: str, class_name: str | None) -> str:
        if class_name is None and self.emit_executable and name == "main":
            return "magic_user_main"
        if class_name is None:
            return name
        return f"{class_name}_{name}"

    def _null_msg(self) -> ir.Constant:
        return ir.Constant(self.char_ptr_type, None)

    def _empty_str_ptr(self, name: str = "empty_str_ptr") -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        empty_global = self.runtime["empty_str"]
        return builder.gep(
            empty_global,
            [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, 0)],
            inbounds=True,
            name=name,
        )

    def _coalesce_str_ptr(self, value: ir.Value, name: str) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        null_ptr = ir.Constant(self.char_ptr_type, None)
        is_null = builder.icmp_signed("==", value, null_ptr, name=f"{name}_is_null")
        empty_ptr = self._empty_str_ptr(f"{name}_empty")
        return builder.select(is_null, empty_ptr, value, name=f"{name}_safe")

    def _memory_error_type_id(self) -> ir.Constant:
        return self._class_type_id_constant("MemoryError")

    def _emit_raise_call(
        self,
        code: ir.Value,
        type_id: ir.Value,
        message: ir.Value | None = None,
    ) -> None:
        assert self.context is not None
        builder = self.context.builder
        msg = message if message is not None else self._null_msg()
        builder.call(self.exception_helpers["magic_raise"], [code, type_id, msg])
        if self.context.except_target is not None:
            builder.branch(self.context.except_target)

    def _resolve_super_method_class(self, class_name: str, method_name: str) -> str:
        past_current = False
        for current in self.class_mros[class_name]:
            if not past_current:
                if current == class_name:
                    past_current = True
                continue
            class_def = self.class_defs[current]
            if any(method.name == method_name for method in class_def.methods):
                return current
        raise MagicCompileError(f"super(): parent has no method {method_name}")

    def _resolve_method_class(self, class_name: str, method_name: str) -> str:
        for current in self.class_mros[class_name]:
            class_def = self.class_defs[current]
            if any(method.name == method_name for method in class_def.methods):
                return current
        raise MagicCompileError(f"undefined method: {class_name}.{method_name}")

    def _resolve_init_class(self, class_name: str) -> str:
        for current in self.class_mros[class_name]:
            class_def = self.class_defs[current]
            if any(method.name == "__init__" for method in class_def.methods):
                return current
        raise MagicCompileError(f"class {class_name} has no __init__")

    def _resolve_callable(self, name: str) -> tuple[str, str]:
        if name in self.imported_names:
            mangled = self.imported_names[name]
            if mangled in self.class_defs:
                return "class", mangled
            if mangled in self.functions:
                return "function", mangled
            raise MagicCompileError(f"undefined imported symbol: {name}")
        if name in self.class_defs:
            return "class", name
        if name in self.functions:
            return "function", name
        raise MagicCompileError(f"undefined function: {name}")

    def _declare_script_function(self) -> None:
        fnty = ir.FunctionType(self.int_type, [])
        func = ir.Function(self.module, fnty, name="__magic_script")
        self.functions["__magic_script"] = func

    def _emit_script_function(self, stmts: list[Stmt]) -> None:
        func = self.functions["__magic_script"]
        entry_block = func.append_basic_block(name="entry")
        builder = ir.IRBuilder(entry_block)
        self.context = CodeGenContext(
            builder=builder,
            symbol_table={},
            symbol_types={},
            list_element_types={},
            list_element_classes={},
            list_type_annotations={},
            fn_type_annotations={},
            instance_classes={},
            var_annotations={},
            modules=dict(self.imported_modules),
            imported_names=dict(self.imported_names),
            func=func,
            var_moved=set(),
            str_heap_owned={},
            borrow_params=set(),
            borrow_locals=set(),
            scope_owned=[],
            parallel_handle_scopes=[],
            joined_handles=set(),
        )
        for stmt in stmts:
            self._emit_stmt(stmt)
        if not self._block_is_terminated():
            self._emit_drop_scope()
            builder.ret(ir.Constant(self.int_type, 0))

    def _emit_executable_entry(self, program: Program) -> None:
        user_main = next(
            (func for func in program.functions if func.name == "main" and not func.type_params),
            None,
        )
        if user_main is not None:
            if user_main.params:
                raise MagicCompileError(
                    "executable entry requires main() with no parameters; "
                    "define main() or add top-level statements"
                )
            user_main_key = self._function_key("main", None)
            if user_main_key not in self.functions:
                raise MagicCompileError("main() was declared but not emitted")
            user_main_fn = self.functions[user_main_key]
            argv_ptr_type = self.char_ptr_type.as_pointer()
            c_main = ir.Function(
                self.module,
                ir.FunctionType(self.int_type, [self.int_type, argv_ptr_type]),
                name="main",
            )
            entry_block = c_main.append_basic_block(name="entry")
            builder = ir.IRBuilder(entry_block)
            builder.call(
                self.runtime["magic_set_argv"],
                [c_main.args[0], c_main.args[1]],
            )
            result = builder.call(user_main_fn, [])
            builder.ret(result)
            return

        if program.top_level and "__magic_script" in self.functions:
            script = self.functions["__magic_script"]
            argv_ptr_type = self.char_ptr_type.as_pointer()
            c_main = ir.Function(
                self.module,
                ir.FunctionType(self.int_type, [self.int_type, argv_ptr_type]),
                name="main",
            )
            entry_block = c_main.append_basic_block(name="entry")
            builder = ir.IRBuilder(entry_block)
            builder.call(
                self.runtime["magic_set_argv"],
                [c_main.args[0], c_main.args[1]],
            )
            result = builder.call(script, [])
            builder.ret(result)
            return

        raise MagicCompileError(
            "no executable entry point: define main() or add top-level statements"
        )

    def _declare_function(self, function: FunctionDef, class_name: str | None) -> None:
        key = self._function_key(function.name, class_name)
        param_types: list[ir.Type] = []
        param_items = list(function.params)
        if class_name is not None:
            struct_ptr = self.class_structs[class_name].as_pointer()
            param_types.append(struct_ptr)
            if param_items and param_items[0].name == "self":
                param_items = param_items[1:]
        saved_instances = dict(self._codegen_instance_classes)
        saved_class = self._codegen_current_class
        if class_name is not None:
            self._codegen_instance_classes["self"] = class_name
            self._codegen_current_class = class_name
        for param in param_items:
            self._codegen_register_param_class(param)
        try:
            for param in param_items:
                param_types.append(self._param_ir_type(param.type))

            return_type = function.return_type or MagicType.INT
            if class_name is not None and function.name == "__init__":
                return_type = MagicType.VOID
            resolved_return = resolve_type_annotation(return_type, type_aliases=self.type_aliases)
            resolved_return = self._resolve_codegen_assoc_type(resolved_return)
            ir_return = self._param_ir_type(resolved_return)
        finally:
            self._codegen_instance_classes = saved_instances
            self._codegen_current_class = saved_class

        fnty = ir.FunctionType(ir_return, param_types)
        func = ir.Function(self.module, fnty, name=key)
        self.functions[key] = func
        self.function_return_types[key] = self._annotation_to_magic_type(resolved_return)
        self.function_params[key] = self._ownership_params(function, class_name)
        param_annotations: list[TypeAnnotation | None] = []
        if class_name is not None:
            param_annotations.append(None)
        for param in param_items:
            param_annotations.append(param.type)
        self.function_param_annotations[key] = param_annotations
        if class_name is None and not function.type_params:
            self.function_fn_types[key] = function_def_to_fn_type(function)

    def _ownership_params(
        self, function: FunctionDef, class_name: str | None
    ) -> list[tuple[str, MagicType, str | None]]:
        params: list[tuple[str, MagicType, str | None]] = []
        param_items = list(function.params)
        if class_name is not None:
            params.append(("self", MagicType.CLASS, "ref"))
            if param_items and param_items[0].name == "self":
                param_items = param_items[1:]
        for param in param_items:
            if isinstance(param.type, ListType):
                magic_type = MagicType.LIST
            elif isinstance(param.type, (RcType, ArcType, WeakType)):
                magic_type = MagicType.CLASS
            elif isinstance(param.type, TypeParam):
                magic_type = MagicType.CLASS
            elif isinstance(param.type, FnType):
                magic_type = MagicType.FN
            elif isinstance(param.type, MagicType):
                magic_type = param.type
            else:
                magic_type = MagicType.INT
            params.append((param.name, magic_type, param.borrow))
        return params

    def _is_move_magic_type(self, magic_type: MagicType) -> bool:
        return magic_type in {MagicType.STR, MagicType.LIST, MagicType.CLASS}

    def _ownership_context_ready(self) -> bool:
        assert self.context is not None
        return self.context.var_moved is not None and self.context.str_heap_owned is not None

    def _ownership_skip_drop_names(self) -> set[str]:
        assert self.context is not None
        skip: set[str] = set()
        if self.context.borrow_params:
            skip.update(self.context.borrow_params)
        if self.context.borrow_locals:
            skip.update(self.context.borrow_locals)
        return skip

    def _record_local(
        self,
        name: str,
        magic_type: MagicType,
        *,
        str_heap: bool = False,
        owns_adt_box: bool = False,
    ) -> None:
        assert self.context is not None
        if self.context.var_moved is None:
            self.context.var_moved = set()
        if self.context.str_heap_owned is None:
            self.context.str_heap_owned = {}
        if self.context.scope_owned is None:
            self.context.scope_owned = []
        self.context.var_moved.discard(name)
        if magic_type == MagicType.STR:
            self.context.str_heap_owned[name] = str_heap
        drops = self._is_move_magic_type(magic_type) or magic_type == MagicType.FN
        if not drops and owns_adt_box and magic_type in _ADT_MAGIC_TYPES:
            # Only locals bound to a fresh ADT value own its boxes. Parameters
            # borrow the caller's boxes, so they are deliberately never marked.
            annotation = self.context.var_annotations.get(name)
            drops = annotation is not None and self._annotation_owns_box(annotation)
        if drops and name not in self._ownership_skip_drop_names():
            if name not in self.context.scope_owned:
                self.context.scope_owned.append(name)

    def _mark_var_moved(self, name: str) -> None:
        if not self._ownership_context_ready():
            return
        assert self.context is not None
        if name in self.context.symbol_table and name != "self":
            self.context.var_moved.add(name)

    def _mark_expr_moved(self, expr: Expr) -> None:
        if isinstance(expr, Name) and self.context.symbol_types.get(expr.id) == MagicType.FN:
            return
        if isinstance(expr, Name) and self._copy_class_name(expr) is not None:
            return
        if isinstance(expr, Name) and self._is_rc_var(expr.id):
            return
        if isinstance(expr, Name) and self._is_arc_var(expr.id):
            return
        if isinstance(expr, Name):
            self._mark_var_moved(expr.id)

    def _clear_transferred_binding(self, expr: Expr) -> None:
        """An environment transfer only consumes the local on the executed path."""
        assert self.context is not None
        if not isinstance(expr, Name) or self._copy_class_name(expr) is not None:
            return
        if isinstance(self._var_annotation(expr.id), (RcType, ArcType, WeakType)):
            return
        ptr = self.context.symbol_table.get(expr.id)
        if ptr is not None:
            self.context.builder.store(ir.Constant(ptr.type.pointee, None), ptr)

    def _mark_adt_alias_moved(self, expr: Expr, annotation: TypeAnnotation) -> None:
        """Transfer box ownership when an ADT variable is copied into a new one.

        ADT values are copied field-by-field, so the box pointer would end up in
        two places and be freed twice.
        """
        if isinstance(expr, Name) and self._annotation_owns_box(annotation):
            self._mark_var_moved(expr.id)

    def _emit_drop_local(self, name: str) -> None:
        if not self._ownership_context_ready() or not self.drop_helpers:
            return
        assert self.context is not None
        if name == "self" or name not in self.context.symbol_table:
            return
        if self.context.borrow_params and name in self.context.borrow_params:
            return
        if self.context.borrow_locals and name in self.context.borrow_locals:
            return
        if name in self.context.var_moved:
            return
        magic_type = self.context.symbol_types.get(name)
        if magic_type is None:
            return
        if magic_type == MagicType.FN:
            ptr = self.context.symbol_table[name]
            value = self.context.builder.load(ptr)
            self._emit_callable_ref("release", value)
            self.context.builder.store(ir.Constant(value.type, None), ptr)
            return
        if magic_type in _ADT_MAGIC_TYPES:
            annotation = self.context.var_annotations.get(name)
            drop_fn = (
                None if annotation is None else self._adt_drop_function(annotation)
            )
            if drop_fn is None:
                return
            adt_builder = self.context.builder
            adt_value = adt_builder.load(
                self.context.symbol_table[name], name=f"{name}_drop_val"
            )
            adt_builder.call(drop_fn, [adt_value])
            self.context.var_moved.add(name)
            return
        if not self._is_move_magic_type(magic_type):
            return
        builder = self.context.builder
        ptr = self.context.symbol_table[name]
        value = builder.load(ptr, name=f"{name}_drop_val")
        if magic_type == MagicType.STR:
            if not self.context.str_heap_owned.get(name, False):
                return
            builder.call(self.drop_helpers["magic_drop_str"], [value])
        elif magic_type == MagicType.LIST:
            builder.call(self.drop_helpers["magic_drop_list"], self._list_drop_args(name, value))
        elif magic_type == MagicType.CLASS:
            if self._is_weak_var(name):
                self._emit_weak_drop(value)
            elif self._is_rc_var(name):
                class_name = self._rc_class_name_for_var(name)
                if class_name is None:
                    return
                self._emit_rc_release(value, class_name)
            elif self._is_arc_var(name):
                class_name = self._arc_class_name_for_var(name)
                if class_name is None:
                    return
                self._emit_arc_release(value, class_name)
            else:
                class_name = self.context.instance_classes.get(name)
                if class_name is None:
                    return
                if class_name == "JoinHandle":
                    with builder.if_then(builder.icmp_unsigned("!=", value, ir.Constant(value.type, None))):
                        self._emit_join_var(name)
                raw = builder.bitcast(value, self.char_ptr_type, name=f"{name}_drop_raw")
                type_id = self._class_type_id_constant(class_name)
                builder.call(self.drop_helpers["magic_drop_obj"], [raw, type_id])
        self.context.var_moved.add(name)

    def _emit_drop_scope(
        self,
        exclude: set[str] | None = None,
        *,
        since: int = 0,
    ) -> None:
        if not self._ownership_context_ready():
            return
        assert self.context is not None
        if not self.context.scope_owned:
            return
        skip = set(exclude or set())
        skip.update(self._ownership_skip_drop_names())
        for name in reversed(self.context.scope_owned[since:]):
            if name in skip:
                continue
            self._emit_drop_local(name)

    def _emit_block_scope_end(self, base: int) -> None:
        self._emit_drop_scope(since=base)
        assert self.context is not None
        if self.context.scope_owned is not None and base < len(self.context.scope_owned):
            del self.context.scope_owned[base:]

    def _emit_drop_locals(self, exclude: set[str] | None = None) -> None:
        self._emit_drop_scope(exclude=exclude)

    def _drop_before_reassign(self, name: str) -> None:
        assert self.context is not None
        if name in self.context.symbol_table:
            self._emit_drop_local(name)
            magic_type = self.context.symbol_types.get(name, MagicType.INT)
            self._record_local(name, magic_type)

    def _return_exclude_names(self, expr: Expr | None) -> set[str]:
        if (
            isinstance(expr, Name) and self.context.symbol_types.get(expr.id) != MagicType.FN
            and self._copy_class_name(expr) is None
        ):
            return {expr.id}
        return set()

    def _is_move_field_ann(self, annotation: TypeAnnotation) -> bool:
        if isinstance(annotation, ListType):
            return True
        if isinstance(annotation, TypeParam):
            return True
        return annotation in {MagicType.STR, MagicType.LIST, MagicType.CLASS}

    def _field_ann_for_attribute(self, expr: Attribute) -> TypeAnnotation | None:
        assert self.context is not None
        if not isinstance(expr.obj, Name):
            return None
        class_name = self.context.instance_classes.get(expr.obj.id)
        if class_name is None:
            return None
        for field_name, field_ann in self.class_field_annotations.get(class_name, []):
            if field_name == expr.attr:
                return field_ann
        return None

    def _cleared_field_store_value(self, field_ann: TypeAnnotation, value: ir.Value) -> ir.Value:
        if field_ann == MagicType.STR:
            return self._empty_str_ptr("field_clear_empty")
        return ir.Constant(value.type, None)

    def _emit_take_field(self, expr: Attribute) -> ir.Value | None:
        """Move a move-type field out of a local class instance (clears the source field)."""
        assert self.context is not None
        if not isinstance(expr.obj, Name):
            return None
        base_name = expr.obj.id
        if base_name not in self.context.symbol_table:
            return None
        if base_name in self.context.var_moved:
            return None
        class_name = self.context.instance_classes.get(base_name)
        if class_name is None:
            return None
        field_ann = self._field_ann_for_attribute(expr)
        if field_ann is None or not self._is_move_field_ann(field_ann):
            return None
        builder = self.context.builder
        obj_ptr = builder.load(self.context.symbol_table[base_name], name=f"{base_name}_take_obj")
        field_index = self._struct_field_index(class_name, expr.attr)
        field_ptr = builder.gep(
            obj_ptr,
            [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, field_index)],
            name=f"{expr.attr}_take_ptr",
        )
        value = builder.load(field_ptr, name=f"{expr.attr}_taken")
        cleared = self._cleared_field_store_value(field_ann, value)
        builder.store(cleared, field_ptr)
        return value

    def _emit_expr_move_out(self, expr: Expr) -> ir.Value:
        if self._resolve_fn_type_for_expr(expr) is not None:
            return self._emit_owned_callable(expr)
        if self._copy_class_name(expr) is not None:
            return self._emit_copy_object(self._emit_expr(expr))
        if isinstance(expr, Attribute):
            taken = self._emit_take_field(expr)
            if taken is not None:
                return taken
        return self._emit_expr(expr)

    def _copy_class_name(self, expr: Expr) -> str | None:
        if not isinstance(expr, (Name, Attribute, Subscript)):
            return None
        if isinstance(expr, Name) and isinstance(self._var_annotation(expr.id), (RcType, ArcType, WeakType)):
            return None
        name = self._class_name_for_expr(expr)
        return name if name in self.class_defs and self.class_defs[name].derive_copy else None

    def _emit_copy_object(self, obj: ir.Value) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        size = self._sizeof(obj.type.pointee)
        raw = builder.call(self.runtime["malloc"], [size], name="copy_object")
        clone = builder.bitcast(raw, obj.type)
        builder.store(builder.load(obj), clone)
        return clone

    def _param_pass_moves(self, param: tuple[str, MagicType, str | None]) -> bool:
        _, magic_type, borrow = param
        if borrow in {"ref", "mut"}:
            return False
        if param[0] == "self":
            return False
        return self._is_move_magic_type(magic_type)

    def _builtin_arg_moves(self, func_name: str, arg_index: int) -> bool:
        borrow_args = _BORROW_STR_BUILTIN_ARGS.get(func_name)
        if borrow_args is not None and arg_index in borrow_args:
            return False
        if func_name == "__list_len":
            return False
        if func_name == "__list_append":
            return False
        if func_name == "len":
            return False
        if func_name == "append":
            return False
        if func_name in BUILTIN_FUNCTIONS:
            params, _ = BUILTIN_FUNCTIONS[func_name]
            if arg_index >= len(params):
                return False
            param_type = params[arg_index]
            return self._is_move_magic_type(param_type)
        return True

    def _coerce_ir_value(self, value: ir.Value, target_type: ir.Type) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        if value.type == target_type:
            return value
        if isinstance(value.type, ir.IntType) and isinstance(target_type, ir.IntType):
            if value.type.width > target_type.width:
                return builder.trunc(value, target_type, name="arg_trunc")
            if value.type.width < target_type.width:
                return builder.sext(value, target_type, name="arg_sext")
        return value

    def _emit_call_args(
        self,
        callee: str,
        expr_args: list[Expr],
        *,
        skip_self: bool = False,
    ) -> list[ir.Value]:
        assert self.context is not None
        builder = self.context.builder
        param_anns = self.function_param_annotations.get(callee, [])
        ann_offset = 1 if skip_self else (1 if param_anns and param_anns[0] is None else 0)
        callee_fn = self.functions.get(callee)
        params = self.function_params.get(callee, [])
        param_offset = 1 if skip_self else 0
        values: list[ir.Value] = []
        for index, arg in enumerate(expr_args):
            param_index = param_offset + index
            ann_index = ann_offset + index
            ann = param_anns[ann_index] if ann_index < len(param_anns) else None
            if ann is not None:
                ann = resolve_type_annotation(ann, type_aliases=self.type_aliases)
            raw_callback = (
                (callee in self.foreign_functions and isinstance(ann, FnType))
                or (index == 0 and callee in {"__apply_fn_i32_i32", "__thread_spawn", "__executor_submit"})
                or (index == 1 and callee == "__par_for_sum_i32")
            )
            if (
                param_index < len(params)
                and self._param_pass_moves(params[param_index])
                and isinstance(arg, Attribute)
            ):
                value = self._emit_expr_move_out(arg)
            else:
                if (
                    ann_index < len(param_anns)
                    and param_anns[ann_index] is not None
                ):
                    arg = self._maybe_box_dyn_value(arg, param_anns[ann_index])
                if raw_callback:
                    fn = self._emit_owned_callable(arg)
                    value = self._callable_slot(builder, fn, 3)
                    self._emit_callable_ref("release", fn)
                elif isinstance(ann, FnType) and (
                    param_index >= len(params) or params[param_index][2] not in {"ref", "mut"}
                ):
                    value = self._emit_owned_callable(arg)
                elif param_index < len(params) and self._param_pass_moves(params[param_index]):
                    copy_name = self._copy_class_name(arg)
                    value = self._emit_copy_object(self._emit_expr(arg)) if copy_name else self._emit_expr(arg)
                else:
                    value = self._emit_expr(arg)
            ann_index = ann_offset + index
            fn_arg_index = index + (1 if skip_self else 0)
            if (
                ann_index < len(param_anns)
                and isinstance(param_anns[ann_index], RcType)
                and isinstance(arg, Name)
                and self._is_rc_var(arg.id)
            ):
                class_name = self._rc_class_name_for_var(arg.id)
                if class_name is not None:
                    value = self._emit_rc_retain(value, class_name)
            if (
                ann_index < len(param_anns)
                and isinstance(param_anns[ann_index], ArcType)
                and isinstance(arg, Name)
                and self._is_arc_var(arg.id)
            ):
                class_name = self._arc_class_name_for_var(arg.id)
                if class_name is not None:
                    value = self._emit_arc_retain(value, class_name)
            if (
                callee_fn is not None
                and fn_arg_index < len(callee_fn.function_type.args)
            ):
                expected_arg = callee_fn.function_type.args[fn_arg_index]
                if (
                    isinstance(expected_arg, ir.PointerType)
                    and isinstance(value.type, ir.PointerType)
                    and expected_arg != value.type
                ):
                    if value.type == self.ptr_type or isinstance(
                        value.type.pointee, ir.LiteralStructType
                    ):
                        value = builder.bitcast(value, expected_arg, name=f"arg{index}_cast")
            if (
                callee_fn is not None
                and fn_arg_index < len(callee_fn.function_type.args)
                and (callee in BUILTIN_FUNCTIONS or callee.startswith("__"))
            ):
                value = self._coerce_ir_value(value, callee_fn.function_type.args[fn_arg_index])
            values.append(value)
        return values

    def _mark_call_args_moved(
        self,
        callee: str,
        args: list[Expr],
        *,
        params: list[tuple[str, MagicType, str | None]] | None = None,
    ) -> None:
        if params is None:
            params = self.function_params.get(callee, [])
        param_anns = self.function_param_annotations.get(callee, [])
        ann_offset = 0
        if param_anns and param_anns[0] is None and len(params) < len(param_anns):
            ann_offset = 1
        for index, arg in enumerate(args):
            if index >= len(params):
                break
            if isinstance(arg, Name) and self._is_rc_var(arg.id):
                continue
            ann_index = ann_offset + index
            if ann_index < len(param_anns) and isinstance(param_anns[ann_index], RcType):
                continue
            if self._param_pass_moves(params[index]):
                self._mark_expr_moved(arg)

    def _mark_builtin_call_args_moved(self, func_name: str, args: list[Expr]) -> None:
        for index, arg in enumerate(args):
            if self._builtin_arg_moves(func_name, index):
                self._mark_expr_moved(arg)

    def _emit_dyn_box_function_body(
        self,
        function: FunctionDef,
        func: ir.Function,
        builder: ir.IRBuilder,
    ) -> None:
        trait_name: str | None = None
        class_name: str | None = None
        for trait, classes in self.program.dyn_impl_map.items():
            for candidate in classes:
                if function.name == box_function_name(trait, candidate):
                    trait_name = trait
                    class_name = candidate
                    break
            if trait_name is not None:
                break
        if trait_name is None or class_name is None:
            raise MagicCompileError(f"unknown dyn box function: {function.name}")

        dyn_name = dyn_class_name(trait_name)
        dyn_class_def = self.class_defs.get(dyn_name)
        if dyn_class_def is None:
            raise MagicCompileError(f"unknown dyn class: {dyn_name}")

        obj_arg = func.args[0]
        obj_ptr = builder.bitcast(
            obj_arg,
            self.class_structs[class_name].as_pointer(),
            name=f"{class_name}_box_src",
        )
        dyn_struct = self.class_structs[dyn_name]
        size = ir.Constant(self.int_type, self._struct_size_bytes(dyn_struct))
        raw_ptr = builder.call(self.runtime["malloc"], [size], name=f"{dyn_name}_raw")
        dyn_ptr = builder.bitcast(raw_ptr, dyn_struct.as_pointer(), name=f"{dyn_name}_obj")

        data_index = self._struct_field_index(dyn_name, "data")
        data_field = builder.gep(
            dyn_ptr,
            [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, data_index)],
            name="dyn_data_field",
        )
        data_i64 = builder.ptrtoint(obj_ptr, self.i64_type, name="dyn_data_i64")
        builder.store(data_i64, data_field)

        for method in dyn_class_def.methods:
            method_key = self._function_key(method.name, class_name)
            if method_key not in self.functions:
                raise MagicCompileError(f"dyn box missing impl method: {method_key}")
            vt_index = self._struct_field_index(dyn_name, f"vt_{method.name}")
            vtable_field = builder.gep(
                dyn_ptr,
                [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, vt_index)],
                name=f"dyn_vt_{method.name}_field",
            )
            method_fn = self.functions[method_key]
            vtable_fn = builder.bitcast(method_fn, self.char_ptr_type, name=f"dyn_vt_{method.name}_fn")
            vtable_i64 = builder.ptrtoint(vtable_fn, self.i64_type, name=f"dyn_vt_{method.name}_i64")
            builder.store(vtable_i64, vtable_field)
        type_id_ptr = builder.gep(
            dyn_ptr,
            [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, 0)],
            name="dyn_type_id_ptr",
        )
        builder.store(self._class_type_id_constant(dyn_name), type_id_ptr)
        builder.ret(dyn_ptr)

    def _emit_generic_collection_method(
        self, function: FunctionDef, class_name: str, func: ir.Function, builder: ir.IRBuilder
    ) -> None:
        """Lower synthesized accessors to the C blob ABI."""
        kind = function.native_body
        self_arg, *args = func.args
        zero = ir.Constant(self.int_type, 0)
        handle_ptr = builder.gep(
            self_arg,
            [zero, ir.Constant(self.int_type, self._struct_field_index(class_name, "handle"))],
            name="handle_ptr",
        )
        slot_types = generic_map_type_args(self.class_defs[class_name])
        assert slot_types is not None
        key_type, *value_types = slot_types
        null = ir.Constant(self.char_ptr_type, None)

        def blob(value: ir.Value, name: str) -> ir.Value:
            ptr = builder.alloca(value.type, name=name)
            builder.store(value, ptr)
            return builder.bitcast(ptr, self.char_ptr_type)

        if kind in {"gmap_new", "gset_new"}:
            callback_kind = "str" if key_type == MagicType.STR else "word"
            hash_fn = self.runtime[f"__gmap_hash_{callback_kind}_slot"]
            eq_fn = self.runtime[f"__gmap_eq_{callback_kind}_slot"]
            value_type = value_types[0] if value_types else None
            key_size, _ = self._ir_type_layout(
                self.char_ptr_type if key_type == MagicType.STR else self.i64_type
            )
            value_size = self._ir_type_layout(self._param_ir_type(value_type))[0] if value_type else 0
            handle = builder.call(
                self.runtime["__gmap_new"],
                [
                    ir.Constant(self.int_type, key_size),
                    ir.Constant(self.int_type, value_size),
                    ir.Constant(self.int_type, int(key_type == MagicType.STR)),
                    ir.Constant(self.int_type, int(value_type == MagicType.STR)),
                    builder.bitcast(hash_fn, self.char_ptr_type),
                    builder.bitcast(eq_fn, self.char_ptr_type),
                ],
            )
            builder.store(handle, handle_ptr)
            builder.ret_void()
            return

        handle = builder.load(handle_ptr, name="handle")
        if kind == "gmap_free":
            builder.call(self.runtime["__gmap_free"], [handle])
            builder.store(ir.Constant(self.i64_type, 0), handle_ptr)
            builder.ret_void()
        elif kind == "gmap_len":
            length = builder.call(self.runtime["__gmap_len"], [handle])
            builder.ret(builder.trunc(length, self.int_type))
        else:
            key = args[0]
            if isinstance(key.type, (ir.FloatType, ir.DoubleType)):
                # Normalize numerical zero and NaNs so equality and hashing
                # agree for both zero signs and all NaN representations.
                width = 32 if key_type == MagicType.FLOAT32 else 64
                bits = ir.IntType(width)
                raw = builder.bitcast(key, bits)
                is_zero = builder.fcmp_ordered("==", key, ir.Constant(key.type, 0.0))
                is_nan = builder.fcmp_unordered("!=", key, key)
                nan_bits = 0x7FC00000 if width == 32 else 0x7FF8000000000000
                normal = builder.select(is_zero, ir.Constant(bits, 0), raw)
                key = builder.select(is_nan, ir.Constant(bits, nan_bits), normal)
            if isinstance(key.type, ir.IntType) and key.type != self.i64_type:
                key = builder.zext(key, self.i64_type)
            key_blob = blob(key, "key_blob")
            if kind in {"gmap_has", "gmap_remove"}:
                builder.ret(builder.call(self.runtime[f"__{kind}"], [handle, key_blob]))
            elif kind in {"gmap_set", "gset_add"}:
                value_blob = blob(args[1], "value_blob") if kind == "gmap_set" else null
                builder.call(self.runtime["__gmap_set"], [handle, key_blob, value_blob])
                builder.ret_void()
            elif kind == "gmap_get":
                result_type = func.function_type.return_type
                out = builder.alloca(result_type, name="value_out")
                default = self._default_ir_constant(result_type)
                if function.return_type == MagicType.STR:
                    default = self.runtime["empty_str"].gep([zero, zero])
                builder.store(default, out)
                builder.call(
                    self.runtime["__gmap_get"],
                    [handle, key_blob, builder.bitcast(out, self.char_ptr_type)],
                )
                builder.ret(builder.load(out))
            else:
                raise MagicCompileError(f"unknown native collection method: {kind}")

    def _emit_function_body(self, function: FunctionDef, class_name: str | None) -> None:
        key = self._function_key(function.name, class_name)
        func = self.functions[key]
        self.context = None
        entry_block = func.append_basic_block(name="entry")
        builder = ir.IRBuilder(entry_block)
        if self.debug_info is not None:
            first_body_line = function.body[0].line if function.body else function.line
            self.debug_info.attach_subprogram(
                func,
                key,
                function.line,
                body_line=first_body_line,
            )
        if class_name is None and function.name.startswith("__dyn_box_"):
            self._emit_dyn_box_function_body(function, func, builder)
            return
        if function.native_body is not None:
            assert class_name is not None
            self._emit_generic_collection_method(function, class_name, func, builder)
            return
        symbol_table: dict[str, ir.Value] = {}
        symbol_types: dict[str, MagicType] = {}
        list_element_types: dict[str, MagicType] = {}
        list_element_classes: dict[str, str] = {}
        list_type_annotations: dict[str, ListType] = {}
        fn_type_annotations: dict[str, FnType] = {}
        instance_classes: dict[str, str] = {}
        var_annotations: dict[str, TypeAnnotation] = {}

        arg_index = 0
        if class_name is not None:
            self_arg = func.args[arg_index]
            self_arg.name = "self"
            self_ptr = builder.alloca(self.class_structs[class_name].as_pointer(), name="self_ptr")
            builder.store(self_arg, self_ptr)
            symbol_table["self"] = self_ptr
            symbol_types["self"] = MagicType.CLASS
            instance_classes["self"] = class_name
            arg_index += 1

        param_items = list(function.params)
        if class_name is not None and param_items and param_items[0].name == "self":
            param_items = param_items[1:]

        for param in param_items:
            if param.type is None:
                continue
            resolved = resolve_type_annotation(param.type, type_aliases=self.type_aliases)
            if isinstance(resolved, TypeParam) and resolved.name in self.class_defs:
                instance_classes[param.name] = resolved.name
            if isinstance(resolved, (RcType, WeakType)):
                rc_class = rc_inner_class_name(
                    resolved if isinstance(resolved, RcType) else RcType(inner=resolved.inner)
                )
                if rc_class is not None:
                    instance_classes[param.name] = rc_class
            if isinstance(resolved, ArcType):
                arc_class = arc_inner_class_name(resolved)
                if arc_class is not None:
                    instance_classes[param.name] = arc_class

        self._codegen_instance_classes = instance_classes
        self._codegen_current_class = class_name

        borrow_params: set[str] = set()
        for param, arg in zip(param_items, func.args[arg_index:], strict=True):
            arg.name = param.name
            magic_type = self._annotation_to_magic_type(param.type or MagicType.INT)
            ir_type = self._param_ir_type(param.type)
            ptr = builder.alloca(ir_type, name=f"{param.name}_ptr")
            builder.store(arg, ptr)
            symbol_table[param.name] = ptr
            symbol_types[param.name] = magic_type
            if magic_type == MagicType.CLASS and isinstance(param.type, TypeParam):
                instance_classes[param.name] = param.type.name
            if isinstance(param.type, ListType):
                list_type_annotations[param.name] = param.type
                list_element_types[param.name] = list_element_type(param.type)
                class_name_for_list = list_element_class_name(param.type)
                if class_name_for_list is not None:
                    list_element_classes[param.name] = class_name_for_list
            if isinstance(param.type, (RcType, WeakType)):
                var_annotations[param.name] = param.type
                rc_class = rc_inner_class_name(
                    param.type if isinstance(param.type, RcType) else RcType(inner=param.type.inner)
                )
                if rc_class is not None:
                    instance_classes[param.name] = rc_class
            elif isinstance(param.type, ArcType):
                var_annotations[param.name] = param.type
            resolved_param = (
                resolve_type_annotation(param.type, type_aliases=self.type_aliases)
                if param.type is not None
                else None
            )
            if isinstance(resolved_param, FnType):
                fn_type_annotations[param.name] = resolved_param
            if isinstance(resolved_param, (OptionType, ResultType)):
                var_annotations[param.name] = resolved_param
            if param.borrow in {"ref", "mut"}:
                borrow_params.add(param.name)

        self.context = CodeGenContext(
            builder=builder,
            symbol_table=symbol_table,
            symbol_types=symbol_types,
            list_element_types=list_element_types,
            list_element_classes=list_element_classes,
            list_type_annotations=list_type_annotations,
            fn_type_annotations=fn_type_annotations,
            instance_classes=instance_classes,
            var_annotations=var_annotations,
            modules=dict(self.imported_modules),
            imported_names=dict(self.imported_names),
            func=func,
            return_magic_type=(
                MagicType.VOID
                if class_name is not None and function.name == "__init__"
                else self._annotation_to_magic_type(
                    resolve_type_annotation(
                        function.return_type or MagicType.INT,
                        type_aliases=self.type_aliases,
                    )
                )
            ),
            return_type_annotation=(
                resolve_type_annotation(function.return_type, type_aliases=self.type_aliases)
                if function.return_type is not None
                else None
            ),
            class_name=class_name,
            var_moved=set(),
            str_heap_owned={},
            borrow_params=borrow_params,
            borrow_locals=set(),
            scope_owned=[],
            parallel_handle_scopes=[],
            joined_handles=set(),
        )
        for param_name, magic_type, borrow in self.function_params.get(key, []):
            if param_name == "self" or borrow in {"ref", "mut"}:
                continue
            self._record_local(param_name, magic_type)

        for stmt in function.body:
            if self.debug_info is not None:
                self.debug_info.set_location(builder, stmt)
            self._emit_stmt(stmt)

        if not self._block_is_terminated():
            self._emit_drop_scope()
            return_type = function.return_type or MagicType.INT
            if class_name is not None and function.name == "__init__":
                return_type = MagicType.VOID
            if return_type == MagicType.VOID:
                builder.ret_void()
            elif return_type == MagicType.STR:
                builder.ret(self._empty_str_ptr("default_ret_str"))
            else:
                # Drive the default off the LLVM signature rather than the Magic
                # type: aggregate returns such as Result[T, E] lower to a struct,
                # and `_default_constant` only knows how to build scalars.
                builder.ret(self._default_ir_constant(func.function_type.return_type))

    def _emit_stmt(self, stmt: Stmt) -> None:
        if self._block_is_terminated():
            return
        if isinstance(stmt, ErrorStmt):
            return
        if isinstance(stmt, AnnAssign):
            self._emit_ann_assign(stmt)
        elif isinstance(stmt, Assign):
            self._emit_assign(stmt)
        elif isinstance(stmt, AttributeAssign):
            self._emit_attribute_assign(stmt)
        elif isinstance(stmt, SubscriptAssign):
            self._emit_subscript_assign(stmt)
        elif isinstance(stmt, TupleUnpack):
            self._emit_tuple_unpack(stmt)
        elif isinstance(stmt, Return):
            self._emit_return(stmt)
        elif isinstance(stmt, If):
            self._emit_if(stmt)
        elif isinstance(stmt, While):
            self._emit_while(stmt)
        elif isinstance(stmt, For):
            self._emit_for(stmt)
        elif isinstance(stmt, ParFor):
            self._emit_par_for(stmt)
        elif isinstance(stmt, ParallelBlock):
            self._emit_parallel_block(stmt)
        elif isinstance(stmt, Print):
            self._emit_print(stmt)
        elif isinstance(stmt, (Break, Continue)):
            self._emit_loop_control(stmt)
        elif isinstance(stmt, Pass):
            return
        elif isinstance(stmt, ExprStmt):
            if self._resolve_fn_type_for_expr(stmt.expr) is not None:
                self._emit_callable_ref("release", self._emit_owned_callable(stmt.expr))
            else:
                self._emit_expr(stmt.expr)
        elif isinstance(stmt, Try):
            self._emit_try(stmt)
        elif isinstance(stmt, Raise):
            self._emit_raise(stmt)
        elif isinstance(stmt, Match):
            self._emit_match(stmt)
        elif isinstance(stmt, UnsafeBlock):
            self._emit_unsafe_block(stmt)
        else:
            raise MagicCompileError(f"unsupported statement: {type(stmt).__name__}")

    def _emit_ann_assign(self, stmt: AnnAssign) -> None:
        assert self.context is not None
        if stmt.name == "_" and isinstance(stmt.value, SpawnExpr) and self.context.parallel_handle_scopes:
            self.closure_counter += 1
            stmt = replace(stmt, name=f"__parallel_discard_{self.closure_counter}")
        builder = self.context.builder
        if isinstance(stmt.type, RcType):
            self._emit_rc_ann_assign(stmt)
            return
        if isinstance(stmt.type, ArcType):
            self._emit_arc_ann_assign(stmt)
            return
        if isinstance(stmt.type, WeakType):
            self._emit_weak_ann_assign(stmt)
            return
        resolved_ann = resolve_type_annotation(stmt.type, type_aliases=self.type_aliases)
        if isinstance(resolved_ann, EnumType) or (
            isinstance(resolved_ann, TypeParam) and resolved_ann.name.startswith("__enum_")
        ):
            if isinstance(resolved_ann, TypeParam):
                enum_name = resolved_ann.name[len("__enum_") :]
                enum_type = self.program.enum_types.get(enum_name)
            else:
                enum_type = resolved_ann
            if enum_type is None:
                raise MagicCompileError(f"unknown enum type for `{stmt.name}`")
            ir_type = self._enum_struct(enum_type)
            if stmt.value is None:
                raise MagicCompileError("enum binding requires an initializer")
            if isinstance(stmt.value, Call) and isinstance(stmt.value.func, Attribute):
                value = self._emit_enum_constructor(
                    enum_type, stmt.value.func.attr, stmt.value.args
                )
            else:
                self._mark_adt_alias_moved(stmt.value, enum_type)
                value = self._emit_expr_move_out(stmt.value)
            if stmt.name in self.context.symbol_table:
                self._drop_before_reassign(stmt.name)
                builder.store(value, self.context.symbol_table[stmt.name])
            else:
                ptr = self._alloca_var(ir_type, name=f"{stmt.name}_ptr", null_init=True)
                builder.store(value, ptr)
                self.context.symbol_table[stmt.name] = ptr
            self.context.symbol_types[stmt.name] = MagicType.ENUM
            self._record_var_annotation(stmt.name, enum_type)
            self._record_local(
                stmt.name, MagicType.ENUM, str_heap=False, owns_adt_box=True
            )
            return
        if isinstance(resolved_ann, (OptionType, ResultType)):
            ir_type = self._param_ir_type(resolved_ann)
            if stmt.value is None:
                raise MagicCompileError("Option/Result binding requires an initializer")
            value = self._emit_adt_value(resolved_ann, stmt.value)
            if stmt.name in self.context.symbol_table:
                self._drop_before_reassign(stmt.name)
                builder.store(value, self.context.symbol_table[stmt.name])
            else:
                ptr = self._alloca_var(ir_type, name=f"{stmt.name}_ptr", null_init=True)
                builder.store(value, ptr)
                self.context.symbol_table[stmt.name] = ptr
            magic_type = (
                MagicType.OPTION if isinstance(resolved_ann, OptionType) else MagicType.RESULT
            )
            self.context.symbol_types[stmt.name] = magic_type
            self._record_var_annotation(stmt.name, resolved_ann)
            self._record_local(
                stmt.name, magic_type, str_heap=False, owns_adt_box=True
            )
            return
        if isinstance(resolved_ann, TupleType):
            ir_type = self._tuple_struct(resolved_ann)
            if stmt.value is None:
                raise MagicCompileError("tuple binding requires an initializer")
            value = self._emit_tuple_value(resolved_ann, stmt.value)
            if stmt.name in self.context.symbol_table:
                self._drop_before_reassign(stmt.name)
                builder.store(value, self.context.symbol_table[stmt.name])
            else:
                ptr = self._alloca_var(ir_type, name=f"{stmt.name}_ptr")
                builder.store(value, ptr)
                self.context.symbol_table[stmt.name] = ptr
            self.context.symbol_types[stmt.name] = MagicType.TUPLE
            self._record_var_annotation(stmt.name, resolved_ann)
            self._record_local(stmt.name, MagicType.TUPLE, str_heap=False)
            return
        magic_type = self._annotation_to_magic_type(resolved_ann)
        if magic_type == MagicType.LIST and isinstance(resolved_ann, ListType):
            element_type = list_element_type(resolved_ann)
        elif magic_type == MagicType.FN and isinstance(resolved_ann, FnType):
            self._record_fn_type_annotation(stmt.name, resolved_ann)
            element_type = None
        else:
            element_type = None
        if isinstance(resolved_ann, TypeParam) and resolved_ann.name in self.class_defs:
            self.context.instance_classes[stmt.name] = resolved_ann.name
        if (
            stmt.borrow
            and stmt.value is not None
            and isinstance(stmt.value, Name)
            and stmt.value.id in self.context.symbol_table
        ):
            if stmt.name in self.context.symbol_table:
                self._drop_before_reassign(stmt.name)
            lender_ptr = self.context.symbol_table[stmt.value.id]
            alias_val = builder.load(lender_ptr, name=f"{stmt.name}_alias_src")
            if stmt.name in self.context.symbol_table:
                builder.store(alias_val, self.context.symbol_table[stmt.name])
            else:
                ptr = self._alloca_var(alias_val.type, name=f"{stmt.name}_ptr")
                builder.store(alias_val, ptr)
                self.context.symbol_table[stmt.name] = ptr
                self.context.symbol_types[stmt.name] = magic_type
            self.context.borrow_locals.add(stmt.name)
            if magic_type == MagicType.LIST and isinstance(resolved_ann, ListType):
                self._record_list_type_annotation(stmt.name, resolved_ann)
            return
        ir_type = self._param_ir_type(stmt.type)
        if stmt.value is not None:
            boxed_value = self._maybe_box_dyn_value(stmt.value, resolved_ann)
            value = self._emit_expr_move_out(boxed_value)
            if value.type != ir_type:
                value = self._coerce_ir_value(value, ir_type)
        elif magic_type == MagicType.STR:
            value = self._empty_str_ptr(f"{stmt.name}_empty_init")
        elif magic_type == MagicType.LIST:
            value = builder.call(
                self.list_helpers["__list_new"],  # type: ignore[arg-type]
                [ir.Constant(self.int_type, 0)],
                name="empty_list",
            )
        else:
            value = self._default_constant(magic_type)
        if stmt.name in self.context.symbol_table:
            self._drop_before_reassign(stmt.name)
            builder.store(value, self.context.symbol_table[stmt.name])
        else:
            ptr = self._alloca_var(ir_type, name=f"{stmt.name}_ptr")
            builder.store(value, ptr)
            self.context.symbol_table[stmt.name] = ptr
            self.context.symbol_types[stmt.name] = magic_type
        self._record_local(
            stmt.name,
            magic_type,
            str_heap=(
                stmt.value is not None
                and self._expr_is_heap_str(stmt.value)
            )
            if magic_type == MagicType.STR
            else False,
        )
        if magic_type == MagicType.LIST and isinstance(resolved_ann, ListType):
            self._record_list_type_annotation(stmt.name, resolved_ann)
        if magic_type == MagicType.LIST and isinstance(stmt.value, ListLiteral):
            self._record_list_literal_elements(stmt.name, stmt.value)
        if stmt.value is not None and isinstance(stmt.value, (Call, GenericInstantiate)):
            call_name = stmt.value.func if isinstance(stmt.value, Call) else stmt.value.name
            if call_name in self.class_defs:
                self.context.instance_classes[stmt.name] = call_name
            elif isinstance(stmt.value, Call) and stmt.value.func in BUILTIN_LIST_RETURN_ELEMENTS:
                self._record_list_type_annotation(
                    stmt.name,
                    BUILTIN_LIST_RETURN_ELEMENTS[stmt.value.func],
                )
        if stmt.value is not None and isinstance(stmt.value, SpawnExpr):
            self.context.instance_classes[stmt.name] = "JoinHandle"
            self._register_parallel_spawn(stmt.name)
        if stmt.value is not None and isinstance(stmt.value, MethodCall) and isinstance(stmt.value.obj, Name):
            module_alias = stmt.value.obj.id
            if module_alias in self.context.modules:
                func_name = module_symbol_name(
                    self.context.modules[module_alias],
                    stmt.value.method,
                )
                if func_name in self.class_defs:
                    self.context.instance_classes[stmt.name] = func_name
                else:
                    return_class = self._function_return_class_name(func_name)
                    if return_class is not None:
                        self.context.instance_classes[stmt.name] = return_class
        elif isinstance(resolved_ann, TypeParam) and resolved_ann.name in self.class_defs:
            self.context.instance_classes[stmt.name] = resolved_ann.name

    def _emit_rc_ann_assign(self, stmt: AnnAssign) -> None:
        assert self.context is not None
        builder = self.context.builder
        rc_ann = stmt.type
        assert isinstance(rc_ann, RcType)
        class_name = rc_inner_class_name(rc_ann)
        if class_name is None:
            raise MagicCompileError(f"unsupported Rc inner type: {rc_ann.inner}")
        struct_type = self.class_structs[class_name]
        ir_type = struct_type.as_pointer()
        if stmt.name in self.context.symbol_table:
            self._drop_before_reassign(stmt.name)
        if stmt.value is None:
            value = ir.Constant(ir_type, None)
        elif isinstance(stmt.value, Call) and stmt.value.func == class_name:
            value = self._emit_rc_class_constructor(stmt.value, class_name)
        elif isinstance(stmt.value, Name):
            src = builder.load(self.context.symbol_table[stmt.value.id], name=f"{stmt.name}_rc_src")
            value = self._emit_rc_retain(src, class_name)
        elif isinstance(stmt.value, Call) and stmt.value.func == "__rc_upgrade":
            value = self._emit_expr(stmt.value)
            if not isinstance(value.type, ir.PointerType):
                value = builder.inttoptr(value, ir_type, name=f"{stmt.name}_upgraded")
        else:
            raise MagicCompileError(f"cannot initialize Rc[{class_name}] from {type(stmt.value).__name__}")
        if stmt.name in self.context.symbol_table:
            builder.store(value, self.context.symbol_table[stmt.name])
        else:
            ptr = self._alloca_var(ir_type, name=f"{stmt.name}_ptr")
            builder.store(value, ptr)
            self.context.symbol_table[stmt.name] = ptr
        self.context.symbol_types[stmt.name] = MagicType.CLASS
        self._record_var_annotation(stmt.name, rc_ann)
        self._record_local(stmt.name, MagicType.CLASS)

    def _emit_arc_ann_assign(self, stmt: AnnAssign) -> None:
        assert self.context is not None
        builder = self.context.builder
        arc_ann = stmt.type
        assert isinstance(arc_ann, ArcType)
        class_name = arc_inner_class_name(arc_ann)
        if class_name is None:
            raise MagicCompileError(f"unsupported Arc inner type: {arc_ann.inner}")
        struct_type = self.class_structs[class_name]
        ir_type = struct_type.as_pointer()
        if stmt.name in self.context.symbol_table:
            self._drop_before_reassign(stmt.name)
        if stmt.value is None:
            value = ir.Constant(ir_type, None)
        elif isinstance(stmt.value, Call) and stmt.value.func == class_name:
            value = self._emit_arc_class_constructor(stmt.value, class_name)
        elif isinstance(stmt.value, Name):
            src = builder.load(self.context.symbol_table[stmt.value.id], name=f"{stmt.name}_arc_src")
            value = self._emit_arc_retain(src, class_name)
        else:
            raise MagicCompileError(f"cannot initialize Arc[{class_name}] from {type(stmt.value).__name__}")
        if stmt.name in self.context.symbol_table:
            builder.store(value, self.context.symbol_table[stmt.name])
        else:
            ptr = self._alloca_var(ir_type, name=f"{stmt.name}_ptr")
            builder.store(value, ptr)
            self.context.symbol_table[stmt.name] = ptr
        self.context.symbol_types[stmt.name] = MagicType.CLASS
        self._record_var_annotation(stmt.name, arc_ann)
        self._record_local(stmt.name, MagicType.CLASS)

    def _emit_weak_ann_assign(self, stmt: AnnAssign) -> None:
        assert self.context is not None
        builder = self.context.builder
        weak_ann = stmt.type
        assert isinstance(weak_ann, WeakType)
        class_name = rc_inner_class_name(RcType(inner=weak_ann.inner))
        if class_name is None:
            raise MagicCompileError(f"unsupported weak inner type: {weak_ann.inner}")
        if stmt.value is None or not isinstance(stmt.value, Name):
            raise MagicCompileError("weak binding requires an Rc source variable")
        struct_type = self.class_structs[class_name]
        ir_type = struct_type.as_pointer()
        if stmt.name in self.context.symbol_table:
            self._drop_before_reassign(stmt.name)
        src = builder.load(self.context.symbol_table[stmt.value.id], name=f"{stmt.name}_weak_src")
        self._emit_weak_increment(src)
        if stmt.name in self.context.symbol_table:
            builder.store(src, self.context.symbol_table[stmt.name])
        else:
            ptr = self._alloca_var(ir_type, name=f"{stmt.name}_ptr")
            builder.store(src, ptr)
            self.context.symbol_table[stmt.name] = ptr
        self.context.symbol_types[stmt.name] = MagicType.CLASS
        self._record_var_annotation(stmt.name, weak_ann)
        self._record_local(stmt.name, MagicType.CLASS)

    def _emit_rc_class_constructor(self, expr: Call, class_name: str) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        struct_type = self.class_structs[class_name]
        total_size = builder.add(self._sizeof(struct_type), ir.Constant(self.int_type, RC_HEADER_SIZE))
        raw_ptr = builder.call(self.runtime["malloc"], [total_size], name=f"{class_name}_rc_raw")
        self._init_rc_header(raw_ptr)
        obj_ptr = self._payload_ptr_from_block(raw_ptr, struct_type)
        self._emit_init_callable_fields(obj_ptr, class_name)
        init_class = self._resolve_init_class(class_name)
        init_key = self._function_key("__init__", init_class)
        if init_key not in self.functions:
            raise MagicCompileError(f"class {class_name} has no __init__")
        init_args = [obj_ptr] + self._emit_call_args(init_key, expr.args, skip_self=True)
        builder.call(self.functions[init_key], init_args)
        self._emit_store_obj_type_id(obj_ptr, class_name)
        init_params = self.function_params.get(init_key, [])
        self._mark_call_args_moved(
            init_key,
            expr.args,
            params=init_params[1:] if init_params and init_params[0][0] == "self" else init_params,
        )
        return obj_ptr

    def _emit_arc_class_constructor(self, expr: Call, class_name: str) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        struct_type = self.class_structs[class_name]
        total_size = builder.add(self._sizeof(struct_type), ir.Constant(self.int_type, RC_HEADER_SIZE))
        raw_ptr = builder.call(self.runtime["malloc"], [total_size], name=f"{class_name}_arc_raw")
        self._init_rc_header(raw_ptr)
        obj_ptr = self._payload_ptr_from_block(raw_ptr, struct_type)
        self._emit_init_callable_fields(obj_ptr, class_name)
        init_class = self._resolve_init_class(class_name)
        init_key = self._function_key("__init__", init_class)
        if init_key not in self.functions:
            raise MagicCompileError(f"class {class_name} has no __init__")
        init_args = [obj_ptr] + self._emit_call_args(init_key, expr.args, skip_self=True)
        builder.call(self.functions[init_key], init_args)
        self._emit_store_obj_type_id(obj_ptr, class_name)
        init_params = self.function_params.get(init_key, [])
        self._mark_call_args_moved(
            init_key,
            expr.args,
            params=init_params[1:] if init_params and init_params[0][0] == "self" else init_params,
        )
        return obj_ptr

    def _record_list_literal_elements(self, name: str, expr: ListLiteral) -> None:
        assert self.context is not None
        if name in self.context.list_type_annotations:
            elem_type = list_element_type(self.context.list_type_annotations[name])
            if elem_type == MagicType.CLASS and expr.elements:
                first = expr.elements[0]
                if isinstance(first, Call):
                    self.context.list_element_classes[name] = first.func
                elif isinstance(first, Name) and first.id in self.context.instance_classes:
                    self.context.list_element_classes[name] = self.context.instance_classes[first.id]
            return
        elem_type = self._resolve_list_element_type(expr)
        self.context.list_element_types[name] = elem_type
        if elem_type == MagicType.CLASS and expr.elements:
            first = expr.elements[0]
            if isinstance(first, Call):
                self.context.list_element_classes[name] = first.func
            elif isinstance(first, Name) and first.id in self.context.instance_classes:
                self.context.list_element_classes[name] = self.context.instance_classes[first.id]

    def _expr_is_heap_str(self, expr: Expr) -> bool:
        if isinstance(expr, BinOp) and expr.op == "+":
            return True
        if isinstance(expr, Subscript):
            return False
        if isinstance(expr, GenericInstantiate):
            return self._expr_is_heap_str(Call(func=expr.name, args=expr.args))
        if isinstance(expr, Call):
            return expr.func in _HEAP_STR_INTRINSICS
        if isinstance(expr, Name):
            assert self.context is not None
            return self.context.str_heap_owned.get(expr.id, False) if self.context.str_heap_owned else False
        if isinstance(expr, Constant) and isinstance(expr.value, str):
            return False
        return True

    def _emit_assign(self, stmt: Assign) -> None:
        assert self.context is not None
        if stmt.name == "_" and isinstance(stmt.value, SpawnExpr) and self.context.parallel_handle_scopes:
            self.closure_counter += 1
            stmt = replace(stmt, name=f"__parallel_discard_{self.closure_counter}")
        builder = self.context.builder
        if stmt.name in self.module_statics and stmt.name not in self.context.symbol_table:
            static_global = self.module_statics[stmt.name]
            value = self._emit_expr(stmt.value)
            builder.store(
                self._coerce_ir_value(value, static_global.value_type), static_global
            )
            return
        if isinstance(stmt.value, Name):
            if not self._is_rc_var(stmt.value.id) and not self._is_arc_var(stmt.value.id):
                self._mark_expr_moved(stmt.value)
        elif isinstance(stmt.value, BinOp) and stmt.value.op == "+":
            left_type = self.context.symbol_types.get(stmt.name)
            if left_type == MagicType.STR or (
                isinstance(stmt.value.left, Constant)
                and isinstance(stmt.value.left.value, str)
            ):
                self._mark_expr_moved(stmt.value.left)
                self._mark_expr_moved(stmt.value.right)
        value = self._emit_expr_move_out(stmt.value)
        fn_ann = self._resolve_fn_type_for_expr(stmt.value)
        if isinstance(stmt.value, Name) and self._is_rc_var(stmt.value.id):
            class_name = self._rc_class_name_for_var(stmt.value.id)
            if class_name is not None:
                value = self._emit_rc_retain(value, class_name)
        elif isinstance(stmt.value, Name) and self._is_arc_var(stmt.value.id):
            class_name = self._arc_class_name_for_var(stmt.value.id)
            if class_name is not None:
                value = self._emit_arc_retain(value, class_name)
        if stmt.name in self.context.symbol_table:
            self._drop_before_reassign(stmt.name)
            builder.store(value, self.context.symbol_table[stmt.name])
        else:
            ptr = self._alloca_var(value.type, name=f"{stmt.name}_ptr")
            builder.store(value, ptr)
            self.context.symbol_table[stmt.name] = ptr
            if fn_ann is not None:
                magic_type = MagicType.FN
            elif isinstance(value.type, ir.PointerType) and value.type.pointee == self.char_type:
                magic_type = MagicType.STR
            elif self._is_list_ptr_type(value.type):
                magic_type = MagicType.LIST
            elif isinstance(value.type, ir.PointerType):
                magic_type = MagicType.CLASS
            elif isinstance(value.type, ir.DoubleType):
                magic_type = MagicType.FLOAT64
            elif isinstance(value.type, ir.IntType) and value.type.width == 64:
                magic_type = MagicType.INT64
            else:
                magic_type = MagicType.INT
            self.context.symbol_types[stmt.name] = magic_type
        if fn_ann is not None:
            self._record_fn_type_annotation(stmt.name, fn_ann)
        if isinstance(stmt.value, Name):
            class_name = self.context.instance_classes.get(stmt.value.id)
            if class_name is not None:
                self.context.instance_classes[stmt.name] = class_name
            src_ann = self.context.var_annotations.get(stmt.value.id)
            if src_ann is not None:
                self._record_var_annotation(stmt.name, src_ann)
                if isinstance(src_ann, ResultType):
                    self.context.symbol_types[stmt.name] = MagicType.RESULT
                elif isinstance(src_ann, OptionType):
                    self.context.symbol_types[stmt.name] = MagicType.OPTION
        elif isinstance(stmt.value, Call) and stmt.value.func in {"Ok", "Err"}:
            ann = self._result_annotation_for_call(stmt.value)
            self._record_var_annotation(stmt.name, ann)
            self.context.symbol_types[stmt.name] = MagicType.RESULT
        elif isinstance(stmt.value, Call):
            func_key = stmt.value.func
            ret_ann = self.function_return_annotations.get(func_key)
            if isinstance(ret_ann, ResultType):
                self._record_var_annotation(stmt.name, ret_ann)
                self.context.symbol_types[stmt.name] = MagicType.RESULT
            elif isinstance(ret_ann, OptionType):
                self._record_var_annotation(stmt.name, ret_ann)
                self.context.symbol_types[stmt.name] = MagicType.OPTION
        magic_type = self.context.symbol_types[stmt.name]
        if magic_type == MagicType.CLASS:
            class_name = self._class_name_for_ir_value(value)
            if class_name is not None:
                self.context.instance_classes[stmt.name] = class_name
        self._record_local(
            stmt.name,
            magic_type,
            str_heap=self._expr_is_heap_str(stmt.value) if magic_type == MagicType.STR else False,
        )
        if isinstance(stmt.value, ListLiteral):
            self._record_list_literal_elements(stmt.name, stmt.value)
        elif isinstance(stmt.value, Subscript):
            self._record_subscript_class_assignment(stmt.name, stmt.value.value)
        if isinstance(stmt.value, (Call, GenericInstantiate)):
            call_name = stmt.value.func if isinstance(stmt.value, Call) else stmt.value.name
            kind, target = self._resolve_callable(call_name)
            if kind == "class":
                self.context.instance_classes[stmt.name] = target
            elif isinstance(stmt.value, Call):
                task_class = async_task_class_name(stmt.value.func)
                if task_class in self.class_defs:
                    self.context.instance_classes[stmt.name] = task_class
                elif stmt.value.func in BUILTIN_LIST_RETURN_ELEMENTS:
                    self._record_list_type_annotation(
                        stmt.name,
                        BUILTIN_LIST_RETURN_ELEMENTS[stmt.value.func],
                    )
                elif stmt.value.func == "__rc_upgrade" and isinstance(stmt.value.args[0], Name):
                    class_name = self._rc_class_name_for_var(stmt.value.args[0].id)
                    if class_name is not None:
                        self.context.instance_classes[stmt.name] = class_name
                        self.context.var_annotations[stmt.name] = RcType(
                            inner=TypeParam(class_name)
                        )
        elif isinstance(stmt.value, SpawnExpr):
            self.context.instance_classes[stmt.name] = "JoinHandle"
            self._register_parallel_spawn(stmt.name)
        elif isinstance(stmt.value, MethodCall) and isinstance(stmt.value.obj, Name):
            module_alias = stmt.value.obj.id
            if module_alias in self.context.modules:
                class_name = module_symbol_name(
                    self.context.modules[module_alias],
                    stmt.value.method,
                )
                if class_name in self.class_defs:
                    self.context.instance_classes[stmt.name] = class_name
                else:
                    return_class = self._function_return_class_name(class_name)
                    if return_class is not None:
                        self.context.instance_classes[stmt.name] = return_class
        elif stmt.name in self.context.instance_classes and not (
            isinstance(stmt.value, (Call, GenericInstantiate))
            and self._resolve_callable(
                stmt.value.func if isinstance(stmt.value, Call) else stmt.value.name
            )[0]
            == "class"
        ):
            if not isinstance(value.type, ir.PointerType):
                del self.context.instance_classes[stmt.name]
        if stmt.name in self.context.list_element_types and not self._is_list_ptr_type(value.type):
            del self.context.list_element_types[stmt.name]
        if stmt.name in self.context.list_element_classes and not self._is_list_ptr_type(value.type):
            del self.context.list_element_classes[stmt.name]
        if stmt.name in self.context.list_type_annotations and not self._is_list_ptr_type(value.type):
            del self.context.list_type_annotations[stmt.name]

    def _emit_subscript_assign(self, stmt: SubscriptAssign) -> None:
        assert self.context is not None
        builder = self.context.builder
        list_val = self._emit_expr(stmt.target)
        index = self._emit_expr(stmt.index)
        elem_type = self._resolve_list_element_type(stmt.target)
        if elem_type == MagicType.FN:
            value = self._emit_owned_callable(stmt.value)
            previous = builder.call(self.list_helpers["__list_get"], [list_val, index])
            self._emit_callable_ref("release", self._decode_list_element(previous, elem_type))
        elif (
            (class_name := self._list_element_class_for_expr(stmt.target)) in self.class_defs
            and self.class_defs[class_name].derive_copy
        ):
            value = self._emit_expr_move_out(stmt.value)
            previous = builder.call(self.list_helpers["__list_get"], [list_val, index])
            builder.call(self.drop_helpers["magic_drop_obj"], [
                builder.inttoptr(previous, self.char_ptr_type), self._class_type_id_constant(class_name),
            ])
        else:
            value = self._emit_expr(stmt.value)
        encoded = self._encode_list_element(value, elem_type)
        builder.call(
            self.list_helpers["__list_set"],  # type: ignore[arg-type]
            [list_val, index, encoded],
        )

    def _is_list_ptr_type(self, ir_type: ir.Type) -> bool:
        list_ptr = self.list_helpers.get("list_ptr_type")
        return list_ptr is not None and ir_type == list_ptr

    def _emit_heap_str_copy(self, src: ir.Value, name: str) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        safe = self._coalesce_str_ptr(src, f"{name}_copy_src")
        msg_len = builder.call(self.runtime["strlen"], [safe], name=f"{name}_copy_len")
        buf_size = builder.add(msg_len, ir.Constant(self.int_type, 1), name=f"{name}_copy_size")
        raw = builder.call(self.runtime["malloc"], [buf_size], name=f"{name}_copy_raw")
        copied = builder.bitcast(raw, self.char_ptr_type, name=f"{name}_copy_ptr")
        builder.call(self.runtime["strcpy"], [copied, safe])
        return copied

    def _emit_attribute_assign(self, stmt: AttributeAssign) -> None:
        assert self.context is not None
        obj_ptr = self._emit_object_ptr(stmt.obj)
        class_name = self._class_name_for_expr(stmt.obj)
        if class_name is None:
            raise MagicCompileError("attribute assignment requires class instance")
        field_index = self._struct_field_index(class_name, stmt.attr)
        user_index = self._field_index(class_name, stmt.attr)
        field_type = self.class_field_orders[class_name][user_index][1]
        field_borrow = self.class_field_borrows.get(class_name, {}).get(stmt.attr)
        field_ann = self.class_field_annotations[class_name][user_index][1]
        builder = self.context.builder
        if field_borrow in {"ref", "mut"}:
            if isinstance(stmt.value, Name):
                value = builder.load(
                    self.context.symbol_table[stmt.value.id],
                    name=f"{stmt.attr}_borrow_src",
                )
            else:
                value = self._emit_expr(stmt.value)
        else:
            if isinstance(stmt.value, Name):
                self._mark_expr_moved(stmt.value)
            value = (
                self._emit_owned_callable(stmt.value)
                if field_type == MagicType.FN else self._emit_expr(stmt.value)
            )
            if self._copy_class_name(stmt.value) is not None:
                value = self._emit_copy_object(value)
            if isinstance(field_ann, (OptionType, ResultType, TupleType, EnumType)):
                expected_ty = self._field_ir_type(field_ann)
                if value.type != expected_ty:
                    value = self._coerce_ir_value(value, expected_ty)
            elif (
                field_type == MagicType.CLASS
                and isinstance(stmt.value, Constant)
                and stmt.value.value == 0
            ):
                value = ir.Constant(self.ptr_type, None)
            if (
                field_type == MagicType.CLASS
                and isinstance(field_ann, MagicType)
                and field_ann == MagicType.CLASS
                and isinstance(value.type, ir.PointerType)
                and value.type != self.ptr_type
            ):
                value = builder.bitcast(value, self.ptr_type, name=f"{stmt.attr}_as_class_ptr")
            if field_type == MagicType.STR:
                value = self._emit_heap_str_copy(value, stmt.attr)
        field_ptr = builder.gep(
            obj_ptr,
            [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, field_index)],
            name=f"{stmt.attr}_ptr",
        )
        if field_type == MagicType.FN and field_borrow not in {"ref", "mut"}:
            self._emit_callable_ref("release", builder.load(field_ptr))
        self.context.builder.store(value, field_ptr)

    def _emit_return(self, stmt: Return) -> None:
        assert self.context is not None
        builder = self.context.builder
        if self.context.finally_target is not None and not self.context.in_finally:
            if stmt.value is None:
                if self.context.has_return_slot is not None:
                    builder.store(ir.Constant(self.bool_type, 1), self.context.has_return_slot)
                builder.branch(self.context.finally_target)
                return
            if isinstance(stmt.value, Name):
                self._mark_expr_moved(stmt.value)
            value = self._emit_expr_move_out(stmt.value)
            value = self._coerce_to_type(
                value,
                self._expr_magic_type(stmt.value),
                self.context.return_magic_type,
                name="ret_coerce",
            )
            if self.context.except_target is not None:
                self._emit_error_check(self.context.except_target)
            if self.context.return_slot is not None:
                builder.store(value, self.context.return_slot)
            if self.context.has_return_slot is not None:
                builder.store(ir.Constant(self.bool_type, 1), self.context.has_return_slot)
            builder.branch(self.context.finally_target)
            return
        if stmt.value is None:
            self._emit_drop_scope()
            builder.ret_void()
        else:
            if isinstance(stmt.value, Name):
                self._mark_expr_moved(stmt.value)
            value = self._emit_expr_move_out(stmt.value)
            unwind_moves = None
            if self.context.except_target is not None:
                self._emit_error_check(self.context.except_target)
                unwind_moves = set(self.context.var_moved or ())
            ret_ann = self.context.return_type_annotation
            if isinstance(ret_ann, TupleType):
                self._emit_drop_scope(exclude=self._return_exclude_names(stmt.value))
                self._guard_return_against_error(value)
                if unwind_moves is not None:
                    self.context.var_moved = unwind_moves
                return
            value = self._coerce_to_type(
                value,
                self._expr_magic_type(stmt.value),
                self.context.return_magic_type,
                name="ret_coerce",
            )
            self._emit_drop_scope(exclude=self._return_exclude_names(stmt.value))
            self._guard_return_against_error(value)
            if unwind_moves is not None:
                self.context.var_moved = unwind_moves

    def _emit_if(self, stmt: If) -> None:
        assert self.context is not None
        builder = self.context.builder
        cond_val = self._emit_expr(stmt.test)
        cond_bool = self._condition_to_bool(
            cond_val,
            self._expr_magic_type(stmt.test),
            name="ifcond",
        )

        then_block = self.context.func.append_basic_block("then")
        else_block = self.context.func.append_basic_block("else")
        merge_block = self.context.func.append_basic_block("merge")

        builder.cbranch(cond_bool, then_block, else_block)

        builder.position_at_end(then_block)
        then_scope_base = len(self.context.scope_owned or [])
        for body_stmt in stmt.body:
            self._emit_stmt(body_stmt)
        if not self._block_is_terminated():
            self._emit_block_scope_end(then_scope_base)
            builder.branch(merge_block)

        builder.position_at_end(else_block)
        else_scope_base = len(self.context.scope_owned or [])
        for else_stmt in stmt.orelse:
            self._emit_stmt(else_stmt)
        if not self._block_is_terminated():
            self._emit_block_scope_end(else_scope_base)
            builder.branch(merge_block)

        builder.position_at_end(merge_block)

    def _emit_while(self, stmt: While, *, latch: list[Stmt] | None = None) -> None:
        """Emit a while loop.

        ``latch`` holds statements that must run after every iteration, including
        one cut short by `continue`. `_emit_for` uses it for the index increment.
        A `while ... else` body becomes the normal-exit block, so `break` skips it
        by jumping straight to the exit.
        """
        assert self.context is not None
        builder = self.context.builder
        cond_block = self.context.func.append_basic_block("while.cond")
        body_block = self.context.func.append_basic_block("while.body")
        latch_block = (
            self.context.func.append_basic_block("while.latch") if latch else cond_block
        )
        else_block = (
            self.context.func.append_basic_block("while.normal_exit")
            if stmt.orelse
            else None
        )
        exit_block = self.context.func.append_basic_block("while.exit")

        builder.branch(cond_block)
        builder.position_at_end(cond_block)
        cond_val = self._emit_expr(stmt.test)
        cond_bool = self._condition_to_bool(
            cond_val,
            self._expr_magic_type(stmt.test),
            name="whilecond",
        )
        builder.cbranch(cond_bool, body_block, else_block or exit_block)

        builder.position_at_end(body_block)
        body_scope_base = len(self.context.scope_owned or [])
        if self.context.loop_stack is None:
            self.context.loop_stack = []
        self.context.loop_stack.append(
            LoopFrame(
                continue_target=latch_block,
                break_target=exit_block,
                scope_base=body_scope_base,
            )
        )
        try:
            for body_stmt in stmt.body:
                self._emit_stmt(body_stmt)
        finally:
            self.context.loop_stack.pop()
        if not self._block_is_terminated():
            self._emit_block_scope_end(body_scope_base)
            builder.branch(latch_block)

        if latch:
            builder.position_at_end(latch_block)
            for latch_stmt in latch:
                self._emit_stmt(latch_stmt)
            if not self._block_is_terminated():
                builder.branch(cond_block)

        if else_block is not None:
            builder.position_at_end(else_block)
            else_scope_base = len(self.context.scope_owned or [])
            for else_stmt in stmt.orelse:
                self._emit_stmt(else_stmt)
            if not self._block_is_terminated():
                self._emit_block_scope_end(else_scope_base)
                builder.branch(exit_block)

        builder.position_at_end(exit_block)

    def _emit_loop_control(self, stmt: Break | Continue) -> None:
        assert self.context is not None
        keyword = "break" if isinstance(stmt, Break) else "continue"
        if not self.context.loop_stack:
            raise MagicCompileError(f"`{keyword}` outside of a loop")
        frame = self.context.loop_stack[-1]
        self._emit_block_scope_end(frame.scope_base)
        target = frame.break_target if isinstance(stmt, Break) else frame.continue_target
        self.context.builder.branch(target)

    def _emit_for(self, stmt: For) -> None:
        if isinstance(stmt.iter_expr, Call) and stmt.iter_expr.func == "range":
            if len(stmt.iter_expr.args) == 1:
                start_expr: Expr = Constant(value=0)
                stop_expr = stmt.iter_expr.args[0]
            elif len(stmt.iter_expr.args) == 2:
                start_expr = stmt.iter_expr.args[0]
                stop_expr = stmt.iter_expr.args[1]
            else:
                raise MagicCompileError("range expects 1 or 2 arguments")

            init_assign = Assign(name=stmt.target, value=start_expr)
            self._emit_assign(init_assign)

            compare = Compare(op="<", left=Name(id=stmt.target), right=stop_expr)
            increment = Assign(
                name=stmt.target,
                value=BinOp(op="+", left=Name(id=stmt.target), right=Constant(value=1)),
            )
            while_stmt = While(test=compare, body=list(stmt.body))
            self._emit_while(while_stmt, latch=[increment])
            return

        index_name = f"__for_idx_{stmt.target}"
        list_expr = stmt.iter_expr
        init_index = Assign(name=index_name, value=Constant(value=0))
        self._emit_assign(init_index)

        len_call = Call(func="len", args=[list_expr])
        compare = Compare(op="<", left=Name(id=index_name), right=len_call)
        item_assign = Assign(
            name=stmt.target,
            value=Subscript(value=list_expr, index=Name(id=index_name)),
        )
        increment = Assign(
            name=index_name,
            value=BinOp(op="+", left=Name(id=index_name), right=Constant(value=1)),
        )
        while_stmt = While(test=compare, body=[item_assign] + list(stmt.body))
        self._emit_while(while_stmt, latch=[increment])

    def _emit_join_handle_new(self, handle: ir.Value) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        class_name = "JoinHandle"
        struct_type = self.class_structs[class_name]
        size = ir.Constant(self.int_type, self._struct_size_bytes(struct_type))
        raw_ptr = builder.call(self.runtime["malloc"], [size], name="join_handle_raw")
        obj_ptr = builder.bitcast(raw_ptr, struct_type.as_pointer(), name="join_handle_obj")
        field_index = self._struct_field_index(class_name, "handle")
        handle_field = builder.gep(
            obj_ptr,
            [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, field_index)],
            name="join_handle_field",
        )
        builder.store(handle, handle_field)
        status_ptr = self._env_field(builder, obj_ptr, self._struct_field_index(class_name, JOIN_STATUS))
        invalid = builder.icmp_unsigned("==", handle, ir.Constant(self.i64_type, 0))
        builder.store(builder.select(
            invalid, ir.Constant(self.int_type, JOIN_START_FAILED), ir.Constant(self.int_type, JOIN_PENDING),
        ), status_ptr)
        self._emit_store_obj_type_id(obj_ptr, class_name)
        return obj_ptr

    def _emit_spawn_expr(self, expr: SpawnExpr) -> ir.Value:
        assert self.context is not None
        parent = self.context
        builder = parent.builder
        fn_type = expr.fn_type or self._resolve_fn_type_for_expr(expr.callee)
        if fn_type is None:
            raise MagicCompileError("internal: spawn is missing its checked signature")
        sig = self._fn_type_to_ir_function_type(fn_type)
        if isinstance(expr.callee, Attribute) and isinstance(expr.callee.obj, Name) and expr.callee.obj.id in parent.modules:
            key = module_symbol_name(parent.modules[expr.callee.obj.id], expr.callee.attr)
            callable_value = self._static_callable(self.functions[key])
        else:
            callable_value = self._emit_owned_callable(expr.callee)
        values: list[ir.Value] = [callable_value]
        for arg, param, expected in zip(expr.args, fn_type.params, sig.args, strict=True):
            ann = param.type
            mtype = self._annotation_to_magic_type(ann)
            if isinstance(ann, FnType):
                value = self._emit_owned_callable(arg)
            elif isinstance(ann, ArcType) and isinstance(arg, Name):
                value = self._emit_arc_retain(self._emit_expr(arg), arc_inner_class_name(ann))
            elif isinstance(ann, (OptionType, ResultType)):
                value = self._emit_adt_value(ann, arg)
            elif isinstance(ann, TupleType):
                value = self._emit_tuple_value(ann, arg)
            else:
                value = self._emit_expr_move_out(arg)
                if mtype == MagicType.STR and not self._expr_is_heap_str(arg):
                    value = self._emit_heap_str_copy(value, "spawn_str")
            if self._is_move_magic_type(mtype) or mtype in _ADT_MAGIC_TYPES:
                self._clear_transferred_binding(arg)
            values.append(self._coerce_ir_value(value, expected))

        self.closure_counter += 1
        name = f"__spawn_{self.closure_counter}"
        layout = ir.LiteralStructType([value.type for value in values])
        raw, _env = self._allocate_env(layout, values, name)
        entry = ir.Function(
            self.module, ir.FunctionType(self.i64_type, [self.char_ptr_type]), name=f"{name}_entry"
        )
        entry.linkage = "internal"
        worker = ir.IRBuilder(entry.append_basic_block("entry"))
        env = worker.bitcast(entry.args[0], layout.as_pointer())
        callee = worker.load(self._env_field(worker, env, 0))
        args = [worker.load(self._env_field(worker, env, n + 1)) for n in range(len(sig.args))]
        result = self._emit_callable_call(worker, callee, sig, args)
        # A str parameter in the current call ABI borrows the backing bytes.
        for value, param in zip(args, fn_type.params, strict=True):
            if param.type == MagicType.STR:
                worker.call(self.drop_helpers["magic_drop_str"], [value])
            elif self._annotation_to_magic_type(param.type) in _ADT_MAGIC_TYPES:
                drop = self._adt_drop_function(param.type)
                if drop is not None:
                    worker.call(drop, [value])
        worker.call(self.drop_helpers["magic_callable_release"], [callee])
        worker.call(self.drop_helpers["free"], [entry.args[0]])
        if isinstance(result.type, ir.VoidType):
            worker.ret(ir.Constant(self.i64_type, 0))
        else:
            worker.ret(worker.sext(result, self.i64_type) if result.type != self.i64_type else result)

        cancel = ir.Function(
            self.module, ir.FunctionType(ir.VoidType(), [self.char_ptr_type]), name=f"{name}_cancel"
        )
        cancel.linkage = "internal"
        cleanup = ir.IRBuilder(cancel.append_basic_block("entry"))
        failed_env = cleanup.bitcast(cancel.args[0], layout.as_pointer())
        cancel_context = replace(
            parent, builder=cleanup, func=cancel,
            symbol_table={}, symbol_types={}, instance_classes={}, var_annotations={},
            list_element_types={}, list_element_classes={}, list_type_annotations={},
            fn_type_annotations={}, var_moved=set(), str_heap_owned={}, borrow_params=set(),
            borrow_locals=set(), scope_owned=[],
        )
        self.context = cancel_context
        try:
            for index, param in reversed(list(enumerate(fn_type.params, start=1))):
                formal = f"arg{index}"
                ann = param.type
                cancel_context.symbol_table[formal] = self._env_field(cleanup, failed_env, index)
                cancel_context.symbol_types[formal] = self._annotation_to_magic_type(ann)
                self._record_var_annotation(formal, ann)
                if isinstance(ann, ListType):
                    self._record_list_type_annotation(formal, ann)
                elif isinstance(ann, TypeParam) and ann.name in self.class_defs:
                    cancel_context.instance_classes[formal] = ann.name
                cancel_context.str_heap_owned[formal] = True
                self._emit_drop_local(formal)
        finally:
            self.context = parent
        cleanup.call(
            self.drop_helpers["magic_callable_release"],
            [cleanup.load(self._env_field(cleanup, failed_env, 0))],
        )
        cleanup.call(self.drop_helpers["free"], [cancel.args[0]])
        cleanup.ret_void()

        sendable = self._callable_slot(builder, callable_value, 4)
        for value, param in zip(values[1:], fn_type.params, strict=True):
            if isinstance(param.type, FnType):
                sendable = builder.and_(sendable, self._callable_slot(builder, value, 4))
        entry_ptr = builder.select(
            sendable, entry.bitcast(self.char_ptr_type), ir.Constant(self.char_ptr_type, None)
        )
        handle = builder.call(
            self.runtime["__thread_spawn_env"],
            [entry_ptr, raw, cancel.bitcast(self.char_ptr_type)],
            name="spawn_handle",
        )
        with builder.if_then(builder.not_(sendable)):
            self._emit_raise_call(
                ir.Constant(self.int_type, 1), self._class_type_id_constant("ValueError"),
                self._emit_string_literal("spawn environment is not Send"),
            )
        return self._emit_join_handle_new(handle)

    def _register_parallel_spawn(self, var_name: str) -> None:
        assert self.context is not None
        if not self.context.parallel_handle_scopes:
            return
        self.context.parallel_handle_scopes[-1].append(var_name)

    def _mark_handle_joined(self, var_name: str) -> None:
        assert self.context is not None
        if self.context.joined_handles is not None:
            self.context.joined_handles.add(var_name)

    def _emit_join_var(self, var_name: str) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        if var_name not in self.context.symbol_table:
            raise MagicCompileError(f"undefined JoinHandle variable: {var_name}")
        obj_ptr = builder.load(
            self.context.symbol_table[var_name],
            name=f"{var_name}_join_obj",
        )
        self._mark_handle_joined(var_name)
        return self._emit_join_obj(obj_ptr)

    def _emit_join_obj(self, obj_ptr: ir.Value) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        handle_ptr = self._env_field(builder, obj_ptr, self._struct_field_index("JoinHandle", "handle"))
        status_ptr = self._env_field(builder, obj_ptr, self._struct_field_index("JoinHandle", JOIN_STATUS))
        handle_val = builder.load(handle_ptr, name="join_handle_value")
        builder.store(ir.Constant(self.i64_type, 0), handle_ptr)
        join_result = builder.call(
            self.runtime["__thread_join_checked"],
            [handle_val, status_ptr],
            name="thread_join_result",
        )
        return builder.trunc(join_result, self.int_type, name="join_result_i32")

    def _emit_parallel_block(self, stmt: ParallelBlock) -> None:
        assert self.context is not None
        scope_base = len(self.context.scope_owned) if self.context.scope_owned is not None else 0
        self.context.parallel_handle_scopes.append([])
        for body_stmt in stmt.body:
            self._emit_stmt(body_stmt)
            if self._block_is_terminated():
                break
        pending = self.context.parallel_handle_scopes.pop()
        if self._block_is_terminated():
            return
        joined = self.context.joined_handles or set()
        for handle_name in reversed(pending):
            if handle_name in joined:
                continue
            self._emit_join_var(handle_name)
            joined.add(handle_name)
        self._emit_block_scope_end(scope_base)

    def _emit_par_for(self, stmt: ParFor) -> None:
        assert self.context is not None
        builder = self.context.builder
        if len(stmt.body) != 1 or not isinstance(stmt.body[0], Assign):
            raise MagicCompileError("par for MVP requires acc = acc + <expr>")
        assign = stmt.body[0]
        if not isinstance(assign.value, BinOp) or assign.value.op != "+":
            raise MagicCompileError("par for body must be acc = acc + <expr>")
        map_fn_ptr: ir.Value
        right = assign.value.right
        if isinstance(right, Name) and right.id == stmt.target:
            map_fn_ptr = ir.Constant(self.char_ptr_type, None)
        elif isinstance(right, Call) and len(right.args) == 1 and isinstance(right.args[0], Name):
            if right.args[0].id != stmt.target:
                raise MagicCompileError("par for map call must use loop variable")
            func_key = self._function_key_for_name(right.func)
            if func_key is None:
                raise MagicCompileError(f"undefined function in par for: {right.func}")
            map_fn_ptr = self._emit_function_address(func_key)
        else:
            raise MagicCompileError("par for map expression not supported in MVP")
        list_val = self._emit_expr(stmt.iter_expr)
        list_ptr = builder.bitcast(list_val, self.char_ptr_type, name="par_list_ptr")
        num_threads = ir.Constant(self.int_type, 4)
        partial_sum = builder.call(
            self.runtime["__par_for_sum_i32"],
            [list_ptr, map_fn_ptr, num_threads],
            name="par_sum",
        )
        if assign.name not in self.context.symbol_table:
            raise MagicCompileError(f"undefined par for accumulator: {assign.name}")
        acc_ptr = self.context.symbol_table[assign.name]
        acc_val = builder.trunc(partial_sum, self.int_type, name="par_sum_i32")
        builder.store(acc_val, acc_ptr)

    def _emit_raise(self, stmt: Raise) -> None:
        assert self.context is not None
        code = ir.Constant(self.int_type, 1)
        type_id = ir.Constant(self.int_type, 0)
        message: ir.Value | None = None
        if stmt.value is None:
            pass
        elif isinstance(stmt.value, Call):
            kind, target = self._resolve_callable(stmt.value.func)
            if kind == "class":
                type_id = self._class_type_id_constant(target)
                if stmt.value.args:
                    arg_val = self._emit_expr(stmt.value.args[0])
                    if isinstance(arg_val.type, ir.PointerType) and arg_val.type.pointee == self.char_type:
                        message = arg_val
                        code = ir.Constant(self.int_type, 1)
                    else:
                        code = arg_val
            else:
                code = self._emit_expr(stmt.value)
        elif isinstance(stmt.value, Name) and self._is_class_name(stmt.value.id):
            type_id = self._class_type_id_constant(stmt.value.id)
        elif isinstance(stmt.value, Constant) and isinstance(stmt.value.value, str):
            message = self._emit_expr(stmt.value)
            type_id = self._class_type_id_constant("ValueError")
        else:
            code = self._emit_expr(stmt.value)
        self._emit_raise_call(code, type_id, message)

    def _emit_try(self, stmt: Try) -> None:
        assert self.context is not None
        builder = self.context.builder
        if not stmt.handlers:
            raise MagicCompileError("try statement requires at least one except clause")

        builder.call(self.exception_helpers["magic_clear_error"], [])

        merge_block = self.context.func.append_basic_block("try.merge")
        finally_block = (
            self.context.func.append_basic_block("try.finally")
            if stmt.finalbody
            else None
        )
        post_handler_target = finally_block or merge_block
        return_ir_type = self._current_return_ir_type()
        return_slot = None
        has_return_slot = None
        if finally_block is not None:
            if not isinstance(return_ir_type, ir.VoidType):
                return_slot = builder.alloca(return_ir_type, name="try.ret")
            has_return_slot = builder.alloca(self.bool_type, name="try.has_ret")
            builder.store(ir.Constant(self.bool_type, 0), has_return_slot)

        handler_entries = [
            self.context.func.append_basic_block(f"try.handler{i}.entry")
            for i in range(len(stmt.handlers))
        ]
        handler_bodies = [
            self.context.func.append_basic_block(f"try.handler{i}.body")
            for i in range(len(stmt.handlers))
        ]
        no_match_block = (
            self.context.func.append_basic_block("try.no_match")
            if any(handler.exc_type is not None for handler in stmt.handlers)
            else post_handler_target
        )

        saved_except_target = self.context.except_target
        saved_finally_target = self.context.finally_target
        saved_return_slot = self.context.return_slot
        saved_has_return_slot = self.context.has_return_slot
        saved_in_finally = self.context.in_finally
        saved_unwind_drop_base = self.context.unwind_drop_base

        self.context.except_target = handler_entries[0]
        self.context.finally_target = finally_block
        self.context.return_slot = return_slot
        self.context.has_return_slot = has_return_slot

        try_block = self.context.func.append_basic_block("try.body")
        builder.branch(try_block)
        builder.position_at_end(try_block)
        try_scope_base = len(self.context.scope_owned or [])
        self.context.unwind_drop_base = try_scope_base
        for body_stmt in stmt.body:
            self._emit_stmt(body_stmt)
            if self._block_is_terminated():
                break
            self._emit_error_check(handler_entries[0])
        if not self._block_is_terminated():
            err_val = builder.call(self.exception_helpers["magic_get_error"], [], name="try_err")
            has_err = builder.icmp_signed(
                "!=",
                err_val,
                ir.Constant(self.int_type, 0),
                name="try_has_err",
            )
            builder.cbranch(has_err, handler_entries[0], post_handler_target)

        for index, handler in enumerate(stmt.handlers):
            next_target = (
                handler_entries[index + 1]
                if index + 1 < len(handler_entries)
                else no_match_block
            )
            builder.position_at_end(handler_entries[index])
            if index == 0:
                base = self.context.unwind_drop_base
                if base is not None:
                    self._emit_drop_scope(since=base)
                    self.context.unwind_drop_base = None
                after_unwind_moves = set(self.context.var_moved)
            if handler.exc_type is None:
                err_val = builder.call(self.exception_helpers["magic_get_error"], [], name="bare_err")
                has_err = builder.icmp_signed(
                    "!=",
                    err_val,
                    ir.Constant(self.int_type, 0),
                    name="bare_has_err",
                )
                builder.cbranch(has_err, handler_bodies[index], next_target)
            else:
                err_type = builder.call(
                    self.exception_helpers["magic_get_error_type"],
                    [],
                    name=f"handler{index}_type",
                )
                matching_ids = self._handler_matching_type_ids(handler.exc_type)
                self._emit_type_id_match(
                    err_type,
                    matching_ids,
                    handler_bodies[index],
                    next_target,
                )

            builder.position_at_end(handler_bodies[index])
            self.context.var_moved = set(after_unwind_moves)
            self.context.except_target = saved_except_target
            err_code = builder.call(
                self.exception_helpers["magic_get_error"],
                [],
                name=f"handler{index}_code",
            )
            err_msg = builder.call(
                self.exception_helpers["magic_get_error_message"],
                [],
                name=f"handler{index}_msg",
            )
            builder.call(self.exception_helpers["magic_clear_error"], [])
            handler_scope_base = len(self.context.scope_owned or [])
            if handler.name is not None:
                self._emit_except_binding(handler.name, err_code, err_msg)
            for handler_stmt in handler.body:
                self._emit_stmt(handler_stmt)
            if not self._block_is_terminated():
                self._emit_drop_scope(since=handler_scope_base)
                builder.branch(post_handler_target)

        if no_match_block is not post_handler_target:
            builder.position_at_end(no_match_block)
            if not self._block_is_terminated():
                builder.branch(post_handler_target)

        if finally_block is not None:
            builder.position_at_end(finally_block)
            self.context.in_finally = True
            self.context.except_target = saved_except_target
            finally_scope_base = len(self.context.scope_owned or [])
            for final_stmt in stmt.finalbody:
                self._emit_stmt(final_stmt)
            self.context.in_finally = saved_in_finally
            if not self._block_is_terminated():
                if has_return_slot is not None:
                    has_ret = builder.load(has_return_slot, name="try.did_ret")
                    should_return = builder.icmp_signed(
                        "!=",
                        has_ret,
                        ir.Constant(self.bool_type, 0),
                        name="try_should_ret",
                    )
                    ret_block = self.context.func.append_basic_block("try.finally.ret")
                    cont_block = self.context.func.append_basic_block("try.finally.cont")
                    builder.cbranch(should_return, ret_block, cont_block)
                    builder.position_at_end(ret_block)
                    self._emit_drop_scope(since=finally_scope_base)
                    self._emit_drop_scope()
                    if return_slot is not None:
                        ret_val = builder.load(return_slot, name="try.ret_val")
                        self._guard_return_against_error(ret_val)
                    else:
                        builder.ret_void()
                    builder.position_at_end(cont_block)
                self._emit_drop_scope(since=finally_scope_base)
                builder.branch(merge_block)

        builder.position_at_end(merge_block)
        self.context.except_target = saved_except_target
        self.context.finally_target = saved_finally_target
        self.context.return_slot = saved_return_slot
        self.context.has_return_slot = saved_has_return_slot
        self.context.unwind_drop_base = saved_unwind_drop_base

    def _struct_size_bytes(self, struct_type: ir.LiteralStructType) -> int:
        return struct_abi_size(struct_type)

    def _sizeof(self, ir_type: ir.Type) -> ir.Constant:
        # LLVM computes padding/alignment for the selected target, including
        # aggregate-valued captures, rather than assuming host pointer sizes.
        sentinel = ir.Constant(ir_type.as_pointer(), None)
        return sentinel.gep([ir.Constant(self.int_type, 1)]).ptrtoint(self.int_type)

    def _emit_except_binding(
        self,
        name: str,
        err_code: ir.Value,
        err_msg: ir.Value,
    ) -> None:
        assert self.context is not None
        builder = self.context.builder
        struct_type = self.class_structs["ActiveError"]
        size = ir.Constant(self.int_type, self._struct_size_bytes(struct_type))
        raw_ptr = builder.call(self.runtime["malloc"], [size], name=f"{name}_raw")
        active_error = builder.bitcast(raw_ptr, struct_type.as_pointer(), name=f"{name}_obj")
        self._emit_store_obj_type_id(active_error, "ActiveError")
        message_ptr = builder.gep(
            active_error,
            [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, OBJ_TYPE_ID_FIELD + 1)],
            name=f"{name}_message_ptr",
        )
        code_ptr = builder.gep(
            active_error,
            [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, OBJ_TYPE_ID_FIELD + 2)],
            name=f"{name}_code_ptr",
        )
        builder.store(err_code, code_ptr)
        null_ptr = ir.Constant(self.char_ptr_type, None)
        has_msg = builder.icmp_signed("!=", err_msg, null_ptr, name=f"{name}_has_msg")
        msg_ok = self.context.func.append_basic_block(f"{name}_msg_copy")
        msg_empty = self.context.func.append_basic_block(f"{name}_msg_empty")
        msg_done = self.context.func.append_basic_block(f"{name}_msg_done")
        builder.cbranch(has_msg, msg_ok, msg_empty)
        builder.position_at_end(msg_ok)
        safe_msg = self._coalesce_str_ptr(err_msg, f"{name}_safe_msg")
        msg_len = builder.call(self.runtime["strlen"], [safe_msg], name=f"{name}_msg_len")
        buf_size = builder.add(msg_len, ir.Constant(self.int_type, 1), name=f"{name}_buf_size")
        raw_msg = builder.call(self.runtime["malloc"], [buf_size], name=f"{name}_msg_raw")
        heap_msg = builder.bitcast(raw_msg, self.char_ptr_type, name=f"{name}_heap_msg")
        builder.call(self.runtime["strcpy"], [heap_msg, safe_msg])
        builder.store(heap_msg, message_ptr)
        builder.branch(msg_done)
        builder.position_at_end(msg_empty)
        builder.store(self._empty_str_ptr(f"{name}_empty_msg"), message_ptr)
        builder.branch(msg_done)
        builder.position_at_end(msg_done)
        obj_slot = self._alloca_var(struct_type.as_pointer(), name=f"{name}_ptr")
        builder.store(active_error, obj_slot)
        self.context.symbol_table[name] = obj_slot
        self.context.symbol_types[name] = MagicType.CLASS
        self.context.instance_classes[name] = "ActiveError"
        self._record_local(name, MagicType.CLASS)
        if self.context.str_heap_owned is not None:
            self.context.str_heap_owned[f"{name}.__message"] = True

    def _emit_type_id_match(
        self,
        err_type: ir.Value,
        matching_ids: list[int],
        on_match: ir.Block,
        on_fail: ir.Block,
    ) -> None:
        assert self.context is not None
        builder = self.context.builder
        if not matching_ids:
            builder.branch(on_fail)
            return
        if len(matching_ids) == 1:
            matches = builder.icmp_signed(
                "==",
                err_type,
                ir.Constant(self.int_type, matching_ids[0]),
                name=f"type_match_{matching_ids[0]}",
            )
            builder.cbranch(matches, on_match, on_fail)
            return
        check_blocks = [
            self.context.func.append_basic_block(f"try.typecheck{i}") for i in range(len(matching_ids))
        ]
        builder.branch(check_blocks[0])
        for index, type_id in enumerate(matching_ids):
            builder.position_at_end(check_blocks[index])
            matches = builder.icmp_signed(
                "==",
                err_type,
                ir.Constant(self.int_type, type_id),
                name=f"type_match_{type_id}",
            )
            if index + 1 < len(matching_ids):
                builder.cbranch(matches, on_match, check_blocks[index + 1])
            else:
                builder.cbranch(matches, on_match, on_fail)

    def _guard_return_against_error(self, value: ir.Value) -> None:
        assert self.context is not None
        builder = self.context.builder
        if self.context.except_target is not None:
            err_val = builder.call(self.exception_helpers["magic_get_error"], [], name="ret_err")
            has_err = builder.icmp_signed(
                "!=",
                err_val,
                ir.Constant(self.int_type, 0),
                name="ret_has_err",
            )
            ok_block = self.context.func.append_basic_block("return.ok")
            builder.cbranch(has_err, self.context.except_target, ok_block)
            builder.position_at_end(ok_block)
        builder.ret(value)

    def _emit_error_check(self, handler_block: ir.Block) -> None:
        assert self.context is not None
        builder = self.context.builder
        err_val = builder.call(self.exception_helpers["magic_get_error"], [], name="pending_err")
        has_err = builder.icmp_signed(
            "!=",
            err_val,
            ir.Constant(self.int_type, 0),
            name="pending_has_err",
        )
        merge_block = self.context.func.append_basic_block("try.nothrow")
        builder.cbranch(has_err, handler_block, merge_block)
        builder.position_at_end(merge_block)

    def _emit_print(self, stmt: Print) -> None:
        assert self.context is not None
        builder = self.context.builder
        printf = self.runtime["printf"]
        value = self._emit_expr(stmt.value)
        expr_type = self._expr_magic_type(stmt.value)
        if expr_type == MagicType.TYPE:
            name_ptr = self._emit_type_name_ptr(value)
            fmt_global = self.runtime["print_str_fmt"]
            fmt_ptr = builder.gep(
                fmt_global,
                [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, 0)],
                inbounds=True,
                name="type_fmt_ptr",
            )
            builder.call(printf, [fmt_ptr, name_ptr])
            return
        if isinstance(value.type, ir.PointerType) and value.type.pointee == self.char_type:
            value = self._coalesce_str_ptr(value, "print_str")
        if isinstance(value.type, ir.PointerType) and value.type.pointee == self.char_type:
            fmt_global = self.runtime["print_str_fmt"]
        else:
            value, fmt_global = self._printf_arg_and_fmt(value, expr_type)
        fmt_ptr = builder.gep(
            fmt_global,
            [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, 0)],
            inbounds=True,
            name="fmt_ptr",
        )
        builder.call(printf, [fmt_ptr, value])

    def _emit_string_literal(self, value: str) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        encoded = (value + "\0").encode("utf-8")
        str_type = ir.ArrayType(self.char_type, len(encoded))
        self.string_counter += 1
        global_name = f"magic.str.{self.string_counter}"
        global_var = ir.GlobalVariable(self.module, str_type, name=global_name)
        global_var.linkage = "private"
        global_var.global_constant = True
        global_var.initializer = ir.Constant(str_type, bytearray(encoded))
        return builder.gep(
            global_var,
            [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, 0)],
            inbounds=True,
            name="str_ptr",
        )

    def _emit_strcat(self, left: ir.Value, right: ir.Value) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        left = self._coalesce_str_ptr(left, "concat_left")
        right = self._coalesce_str_ptr(right, "concat_right")
        left_len = builder.call(self.runtime["strlen"], [left], name="left_len")
        right_len = builder.call(self.runtime["strlen"], [right], name="right_len")
        left_len_i64 = builder.sext(left_len, self.i64_type, name="left_len_i64")
        right_len_i64 = builder.sext(right_len, self.i64_type, name="right_len_i64")
        total_len_i64 = builder.add(left_len_i64, right_len_i64, name="total_len_i64")
        buf_size_i64 = builder.add(total_len_i64, ir.Constant(self.i64_type, 1), name="buf_size_i64")
        max_i64 = ir.Constant(self.i64_type, MAX_ALLOC_BYTES)
        overflow = builder.icmp_unsigned(">", buf_size_i64, max_i64, name="concat_overflow")
        ok_block = self.context.func.append_basic_block("concat.ok")
        raise_block = self.context.func.append_basic_block("concat.raise")
        end_block = self.context.func.append_basic_block("concat.end")
        builder.cbranch(overflow, raise_block, ok_block)
        builder.position_at_end(raise_block)
        self._emit_raise_call(ir.Constant(self.int_type, 1), self._memory_error_type_id())
        fallback = self._empty_str_ptr("concat_fallback")
        if self.context.except_target is None:
            builder.branch(end_block)
        builder.position_at_end(ok_block)
        buf_size = builder.trunc(buf_size_i64, self.int_type, name="buf_size")
        raw_ptr = builder.call(self.runtime["malloc"], [buf_size], name="concat_raw")
        result = builder.bitcast(raw_ptr, self.char_ptr_type, name="concat_ptr")
        builder.call(self.runtime["strcpy"], [result, left])
        dest = builder.gep(result, [left_len], inbounds=False, name="concat_dest")
        builder.call(self.runtime["strcpy"], [dest, right])
        if self.context.except_target is None:
            builder.branch(end_block)
            builder.position_at_end(end_block)
            phi = builder.phi(self.char_ptr_type, name="concat_phi")
            phi.add_incoming(fallback, raise_block)
            phi.add_incoming(result, ok_block)
            return phi
        return result

    def _emit_guarded_value(
        self,
        label: str,
        bad: ir.Value,
        exception_class: str,
        compute,
        result_type: ir.Type,
    ) -> ir.Value:
        """Raise ``exception_class`` when ``bad`` holds, otherwise return ``compute()``.

        Mirrors the existing division-by-zero shape: a raise block, an ok block,
        and a merge that phis in a dummy value for the raising path when there is
        no enclosing handler to jump to.
        """
        assert self.context is not None
        builder = self.context.builder
        ok_block = self.context.func.append_basic_block(f"{label}.ok")
        raise_block = self.context.func.append_basic_block(f"{label}.raise")
        end_block = self.context.func.append_basic_block(f"{label}.end")
        builder.cbranch(bad, raise_block, ok_block)

        builder.position_at_end(raise_block)
        self._emit_raise_call(
            ir.Constant(self.int_type, 1), self._class_type_id_constant(exception_class)
        )
        if self.context.except_target is None:
            builder.branch(end_block)

        builder.position_at_end(ok_block)
        value = compute()
        ok_exit = builder.basic_block
        builder.branch(end_block)
        builder.position_at_end(end_block)
        if self.context.except_target is None:
            phi = builder.phi(result_type, name=f"{label}phi")
            zero_value = (
                ir.Constant(result_type, None)
                if isinstance(result_type, ir.PointerType)
                else ir.Constant(result_type, 0)
            )
            phi.add_incoming(zero_value, raise_block)
            phi.add_incoming(value, ok_exit)
            return phi
        return value

    def _emit_checked_divide(
        self, op: str, left: ir.Value, right: ir.Value, op_info
    ) -> ir.Value:
        """Emit `/`, `//` or `%` for integers, guarding against a zero divisor."""
        assert self.context is not None
        builder = self.context.builder
        unsigned = op_info is not None and not op_info.is_signed
        zero = ir.Constant(left.type, 0)
        icmp = builder.icmp_unsigned if unsigned else builder.icmp_signed
        is_zero = icmp("==", right, zero, name="divzero")
        label = {"/": "div", "//": "floordiv", "%": "mod"}[op]

        def compute() -> ir.Value:
            if op == "/":
                return (
                    builder.udiv(left, right, name="divtmp")
                    if unsigned
                    else builder.sdiv(left, right, name="divtmp")
                )
            if op == "%":
                if unsigned:
                    return builder.urem(left, right, name="remtmp")
                # srem takes the sign of the dividend (C semantics), but `//`
                # floors, and the two must satisfy `(a // b) * b + a % b == a`.
                # Add the divisor back when the raw remainder disagrees in sign.
                remainder = builder.srem(left, right, name="mod_trunc")
                rem_nonzero = builder.icmp_signed("!=", remainder, zero, name="mod_rem_nz")
                rem_neg = builder.icmp_signed("<", remainder, zero, name="mod_rneg")
                div_neg = builder.icmp_signed("<", right, zero, name="mod_dneg")
                signs_differ = builder.xor(rem_neg, div_neg, name="mod_signs")
                adjust = builder.and_(rem_nonzero, signs_differ, name="mod_adjust")
                shifted = builder.add(remainder, right, name="mod_plus_div")
                return builder.select(adjust, shifted, remainder, name="remtmp")
            if unsigned:
                # Unsigned operands can never disagree in sign, so truncation and
                # flooring coincide.
                return builder.udiv(left, right, name="floordivtmp")
            # sdiv truncates toward zero; Python's // floors. When the remainder
            # is non-zero and the operands have opposite signs the quotient is one
            # too large, so subtract one.
            quotient = builder.sdiv(left, right, name="fdiv_trunc")
            remainder = builder.srem(left, right, name="fdiv_rem")
            rem_nonzero = builder.icmp_signed("!=", remainder, zero, name="fdiv_rem_nz")
            left_neg = builder.icmp_signed("<", left, zero, name="fdiv_lneg")
            right_neg = builder.icmp_signed("<", right, zero, name="fdiv_rneg")
            signs_differ = builder.xor(left_neg, right_neg, name="fdiv_signs")
            adjust = builder.and_(rem_nonzero, signs_differ, name="fdiv_adjust")
            adjusted = builder.sub(
                quotient, ir.Constant(left.type, 1), name="fdiv_minus1"
            )
            return builder.select(adjust, adjusted, quotient, name="floordivtmp")

        return self._emit_guarded_value(
            label, is_zero, "ZeroDivisionError", compute, left.type
        )

    def _emit_checked_shift(
        self, op: str, left: ir.Value, right: ir.Value, op_info
    ) -> ir.Value:
        """Emit `<<` / `>>`, rejecting shift counts that would be undefined."""
        assert self.context is not None
        builder = self.context.builder
        unsigned = op_info is not None and not op_info.is_signed
        width = left.type.width
        zero = ir.Constant(right.type, 0)
        limit = ir.Constant(right.type, width)
        too_large = builder.icmp_unsigned(">=", right, limit, name="shift_wide")
        if unsigned:
            invalid = too_large
        else:
            negative = builder.icmp_signed("<", right, zero, name="shift_neg")
            invalid = builder.or_(negative, too_large, name="shift_bad")

        def compute() -> ir.Value:
            if op == "<<":
                return builder.shl(left, right, name="shltmp")
            # Arithmetic shift for signed operands preserves the sign bit.
            return (
                builder.lshr(left, right, name="shrtmp")
                if unsigned
                else builder.ashr(left, right, name="shrtmp")
            )

        return self._emit_guarded_value(
            "shift", invalid, "ValueError", compute, left.type
        )

    def _emit_int_pow(self, base: ir.Value, exponent: ir.Value) -> ir.Value:
        """Integer exponentiation as an inline repeated-multiply loop.

        Emitted inline rather than as a runtime intrinsic so that no new C symbol
        has to be registered. A negative exponent raises ValueError because the
        result would not be an integer.
        """
        assert self.context is not None
        builder = self.context.builder
        int_type = base.type
        zero = ir.Constant(exponent.type, 0)
        negative = builder.icmp_signed("<", exponent, zero, name="pow_neg")

        def compute() -> ir.Value:
            acc_ptr = self._alloca_var(int_type, name="pow_acc")
            index_ptr = self._alloca_var(exponent.type, name="pow_i")
            builder.store(ir.Constant(int_type, 1), acc_ptr)
            builder.store(zero, index_ptr)
            cond_block = self.context.func.append_basic_block("pow.cond")
            body_block = self.context.func.append_basic_block("pow.body")
            done_block = self.context.func.append_basic_block("pow.done")
            builder.branch(cond_block)

            builder.position_at_end(cond_block)
            index = builder.load(index_ptr, name="pow_i_val")
            builder.cbranch(
                builder.icmp_signed("<", index, exponent, name="pow_more"),
                body_block,
                done_block,
            )

            builder.position_at_end(body_block)
            acc = builder.load(acc_ptr, name="pow_acc_val")
            builder.store(builder.mul(acc, base, name="pow_mul"), acc_ptr)
            builder.store(
                builder.add(index, ir.Constant(exponent.type, 1), name="pow_next"),
                index_ptr,
            )
            builder.branch(cond_block)

            builder.position_at_end(done_block)
            return builder.load(acc_ptr, name="powtmp")

        return self._emit_guarded_value(
            "pow", negative, "ValueError", compute, int_type
        )

    def _emit_float_mod(self, left: ir.Value, right: ir.Value) -> ir.Value:
        """Floating-point `%` with the sign of the divisor, as in Python."""
        assert self.context is not None
        builder = self.context.builder
        zero = ir.Constant(left.type, 0.0)
        remainder = builder.frem(left, right, name="fmod_trunc")
        rem_nonzero = builder.fcmp_ordered("!=", remainder, zero, name="fmod_nz")
        rem_neg = builder.fcmp_ordered("<", remainder, zero, name="fmod_rneg")
        div_neg = builder.fcmp_ordered("<", right, zero, name="fmod_dneg")
        signs_differ = builder.xor(rem_neg, div_neg, name="fmod_signs")
        adjust = builder.and_(rem_nonzero, signs_differ, name="fmod_adjust")
        shifted = builder.fadd(remainder, right, name="fmod_plus_div")
        return builder.select(adjust, shifted, remainder, name="remtmp")

    def _emit_float_pow(
        self, base: ir.Value, exponent: ir.Value, op_type: MagicType
    ) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        pow_fn = self.functions.get("__pow")
        if pow_fn is None:
            raise MagicCompileError("float ** requires the __pow runtime helper")
        base_d = base
        exponent_d = exponent
        if op_type == MagicType.FLOAT32:
            base_d = builder.fpext(base, self.double_type, name="pow_base_d")
            exponent_d = builder.fpext(exponent, self.double_type, name="pow_exp_d")
        result = builder.call(pow_fn, [base_d, exponent_d], name="powtmp")
        if op_type == MagicType.FLOAT32:
            return builder.fptrunc(result, self.float_type, name="pow_f32")
        return result

    def _emit_bool_op(self, expr: BoolOp) -> ir.Value:
        """Short-circuit `and` / `or`: the right operand is only evaluated when needed."""
        assert self.context is not None
        builder = self.context.builder
        left = self._emit_expr(expr.left)
        left_bool = self._condition_to_bool(
            left, self._expr_magic_type(expr.left), name=f"{expr.op}_lhs"
        )
        # Emitting the left operand can itself create blocks (a guarded divide,
        # say), so the phi predecessor is wherever the builder ended up.
        entry_block = builder.basic_block
        rhs_block = self.context.func.append_basic_block(f"{expr.op}.rhs")
        merge_block = self.context.func.append_basic_block(f"{expr.op}.merge")
        if expr.op == "and":
            builder.cbranch(left_bool, rhs_block, merge_block)
            shortcut = ir.Constant(self.bool_type, 0)
        else:
            builder.cbranch(left_bool, merge_block, rhs_block)
            shortcut = ir.Constant(self.bool_type, 1)

        builder.position_at_end(rhs_block)
        right = self._emit_expr(expr.right)
        right_bool = self._condition_to_bool(
            right, self._expr_magic_type(expr.right), name=f"{expr.op}_rhs"
        )
        rhs_exit = builder.basic_block
        terminated = self._block_is_terminated()
        if not terminated:
            builder.branch(merge_block)

        builder.position_at_end(merge_block)
        phi = builder.phi(self.bool_type, name=f"{expr.op}tmp")
        phi.add_incoming(shortcut, entry_block)
        if not terminated:
            phi.add_incoming(right_bool, rhs_exit)
        return phi

    def _emit_if_expr(self, expr: IfExpr) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        cond = self._emit_expr(expr.test)
        cond_bool = self._condition_to_bool(
            cond, self._expr_magic_type(expr.test), name="ifexprcond"
        )
        then_block = self.context.func.append_basic_block("ifexpr.then")
        else_block = self.context.func.append_basic_block("ifexpr.else")
        merge_block = self.context.func.append_basic_block("ifexpr.merge")
        builder.cbranch(cond_bool, then_block, else_block)

        builder.position_at_end(then_block)
        emit = self._emit_owned_callable if self._resolve_fn_type_for_expr(expr) else self._emit_expr
        then_value = emit(expr.body)
        then_exit = builder.basic_block
        then_terminated = self._block_is_terminated()
        if not then_terminated:
            builder.branch(merge_block)

        builder.position_at_end(else_block)
        else_value = emit(expr.orelse)
        else_exit = builder.basic_block
        else_terminated = self._block_is_terminated()
        if not else_terminated:
            builder.branch(merge_block)

        builder.position_at_end(merge_block)
        result_type = then_value.type if not then_terminated else else_value.type
        phi = builder.phi(result_type, name="ifexprtmp")
        if not then_terminated:
            phi.add_incoming(then_value, then_exit)
        if not else_terminated:
            phi.add_incoming(else_value, else_exit)
        return phi

    def _emit_list_comp(self, expr: ListComp) -> ir.Value:
        """Run a comprehension's loop inline and yield the list it filled.

        Expanded here rather than in an early desugaring pass because the
        temporary list needs an element annotation, which only exists after the
        type checker has inferred the element expression's type.
        """
        assert self.context is not None
        if expr.element_type is None:
            raise MagicCompileError(
                "list comprehension element type was not inferred; comprehensions "
                "require type checking",
                line=expr.line,
                col=expr.col,
            )
        self.comprehension_counter += 1
        name = f"__comp{self.comprehension_counter}"
        span = {"line": expr.line, "col": expr.col}
        body: list[Stmt] = [
            ExprStmt(
                expr=Call(
                    func="append",
                    args=[Name(id=name, **span), expr.element],
                    **span,
                ),
                **span,
            )
        ]
        if expr.condition is not None:
            body = [If(test=expr.condition, body=body, orelse=[], **span)]
        self._emit_stmt(
            AnnAssign(
                name=name,
                type=expr.element_type,
                value=ListLiteral(elements=[], **span),
                **span,
            )
        )
        self._emit_stmt(
            For(target=expr.target, iter_expr=expr.iter_expr, body=body, **span)
        )
        # The list escapes into the surrounding expression, so the temporary must
        # not be dropped when this scope ends.
        self._mark_var_moved(name)
        return self.context.builder.load(
            self.context.symbol_table[name], name=f"{name}_val"
        )

    def _emit_slice_bounds(
        self, expr: SliceExpr, length: ir.Value
    ) -> tuple[ir.Value, ir.Value, ir.Value, ir.Value]:
        """Resolve slice bounds against a length, Python style."""
        assert self.context is not None
        builder = self.context.builder
        zero = ir.Constant(self.int_type, 0)
        one = ir.Constant(self.int_type, 1)

        def clamp(value: ir.Value, name: str) -> ir.Value:
            # A negative bound counts back from the end; everything is then
            # clamped into [0, len] the way Python does it.
            wrapped = builder.add(value, length, name=f"{name}_wrap")
            is_negative = builder.icmp_signed("<", value, zero, name=f"{name}_neg")
            value = builder.select(is_negative, wrapped, value, name=f"{name}_unwrapped")
            below = builder.icmp_signed("<", value, zero, name=f"{name}_low")
            value = builder.select(below, zero, value, name=f"{name}_lowclamped")
            above = builder.icmp_signed(">", value, length, name=f"{name}_high")
            return builder.select(above, length, value, name=name)

        lower = (
            zero
            if expr.lower is None
            else clamp(self._emit_expr(expr.lower), "slice_lo")
        )
        upper = (
            length
            if expr.upper is None
            else clamp(self._emit_expr(expr.upper), "slice_hi")
        )
        step = one if expr.step is None else self._emit_expr(expr.step)
        invalid_step = builder.icmp_signed("<", step, one, name="slice_step_bad")
        return lower, upper, step, invalid_step

    def _emit_slice_count(
        self, lower: ir.Value, upper: ir.Value, step: ir.Value
    ) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        zero = ir.Constant(self.int_type, 0)
        one = ir.Constant(self.int_type, 1)
        span = builder.sub(upper, lower, name="slice_span")
        positive = builder.icmp_signed(">", span, zero, name="slice_nonempty")
        # Ceiling division so that a partial final stride still yields an item.
        rounded = builder.add(
            builder.sub(span, one, name="slice_span_m1"), step, name="slice_round"
        )
        raw_count = builder.sdiv(rounded, step, name="slice_count_raw")
        return builder.select(positive, raw_count, zero, name="slice_count")

    def _emit_str_slice(self, expr: SliceExpr, source: ir.Value) -> ir.Value:
        """Copy a byte range of a str into a fresh NUL-terminated buffer.

        Emitted inline rather than as a `__str_slice` runtime call so that no new
        C symbol is needed. Bounds are byte offsets, matching `str.len`.
        """
        assert self.context is not None
        builder = self.context.builder
        int_type = self.int_type
        zero = ir.Constant(int_type, 0)
        one = ir.Constant(int_type, 1)
        safe = self._coalesce_str_ptr(source, "strslice_src")
        length = builder.call(self.runtime["strlen"], [safe], name="strslice_len")
        lower, upper, step, invalid_step = self._emit_slice_bounds(expr, length)

        def compute() -> ir.Value:
            count = self._emit_slice_count(lower, upper, step)
            buffer = builder.bitcast(
                builder.call(
                    self.runtime["malloc"],
                    [builder.add(count, one, name="strslice_size")],
                    name="strslice_raw",
                ),
                self.char_ptr_type,
                name="strslice_buf",
            )
            source_index = self._alloca_var(int_type, name="strslice_src_i")
            dest_index = self._alloca_var(int_type, name="strslice_dst_i")
            builder.store(lower, source_index)
            builder.store(zero, dest_index)

            cond_block = self.context.func.append_basic_block("strslice.cond")
            body_block = self.context.func.append_basic_block("strslice.body")
            done_block = self.context.func.append_basic_block("strslice.done")
            builder.branch(cond_block)

            builder.position_at_end(cond_block)
            current_dest = builder.load(dest_index, name="strslice_dst_val")
            builder.cbranch(
                builder.icmp_signed("<", current_dest, count, name="strslice_more"),
                body_block,
                done_block,
            )

            builder.position_at_end(body_block)
            current_source = builder.load(source_index, name="strslice_src_val")
            current_dest = builder.load(dest_index, name="strslice_dst_val2")
            byte = builder.load(
                builder.gep(safe, [current_source], name="strslice_src_ptr"),
                name="strslice_byte",
            )
            builder.store(
                byte, builder.gep(buffer, [current_dest], name="strslice_dst_ptr")
            )
            builder.store(
                builder.add(current_source, step, name="strslice_src_next"),
                source_index,
            )
            builder.store(
                builder.add(current_dest, one, name="strslice_dst_next"), dest_index
            )
            builder.branch(cond_block)

            builder.position_at_end(done_block)
            builder.store(
                ir.Constant(self.char_type, 0),
                builder.gep(buffer, [count], name="strslice_term_ptr"),
            )
            return buffer

        return self._emit_guarded_value(
            "strslice", invalid_step, "ValueError", compute, self.char_ptr_type
        )

    def _emit_slice(self, expr: SliceExpr) -> ir.Value:
        """Copy a sub-range of a list into a fresh list with an inline loop.

        Emitted inline rather than as a `__list_slice` runtime call so that no new
        C symbol is needed. Elements are moved in their already-encoded form, so
        this works for every element type without knowing which one it is.
        """
        assert self.context is not None
        builder = self.context.builder
        source = self._emit_expr(expr.value)
        if source.type == self.char_ptr_type:
            return self._emit_str_slice(expr, source)
        if not self._is_list_ptr_type(source.type):
            raise MagicCompileError(
                "slicing requires a list or a str", line=expr.line, col=expr.col
            )
        length = builder.call(
            self.list_helpers["__list_len_impl"],  # type: ignore[arg-type]
            [source],
            name="slice_len",
        )
        int_type = self.int_type
        zero = ir.Constant(int_type, 0)
        one = ir.Constant(int_type, 1)
        lower, upper, step, invalid_step = self._emit_slice_bounds(expr, length)

        def compute() -> ir.Value:
            count = self._emit_slice_count(lower, upper, step)

            destination = builder.call(
                self.list_helpers["__list_new"],  # type: ignore[arg-type]
                [count],
                name="slice_new",
            )
            source_index = self._alloca_var(int_type, name="slice_src_i")
            dest_index = self._alloca_var(int_type, name="slice_dst_i")
            builder.store(lower, source_index)
            builder.store(zero, dest_index)

            cond_block = self.context.func.append_basic_block("slice.cond")
            body_block = self.context.func.append_basic_block("slice.body")
            done_block = self.context.func.append_basic_block("slice.done")
            builder.branch(cond_block)

            builder.position_at_end(cond_block)
            current_dest = builder.load(dest_index, name="slice_dst_val")
            builder.cbranch(
                builder.icmp_signed("<", current_dest, count, name="slice_more"),
                body_block,
                done_block,
            )

            builder.position_at_end(body_block)
            current_source = builder.load(source_index, name="slice_src_val")
            current_dest = builder.load(dest_index, name="slice_dst_val2")
            encoded = builder.call(
                self.list_helpers["__list_get"],  # type: ignore[arg-type]
                [source, current_source],
                name="slice_get",
            )
            builder.call(
                self.list_helpers["__list_set"],  # type: ignore[arg-type]
                [destination, current_dest, encoded],
            )
            builder.store(
                builder.add(current_source, step, name="slice_src_next"), source_index
            )
            builder.store(
                builder.add(current_dest, one, name="slice_dst_next"), dest_index
            )
            builder.branch(cond_block)

            builder.position_at_end(done_block)
            return destination

        return self._emit_guarded_value(
            "slice", invalid_step, "ValueError", compute, source.type
        )

    def _emit_formatted_string(self, expr: FormattedString) -> ir.Value:
        """Lower an f-string into a chain of string concatenations.

        This happens in codegen rather than in an early desugaring pass because
        choosing the right value-to-string conversion needs the operand's type,
        which is not known until after type checking.
        """
        if not expr.parts:
            return self._emit_string_literal("")
        result: ir.Value | None = None
        for part in expr.parts:
            if isinstance(part, str):
                rendered = self._emit_string_literal(part)
            else:
                rendered = self._emit_to_str(part)
            result = rendered if result is None else self._emit_strcat(result, rendered)
        assert result is not None
        return result

    def _emit_to_str(self, part: Expr) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        part_type = self._expr_magic_type(part)
        value = self._emit_expr(part)
        if part_type == MagicType.STR:
            return value
        if part_type == MagicType.BOOL:
            # No bool-to-string runtime helper exists, and adding one would mean
            # touching the C sources, so select between two literals instead.
            condition = self._condition_to_bool(value, part_type, name="fstr_bool")
            return builder.select(
                condition,
                self._emit_string_literal("true"),
                self._emit_string_literal("false"),
                name="fstr_boolstr",
            )
        info = numeric_info(part_type)
        if info is None:
            raise MagicCompileError(
                f"cannot interpolate {part_type.value} into an f-string"
            )
        if info.is_float:
            widened = (
                builder.fpext(value, self.double_type, name="fstr_f64")
                if part_type == MagicType.FLOAT32
                else value
            )
            return builder.call(
                self.functions["__float64_to_str"], [widened], name="fstr_float"
            )
        if part_type == MagicType.INT:
            return builder.call(self.functions["__int_to_str"], [value], name="fstr_int")
        widened = self._emit_cast(value, part_type, MagicType.INT64, name="fstr_i64")
        return builder.call(
            self.functions["__int64_to_str"], [widened], name="fstr_int64"
        )

    def _emit_expr(self, expr: Expr) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        if isinstance(expr, Constant):
            if isinstance(expr.value, str):
                return self._emit_string_literal(expr.value)
            if isinstance(expr.value, bool):
                return ir.Constant(self.bool_type, int(expr.value))
            if isinstance(expr.value, float):
                return ir.Constant(self.double_type, expr.value)
            lit_type = infer_int_literal(expr.value)
            return ir.Constant(self._magic_type_to_ir(lit_type), expr.value)
        if isinstance(expr, Name):
            if expr.id in self.module_constants:
                const_global = self.module_constants[expr.id]
                if isinstance(const_global.type, ir.ArrayType):
                    zero = ir.Constant(ir.IntType(32), 0)
                    indices = [zero, zero]
                    return builder.gep(const_global, indices, name=f"{expr.id}_const")
                return builder.load(const_global, name=f"{expr.id}_const")
            if (
                expr.id in self.module_statics
                and expr.id not in self.context.symbol_table
            ):
                static_global = self.module_statics[expr.id]
                if isinstance(static_global.value_type, ir.ArrayType):
                    zero = ir.Constant(ir.IntType(32), 0)
                    return builder.gep(
                        static_global, [zero, zero], name=f"{expr.id}_static"
                    )
                return builder.load(static_global, name=f"{expr.id}_static")
            if expr.id in self.context.symbol_table:
                ptr = self.context.symbol_table[expr.id]
                return builder.load(ptr, name=expr.id)
            func_key = self._function_key_for_name(expr.id)
            if func_key is not None:
                return self._static_callable(self.functions[func_key])
            if self._is_type_value_name(expr.id):
                return self._emit_type_value(expr.id)
            if expr.id in self.context.imported_names:
                mangled = self.context.imported_names[expr.id]
                if mangled in self.class_defs:
                    return self._type_id_constant(self.class_type_ids.get(mangled, 0))
            raise MagicCompileError(f"undefined variable: {expr.id}")
        if isinstance(expr, BinOp):
            if expr.overload is not None:
                return self._emit_expr(expr.overload)
            left = self._emit_expr(expr.left)
            right = self._emit_expr(expr.right)
            if expr.op == "+":
                if (
                    isinstance(left.type, ir.PointerType)
                    and left.type.pointee == self.char_type
                ):
                    self._mark_expr_moved(expr.left)
                    self._mark_expr_moved(expr.right)
                    return self._emit_strcat(left, right)
            op_type = self._expr_magic_type(expr.left)
            if (
                expr.op == "-"
                and op_type == MagicType.INT
                and isinstance(expr.left, Constant)
                and expr.left.value == 0
            ):
                op_type = self._expr_magic_type(expr.right)
            op_info = numeric_info(op_type)
            if op_info is not None and op_info.is_float:
                if expr.op == "+":
                    return builder.fadd(left, right, name="addtmp")
                if expr.op == "-":
                    return builder.fsub(left, right, name="subtmp")
                if expr.op == "*":
                    return builder.fmul(left, right, name="multmp")
                if expr.op == "/":
                    return builder.fdiv(left, right, name="divtmp")
                if expr.op == "%":
                    return self._emit_float_mod(left, right)
                if expr.op == "**":
                    return self._emit_float_pow(left, right, op_type)
            if expr.op == "+":
                return builder.add(left, right, name="addtmp")
            if expr.op == "-":
                return builder.sub(left, right, name="subtmp")
            if expr.op == "*":
                return builder.mul(left, right, name="multmp")
            if expr.op in {"/", "//", "%"}:
                return self._emit_checked_divide(expr.op, left, right, op_info)
            if expr.op == "**":
                return self._emit_int_pow(left, right)
            if expr.op == "&":
                return builder.and_(left, right, name="andtmp")
            if expr.op == "|":
                return builder.or_(left, right, name="ortmp")
            if expr.op == "^":
                return builder.xor(left, right, name="xortmp")
            if expr.op in {"<<", ">>"}:
                return self._emit_checked_shift(expr.op, left, right, op_info)
            raise MagicCompileError(f"unsupported operator: {expr.op}")
        if isinstance(expr, UnaryOp):
            if expr.op == "not":
                operand = self._emit_expr(expr.operand)
                operand_bool = self._condition_to_bool(
                    operand, self._expr_magic_type(expr.operand), name="notcond"
                )
                return builder.xor(
                    operand_bool, ir.Constant(self.bool_type, 1), name="nottmp"
                )
            if expr.op == "~":
                operand = self._emit_expr(expr.operand)
                return builder.xor(
                    operand, ir.Constant(operand.type, -1), name="invtmp"
                )
            raise MagicCompileError(f"unsupported unary operator: {expr.op}")
        if isinstance(expr, BoolOp):
            return self._emit_bool_op(expr)
        if isinstance(expr, IfExpr):
            return self._emit_if_expr(expr)
        if isinstance(expr, FormattedString):
            return self._emit_formatted_string(expr)
        if isinstance(expr, SliceExpr):
            return self._emit_slice(expr)
        if isinstance(expr, ListComp):
            return self._emit_list_comp(expr)
        if isinstance(expr, Compare):
            if expr.overload is not None:
                return self._emit_expr(expr.overload)
            left = self._emit_expr(expr.left)
            right = self._emit_expr(expr.right)
            cmp_type = self._expr_magic_type(expr.left)
            if cmp_type == MagicType.TYPE:
                pred = {"==": "==", "!=": "!="}[expr.op]
                return builder.icmp_signed(pred, left, right, name="type_cmptmp")
            cmp_info = numeric_info(cmp_type)
            if cmp_type == MagicType.BOOL:
                int_pred = {
                    "<": "ult",
                    "<=": "ule",
                    ">": "ugt",
                    ">=": "uge",
                    "==": "==",
                    "!=": "!=",
                }[expr.op]
                return builder.icmp_unsigned(int_pred, left, right, name="cmptmp")
            if cmp_info is not None and cmp_info.is_float:
                float_pred = {
                    "<": "olt",
                    "<=": "ole",
                    ">": "ogt",
                    ">=": "oge",
                    "==": "oeq",
                    "!=": "one",
                }[expr.op]
                return builder.fcmp_ordered(float_pred, left, right, name="cmptmp")
            int_pred = {
                "<": "<",
                "<=": "<=",
                ">": ">",
                ">=": ">=",
                "==": "==",
                "!=": "!=",
            }[expr.op]
            icmp = (
                builder.icmp_unsigned
                if cmp_info is not None and not cmp_info.is_signed
                else builder.icmp_signed
            )
            return icmp(int_pred, left, right, name="cmptmp")
        if isinstance(expr, GenericInstantiate):
            return self._emit_expr(Call(func=expr.name, args=expr.args))
        if isinstance(expr, Call):
            if expr.func in {"Ok", "Err"}:
                return self._emit_adt_value(self._result_annotation_for_call(expr), expr)
            if expr.func in {"Some", "None"}:
                return self._emit_adt_value(self._option_annotation_for_call(expr), expr)
            if isinstance(expr.func, Attribute) and isinstance(expr.func.obj, Name):
                enum_type = enum_type_for_name(
                    self.program.enum_types, self.type_aliases, expr.func.obj.id
                )
                if enum_type is not None:
                    return self._emit_enum_constructor(
                        enum_type, expr.func.attr, expr.args
                    )
            if expr.func == "type":
                if len(expr.args) != 1:
                    raise MagicCompileError("type() expects 1 argument")
                return self._emit_type_of(expr.args[0])
            if expr.func == "isinstance":
                if len(expr.args) != 2:
                    raise MagicCompileError("isinstance() expects 2 arguments")
                return self._emit_isinstance(expr.args[0], expr.args[1])
            if expr.func == "typeid":
                if len(expr.args) != 1:
                    raise MagicCompileError("typeid() expects 1 argument")
                return self._emit_typeid(expr.args[0])
            if is_cast_function(expr.func):
                if len(expr.args) != 1:
                    raise MagicCompileError(f"{expr.func}() expects 1 argument")
                target = cast_target_type(expr.func)
                assert target is not None
                arg_val = self._emit_expr(expr.args[0])
                arg_type = self._expr_magic_type(expr.args[0])
                return self._emit_cast(arg_val, arg_type, target, name=f"{expr.func}_cast")
            if expr.func == "len":
                if len(expr.args) != 1:
                    raise MagicCompileError("len() expects 1 argument")
                arg = self._emit_expr(expr.args[0])
                if self._is_list_ptr_type(arg.type):
                    return builder.call(
                        self.list_helpers["__list_len_impl"],  # type: ignore[arg-type]
                        [arg],
                        name="list_len",
                    )
                return builder.call(self.functions["__strlen"], [arg], name="str_len")
            if expr.func == "append":
                if len(expr.args) != 2:
                    raise MagicCompileError("append() expects 2 arguments")
                list_val = self._emit_expr(expr.args[0])
                elem_type = self._resolve_list_element_type(expr.args[0])
                item = expr.args[1]
                drop_class = self._class_name_for_expr(item) if elem_type == MagicType.CLASS else None
                if drop_class in self.user_drop_classes:
                    value = self._emit_expr_move_out(item)
                    self._clear_transferred_binding(item)
                    list_len = self.list_helpers["__list_len_impl"]
                    previous_len = builder.call(list_len, [list_val])
                else:
                    value = self._emit_owned_callable(item) if elem_type == MagicType.FN else self._emit_expr(item)
                encoded = self._encode_list_element(value, elem_type)
                builder.call(
                    self.list_helpers["__list_append_impl"],  # type: ignore[arg-type]
                    [list_val, encoded],
                )
                if drop_class in self.user_drop_classes:
                    current_len = builder.call(list_len, [list_val])
                    with builder.if_then(builder.icmp_unsigned("==", previous_len, current_len)):
                        builder.call(self.drop_helpers["magic_drop_obj"], [
                            builder.inttoptr(encoded, self.char_ptr_type), self._class_type_id_constant(drop_class),
                        ])
                return ir.Constant(self.int_type, 0)
            if expr.func == "__rc_upgrade":
                if len(expr.args) != 1:
                    raise MagicCompileError("__rc_upgrade() expects 1 argument")
                if not isinstance(expr.args[0], Name):
                    raise MagicCompileError("__rc_upgrade() requires a weak variable")
                weak_name = expr.args[0].id
                payload = self._emit_expr(expr.args[0])
                class_name = self._rc_class_name_for_var(weak_name)
                if class_name is None:
                    raise MagicCompileError("__rc_upgrade() requires a weak variable")
                type_id = self._class_type_id_constant(class_name)
                upgraded = builder.call(
                    self.drop_helpers["magic_weak_upgrade"],
                    [self._as_rc_payload_i8(payload), type_id],
                    name="rc_upgrade",
                )
                struct_type = self.class_structs[class_name]
                return builder.bitcast(upgraded, struct_type.as_pointer(), name="rc_upgraded")
            if (
                expr.func in self.context.symbol_types
                and self.context.symbol_types[expr.func] == MagicType.FN
            ):
                fn_type = self.context.fn_type_annotations.get(expr.func)
                if fn_type is None:
                    raise MagicCompileError(f"undefined fn variable: {expr.func}")
                return self._emit_indirect_call(Name(id=expr.func), fn_type, expr.args)
            kind, target = self._resolve_callable(expr.func)
            if kind == "class":
                return self._emit_class_constructor(Call(func=target, args=expr.args))
            if target == "__arc_obj_ptr":
                if len(expr.args) != 1:
                    raise MagicCompileError("__arc_obj_ptr() expects one argument")
                payload = self._emit_expr(expr.args[0])
                payload_i8 = self._as_rc_payload_i8(payload)
                self._mark_builtin_call_args_moved(target, expr.args)
                return builder.call(
                    self.functions[target],
                    [payload_i8],
                    name="__arc_obj_ptr_call",
                )
            if target == "asyncio__run" and len(expr.args) == 1:
                return self._emit_asyncio_run_inline(expr.args[0])
            args = self._emit_call_args(target, expr.args)
            if target in BUILTIN_FUNCTIONS or target.startswith("__"):
                self._mark_builtin_call_args_moved(target, expr.args)
            else:
                self._mark_call_args_moved(target, expr.args)
            if target in self.foreign_functions:
                return self._emit_foreign_call(target, args)
            return builder.call(self.functions[target], args, name=f"{target}_call")
        if isinstance(expr, Attribute):
            if isinstance(expr.obj, Name):
                enum_type = enum_type_for_name(
                    self.program.enum_types, self.type_aliases, expr.obj.id
                )
                if enum_type is not None:
                    return self._emit_enum_constructor(enum_type, expr.attr, [])
                adt_ann = self.context.var_annotations.get(expr.obj.id)
                if isinstance(adt_ann, (OptionType, ResultType)):
                    return self._emit_adt_field(adt_ann, expr.obj, expr.attr)
            if isinstance(expr.obj, Attribute) and isinstance(expr.obj.obj, Name):
                base_name = expr.obj.obj.id
                if base_name in self.context.instance_classes:
                    class_name = self.context.instance_classes[base_name]
                    mid_field = expr.obj.attr
                    if mid_field in dict(self.class_field_annotations.get(class_name, [])):
                        field_ann = next(
                            ann
                            for name, ann in self.class_field_annotations[class_name]
                            if name == mid_field
                        )
                        if isinstance(field_ann, (OptionType, ResultType)) and expr.attr in {
                            "tag",
                            "value",
                            "error",
                        }:
                            base_ptr = self._emit_object_ptr(expr.obj.obj)
                            field_index = self._struct_field_index(class_name, mid_field)
                            field_ptr = builder.gep(
                                base_ptr,
                                [
                                    ir.Constant(self.int_type, 0),
                                    ir.Constant(self.int_type, field_index),
                                ],
                                name=f"{mid_field}_adt_ptr",
                            )
                            tmp = builder.alloca(field_ptr.type.pointee, name=f"{mid_field}_adt_tmp")
                            builder.store(builder.load(field_ptr), tmp)
                            self.context.symbol_table["__adt_tmp"] = tmp
                            return self._emit_adt_field(
                                field_ann, Name(id="__adt_tmp"), expr.attr
                            )
            obj_ptr = self._emit_object_ptr(expr.obj)
            class_name = self._class_name_for_expr(expr.obj)
            if class_name is None:
                raise MagicCompileError("attribute access requires class instance")
            field_index = self._struct_field_index(class_name, expr.attr)
            field_ptr = builder.gep(
                obj_ptr,
                [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, field_index)],
                name=f"{expr.attr}_ptr",
            )
            return builder.load(field_ptr, name=expr.attr)
        if isinstance(expr, MethodCall):
            if isinstance(expr.obj, Name):
                enum_type = enum_type_for_name(
                    self.program.enum_types, self.type_aliases, expr.obj.id
                )
                if enum_type is not None:
                    return self._emit_enum_constructor(enum_type, expr.method, expr.args)
            if isinstance(expr.obj, Name) and expr.obj.id in self.context.modules:
                module_name = self.context.modules[expr.obj.id]
                class_name = module_symbol_name(module_name, expr.method)
                if class_name in self.class_defs:
                    call = Call(func=class_name, args=expr.args)
                    return self._emit_class_constructor(call)
                func_name = module_symbol_name(module_name, expr.method)
                if func_name == "asyncio__run" and len(expr.args) == 1:
                    return self._emit_asyncio_run_inline(expr.args[0])
                if func_name not in self.functions:
                    raise MagicCompileError(f"undefined function: {module_name}.{expr.method}")
                args = self._emit_call_args(func_name, expr.args)
                self._mark_call_args_moved(func_name, expr.args)
                return builder.call(self.functions[func_name], args, name=f"{func_name}_call")
            class_name = self._class_name_for_expr(expr.obj)
            if class_name is None:
                raise MagicCompileError("method call requires class instance")
            if class_name.startswith("__dyn_"):
                return self._emit_dyn_method_call(class_name, expr)
            if class_name == "JoinHandle" and expr.method == "join":
                if isinstance(expr.obj, Name):
                    return self._emit_join_var(expr.obj.id)
                return self._emit_join_obj(self._emit_object_ptr(expr.obj))
            for field_name, field_ann in self.class_field_annotations.get(class_name, []):
                if field_name == expr.method:
                    resolved = resolve_type_annotation(field_ann, type_aliases=self.type_aliases)
                    if isinstance(resolved, FnType):
                        callee = Attribute(obj=expr.obj, attr=expr.method)
                        return self._emit_indirect_call(callee, resolved, expr.args)
            defining_class = self._resolve_method_class(class_name, expr.method)
            method_key = self._function_key(expr.method, defining_class)
            if method_key not in self.functions:
                raise MagicCompileError(f"undefined method: {class_name}.{expr.method}")
            obj_ptr = self._emit_object_ptr(expr.obj)
            args = [obj_ptr] + self._emit_call_args(method_key, expr.args, skip_self=True)
            self._mark_call_args_moved(
                method_key,
                expr.args,
                params=self.function_params.get(method_key, [])[1:],
            )
            return builder.call(self.functions[method_key], args, name=f"{method_key}_call")
        if isinstance(expr, CallExpr):
            fn_type = self._resolve_fn_type_for_expr(expr.callee)
            if fn_type is None:
                raise MagicCompileError("indirect call requires fn(...) type")
            return self._emit_indirect_call(expr.callee, fn_type, expr.args)
        if isinstance(expr, ListLiteral):
            return self._emit_list_literal(expr)
        if isinstance(expr, Subscript):
            if expr.overload is not None:
                return self._emit_expr(expr.overload)
            list_val = self._emit_expr(expr.value)
            index = self._emit_expr(expr.index)
            elem_type = self._resolve_list_element_type(expr.value)
            encoded = builder.call(
                self.list_helpers["__list_get"],  # type: ignore[arg-type]
                [list_val, index],
                name="list_get",
            )
            obj = self._decode_list_element(encoded, elem_type)
            class_name = self._list_element_class_for_expr(expr.value)
            if elem_type == MagicType.CLASS and class_name is not None:
                return builder.bitcast(
                    obj,
                    self.class_structs[class_name].as_pointer(),
                    name="list_elem_obj",
                )
            if elem_type == MagicType.FN:
                return builder.inttoptr(obj, self.char_ptr_type, name="list_elem_fn")
            return obj
        if isinstance(expr, SpawnExpr):
            return self._emit_spawn_expr(expr)
        if isinstance(expr, LambdaExpr):
            return self._emit_lambda(expr)
        if isinstance(expr, SuperCall):
            if self.context.class_name is None:
                raise MagicCompileError("super() outside of class method")
            if expr.method is None:
                raise MagicCompileError("super() must be followed by a method call")
            parent_class = self._resolve_super_method_class(self.context.class_name, expr.method)
            method_key = self._function_key(expr.method, parent_class)
            if method_key not in self.functions:
                raise MagicCompileError(f"undefined method: {parent_class}.{expr.method}")
            if "self" not in self.context.symbol_table:
                raise MagicCompileError("super() requires self")
            self_ptr = self._emit_object_ptr(Name(id="self"))
            parent_struct = self.class_structs[parent_class]
            if self.context.class_name is not None:
                current_struct = self.class_structs[self.context.class_name]
                if current_struct != parent_struct:
                    self_ptr = builder.bitcast(
                        self_ptr,
                        parent_struct.as_pointer(),
                        name="super_self",
                    )
            args = [self_ptr] + [self._emit_expr(arg) for arg in expr.args]
            self._mark_call_args_moved(method_key, expr.args, params=self.function_params.get(method_key, [])[1:])
            return builder.call(self.functions[method_key], args, name=f"{method_key}_call")
        if isinstance(expr, TupleExpr):
            element_types = [self._expr_magic_type(element) for element in expr.elements]
            from magic.types import TupleType as TupleTypeNode

            annotation = TupleTypeNode(
                elements=tuple(
                    self._magic_type_to_annotation(magic_type)
                    for magic_type in element_types
                )
            )
            return self._emit_tuple_value(annotation, expr)
        raise MagicCompileError(f"unsupported expression: {type(expr).__name__}")

    def _emit_list_literal(self, expr: ListLiteral) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        count = ir.Constant(self.int_type, len(expr.elements))
        list_ptr = builder.call(
            self.list_helpers["__list_new"],  # type: ignore[arg-type]
            [count],
            name="list_new",
        )
        for index, element in enumerate(expr.elements):
            elem_type = self._resolve_list_element_type(expr)
            if elem_type == MagicType.FN:
                value = self._emit_owned_callable(element)
            elif elem_type == MagicType.CLASS and self._class_name_for_expr(element) in self.user_drop_classes:
                value = self._emit_expr_move_out(element)
                self._clear_transferred_binding(element)
            elif self._copy_class_name(element) is not None:
                value = self._emit_copy_object(self._emit_expr(element))
            else:
                value = self._emit_expr(element)
            encoded = self._encode_list_element(value, elem_type)
            builder.call(
                self.list_helpers["__list_set"],  # type: ignore[arg-type]
                [list_ptr, ir.Constant(self.int_type, index), encoded],
            )
        return list_ptr

    def _emit_init_callable_fields(self, obj: ir.Value, class_name: str) -> None:
        assert self.context is not None
        builder = self.context.builder
        for field, ann in self.class_field_annotations[class_name]:
            resolved = resolve_type_annotation(ann, type_aliases=self.type_aliases)
            if isinstance(resolved, FnType):
                ptr = self._env_field(builder, obj, self._struct_field_index(class_name, field))
                builder.store(ir.Constant(ptr.type.pointee, None), ptr)

    def _emit_class_constructor(self, expr: Call) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        class_name = expr.func
        struct_type = self.class_structs[class_name]
        size = self._sizeof(struct_type)
        raw_ptr = builder.call(self.runtime["malloc"], [size], name=f"{class_name}_raw")
        obj_ptr = builder.bitcast(raw_ptr, struct_type.as_pointer(), name=f"{class_name}_obj")
        self._emit_init_callable_fields(obj_ptr, class_name)

        init_class = self._resolve_init_class(class_name)
        init_key = self._function_key("__init__", init_class)
        if init_key not in self.functions:
            raise MagicCompileError(f"class {class_name} has no __init__")
        init_args = [obj_ptr] + self._emit_call_args(init_key, expr.args, skip_self=True)
        builder.call(self.functions[init_key], init_args)
        self._emit_store_obj_type_id(obj_ptr, class_name)
        init_params = self.function_params.get(init_key, [])
        self._mark_call_args_moved(
            init_key,
            expr.args,
            params=init_params[1:] if init_params and init_params[0][0] == "self" else init_params,
        )
        return obj_ptr

    def _emit_object_ptr(self, expr: Expr) -> ir.Value:
        assert self.context is not None
        builder = self.context.builder
        if isinstance(expr, Attribute):
            parent_ptr = self._emit_object_ptr(expr.obj)
            parent_class = self._class_name_for_expr(expr.obj)
            if parent_class is None:
                raise MagicCompileError("attribute access requires class instance")
            field_index = self._struct_field_index(parent_class, expr.attr)
            field_ptr = builder.gep(
                parent_ptr,
                [ir.Constant(self.int_type, 0), ir.Constant(self.int_type, field_index)],
                name=f"{expr.attr}_obj_ptr",
            )
            return builder.load(field_ptr, name=f"{expr.attr}_obj")
        if isinstance(expr, Subscript):
            list_val = self._emit_expr(expr.value)
            index = self._emit_expr(expr.index)
            encoded = builder.call(
                self.list_helpers["__list_get"],  # type: ignore[arg-type]
                [list_val, index],
                name="sub_obj_get",
            )
            elem_type = self._resolve_list_element_type(expr.value)
            obj = self._decode_list_element(encoded, elem_type)
            class_name = self._list_element_class_for_expr(expr.value)
            if elem_type == MagicType.CLASS and class_name is not None:
                return builder.bitcast(
                    obj,
                    self.class_structs[class_name].as_pointer(),
                    name="sub_obj",
                )
            return obj
        if isinstance(expr, Name):
            if expr.id not in self.context.symbol_table:
                raise MagicCompileError(f"undefined variable: {expr.id}")
            ptr = self.context.symbol_table[expr.id]
            pointee = ptr.type.pointee
            if expr.id in self.context.instance_classes and not isinstance(
                pointee, ir.PointerType
            ):
                return ptr
            if isinstance(pointee, ir.PointerType):
                return builder.load(ptr, name=f"{expr.id}_obj")
            raise MagicCompileError(f"variable {expr.id} is not a class instance")
        raise MagicCompileError("invalid object expression")

    def _class_name_for_expr(self, expr: Expr) -> str | None:
        assert self.context is not None
        if isinstance(expr, Attribute):
            if isinstance(expr.obj, Name) and expr.obj.id == "self" and self.context.class_name is not None:
                for name, ann in self.class_field_annotations.get(self.context.class_name, []):
                    if name != expr.attr:
                        continue
                    if isinstance(ann, TypeParam) and ann.name in self.class_defs:
                        return ann.name
                    if isinstance(ann, ListType):
                        return list_element_class_name(ann)
                    return None
            parent_class = self._class_name_for_expr(expr.obj)
            if parent_class is None:
                return None
            for name, ann in self.class_field_annotations.get(parent_class, []):
                if name != expr.attr:
                    continue
                if isinstance(ann, TypeParam) and ann.name in self.class_defs:
                    return ann.name
                if isinstance(ann, ListType):
                    return list_element_class_name(ann)
                return None
            return None
        if isinstance(expr, Subscript):
            return self._list_element_class_for_expr(expr.value)
        if isinstance(expr, Name):
            if expr.id in self.context.instance_classes:
                return self.context.instance_classes[expr.id]
            if expr.id in self.context.imported_names:
                mangled = self.context.imported_names[expr.id]
                if mangled in self.class_defs:
                    return mangled
            if expr.id == "self" and self.context.class_name is not None:
                return self.context.class_name
        return None

    def _field_index(self, class_name: str, field_name: str) -> int:
        field_order = self.class_field_orders[class_name]
        for index, (name, _) in enumerate(field_order):
            if name == field_name:
                return index
        raise MagicCompileError(f"undefined field: {class_name}.{field_name}")

    def _struct_field_index(self, class_name: str, field_name: str) -> int:
        return self._field_index(class_name, field_name) + OBJ_TYPE_ID_FIELD + 1

    def _block_is_terminated(self) -> bool:
        assert self.context is not None
        block = self.context.builder.basic_block
        return block.is_terminated
