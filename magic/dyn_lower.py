"""Lower ``dyn Trait`` into synthetic trait-object classes (RFC 002)."""

from __future__ import annotations

from dataclasses import replace

from magic.ast_nodes import (
    AnnAssign,
    Assign,
    ClassDef,
    Constant,
    FunctionDef,
    Param,
    Pass,
    Program,
    Return,
    TraitDef,
    TypeAlias,
)
from magic.errors import MagicCompileError
from magic.types import (
    ArcType,
    DynType,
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
)


def dyn_class_name(trait_name: str) -> str:
    return f"__dyn_{trait_name}"


def box_function_name(trait_name: str, class_name: str) -> str:
    return f"__dyn_box_{trait_name}_{class_name}"


def _replace_dyn_annotations(annotation: TypeAnnotation) -> TypeAnnotation:
    if isinstance(annotation, DynType):
        return TypeParam(dyn_class_name(annotation.trait_name))
    if isinstance(annotation, TypeParam) and annotation.name.startswith("__dyn_"):
        return annotation
    return annotation


def _rewrite_function_params(function: FunctionDef) -> FunctionDef:
    params = [
        replace(param, type=_replace_dyn_annotations(param.type) if param.type else None)
        for param in function.params
    ]
    return_type = function.return_type
    if return_type is not None:
        return_type = _replace_dyn_annotations(return_type)
    return replace(function, params=params, return_type=return_type)


def _rewrite_stmt_annotation(stmt: AnnAssign) -> AnnAssign:
    return replace(stmt, type=_replace_dyn_annotations(stmt.type))


def _rewrite_function(function: FunctionDef) -> FunctionDef:
    updated = _rewrite_function_params(function)
    body: list = []
    for stmt in updated.body:
        if isinstance(stmt, AnnAssign):
            body.append(_rewrite_stmt_annotation(stmt))
        elif isinstance(stmt, Assign):
            body.append(stmt)
        elif isinstance(stmt, FunctionDef):
            body.append(_rewrite_function(stmt))
        else:
            body.append(stmt)
    return replace(updated, body=body)


def _rewrite_class(class_def: ClassDef) -> ClassDef:
    fields = [
        (name, _replace_dyn_annotations(ann), borrow)
        for name, ann, borrow in class_def.fields
    ]
    methods = [_rewrite_function(method) for method in class_def.methods]
    return replace(class_def, fields=fields, methods=methods)


def _rewrite_program_types(program: Program) -> Program:
    type_aliases = [
        TypeAlias(name=alias.name, target=_replace_dyn_annotations(alias.target), line=alias.line, col=alias.col)
        for alias in program.type_aliases
    ]
    functions = [_rewrite_function(func) for func in program.functions]
    classes = [_rewrite_class(class_def) for class_def in program.classes]
    return replace(program, type_aliases=type_aliases, functions=functions, classes=classes)


def _check_object_safe(trait: TraitDef) -> None:
    for method in trait.methods:
        if method.type_params:
            raise MagicCompileError(
                f"trait `{trait.name}` method `{method.name}` is not object-safe: generic method"
            )
        for param in method.params:
            if param.name == "self" and param.borrow is None:
                raise MagicCompileError(
                    f"trait `{trait.name}` method `{method.name}` is not object-safe: by-value self"
                )
            if param.type is not None and isinstance(param.type, TypeParam) and param.type.name == "Self":
                raise MagicCompileError(
                    f"trait `{trait.name}` method `{method.name}` is not object-safe: Self parameter"
                )
        if method.return_type is not None and isinstance(method.return_type, TypeParam):
            if method.return_type.name == "Self":
                raise MagicCompileError(
                    f"trait `{trait.name}` method `{method.name}` is not object-safe: Self return"
                )


def _walk_type_annotation(annotation: TypeAnnotation, visitor) -> None:
    visitor(annotation)
    if isinstance(annotation, ListType):
        _walk_type_annotation(annotation.element, visitor)  # type: ignore[arg-type]
    elif isinstance(annotation, (RcType, WeakType, ArcType)):
        _walk_type_annotation(annotation.inner, visitor)
    elif isinstance(annotation, FnType):
        for param in annotation.params:
            _walk_type_annotation(param.type, visitor)
        _walk_type_annotation(annotation.return_type, visitor)
    elif isinstance(annotation, OptionType):
        _walk_type_annotation(annotation.inner, visitor)
    elif isinstance(annotation, ResultType):
        _walk_type_annotation(annotation.ok_type, visitor)
        _walk_type_annotation(annotation.err_type, visitor)
    elif isinstance(annotation, TupleType):
        for element in annotation.elements:
            _walk_type_annotation(element, visitor)


def _program_uses_dyn(program: Program) -> bool:
    found = False

    def visit(annotation: TypeAnnotation) -> None:
        nonlocal found
        if isinstance(annotation, DynType):
            found = True

    for alias in program.type_aliases:
        _walk_type_annotation(alias.target, visit)
    for function in program.functions:
        for param in function.params:
            if param.type is not None:
                _walk_type_annotation(param.type, visit)
        if function.return_type is not None:
            _walk_type_annotation(function.return_type, visit)
    for class_def in program.classes:
        for _name, ann, _borrow in class_def.fields:
            _walk_type_annotation(ann, visit)
        for method in class_def.methods:
            for param in method.params:
                if param.type is not None:
                    _walk_type_annotation(param.type, visit)
            if method.return_type is not None:
                _walk_type_annotation(method.return_type, visit)
    return found


def lower_dyn(program: Program) -> Program:
    """Inject vtable-backed trait object classes for ``dyn Trait`` annotations."""
    if not program.traits or not _program_uses_dyn(program):
        return replace(program, traits=[], impls=[])

    impls_by_trait: dict[str, list[tuple[str, list[FunctionDef]]]] = {}
    dyn_impl_map: dict[str, list[str]] = {}
    for impl in program.impls:
        methods = [m for m in impl.methods if m.name]
        if not methods:
            continue
        impls_by_trait.setdefault(impl.trait_name, []).append((impl.class_name, methods))
        dyn_impl_map.setdefault(impl.trait_name, [])
        if impl.class_name not in dyn_impl_map[impl.trait_name]:
            dyn_impl_map[impl.trait_name].append(impl.class_name)

    injected_classes: list[ClassDef] = []
    injected_functions: list[FunctionDef] = []

    for trait in program.traits:
        if not trait.methods:
            continue
        _check_object_safe(trait)
        dyn_name = dyn_class_name(trait.name)
        if any(class_def.name == dyn_name for class_def in program.classes):
            continue

        vtable_fields = [(f"vt_{method.name}", MagicType.INT64, None) for method in trait.methods]
        dispatch_methods = [
            FunctionDef(
                name=method.name,
                type_params=[],
                params=[Param(name="self")],
                return_type=method.return_type or MagicType.INT,
                body=[Return(value=Constant(value=0))],
            )
            for method in trait.methods
        ]
        injected_classes.append(
            ClassDef(
                name=dyn_name,
                type_params=[],
                base_classes=[],
                fields=[("data", MagicType.INT64, None), *vtable_fields],
                methods=dispatch_methods,
            )
        )

        for class_name, _impl_methods in impls_by_trait.get(trait.name, []):
            injected_functions.append(
                FunctionDef(
                    name=box_function_name(trait.name, class_name),
                    type_params=[],
                    params=[Param(name="obj", type=TypeParam(class_name))],
                    return_type=TypeParam(dyn_name),
                    body=[Pass()],
                    is_private=True,
                )
            )

    if not injected_classes and not injected_functions:
        return _rewrite_program_types(program)

    return _rewrite_program_types(
        replace(
            program,
            classes=list(program.classes) + injected_classes,
            functions=list(program.functions) + injected_functions,
            dyn_impl_map=dyn_impl_map,
            traits=[],
            impls=[],
        )
    )
