"""RFC 002: trait coherence, orphan rules, and associated type validation."""

from __future__ import annotations

from magic.ast_nodes import (
    AnnAssign,
    Assign,
    Attribute,
    AttributeAssign,
    Await,
    BinOp,
    Call,
    CallExpr,
    ClassDef,
    Compare,
    Constant,
    Expr,
    ExprStmt,
    For,
    FunctionDef,
    GenericInstantiate,
    If,
    ImplDef,
    ListLiteral,
    MacroCall,
    MethodCall,
    Name,
    ParFor,
    ParallelBlock,
    Pass,
    Print,
    Program,
    Raise,
    Return,
    SpawnExpr,
    Subscript,
    SubscriptAssign,
    SuperCall,
    TraitDef,
    Try,
    TryExpr,
    TupleExpr,
    TupleUnpack,
    TypeAlias,
    UnsafeBlock,
    While,
)
from magic.errors import MagicCompileError, MagicTypeError
from magic.types import MagicType, TypeAnnotation, TypeParam, is_send_annotation, is_sync_annotation

#: Operator traits the compiler knows about without a `trait` declaration.
#: Maps trait name to the method an impl must provide.
OPERATOR_TRAIT_METHODS: dict[str, str] = {
    "Add": "add",
    "Sub": "sub",
    "Mul": "mul",
    "Div": "div",
    "Neg": "neg",
    "Ord": "cmp",
    "Index": "index",
}

BUILTIN_TRAITS = frozenset({"Drop", "Send", "Sync"}) | frozenset(OPERATOR_TRAIT_METHODS)


def _local_type_names(program: Program) -> set[str]:
    return {class_def.name for class_def in program.classes}


def _local_trait_names(program: Program) -> set[str]:
    return {trait.name for trait in program.traits} | BUILTIN_TRAITS


def _is_blanket_impl(impl: ImplDef) -> bool:
    """True when the impl target is a generic type parameter (blanket impl)."""
    return bool(impl.type_params) and impl.class_name in impl.type_params


def _impl_kind_label(impl: ImplDef) -> str:
    if _is_blanket_impl(impl):
        if impl.type_param_bounds:
            bound_parts = []
            for param in impl.type_params:
                bounds = impl.type_param_bounds.get(param)
                if bounds:
                    bound_parts.append(f"{param}: {' + '.join(bounds)}")
                else:
                    bound_parts.append(param)
            params = ", ".join(bound_parts)
            return f"blanket impl[{params}] `{impl.trait_name}` for `{impl.class_name}`"
        return f"blanket impl `{impl.trait_name}` for `{impl.class_name}`"
    return f"impl `{impl.trait_name}` for `{impl.class_name}`"


def _impl_location(impl: ImplDef) -> str:
    if impl.line is not None:
        return f" at line {impl.line}"
    return ""


def _impls_may_overlap(first: ImplDef, second: ImplDef) -> bool:
    """Conservative overlap: blanket impls intersect concrete and other blanket impls."""
    if first.trait_name != second.trait_name:
        return False
    if _is_blanket_impl(first) or _is_blanket_impl(second):
        return True
    return False


def check_trait_coherence(program: Program) -> None:
    """Reject orphan/overlapping impls and validate associated types."""
    local_types = _local_type_names(program)
    local_traits = _local_trait_names(program)
    seen_impls: set[tuple[str, str]] = set()
    trait_assoc: dict[str, tuple[str, ...]] = {
        trait.name: tuple(trait.associated_types.keys()) for trait in program.traits
    }

    for index, impl in enumerate(program.impls):
        key = (impl.trait_name, impl.class_name)
        if key in seen_impls:
            raise MagicCompileError(
                f"duplicate impl of `{impl.trait_name}` for `{impl.class_name}`"
                f"{_impl_location(impl)} (RFC 002 coherence)"
            )
        seen_impls.add(key)

        trait_local = impl.trait_name in local_traits
        type_local = impl.class_name in local_types
        if not _is_blanket_impl(impl) and not trait_local and not type_local:
            raise MagicCompileError(
                f"orphan impl `{impl.trait_name}` for `{impl.class_name}`"
                f"{_impl_location(impl)}: "
                "trait or type must be defined in this compilation unit"
            )
        if _is_blanket_impl(impl) and not trait_local:
            raise MagicCompileError(
                f"orphan blanket impl `{impl.trait_name}` for `{impl.class_name}`"
                f"{_impl_location(impl)}: trait must be defined in this compilation unit"
            )

        expected = trait_assoc.get(impl.trait_name, ())
        if expected:
            _check_associated_types(impl, expected)

        for other_index, other in enumerate(program.impls):
            if other_index <= index:
                continue
            if _impls_may_overlap(impl, other):
                raise MagicCompileError(
                    f"overlapping impls of `{impl.trait_name}`: "
                    f"{_impl_kind_label(impl)}{_impl_location(impl)} and "
                    f"{_impl_kind_label(other)}{_impl_location(other)} "
                    "(RFC 002 coherence; trait bounds do not make blanket impls disjoint)"
                )


def _check_associated_types(impl: ImplDef, expected: tuple[str, ...]) -> None:
    provided = set(impl.associated_types.keys())
    missing = [name for name in expected if name not in provided]
    if missing:
        raise MagicCompileError(
            f"impl `{impl.trait_name}` for `{impl.class_name}` missing associated type(s): "
            + ", ".join(missing)
        )
    extra = sorted(name for name in provided if name not in expected)
    if extra:
        raise MagicCompileError(
            f"impl `{impl.trait_name}` for `{impl.class_name}` has unknown associated type(s): "
            + ", ".join(extra)
        )


def trait_has_associated_type(trait: TraitDef, name: str) -> bool:
    return name in trait.associated_types


def assoc_projection_parts(name: str) -> tuple[str, str] | None:
    if "__" not in name:
        return None
    return name.split("__", 1)


def trait_assoc_path(
    annotation: TypeAnnotation,
    trait_assoc_defs: dict[str, tuple[str, ...]],
    *,
    type_aliases: dict[str, TypeAnnotation] | None = None,
) -> tuple[str, str] | None:
    from magic.type_registry import resolve_type_annotation

    resolved = resolve_type_annotation(annotation, type_aliases=type_aliases or {})
    if not isinstance(resolved, TypeParam) or "__" not in resolved.name:
        return None
    trait_name, assoc_name = resolved.name.split("__", 1)
    if trait_name not in trait_assoc_defs:
        return None
    return trait_name, assoc_name


def _walk_expr_for_classes(expr: Expr, classes: set[str], class_defs: set[str]) -> None:
    if isinstance(expr, Call) and expr.func in class_defs:
        classes.add(expr.func)
    if isinstance(expr, GenericInstantiate) and expr.name in class_defs:
        classes.add(expr.name)
    if isinstance(expr, Name) and expr.id in class_defs:
        classes.add(expr.id)
    if isinstance(expr, MethodCall):
        _walk_expr_for_classes(expr.obj, classes, class_defs)
        for arg in expr.args:
            _walk_expr_for_classes(arg, classes, class_defs)
    elif isinstance(expr, BinOp):
        _walk_expr_for_classes(expr.left, classes, class_defs)
        _walk_expr_for_classes(expr.right, classes, class_defs)
    elif isinstance(expr, Compare):
        _walk_expr_for_classes(expr.left, classes, class_defs)
        _walk_expr_for_classes(expr.right, classes, class_defs)
    elif isinstance(expr, Call):
        for arg in expr.args:
            _walk_expr_for_classes(arg, classes, class_defs)
    elif isinstance(expr, CallExpr):
        _walk_expr_for_classes(expr.callee, classes, class_defs)
        for arg in expr.args:
            _walk_expr_for_classes(arg, classes, class_defs)
    elif isinstance(expr, Attribute):
        _walk_expr_for_classes(expr.obj, classes, class_defs)
    elif isinstance(expr, GenericInstantiate):
        for arg in expr.args:
            _walk_expr_for_classes(arg, classes, class_defs)
    elif isinstance(expr, ListLiteral):
        for element in expr.elements:
            _walk_expr_for_classes(element, classes, class_defs)
    elif isinstance(expr, Subscript):
        _walk_expr_for_classes(expr.value, classes, class_defs)
        _walk_expr_for_classes(expr.index, classes, class_defs)
    elif isinstance(expr, SpawnExpr):
        _walk_expr_for_classes(expr.callee, classes, class_defs)
        for arg in expr.args:
            _walk_expr_for_classes(arg, classes, class_defs)
    elif isinstance(expr, Await):
        _walk_expr_for_classes(expr.value, classes, class_defs)
    elif isinstance(expr, TryExpr):
        _walk_expr_for_classes(expr.value, classes, class_defs)
    elif isinstance(expr, TupleExpr):
        for element in expr.elements:
            _walk_expr_for_classes(element, classes, class_defs)
    elif isinstance(expr, SuperCall):
        for arg in expr.args:
            _walk_expr_for_classes(arg, classes, class_defs)


def _walk_stmts_for_classes(stmts: list, classes: set[str], class_defs: set[str]) -> None:
    for stmt in stmts:
        if isinstance(stmt, AnnAssign):
            if isinstance(stmt.type, TypeParam) and stmt.type.name in class_defs:
                classes.add(stmt.type.name)
            if stmt.value is not None:
                _walk_expr_for_classes(stmt.value, classes, class_defs)
        elif isinstance(stmt, Assign):
            _walk_expr_for_classes(stmt.value, classes, class_defs)
        elif isinstance(stmt, AttributeAssign):
            _walk_expr_for_classes(stmt.obj, classes, class_defs)
            _walk_expr_for_classes(stmt.value, classes, class_defs)
        elif isinstance(stmt, SubscriptAssign):
            _walk_expr_for_classes(stmt.target, classes, class_defs)
            _walk_expr_for_classes(stmt.index, classes, class_defs)
            _walk_expr_for_classes(stmt.value, classes, class_defs)
        elif isinstance(stmt, TupleUnpack):
            _walk_expr_for_classes(stmt.value, classes, class_defs)
        elif isinstance(stmt, ExprStmt):
            _walk_expr_for_classes(stmt.expr, classes, class_defs)
        elif isinstance(stmt, Return) and stmt.value is not None:
            _walk_expr_for_classes(stmt.value, classes, class_defs)
        elif isinstance(stmt, If):
            _walk_expr_for_classes(stmt.test, classes, class_defs)
            _walk_stmts_for_classes(stmt.body, classes, class_defs)
            _walk_stmts_for_classes(stmt.orelse, classes, class_defs)
        elif isinstance(stmt, (While, For, ParFor)):
            _walk_expr_for_classes(stmt.test if isinstance(stmt, While) else stmt.iter_expr, classes, class_defs)
            _walk_stmts_for_classes(stmt.body, classes, class_defs)
        elif isinstance(stmt, ParallelBlock):
            _walk_stmts_for_classes(stmt.body, classes, class_defs)
        elif isinstance(stmt, Print):
            _walk_expr_for_classes(stmt.value, classes, class_defs)
        elif isinstance(stmt, Try):
            _walk_stmts_for_classes(stmt.body, classes, class_defs)
            _walk_stmts_for_classes(stmt.finalbody, classes, class_defs)
        elif isinstance(stmt, Raise) and stmt.value is not None:
            _walk_expr_for_classes(stmt.value, classes, class_defs)
        elif isinstance(stmt, UnsafeBlock):
            _walk_stmts_for_classes(stmt.body, classes, class_defs)


def collect_used_class_names(program: Program) -> set[str]:
    """Collect concrete class names referenced in the program."""
    class_defs = {class_def.name for class_def in program.classes if not class_def.type_params}
    used = set(class_defs)
    for class_def in program.classes:
        if class_def.type_params:
            continue
        for _name, ann, _borrow in class_def.fields:
            if isinstance(ann, TypeParam) and ann.name in class_defs:
                used.add(ann.name)
        for method in class_def.methods:
            for param in method.params:
                if param.type is not None and isinstance(param.type, TypeParam):
                    if param.type.name in class_defs:
                        used.add(param.type.name)
            _walk_stmts_for_classes(method.body, used, class_defs)
    for function in program.functions:
        for param in function.params:
            if param.type is not None and isinstance(param.type, TypeParam):
                if param.type.name in class_defs:
                    used.add(param.type.name)
        _walk_stmts_for_classes(function.body, used, class_defs)
    _walk_stmts_for_classes(program.top_level, used, class_defs)
    for alias in program.type_aliases:
        if isinstance(alias.target, TypeParam) and alias.target.name in class_defs:
            used.add(alias.target.name)
    return used


def _class_field_annotations(program: Program) -> dict[str, list[tuple[str, TypeAnnotation]]]:
    from magic.inheritance import flatten_fields

    class_defs = {class_def.name: class_def for class_def in program.classes}
    result: dict[str, list[tuple[str, TypeAnnotation]]] = {}
    for class_name, class_def in class_defs.items():
        if class_def.type_params:
            continue
        try:
            field_order = flatten_fields(class_def, class_defs)
        except Exception:
            continue
        result[class_name] = [(name, ann) for name, ann, _borrow in field_order]
    return result


def _class_field_not_send(program: Program) -> dict[str, set[str]]:
    return {
        class_def.name: set(class_def.field_not_send)
        for class_def in program.classes
        if class_def.field_not_send
    }


def blanket_applies_to_class(
    impl: ImplDef,
    class_name: str,
    *,
    program: Program,
    trait_impls: set[tuple[str, str]],
) -> bool:
    if not _is_blanket_impl(impl):
        return False
    if (impl.trait_name, class_name) in trait_impls and impl.class_name != class_name:
        return False
    param = impl.class_name
    bounds = impl.type_param_bounds.get(param, ())
    unsafe_send = {item.type_name for item in program.unsafe_impls if item.trait_name == "Send"}
    unsafe_sync = {item.type_name for item in program.unsafe_impls if item.trait_name == "Sync"}
    field_anns = _class_field_annotations(program)
    field_not_send = _class_field_not_send(program)
    for bound in bounds:
        if bound == "Send":
            if class_name in unsafe_send:
                continue
            if not is_send_annotation(
                TypeParam(class_name),
                class_field_annotations=field_anns,
                class_field_not_send=field_not_send,
                type_aliases={alias.name: alias.target for alias in program.type_aliases},
            ):
                return False
        elif bound == "Sync":
            if class_name in unsafe_sync:
                continue
            if not is_sync_annotation(
                TypeParam(class_name),
                class_field_annotations=field_anns,
                type_aliases={alias.name: alias.target for alias in program.type_aliases},
                unsafe_sync_types=unsafe_sync,
            ):
                return False
        elif (bound, class_name) not in trait_impls:
            return False
    return True


def resolve_trait_assoc_annotation(
    annotation: TypeAnnotation,
    *,
    trait_assoc_defs: dict[str, tuple[str, ...]],
    trait_assoc_impls: dict[tuple[str, str], dict[str, TypeAnnotation]],
    trait_impls: set[tuple[str, str]],
    impl_classes: list[str],
    type_aliases: dict[str, TypeAnnotation] | None = None,
    error_type: type[Exception] = MagicTypeError,
    type_param_bounds: dict[str, tuple[str, ...]] | None = None,
    self_class: str | None = None,
) -> TypeAnnotation:
    from magic.type_registry import resolve_type_annotation

    resolved = resolve_type_annotation(annotation, type_aliases=type_aliases or {})
    if isinstance(resolved, TypeParam):
        projection = assoc_projection_parts(resolved.name)
        if projection is not None:
            prefix, assoc_name = projection
            if prefix == "Self":
                if self_class is None:
                    raise error_type(
                        f"cannot resolve `Self.{assoc_name}` outside trait or impl body"
                    )
                impl_classes = [self_class]
                trait_candidates = [
                    trait_name
                    for trait_name, assoc_names in trait_assoc_defs.items()
                    if assoc_name in assoc_names and (trait_name, self_class) in trait_impls
                ]
                if not trait_candidates:
                    raise error_type(
                        f"type `{self_class}` does not implement a trait with associated type `{assoc_name}`"
                    )
                if len(trait_candidates) > 1:
                    raise error_type(
                        f"ambiguous `Self.{assoc_name}`: multiple traits declare `{assoc_name}` "
                        f"({', '.join(trait_candidates)})"
                    )
                trait_name = trait_candidates[0]
                bound = trait_assoc_impls.get((trait_name, self_class), {}).get(assoc_name)
                if bound is None:
                    raise error_type(
                        f"impl `{trait_name}` for `{self_class}` missing associated type `{assoc_name}`"
                    )
                return resolve_type_annotation(bound, type_aliases=type_aliases or {})
            if type_param_bounds and prefix in type_param_bounds:
                bounds = type_param_bounds[prefix]
                if not bounds:
                    raise error_type(
                        f"cannot resolve `{prefix}.{assoc_name}`: type parameter `{prefix}` is unbounded"
                    )
                matching = [
                    bound
                    for bound in bounds
                    if assoc_name in trait_assoc_defs.get(bound, ())
                ]
                if not matching:
                    raise error_type(
                        f"type parameter `{prefix}` has no bound declaring associated type `{assoc_name}`"
                    )
                if len(matching) > 1:
                    raise error_type(
                        f"ambiguous `{prefix}.{assoc_name}`: multiple bounds declare `{assoc_name}` "
                        f"({', '.join(matching)})"
                    )
                if not impl_classes:
                    return TypeParam(f"{matching[0]}__{assoc_name}")
                if len(impl_classes) > 1:
                    names = ", ".join(impl_classes)
                    raise error_type(
                        f"ambiguous `{prefix}.{assoc_name}`: multiple implementing types in scope ({names})"
                    )
                impl_class = impl_classes[0]
                trait_name = matching[0]
                if (trait_name, impl_class) not in trait_impls:
                    raise error_type(f"type `{impl_class}` does not implement trait `{trait_name}`")
                bound = trait_assoc_impls.get((trait_name, impl_class), {}).get(assoc_name)
                if bound is None:
                    raise error_type(
                        f"impl `{trait_name}` for `{impl_class}` missing associated type `{assoc_name}`"
                    )
                return resolve_type_annotation(bound, type_aliases=type_aliases or {})

    path = trait_assoc_path(annotation, trait_assoc_defs, type_aliases=type_aliases)
    if path is None:
        return annotation
    trait_name, assoc_name = path
    if assoc_name not in trait_assoc_defs.get(trait_name, ()):
        raise error_type(f"trait `{trait_name}` has no associated type `{assoc_name}`")
    if not impl_classes:
        raise error_type(
            f"cannot resolve `{trait_name}.{assoc_name}`: no type in scope implements `{trait_name}`"
        )
    if len(impl_classes) > 1:
        names = ", ".join(impl_classes)
        raise error_type(
            f"ambiguous `{trait_name}.{assoc_name}`: multiple types implement `{trait_name}` ({names})"
        )
    impl_class = impl_classes[0]
    if (trait_name, impl_class) not in trait_impls:
        raise error_type(f"type `{impl_class}` does not implement trait `{trait_name}`")
    bound = trait_assoc_impls.get((trait_name, impl_class), {}).get(assoc_name)
    if bound is None:
        raise error_type(
            f"impl `{trait_name}` for `{impl_class}` missing associated type `{assoc_name}`"
        )
    return resolve_type_annotation(bound, type_aliases=type_aliases or {})
