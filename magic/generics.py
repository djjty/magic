"""Generic type monomorphization helpers for Magic."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import fields, is_dataclass, replace
from typing import Any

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
    ListComp,
    ListLiteral,
    MacroCall,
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
    Try,
    TryExpr,
    TupleExpr,
    TupleUnpack,
    UnaryOp,
    UnsafeBlock,
    While,
)
from magic.types import (
    ArcType,
    FnType,
    GenericClassType,
    ListType,
    MagicType,
    RcType,
    TupleType,
    TypeAnnotation,
    TypeParam,
    WeakType,
    mangle_generic,
    mangle_generic_annotations,
)

#: Generic collection templates lowered onto the monomorphized hash table in
#: ``magic/csrc/magic_gmap.c``. Keyed by the template's simple (unmangled) name.
GENERIC_MAP_TEMPLATES = frozenset({"HashMap", "Set"})

#: Scalar and string key types with a compiler-provided ``Hash``/``Eq`` impl.
BUILTIN_HASH_EQ_TYPES = frozenset(
    {
        MagicType.STR,
        MagicType.BOOL,
        MagicType.INT8,
        MagicType.INT16,
        MagicType.INT,
        MagicType.INT64,
        MagicType.UINT8,
        MagicType.UINT16,
        MagicType.UINT32,
        MagicType.UINT64,
        MagicType.FLOAT32,
        MagicType.FLOAT64,
    }
)


def generic_map_template_name(name: str) -> str | None:
    """Return ``HashMap``/``Set`` when ``name`` denotes one of those templates.

    Handles the module-mangled form (``collections__HashMap``) as well as the
    bare name.
    """
    simple = name.rsplit("__", 1)[-1]
    return simple if simple in GENERIC_MAP_TEMPLATES else None


def _key_borrow(annotation: TypeAnnotation) -> str | None:
    """Borrow pointer arguments; the table takes its own copy of a `str`."""
    if annotation == MagicType.STR:
        return "ref"
    if isinstance(annotation, TypeParam):
        return "ref"
    return None


def _param(name: str, annotation: TypeAnnotation) -> Param:
    return Param(name=name, type=annotation, borrow=_key_borrow(annotation))


def _native_method(
    name: str,
    params: list[Param],
    return_type: TypeAnnotation | None,
    native_body: str,
) -> FunctionDef:
    return FunctionDef(
        name=name,
        type_params=[],
        params=[Param(name="self"), *params],
        return_type=return_type,
        body=[],
        native_body=native_body,
    )


def generic_map_class_name(template_name: str, type_args: list[TypeAnnotation]) -> str:
    return mangle_generic_annotations(template_name, type_args)


def synthesize_generic_map_class(
    template_name: str,
    type_args: list[TypeAnnotation],
) -> ClassDef:
    """Build the monomorphized ``HashMap[K, V]`` / ``Set[T]`` class.

    Every method body is emitted natively by codegen (see
    ``FunctionDef.native_body``): the accessors have to bitcast key and value
    blobs and pass their addresses to the C table, which Magic source cannot
    express.
    """
    simple = generic_map_template_name(template_name)
    if simple is None:
        raise ValueError(f"not a generic map template: {template_name}")
    name = generic_map_class_name(template_name, type_args)
    fields: list[tuple[str, TypeAnnotation, str | None]] = [
        ("handle", MagicType.INT64, None)
    ]
    if simple == "HashMap":
        key_ann, value_ann = type_args
        methods = [
            _native_method("__init__", [], None, "gmap_new"),
            _native_method("len", [], MagicType.INT, "gmap_len"),
            _native_method("has", [_param("key", key_ann)], MagicType.INT, "gmap_has"),
            _native_method(
                "set",
                [_param("key", key_ann), _param("value", value_ann)],
                MagicType.VOID,
                "gmap_set",
            ),
            _native_method("get", [_param("key", key_ann)], value_ann, "gmap_get"),
            _native_method(
                "remove", [_param("key", key_ann)], MagicType.INT, "gmap_remove"
            ),
            _native_method("free", [], MagicType.VOID, "gmap_free"),
        ]
    else:
        (elem_ann,) = type_args
        methods = [
            _native_method("__init__", [], None, "gset_new"),
            _native_method("len", [], MagicType.INT, "gmap_len"),
            _native_method("add", [_param("value", elem_ann)], MagicType.VOID, "gset_add"),
            _native_method(
                "contains", [_param("value", elem_ann)], MagicType.INT, "gmap_has"
            ),
            _native_method(
                "remove", [_param("value", elem_ann)], MagicType.INT, "gmap_remove"
            ),
            _native_method("free", [], MagicType.VOID, "gmap_free"),
        ]
    return ClassDef(
        name=name,
        type_params=[],
        base_classes=[],
        fields=fields,
        methods=methods,
    )


def generic_map_type_args(class_def: ClassDef) -> list[TypeAnnotation] | None:
    """Recover the key (and value) annotations from a synthesized map class.

    Codegen needs them when emitting ``__init__``, which has no parameters of
    its own; reading them back off the sibling accessors avoids threading a side
    table from the type checker into codegen.
    """
    by_name = {method.name: method for method in class_def.methods}
    setter = by_name.get("set")
    if setter is not None and setter.native_body == "gmap_set":
        key_param, value_param = setter.params[1], setter.params[2]
        if key_param.type is None or value_param.type is None:
            return None
        return [key_param.type, value_param.type]
    adder = by_name.get("add")
    if adder is not None and adder.native_body == "gset_add":
        elem_param = adder.params[1]
        if elem_param.type is None:
            return None
        return [elem_param.type]
    return None


#: Exact representations served by the legacy classes. The `Int` classes
#: expose `int`, not interchangeable signed/unsigned integer widths.
_SCALAR_IMPL_SUFFIXES: dict[MagicType, str] = {
    MagicType.STR: "Str",
    MagicType.INT: "Int",
}


def resolve_collection_impl(template_name: str, type_args: list[MagicType]) -> str | None:
    """Return the impl class name for a generic collection instantiation.

    ``HashMap[str, int]`` -> ``HashMapStrInt`` and ``Set[str]`` -> ``HashSetStr``
    reuse the hand-written concrete classes in ``magic/stdlib/collections.magic``.
    Other combinations return ``None`` and use the gmap-backed specialization.
    """
    simple = generic_map_template_name(template_name)
    if simple is None:
        return None
    if simple == "HashMap" and len(type_args) == 2:
        key_suffix = _SCALAR_IMPL_SUFFIXES.get(type_args[0])
        val_suffix = _SCALAR_IMPL_SUFFIXES.get(type_args[1])
        if key_suffix is not None and val_suffix is not None:
            return f"HashMap{key_suffix}{val_suffix}"
    if simple == "Set" and len(type_args) == 1:
        elem_suffix = _SCALAR_IMPL_SUFFIXES.get(type_args[0])
        if elem_suffix is not None:
            return f"HashSet{elem_suffix}"
    return None


def lower_generic_class_annotations(
    program: Program, specialize: Callable[[GenericClassType], TypeParam]
) -> None:
    """Replace collection annotations with concrete class names before checking."""
    def lower(value: Any) -> Any:
        if isinstance(value, GenericClassType):
            return specialize(value)
        if isinstance(value, (list, tuple)):
            children = [lower(item) for item in value]
            if any(a is not b for a, b in zip(value, children, strict=True)):
                return children if isinstance(value, list) else tuple(children)
        elif isinstance(value, dict):
            children = {key: lower(item) for key, item in value.items()}
            if any(item is not value[key] for key, item in children.items()):
                return children
        elif is_dataclass(value):
            changes = {}
            for field in fields(value):
                old = getattr(value, field.name)
                new = lower(old)
                if new is not old:
                    changes[field.name] = new
            if changes:
                return replace(value, **changes)
        return value

    for field in fields(program):
        setattr(program, field.name, lower(getattr(program, field.name)))


def substitute_annotation(
    annotation: TypeAnnotation | None,
    mapping: dict[str, MagicType],
    *,
    class_name_mapping: dict[str, str] | None = None,
    type_param_bounds: dict[str, tuple[str, ...]] | None = None,
    trait_assoc_defs: dict[str, tuple[str, ...]] | None = None,
    trait_assoc_impls: dict[tuple[str, str], dict[str, TypeAnnotation]] | None = None,
) -> TypeAnnotation | None:
    if annotation is None:
        return None
    if isinstance(annotation, TypeParam):
        if "__" in annotation.name:
            param_name, assoc_name = annotation.name.split("__", 1)
            if param_name in mapping:
                return _resolve_type_param_assoc_projection(
                    param_name,
                    assoc_name,
                    mapping=mapping,
                    class_name_mapping=class_name_mapping,
                    type_param_bounds=type_param_bounds,
                    trait_assoc_defs=trait_assoc_defs,
                    trait_assoc_impls=trait_assoc_impls,
                )
            if param_name == "Self" and class_name_mapping:
                self_class = class_name_mapping.get("Self")
                if self_class is not None and trait_assoc_impls is not None:
                    for (trait_name, class_name), assoc_map in trait_assoc_impls.items():
                        if class_name != self_class:
                            continue
                        bound = assoc_map.get(assoc_name)
                        if bound is not None:
                            return substitute_annotation(
                                bound,
                                mapping,
                                class_name_mapping=class_name_mapping,
                                type_param_bounds=type_param_bounds,
                                trait_assoc_defs=trait_assoc_defs,
                                trait_assoc_impls=trait_assoc_impls,
                            )
        if annotation.name not in mapping:
            raise ValueError(f"unbound type parameter: {annotation.name}")
        if class_name_mapping and annotation.name in class_name_mapping:
            return TypeParam(class_name_mapping[annotation.name])
        concrete = mapping[annotation.name]
        if isinstance(concrete, MagicType):
            return concrete
        return TypeParam(concrete.value) if hasattr(concrete, "value") else concrete
    if isinstance(annotation, ListType):
        element = annotation.element
        element_class = annotation.element_class
        if isinstance(element, MagicType) and element == MagicType.CLASS and element_class in mapping:
            concrete = mapping[element_class]
            if isinstance(concrete, MagicType):
                return ListType(element=concrete)
            raise ValueError(f"cannot substitute list element with {concrete!r}")
        if isinstance(element, ListType):
            substituted = substitute_annotation(element, mapping)
            if not isinstance(substituted, ListType):
                raise ValueError("nested list substitution produced non-list type")
            return ListType(element=substituted)
        if isinstance(element, TypeParam) and element.name in mapping:
            concrete = mapping[element.name]
            if isinstance(concrete, MagicType):
                return ListType(element=concrete)
            raise ValueError(f"cannot substitute list element with {concrete!r}")
        if isinstance(element, MagicType):
            return annotation
        if isinstance(element, FnType):
            return ListType(element=substitute_fn_type(element, mapping))
        raise ValueError(f"unsupported list element annotation: {element!r}")
    if isinstance(annotation, RcType):
        inner = substitute_annotation(annotation.inner, mapping)
        if inner is None:
            raise ValueError("Rc inner type cannot be None")
        return RcType(inner=inner)
    if isinstance(annotation, ArcType):
        inner = substitute_annotation(annotation.inner, mapping)
        if inner is None:
            raise ValueError("Arc inner type cannot be None")
        return ArcType(inner=inner)
    if isinstance(annotation, WeakType):
        inner = substitute_annotation(annotation.inner, mapping)
        if inner is None:
            raise ValueError("weak inner type cannot be None")
        return WeakType(inner=inner)
    if isinstance(annotation, FnType):
        return substitute_fn_type(annotation, mapping)
    if isinstance(annotation, TupleType):
        return TupleType(
            elements=tuple(
                substitute_annotation(element, mapping)  # type: ignore[arg-type]
                for element in annotation.elements
            )
        )
    return annotation


def _resolve_type_param_assoc_projection(
    param_name: str,
    assoc_name: str,
    *,
    mapping: dict[str, MagicType],
    class_name_mapping: dict[str, str] | None,
    type_param_bounds: dict[str, tuple[str, ...]] | None,
    trait_assoc_defs: dict[str, tuple[str, ...]] | None,
    trait_assoc_impls: dict[tuple[str, str], dict[str, TypeAnnotation]] | None,
) -> TypeAnnotation:
    if not type_param_bounds or not trait_assoc_defs or not trait_assoc_impls:
        raise ValueError(
            f"cannot resolve associated type projection `{param_name}.{assoc_name}` without trait context"
        )
    bounds = type_param_bounds.get(param_name, ())
    class_name = (class_name_mapping or {}).get(param_name)
    for bound in bounds:
        if assoc_name not in trait_assoc_defs.get(bound, ()):
            continue
        if class_name is None:
            return TypeParam(f"{bound}__{assoc_name}")
        bound_type = trait_assoc_impls.get((bound, class_name), {}).get(assoc_name)
        if bound_type is None:
            raise ValueError(
                f"impl `{bound}` for `{class_name}` missing associated type `{assoc_name}`"
            )
        return substitute_annotation(
            bound_type,
            mapping,
            class_name_mapping=class_name_mapping,
            type_param_bounds=type_param_bounds,
            trait_assoc_defs=trait_assoc_defs,
            trait_assoc_impls=trait_assoc_impls,
        )
    raise ValueError(
        f"type parameter `{param_name}` has no bound declaring associated type `{assoc_name}`"
    )


def _substitute_expr(expr: Expr, name_mapping: dict[str, str]) -> Expr:
    if isinstance(expr, Name):
        if expr.id in name_mapping:
            return replace(expr, id=name_mapping[expr.id])
        return expr
    if isinstance(expr, (BinOp, Compare, BoolOp)):
        return replace(
            expr,
            left=_substitute_expr(expr.left, name_mapping),
            right=_substitute_expr(expr.right, name_mapping),
        )
    if isinstance(expr, UnaryOp):
        return replace(expr, operand=_substitute_expr(expr.operand, name_mapping))
    if isinstance(expr, IfExpr):
        return replace(
            expr,
            test=_substitute_expr(expr.test, name_mapping),
            body=_substitute_expr(expr.body, name_mapping),
            orelse=_substitute_expr(expr.orelse, name_mapping),
        )
    if isinstance(expr, FormattedString):
        return replace(
            expr,
            parts=[
                part if isinstance(part, str) else _substitute_expr(part, name_mapping)
                for part in expr.parts
            ],
        )
    if isinstance(expr, SliceExpr):
        return replace(
            expr,
            value=_substitute_expr(expr.value, name_mapping),
            lower=None if expr.lower is None else _substitute_expr(expr.lower, name_mapping),
            upper=None if expr.upper is None else _substitute_expr(expr.upper, name_mapping),
            step=None if expr.step is None else _substitute_expr(expr.step, name_mapping),
        )
    if isinstance(expr, ListComp):
        inner = {key: value for key, value in name_mapping.items() if key != expr.target}
        return replace(
            expr,
            element=_substitute_expr(expr.element, inner),
            iter_expr=_substitute_expr(expr.iter_expr, name_mapping),
            condition=None
            if expr.condition is None
            else _substitute_expr(expr.condition, inner),
        )
    if isinstance(expr, Call):
        return replace(
            expr,
            args=[_substitute_expr(arg, name_mapping) for arg in expr.args],
            kwargs=[
                (name, _substitute_expr(value, name_mapping)) for name, value in expr.kwargs
            ],
        )
    if isinstance(expr, MacroCall):
        return replace(expr, args=[_substitute_expr(arg, name_mapping) for arg in expr.args])
    if isinstance(expr, GenericInstantiate):
        return replace(expr, args=[_substitute_expr(arg, name_mapping) for arg in expr.args])
    if isinstance(expr, CallExpr):
        return replace(
            expr,
            callee=_substitute_expr(expr.callee, name_mapping),
            args=[_substitute_expr(arg, name_mapping) for arg in expr.args],
        )
    if isinstance(expr, Attribute):
        return replace(expr, obj=_substitute_expr(expr.obj, name_mapping))
    if isinstance(expr, MethodCall):
        return replace(
            expr,
            obj=_substitute_expr(expr.obj, name_mapping),
            args=[_substitute_expr(arg, name_mapping) for arg in expr.args],
        )
    if isinstance(expr, SuperCall):
        return replace(expr, args=[_substitute_expr(arg, name_mapping) for arg in expr.args])
    if isinstance(expr, ListLiteral):
        return replace(
            expr,
            elements=[_substitute_expr(element, name_mapping) for element in expr.elements],
        )
    if isinstance(expr, Subscript):
        return replace(
            expr,
            value=_substitute_expr(expr.value, name_mapping),
            index=_substitute_expr(expr.index, name_mapping),
        )
    if isinstance(expr, SpawnExpr):
        return replace(
            expr,
            callee=_substitute_expr(expr.callee, name_mapping),
            args=[_substitute_expr(arg, name_mapping) for arg in expr.args],
        )
    if isinstance(expr, Await):
        return replace(expr, value=_substitute_expr(expr.value, name_mapping))
    if isinstance(expr, TryExpr):
        return replace(expr, value=_substitute_expr(expr.value, name_mapping))
    if isinstance(expr, TupleExpr):
        return replace(
            expr,
            elements=[_substitute_expr(element, name_mapping) for element in expr.elements],
        )
    return expr


def _substitute_stmt_types(
    stmt: Stmt,
    *,
    type_mapping: dict[str, MagicType],
    class_name: str | None = None,
    type_param_bounds: dict[str, tuple[str, ...]] | None = None,
    trait_assoc_defs: dict[str, tuple[str, ...]] | None = None,
    trait_assoc_impls: dict[tuple[str, str], dict[str, TypeAnnotation]] | None = None,
    class_name_mapping: dict[str, str] | None = None,
) -> Stmt:
    def sub_ann(annotation: TypeAnnotation | None) -> TypeAnnotation | None:
        return substitute_annotation(
            annotation,
            type_mapping,
            class_name_mapping=class_name_mapping,
            type_param_bounds=type_param_bounds,
            trait_assoc_defs=trait_assoc_defs,
            trait_assoc_impls=trait_assoc_impls,
        )

    subst_kwargs = {
        "type_mapping": type_mapping,
        "class_name": class_name,
        "type_param_bounds": type_param_bounds,
        "trait_assoc_defs": trait_assoc_defs,
        "trait_assoc_impls": trait_assoc_impls,
        "class_name_mapping": class_name_mapping,
    }

    if isinstance(stmt, AnnAssign):
        return replace(stmt, type=sub_ann(stmt.type) or stmt.type)
    if isinstance(stmt, If):
        return replace(
            stmt,
            body=[_substitute_stmt_types(inner, **subst_kwargs) for inner in stmt.body],
            orelse=[_substitute_stmt_types(inner, **subst_kwargs) for inner in stmt.orelse],
        )
    if isinstance(stmt, While):
        return replace(
            stmt,
            body=[_substitute_stmt_types(inner, **subst_kwargs) for inner in stmt.body],
            orelse=[_substitute_stmt_types(inner, **subst_kwargs) for inner in stmt.orelse],
        )
    if isinstance(stmt, For):
        return replace(stmt, body=[_substitute_stmt_types(inner, **subst_kwargs) for inner in stmt.body])
    if isinstance(stmt, ParFor):
        return replace(stmt, body=[_substitute_stmt_types(inner, **subst_kwargs) for inner in stmt.body])
    if isinstance(stmt, ParallelBlock):
        return replace(
            stmt,
            body=[_substitute_stmt_types(inner, **subst_kwargs) for inner in stmt.body],
        )
    if isinstance(stmt, Try):
        return replace(
            stmt,
            body=[_substitute_stmt_types(inner, **subst_kwargs) for inner in stmt.body],
            finalbody=[_substitute_stmt_types(inner, **subst_kwargs) for inner in stmt.finalbody],
        )
    if isinstance(stmt, UnsafeBlock):
        return replace(
            stmt,
            body=[_substitute_stmt_types(inner, **subst_kwargs) for inner in stmt.body],
        )
    return stmt


def _substitute_stmt(
    stmt: Stmt,
    *,
    type_mapping: dict[str, MagicType],
    name_mapping: dict[str, str],
    class_name: str | None = None,
    type_param_bounds: dict[str, tuple[str, ...]] | None = None,
    trait_assoc_defs: dict[str, tuple[str, ...]] | None = None,
    trait_assoc_impls: dict[tuple[str, str], dict[str, TypeAnnotation]] | None = None,
) -> Stmt:
    class_name_mapping: dict[str, str] = {}
    if class_name is not None:
        class_name_mapping["Self"] = class_name
    for param, concrete in name_mapping.items():
        class_name_mapping[param] = concrete

    def sub_ann(annotation: TypeAnnotation | None) -> TypeAnnotation | None:
        return substitute_annotation(
            annotation,
            type_mapping,
            class_name_mapping=class_name_mapping,
            type_param_bounds=type_param_bounds,
            trait_assoc_defs=trait_assoc_defs,
            trait_assoc_impls=trait_assoc_impls,
        )

    subst_kwargs = {
        "type_mapping": type_mapping,
        "name_mapping": name_mapping,
        "class_name": class_name,
        "type_param_bounds": type_param_bounds,
        "trait_assoc_defs": trait_assoc_defs,
        "trait_assoc_impls": trait_assoc_impls,
    }

    if isinstance(stmt, AnnAssign):
        return replace(
            stmt,
            type=sub_ann(stmt.type) or stmt.type,
            value=_substitute_expr(stmt.value, name_mapping) if stmt.value is not None else None,
        )
    if isinstance(stmt, Assign):
        return replace(stmt, value=_substitute_expr(stmt.value, name_mapping))
    if isinstance(stmt, AttributeAssign):
        return replace(
            stmt,
            obj=_substitute_expr(stmt.obj, name_mapping),
            value=_substitute_expr(stmt.value, name_mapping),
        )
    if isinstance(stmt, SubscriptAssign):
        return replace(
            stmt,
            target=_substitute_expr(stmt.target, name_mapping),
            index=_substitute_expr(stmt.index, name_mapping),
            value=_substitute_expr(stmt.value, name_mapping),
        )
    if isinstance(stmt, TupleUnpack):
        return replace(stmt, value=_substitute_expr(stmt.value, name_mapping))
    if isinstance(stmt, ExprStmt):
        return replace(stmt, expr=_substitute_expr(stmt.expr, name_mapping))
    if isinstance(stmt, Return):
        return replace(
            stmt,
            value=_substitute_expr(stmt.value, name_mapping) if stmt.value is not None else None,
        )
    if isinstance(stmt, If):
        return replace(
            stmt,
            test=_substitute_expr(stmt.test, name_mapping),
            body=[_substitute_stmt(inner, **subst_kwargs) for inner in stmt.body],
            orelse=[_substitute_stmt(inner, **subst_kwargs) for inner in stmt.orelse],
        )
    if isinstance(stmt, While):
        return replace(
            stmt,
            test=_substitute_expr(stmt.test, name_mapping),
            body=[_substitute_stmt(inner, **subst_kwargs) for inner in stmt.body],
            orelse=[_substitute_stmt(inner, **subst_kwargs) for inner in stmt.orelse],
        )
    if isinstance(stmt, (Break, Continue)):
        return stmt
    if isinstance(stmt, For):
        return replace(
            stmt,
            iter_expr=_substitute_expr(stmt.iter_expr, name_mapping),
            body=[_substitute_stmt(inner, **subst_kwargs) for inner in stmt.body],
        )
    if isinstance(stmt, ParFor):
        return replace(
            stmt,
            iter_expr=_substitute_expr(stmt.iter_expr, name_mapping),
            body=[_substitute_stmt(inner, **subst_kwargs) for inner in stmt.body],
        )
    if isinstance(stmt, ParallelBlock):
        return replace(stmt, body=[_substitute_stmt(inner, **subst_kwargs) for inner in stmt.body])
    if isinstance(stmt, Print):
        return replace(stmt, value=_substitute_expr(stmt.value, name_mapping))
    if isinstance(stmt, Pass):
        return stmt
    if isinstance(stmt, Try):
        return replace(
            stmt,
            body=[_substitute_stmt(inner, **subst_kwargs) for inner in stmt.body],
            finalbody=[_substitute_stmt(inner, **subst_kwargs) for inner in stmt.finalbody],
        )
    if isinstance(stmt, Raise):
        return replace(
            stmt,
            value=_substitute_expr(stmt.value, name_mapping) if stmt.value is not None else None,
        )
    if isinstance(stmt, UnsafeBlock):
        return replace(stmt, body=[_substitute_stmt(inner, **subst_kwargs) for inner in stmt.body])
    return stmt


def substitute_impl_method(
    method: FunctionDef,
    *,
    type_param: str,
    concrete_class: str,
    type_param_bounds: dict[str, tuple[str, ...]] | None = None,
    trait_assoc_defs: dict[str, tuple[str, ...]] | None = None,
    trait_assoc_impls: dict[tuple[str, str], dict[str, TypeAnnotation]] | None = None,
) -> FunctionDef:
    type_mapping = {type_param: MagicType.CLASS}
    name_mapping = {type_param: concrete_class}
    class_name_mapping = {"Self": concrete_class, type_param: concrete_class}
    params = [
        Param(
            name=param.name,
            type=substitute_annotation(
                param.type,
                type_mapping,
                class_name_mapping=class_name_mapping,
                type_param_bounds=type_param_bounds,
                trait_assoc_defs=trait_assoc_defs,
                trait_assoc_impls=trait_assoc_impls,
            ),
            borrow=param.borrow,
        )
        for param in method.params
    ]
    return_type = substitute_annotation(
        method.return_type,
        type_mapping,
        class_name_mapping=class_name_mapping,
        type_param_bounds=type_param_bounds,
        trait_assoc_defs=trait_assoc_defs,
        trait_assoc_impls=trait_assoc_impls,
    )
    body = [
        _substitute_stmt(
            stmt,
            type_mapping=type_mapping,
            name_mapping=name_mapping,
            class_name=concrete_class,
            type_param_bounds=type_param_bounds,
            trait_assoc_defs=trait_assoc_defs,
            trait_assoc_impls=trait_assoc_impls,
        )
        for stmt in method.body
    ]
    return replace(method, params=params, return_type=return_type, body=body)


def substitute_fn_type(fn_type: FnType, mapping: dict[str, MagicType]) -> FnType:
    params = tuple(
        replace(
            param,
            type=substitute_annotation(param.type, mapping),
        )
        for param in fn_type.params
    )
    return_type = substitute_annotation(fn_type.return_type, mapping)
    if return_type is None:
        raise ValueError("function return type cannot be None")
    return FnType(params=params, return_type=return_type)


def type_arg_to_magic_type(annotation: TypeAnnotation) -> MagicType:
    if isinstance(annotation, MagicType):
        return annotation
    raise ValueError(f"type argument must be a concrete type, got {annotation!r}")


def _merge_inference(inferred: dict[str, MagicType], name: str, magic_type: MagicType) -> None:
    existing = inferred.get(name)
    if existing is not None and existing != magic_type:
        raise ValueError(f"conflicting inference for {name}")
    inferred[name] = magic_type


def _infer_from_annotation(
    expected: TypeAnnotation,
    actual: MagicType,
    inferred: dict[str, MagicType],
    *,
    list_element: MagicType | None = None,
) -> None:
    if isinstance(expected, TypeParam):
        _merge_inference(inferred, expected.name, actual)
        return
    if isinstance(expected, MagicType):
        if expected == MagicType.LIST:
            if actual != MagicType.LIST:
                raise ValueError("argument type mismatch")
            return
        if expected != actual:
            raise ValueError("argument type mismatch")
        return
    if isinstance(expected, ListType):
        if actual != MagicType.LIST:
            raise ValueError("argument type mismatch")
        inner = expected.element
        if isinstance(inner, MagicType):
            if inner == MagicType.CLASS and expected.element_class:
                if list_element is None:
                    raise ValueError("could not infer list element type")
                _merge_inference(inferred, expected.element_class, list_element)
                return
            if list_element is not None and list_element != inner:
                raise ValueError("list element type mismatch")
            return
        if isinstance(inner, ListType):
            if list_element != MagicType.LIST:
                raise ValueError("nested list type mismatch")
            return
        if isinstance(inner, TypeParam):
            if list_element is None:
                raise ValueError("could not infer list element type")
            _merge_inference(inferred, inner.name, list_element)
            return
        raise ValueError("unsupported list type parameter")
    if isinstance(expected, (RcType, ArcType, WeakType)):
        if actual != MagicType.CLASS:
            raise ValueError("argument type mismatch")
        return
    raise ValueError("argument type mismatch")


def infer_type_args_from_call(
    template: FunctionDef,
    arg_types: list[MagicType],
    *,
    list_elements: list[MagicType | None] | None = None,
) -> list[MagicType]:
    if not template.type_params:
        raise ValueError("function is not generic")
    param_items = list(template.params)
    if len(param_items) != len(arg_types):
        raise ValueError("argument count mismatch")
    inferred: dict[str, MagicType] = {}
    list_elements = list_elements or [None] * len(arg_types)
    for param, arg_type, list_element in zip(param_items, arg_types, list_elements, strict=True):
        if param.type is None:
            continue
        _infer_from_annotation(
            param.type,
            arg_type,
            inferred,
            list_element=list_element,
        )
    if len(inferred) != len(template.type_params):
        raise ValueError("could not infer all type parameters")
    return [inferred[name] for name in template.type_params]


def infer_type_args_from_class_init(
    template: ClassDef,
    arg_types: list[MagicType],
    *,
    list_elements: list[MagicType | None] | None = None,
) -> list[MagicType]:
    if not template.type_params:
        raise ValueError("class is not generic")
    init_method = next((method for method in template.methods if method.name == "__init__"), None)
    if init_method is None:
        raise ValueError(f"class {template.name} has no __init__")
    param_items = list(init_method.params)
    if param_items and param_items[0].name == "self":
        param_items = param_items[1:]
    if len(param_items) != len(arg_types):
        raise ValueError("constructor argument count mismatch")
    inferred: dict[str, MagicType] = {}
    list_elements = list_elements or [None] * len(arg_types)
    for param, arg_type, list_element in zip(param_items, arg_types, list_elements, strict=True):
        if param.type is None:
            continue
        _infer_from_annotation(
            param.type,
            arg_type,
            inferred,
            list_element=list_element,
        )
    if len(inferred) != len(template.type_params):
        raise ValueError("could not infer all type parameters")
    return [inferred[name] for name in template.type_params]


def instantiate_function(
    template: FunctionDef,
    type_args: list[MagicType],
    *,
    class_names: list[str | None] | None = None,
    trait_assoc_defs: dict[str, tuple[str, ...]] | None = None,
    trait_assoc_impls: dict[tuple[str, str], dict[str, TypeAnnotation]] | None = None,
) -> FunctionDef:
    if len(template.type_params) != len(type_args):
        raise ValueError("type argument count mismatch")
    mapping = dict(zip(template.type_params, type_args, strict=True))
    class_name_mapping: dict[str, str] = {}
    if class_names is not None:
        for param_name, class_name in zip(template.type_params, class_names, strict=True):
            if class_name is not None:
                class_name_mapping[param_name] = class_name
    subst_kwargs = {
        "class_name_mapping": class_name_mapping or None,
        "type_param_bounds": template.type_param_bounds or None,
        "trait_assoc_defs": trait_assoc_defs,
        "trait_assoc_impls": trait_assoc_impls,
    }
    params = [
        Param(
            name=param.name,
            type=substitute_annotation(param.type, mapping, **subst_kwargs),
            borrow=param.borrow,
        )
        for param in template.params
    ]
    return_type = substitute_annotation(template.return_type, mapping, **subst_kwargs)
    if return_type is None:
        raise ValueError("function return type cannot be None")
    body = [
        _substitute_stmt_types(
            stmt,
            type_mapping=mapping,
            class_name_mapping=class_name_mapping or None,
            type_param_bounds=template.type_param_bounds or None,
            trait_assoc_defs=trait_assoc_defs,
            trait_assoc_impls=trait_assoc_impls,
        )
        for stmt in template.body
    ]
    return FunctionDef(
        name=mangle_generic(template.name, type_args),
        type_params=[],
        params=params,
        return_type=return_type,
        body=body,
    )


def instantiate_class(
    template: ClassDef,
    type_args: list[MagicType],
    *,
    impl_template: ClassDef | None = None,
) -> ClassDef:
    if len(template.type_params) != len(type_args):
        raise ValueError("type argument count mismatch")
    source = impl_template or template
    mapping = dict(zip(template.type_params, type_args, strict=True))
    fields = [
        (name, substitute_annotation(field_type, mapping), borrow)
        for name, field_type, borrow in source.fields
    ]
    methods = [
        replace(
            method,
            params=[
                Param(
                    name=param.name,
                    type=substitute_annotation(param.type, mapping),
                    borrow=param.borrow,
                )
                for param in method.params
            ],
            return_type=substitute_annotation(method.return_type, mapping),
        )
        for method in source.methods
    ]
    return ClassDef(
        name=mangle_generic(template.name, type_args),
        type_params=[],
        base_classes=list(template.base_classes),
        fields=fields,
        methods=methods,
    )
