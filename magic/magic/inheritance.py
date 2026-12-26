"""Class inheritance helpers using Python-style C3 linearization."""

from __future__ import annotations

from magic.ast_nodes import ClassDef
from magic.errors import MagicCompileError


def _c3_merge(sequences: list[list[str]]) -> list[str]:
    """Merge parent MRO sequences using C3 linearization."""
    result: list[str] = []
    while True:
        non_empty = [seq for seq in sequences if seq]
        if not non_empty:
            return result
        candidate: str | None = None
        for seq in non_empty:
            head = seq[0]
            if not any(head in other[1:] for other in non_empty):
                candidate = head
                break
        if candidate is None:
            raise MagicCompileError("inconsistent method resolution order (C3)")
        result.append(candidate)
        for seq in non_empty:
            if seq[0] == candidate:
                del seq[0]


def compute_mro(class_name: str, class_defs: dict[str, ClassDef]) -> list[str]:
    """Return the C3 MRO for a class, including the class itself first."""
    class_def = class_defs[class_name]
    if not class_def.base_classes:
        return [class_name]

    sequences: list[list[str]] = []
    for base in class_def.base_classes:
        if base not in class_defs:
            raise MagicCompileError(f"undefined base class: {base}")
        sequences.append(compute_mro(base, class_defs))
    sequences.append(list(class_def.base_classes))
    return [class_name, *_c3_merge(sequences)]


def flatten_fields(
    class_def: ClassDef,
    class_defs: dict[str, ClassDef],
    *,
    field_orders: dict[str, list[tuple[str, object]]] | None = None,
) -> list[tuple[str, object]]:
    """Flatten inherited fields in MRO order using each class's declared fields."""
    del field_orders  # kept for call-site compatibility
    if not class_def.base_classes:
        return list(class_def.fields)

    mro = compute_mro(class_def.name, class_defs)
    merged: list[tuple[str, object, str | None]] = []
    seen: set[str] = set()
    for base_name in reversed(mro[1:]):
        base_def = class_defs[base_name]
        for name, field_type, borrow in base_def.fields:
            if name in seen:
                raise MagicCompileError(
                    f"field {name} conflicts in inheritance hierarchy of {class_def.name}"
                )
            seen.add(name)
            merged.append((name, field_type, borrow))

    for name, field_type, borrow in class_def.fields:
        if name in seen:
            raise MagicCompileError(
                f"field {name} already defined in a base class of {class_def.name}"
            )
        merged.append((name, field_type, borrow))
    return merged
