"""Lower ``trait`` / ``impl`` into class methods (Gen2 static dispatch MVP)."""

from __future__ import annotations

from dataclasses import replace

from magic.ast_nodes import ClassDef, FunctionDef, ImplDef, Program, TraitDef
from magic.generics import substitute_annotation, substitute_impl_method
from magic.trait_check import (
    _is_blanket_impl,
    blanket_applies_to_class,
    collect_used_class_names,
)


def _substitute_assoc_types(
    assoc_types: dict[str, object],
    *,
    type_param: str,
    concrete_class: str,
    type_param_bounds: dict[str, tuple[str, ...]],
    trait_assoc_defs: dict[str, tuple[str, ...]],
    trait_assoc_impls: dict[tuple[str, str], dict],
) -> dict[str, object]:
    from magic.types import MagicType, TypeAnnotation

    type_mapping = {type_param: MagicType.CLASS}
    class_name_mapping = {"Self": concrete_class, type_param: concrete_class}
    result: dict[str, object] = {}
    for name, bound in assoc_types.items():
        if not isinstance(bound, TypeAnnotation):
            result[name] = bound
            continue
        result[name] = substitute_annotation(
            bound,
            type_mapping,
            class_name_mapping=class_name_mapping,
            type_param_bounds=type_param_bounds,
            trait_assoc_defs=trait_assoc_defs,
            trait_assoc_impls=trait_assoc_impls,
        )
    return result


def _merge_impl_into_class(
    class_index: dict[str, ClassDef],
    impl: ImplDef,
    *,
    trait_assoc_impls: dict[tuple[str, str], dict],
) -> None:
    class_def = class_index.get(impl.class_name)
    if class_def is None:
        return
    existing = {method.name for method in class_def.methods}
    merged = list(class_def.methods)
    for method in impl.methods:
        if method.name in existing:
            merged = [m for m in merged if m.name != method.name]
        merged.append(method)
    class_index[impl.class_name] = replace(class_def, methods=merged)
    if impl.associated_types:
        trait_assoc_impls[(impl.trait_name, impl.class_name)] = dict(impl.associated_types)


def _instantiate_blanket_impl(
    impl: ImplDef,
    concrete_class: str,
    *,
    trait_assoc_defs: dict[str, tuple[str, ...]],
    trait_assoc_impls: dict[tuple[str, str], dict],
) -> ImplDef:
    type_param = impl.class_name
    methods = [
        substitute_impl_method(
            method,
            type_param=type_param,
            concrete_class=concrete_class,
            type_param_bounds=impl.type_param_bounds,
            trait_assoc_defs=trait_assoc_defs,
            trait_assoc_impls=trait_assoc_impls,
        )
        for method in impl.methods
    ]
    associated_types = _substitute_assoc_types(
        dict(impl.associated_types),
        type_param=type_param,
        concrete_class=concrete_class,
        type_param_bounds=impl.type_param_bounds,
        trait_assoc_defs=trait_assoc_defs,
        trait_assoc_impls=trait_assoc_impls,
    )
    return ImplDef(
        trait_name=impl.trait_name,
        class_name=concrete_class,
        methods=methods,
        type_params=[],
        type_param_bounds={},
        associated_types=associated_types,  # type: ignore[arg-type]
        line=impl.line,
        col=impl.col,
    )


def lower_traits(program: Program) -> Program:
    """Merge ``impl Trait for Type`` methods into the target class."""
    trait_assoc_defs = {
        trait.name: tuple(trait.associated_types.keys()) for trait in program.traits
    }
    trait_assoc_impls: dict[tuple[str, str], dict] = dict(program.trait_assoc_impls)
    if not program.impls:
        return replace(
            program,
            trait_assoc_defs=trait_assoc_defs or program.trait_assoc_defs,
            trait_assoc_impls=trait_assoc_impls,
        )

    class_index = {class_def.name: class_def for class_def in program.classes}
    trait_impls = set(program.trait_impls)
    blanket_trait_impls: dict[tuple[str, str], ImplDef] = dict(program.blanket_trait_impls)
    expanded_impls: list[ImplDef] = []
    used_classes = collect_used_class_names(program)

    concrete_impls = [impl for impl in program.impls if not _is_blanket_impl(impl)]
    blanket_impls = [impl for impl in program.impls if _is_blanket_impl(impl)]

    for impl in concrete_impls:
        trait_impls.add((impl.trait_name, impl.class_name))
        _merge_impl_into_class(class_index, impl, trait_assoc_impls=trait_assoc_impls)
        expanded_impls.append(impl)

    for impl in blanket_impls:
        for class_name in sorted(used_classes):
            if (impl.trait_name, class_name) in trait_impls:
                continue
            if not blanket_applies_to_class(
                impl,
                class_name,
                program=program,
                trait_impls=trait_impls,
            ):
                continue
            synthetic = _instantiate_blanket_impl(
                impl,
                class_name,
                trait_assoc_defs=trait_assoc_defs,
                trait_assoc_impls=trait_assoc_impls,
            )
            trait_impls.add((impl.trait_name, class_name))
            blanket_trait_impls[(impl.trait_name, class_name)] = impl
            _merge_impl_into_class(class_index, synthetic, trait_assoc_impls=trait_assoc_impls)
            expanded_impls.append(synthetic)

    return replace(
        program,
        classes=list(class_index.values()),
        impls=expanded_impls,
        trait_impls=trait_impls,
        trait_assoc_defs=trait_assoc_defs,
        trait_assoc_impls=trait_assoc_impls,
        blanket_trait_impls=blanket_trait_impls,
        blanket_impl_templates=blanket_impls,
    )
