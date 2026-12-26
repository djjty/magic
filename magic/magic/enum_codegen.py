"""Tagged-union enum IR helpers for RFC 001 codegen."""

from __future__ import annotations

from magic.ast_nodes import Attribute, Call, Expr, MethodCall, Name
from magic.types import EnumType, TypeAnnotation, TypeParam


def enum_type_for_name(
    enum_types: dict[str, EnumType],
    type_aliases: dict[str, TypeAnnotation],
    name: str,
) -> EnumType | None:
    if name in enum_types:
        return enum_types[name]
    alias = type_aliases.get(name)
    if isinstance(alias, TypeParam) and alias.name.startswith("__enum_"):
        enum_name = alias.name[len("__enum_") :]
        return enum_types.get(enum_name)
    return None


def parse_enum_pattern(
    pattern: Expr,
    enum_types: dict[str, EnumType],
) -> tuple[str, str, list[str]] | str | None:
    """Return (enum, variant, field_names), '_' for wildcard, or None."""
    if isinstance(pattern, Name) and pattern.id == "_":
        return "_"
    if isinstance(pattern, MethodCall) and isinstance(pattern.obj, Name):
        if pattern.obj.id in enum_types and pattern.method in {v.name for v in enum_types[pattern.obj.id].variants}:
            field_names = [name.id for name in pattern.args if isinstance(name, Name)]
            return pattern.obj.id, pattern.method, field_names
    if isinstance(pattern, Call) and isinstance(pattern.func, Attribute):
        obj = pattern.func.obj
        if isinstance(obj, Name) and obj.id in enum_types:
            variant = pattern.func.attr
            field_names = [name.id for name in pattern.args if isinstance(name, Name)]
            return obj.id, variant, field_names
    if isinstance(pattern, Attribute) and isinstance(pattern.obj, Name):
        if pattern.obj.id in enum_types:
            return pattern.obj.id, pattern.attr, []
    return None


def enum_field_annotations(enum_type: EnumType, variant_name: str) -> list[tuple[str, TypeAnnotation]]:
    for variant in enum_type.variants:
        if variant.name == variant_name:
            return list(variant.fields)
    return []


def max_payload_fields(enum_type: EnumType) -> list[tuple[str, TypeAnnotation]]:
    """Flatten payload slots using the widest variant field list."""
    widest: list[tuple[str, TypeAnnotation]] = []
    for variant in enum_type.variants:
        if len(variant.fields) > len(widest):
            widest = list(variant.fields)
    return widest
