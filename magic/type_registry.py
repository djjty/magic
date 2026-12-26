"""Global type_id registry and runtime type name table for Magic reflection."""

from __future__ import annotations

from llvmlite import ir

from magic.types import FnParam, FnType, ListType, MagicType, ArcType, OptionType, RcType, ResultType, TupleType, TypeAnnotation, TypeParam, WeakType, parse_type_name

# Hidden object header field index in every class struct payload.
OBJ_TYPE_ID_FIELD: int = 0

# Per-program class type_ids start at 1; primitives use a fixed high range.
PRIMITIVE_TYPE_ID_START: int = 256

_PRIMITIVE_ENTRIES: list[tuple[str, MagicType | str]] = [
    ("void", MagicType.VOID),
    ("bool", MagicType.BOOL),
    ("int8", MagicType.INT8),
    ("int16", MagicType.INT16),
    ("int32", MagicType.INT),
    ("int64", MagicType.INT64),
    ("uint8", MagicType.UINT8),
    ("uint16", MagicType.UINT16),
    ("uint32", MagicType.UINT32),
    ("uint64", MagicType.UINT64),
    ("float32", MagicType.FLOAT32),
    ("float64", MagicType.FLOAT64),
    ("str", MagicType.STR),
    ("list", "list"),
    ("type", MagicType.TYPE),
]


def build_primitive_type_ids() -> tuple[dict[MagicType, int], dict[str, int], dict[int, str]]:
    """Return (magic_type->id, name->id, id->name) for fixed primitive types."""
    magic_to_id: dict[MagicType, int] = {}
    name_to_id: dict[str, int] = {}
    id_to_name: dict[int, str] = {}
    for index, (name, key) in enumerate(_PRIMITIVE_ENTRIES):
        type_id = PRIMITIVE_TYPE_ID_START + index
        id_to_name[type_id] = name
        name_to_id[name] = type_id
        if isinstance(key, MagicType):
            magic_to_id[key] = type_id
        else:
            name_to_id[key] = type_id
    return magic_to_id, name_to_id, id_to_name


MAGIC_TYPE_IDS, PRIMITIVE_NAME_TO_ID, PRIMITIVE_ID_TO_NAME = build_primitive_type_ids()


def is_known_type_name(name: str, *, class_names: set[str], type_aliases: set[str]) -> bool:
    """Return True when ``name`` can appear as a ``type`` value."""
    if name in type_aliases or name in class_names:
        return True
    try:
        parse_type_name(name)
        return True
    except ValueError:
        return False


def resolve_type_value_name(
    name: str,
    *,
    class_names: set[str],
    type_aliases: dict[str, TypeAnnotation],
) -> TypeAnnotation | str | None:
    """Resolve a type-value name to an annotation, class name, or None."""
    if name in type_aliases:
        return _resolve_alias(type_aliases[name], type_aliases)
    if name in class_names:
        return name
    try:
        return parse_type_name(name)
    except ValueError:
        return None


def _resolve_alias(annotation: TypeAnnotation, aliases: dict[str, TypeAnnotation]) -> TypeAnnotation:
    if isinstance(annotation, TypeParam) and annotation.name in aliases:
        return _resolve_alias(aliases[annotation.name], aliases)
    return annotation


def resolve_type_annotation(
    annotation: TypeAnnotation,
    *,
    type_aliases: dict[str, TypeAnnotation],
) -> TypeAnnotation:
    """Expand type aliases in an annotation."""
    if isinstance(annotation, TypeParam) and annotation.name in type_aliases:
        return resolve_type_annotation(type_aliases[annotation.name], type_aliases=type_aliases)
    if isinstance(annotation, ListType):
        inner = annotation.element
        if isinstance(inner, TypeParam) and inner.name in type_aliases:
            resolved = resolve_type_annotation(type_aliases[inner.name], type_aliases=type_aliases)
            if isinstance(resolved, MagicType):
                return ListType(
                    element=resolved,
                    element_class=annotation.element_class if resolved == MagicType.CLASS else None,
                )
            if isinstance(resolved, ListType):
                return ListType(element=resolved)
        return annotation
    if isinstance(annotation, (RcType, WeakType, ArcType)):
        inner = resolve_type_annotation(annotation.inner, type_aliases=type_aliases)
        if isinstance(annotation, RcType):
            return RcType(inner=inner)
        if isinstance(annotation, ArcType):
            return ArcType(inner=inner)
        return WeakType(inner=inner)
    if isinstance(annotation, FnType):
        resolved_params = tuple(
            FnParam(
                type=resolve_type_annotation(param.type, type_aliases=type_aliases),
                borrow=param.borrow,
            )
            for param in annotation.params
        )
        return FnType(
            params=resolved_params,
            return_type=resolve_type_annotation(annotation.return_type, type_aliases=type_aliases),
        )
    if isinstance(annotation, OptionType):
        return OptionType(
            inner=resolve_type_annotation(annotation.inner, type_aliases=type_aliases)
        )
    if isinstance(annotation, ResultType):
        return ResultType(
            ok_type=resolve_type_annotation(annotation.ok_type, type_aliases=type_aliases),
            err_type=resolve_type_annotation(annotation.err_type, type_aliases=type_aliases),
        )
    if isinstance(annotation, TupleType):
        return TupleType(
            elements=tuple(
                resolve_type_annotation(element, type_aliases=type_aliases)
                for element in annotation.elements
            )
        )
    return annotation


def type_id_for_annotation(
    annotation: TypeAnnotation,
    *,
    class_type_ids: dict[str, int],
) -> int:
    """Map a resolved type annotation to its runtime type_id."""
    if isinstance(annotation, str):
        return class_type_ids.get(annotation, 0)
    if isinstance(annotation, ListType):
        return PRIMITIVE_NAME_TO_ID["list"]
    if isinstance(annotation, (RcType, WeakType, ArcType)):
        inner_name = annotation.inner
        if isinstance(inner_name, TypeParam):
            return class_type_ids.get(inner_name.name, 0)
        if inner_name == MagicType.CLASS:
            return 0
        if isinstance(inner_name, MagicType):
            return MAGIC_TYPE_IDS.get(inner_name, 0)
        return 0
    if isinstance(annotation, TypeParam):
        return class_type_ids.get(annotation.name, 0)
    if isinstance(annotation, MagicType):
        return MAGIC_TYPE_IDS.get(annotation, 0)
    return 0


def type_id_for_magic_type(
    magic_type: MagicType,
    *,
    class_type_ids: dict[str, int],
    class_name: str | None = None,
) -> int:
    """Map a MagicType (and optional class name) to a runtime type_id."""
    if magic_type == MagicType.CLASS and class_name is not None:
        return class_type_ids.get(class_name, 0)
    return MAGIC_TYPE_IDS.get(magic_type, 0)


def merge_type_name_table(
    class_type_ids: dict[str, int],
    *,
    id_to_class: dict[int, str] | None = None,
) -> dict[int, str]:
    """Build id->display-name table for primitives and program classes."""
    table = dict(PRIMITIVE_ID_TO_NAME)
    reverse = id_to_class if id_to_class is not None else {tid: name for name, tid in class_type_ids.items()}
    for type_id, class_name in reverse.items():
        table[type_id] = class_name
    return table


def isinstance_matching_type_ids(
    target_class: str,
    *,
    class_type_ids: dict[str, int],
    class_mros: dict[str, list[str]],
) -> list[int]:
    """Return runtime type_ids whose instances satisfy isinstance(_, target_class)."""
    matching: list[int] = []
    for class_name, type_id in class_type_ids.items():
        mro = class_mros.get(class_name, [class_name])
        if target_class in mro:
            matching.append(type_id)
    return matching


def declare_type_name_table(
    module: ir.Module,
    type_id_to_name: dict[int, str],
) -> ir.GlobalVariable:
    """Emit a global i8** table mapping type_id to a constant type name string."""
    int_type = ir.IntType(32)
    char_type = ir.IntType(8)
    char_ptr_type = char_type.as_pointer()

    if not type_id_to_name:
        empty = ir.GlobalVariable(module, char_ptr_type, name="magic_type_names.empty")
        empty.linkage = "private"
        empty.global_constant = True
        empty.initializer = ir.Constant(char_ptr_type, None)
        return empty

    max_id = max(type_id_to_name)
    string_globals: list[ir.GlobalVariable] = []
    for type_id in range(max_id + 1):
        name = type_id_to_name.get(type_id, "unknown")
        encoded = (name + "\0").encode("utf-8")
        str_type = ir.ArrayType(char_type, len(encoded))
        global_var = ir.GlobalVariable(module, str_type, name=f"magic.type_name.{type_id}")
        global_var.linkage = "private"
        global_var.global_constant = True
        global_var.initializer = ir.Constant(str_type, bytearray(encoded))
        string_globals.append(global_var)

    table_type = ir.ArrayType(char_ptr_type, max_id + 1)
    table = ir.GlobalVariable(module, table_type, name="magic_type_names")
    table.linkage = "private"
    table.global_constant = True
    entries = []
    for index, global_var in enumerate(string_globals):
        entries.append(
            global_var.gep(
                [ir.Constant(int_type, 0), ir.Constant(int_type, 0)],
            )
        )
    table.initializer = ir.Constant(table_type, entries)
    return table
