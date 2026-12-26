"""Magic language type definitions."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class MagicType(Enum):
    INT = "int"
    INT8 = "int8"
    INT16 = "int16"
    INT32 = "int"
    INT64 = "int64"
    UINT8 = "uint8"
    UINT16 = "uint16"
    UINT32 = "uint32"
    UINT64 = "uint64"
    FLOAT32 = "float32"
    FLOAT64 = "float64"
    BOOL = "bool"
    STR = "str"
    VOID = "void"
    TYPE = "type"
    CLASS = "class"
    LIST = "list"
    FN = "fn"
    OPTION = "option"
    RESULT = "result"
    TUPLE = "tuple"
    ENUM = "enum"
    CHAR = "uint8"
    BYTE = "uint8"


_TYPE_NAME_ALIASES: dict[str, MagicType] = {
    "int": MagicType.INT,
    "int32": MagicType.INT,
    "char": MagicType.UINT8,
    "byte": MagicType.UINT8,
}


@dataclass(frozen=True, eq=True)
class TypeParam:
    """A generic type parameter such as T in def identity[T](x: T)."""

    name: str


@dataclass(frozen=True, eq=True)
class GenericClassType:
    """A class specialization annotation, e.g. ``HashMap[str, int]``."""

    name: str
    type_args: tuple[TypeAnnotation, ...]


@dataclass(frozen=True, eq=True)
class ListType:
    """Homogeneous list type such as list[int] or list[Foo]."""

    element: ListElementAnnotation
    element_class: str | None = None


@dataclass(frozen=True, eq=True)
class RcType:
    """Shared-ownership reference-counted handle such as Rc[Foo]."""

    inner: TypeAnnotation


@dataclass(frozen=True, eq=True)
class ArcType:
    """Thread-safe shared-ownership handle such as Arc[Foo] (atomic reference count)."""

    inner: TypeAnnotation


@dataclass(frozen=True, eq=True)
class WeakType:
    """Non-owning weak handle such as weak[Foo]."""

    inner: TypeAnnotation


@dataclass(frozen=True, eq=True)
class FnParam:
    """A parameter in a function pointer type such as fn(ref x: int)."""

    type: TypeAnnotation
    borrow: str | None = None


@dataclass(frozen=True, eq=True)
class FnType:
    """Function pointer type such as fn(int, int) -> int."""

    params: tuple[FnParam, ...]
    return_type: TypeAnnotation


@dataclass(frozen=True, eq=True)
class OptionType:
    """Optional value type such as Option[int]."""

    inner: TypeAnnotation


@dataclass(frozen=True, eq=True)
class ResultType:
    """Result type such as Result[int, str]."""

    ok_type: TypeAnnotation
    err_type: TypeAnnotation


@dataclass(frozen=True, eq=True)
class TupleType:
    """Fixed-arity tuple type such as (int, str)."""

    elements: tuple[TypeAnnotation, ...]


@dataclass(frozen=True, eq=True)
class DynType:
    """Trait object type such as dyn Display."""

    trait_name: str


@dataclass(frozen=True, eq=True)
class EnumVariantSpec:
    """Single enum variant with optional payload fields."""

    name: str
    fields: tuple[tuple[str, TypeAnnotation], ...] = ()


@dataclass(frozen=True, eq=True)
class EnumType:
    """User-defined algebraic enum such as Color or Shape."""

    name: str
    variants: tuple[EnumVariantSpec, ...]

    def tag_of(self, variant_name: str) -> int:
        for index, variant in enumerate(self.variants):
            if variant.name == variant_name:
                return index
        raise KeyError(variant_name)


TypeAnnotation = (
    MagicType
    | TypeParam
    | GenericClassType
    | ListType
    | RcType
    | ArcType
    | WeakType
    | FnType
    | OptionType
    | ResultType
    | TupleType
    | DynType
    | EnumType
)
ListElementAnnotation = MagicType | ListType | FnType


def parse_type_name(name: str) -> MagicType:
    """Parse a type annotation name into a MagicType."""
    if name in _TYPE_NAME_ALIASES:
        return _TYPE_NAME_ALIASES[name]
    if name == "None":
        return MagicType.VOID
    if name == "list":
        return MagicType.LIST
    try:
        return MagicType(name)
    except ValueError as exc:
        raise ValueError(f"unknown type: {name}") from exc


def list_element_type(annotation: TypeAnnotation) -> MagicType:
    """Return the element type for a list annotation, defaulting to int."""
    if annotation == MagicType.LIST:
        return MagicType.INT
    if isinstance(annotation, ListType):
        inner = annotation.element
        if isinstance(inner, ListType):
            return MagicType.LIST
        if isinstance(inner, FnType):
            return MagicType.FN
        return inner
    raise ValueError(f"not a list type: {annotation}")


def list_element_class_name(annotation: ListType) -> str | None:
    """Return the concrete class name for list[Foo], if known."""
    inner = annotation.element
    if isinstance(inner, ListType):
        return list_element_class_name(inner)
    if inner == MagicType.CLASS:
        return annotation.element_class
    return None


def list_drop_metadata(
    annotation: ListType,
    class_type_ids: dict[str, int],
) -> tuple[int, int, int]:
    """Return (elem_kind, elem_type_id, nested_elem_kind) for magic_drop_list."""
    inner = annotation.element
    if isinstance(inner, ListType):
        nested_elem_kind = _list_elem_kind_value(list_element_type(inner))
        nested_type_id = 0
        class_name = list_element_class_name(inner)
        if class_name is not None:
            nested_type_id = class_type_ids.get(class_name, 0)
        return _list_elem_kind_value(MagicType.LIST), nested_type_id, nested_elem_kind
    elem_kind = _list_elem_kind_value(list_element_type(annotation))
    type_id = 0
    if inner == MagicType.CLASS:
        class_name = annotation.element_class
        if class_name is not None:
            type_id = class_type_ids.get(class_name, 0)
    return elem_kind, type_id, 0


def rc_inner_class_name(annotation: RcType) -> str | None:
    """Return the concrete class name for Rc[Foo], if known."""
    return _class_name_from_annotation(annotation.inner)


def arc_inner_class_name(annotation: ArcType) -> str | None:
    """Return the concrete class name for Arc[Foo], if known."""
    return _class_name_from_annotation(annotation.inner)


def weak_inner_class_name(annotation: WeakType) -> str | None:
    """Return the concrete class name for weak[Foo], if known."""
    return _class_name_from_annotation(annotation.inner)


def _class_name_from_annotation(annotation: TypeAnnotation) -> str | None:
    if isinstance(annotation, TypeParam):
        return annotation.name
    if annotation == MagicType.CLASS:
        return None
    if isinstance(annotation, RcType):
        return rc_inner_class_name(annotation)
    if isinstance(annotation, ArcType):
        return arc_inner_class_name(annotation)
    if isinstance(annotation, WeakType):
        return weak_inner_class_name(annotation)
    return None


def rc_types_compatible(expected: RcType, actual: RcType) -> bool:
    """Return True when two Rc annotations refer to the same inner class."""
    return rc_inner_class_name(expected) == rc_inner_class_name(actual)


def arc_types_compatible(expected: ArcType, actual: ArcType) -> bool:
    """Return True when two Arc annotations refer to the same inner class."""
    return arc_inner_class_name(expected) == arc_inner_class_name(actual)


def weak_matches_rc(weak: WeakType, rc: RcType) -> bool:
    """Return True when weak[T] can be created from Rc[T]."""
    return weak_inner_class_name(weak) == rc_inner_class_name(rc)


def _annotation_key(annotation: TypeAnnotation) -> tuple:
    """Build a hashable key for structural type comparison."""
    if isinstance(annotation, MagicType):
        return ("magic", annotation)
    if isinstance(annotation, TypeParam):
        return ("param", annotation.name)
    if isinstance(annotation, ListType):
        return (
            "list",
            _annotation_key(annotation.element),
            annotation.element_class,
        )
    if isinstance(annotation, RcType):
        return ("rc", _annotation_key(annotation.inner))
    if isinstance(annotation, ArcType):
        return ("arc", _annotation_key(annotation.inner))
    if isinstance(annotation, WeakType):
        return ("weak", _annotation_key(annotation.inner))
    if isinstance(annotation, FnType):
        return (
            "fn",
            tuple((param.borrow, _annotation_key(param.type)) for param in annotation.params),
            _annotation_key(annotation.return_type),
        )
    raise TypeError(f"unsupported annotation: {annotation!r}")


def annotations_structurally_equal(left: TypeAnnotation, right: TypeAnnotation) -> bool:
    """Return True when two annotations have the same structure."""
    return _annotation_key(left) == _annotation_key(right)


def fn_types_compatible(expected: FnType, actual: FnType) -> bool:
    """Return True when two function pointer types are assignment-compatible."""
    if len(expected.params) != len(actual.params):
        return False
    for expected_param, actual_param in zip(expected.params, actual.params, strict=True):
        if expected_param.borrow != actual_param.borrow:
            return False
        if not annotations_structurally_equal(expected_param.type, actual_param.type):
            return False
    return annotations_structurally_equal(expected.return_type, actual.return_type)


def _list_elem_kind_value(element: MagicType) -> int:
    if element == MagicType.STR:
        return 1
    if element == MagicType.LIST:
        return 2
    if element == MagicType.CLASS:
        return 3
    if element == MagicType.FN:
        return 4
    return 0


def mangle_generic(name: str, type_args: list[MagicType]) -> str:
    """Build a monomorphized symbol name such as identity__int."""
    suffix = "__".join(arg.value for arg in type_args)
    return f"{name}__{suffix}"


def annotation_mangle_token(annotation: TypeAnnotation) -> str:
    """Build one symbol-safe token identifying a concrete type argument.

    ``mangle_generic`` collapses every class to ``MagicType.CLASS``, which is
    fine while a type argument only selects an IR representation but not when it
    selects a monomorphized `Hash`/`Eq` impl: ``HashMap[Point, int]`` and
    ``HashMap[Line, int]`` must not share a name.
    """
    if isinstance(annotation, MagicType):
        return annotation.value
    if isinstance(annotation, TypeParam):
        return annotation.name
    if isinstance(annotation, ListType):
        return f"list_{annotation_mangle_token(annotation.element)}"
    if isinstance(annotation, RcType):
        return f"rc_{annotation_mangle_token(annotation.inner)}"
    if isinstance(annotation, ArcType):
        return f"arc_{annotation_mangle_token(annotation.inner)}"
    if isinstance(annotation, WeakType):
        return f"weak_{annotation_mangle_token(annotation.inner)}"
    if isinstance(annotation, OptionType):
        return f"opt_{annotation_mangle_token(annotation.inner)}"
    if isinstance(annotation, ResultType):
        ok = annotation_mangle_token(annotation.ok_type)
        err = annotation_mangle_token(annotation.err_type)
        return f"res_{ok}_{err}"
    if isinstance(annotation, TupleType):
        inner = "_".join(annotation_mangle_token(item) for item in annotation.elements)
        return f"tup_{inner}"
    if isinstance(annotation, EnumType):
        return f"enum_{annotation.name}"
    if isinstance(annotation, DynType):
        return f"dyn_{annotation.trait_name}"
    raise ValueError(f"cannot mangle type argument: {annotation!r}")


def mangle_generic_annotations(name: str, type_args: list[TypeAnnotation]) -> str:
    """Like ``mangle_generic`` but keeps class identity in the symbol name."""
    suffix = "__".join(annotation_mangle_token(arg) for arg in type_args)
    return f"{name}__{suffix}"


def is_send_annotation(
    annotation: TypeAnnotation,
    *,
    class_field_annotations: dict[str, list[tuple[str, TypeAnnotation]]] | None = None,
    class_field_not_send: dict[str, set[str]] | None = None,
    class_name: str | None = None,
    field_name: str | None = None,
    type_aliases: dict[str, TypeAnnotation] | None = None,
    _seen: frozenset[str] = frozenset(),
) -> bool:
    """Return True when a type may be moved across thread boundaries (Send)."""
    from magic.type_registry import resolve_type_annotation

    if (
        class_name is not None
        and field_name is not None
        and class_field_not_send is not None
        and field_name in class_field_not_send.get(class_name, set())
    ):
        return False

    resolved = resolve_type_annotation(annotation, type_aliases=type_aliases or {})
    if isinstance(resolved, RcType) or isinstance(resolved, WeakType):
        return False
    if isinstance(resolved, ArcType):
        return is_send_annotation(
            resolved.inner,
            class_field_annotations=class_field_annotations,
            class_field_not_send=class_field_not_send,
            type_aliases=type_aliases,
            _seen=_seen,
        )
    if isinstance(resolved, MagicType):
        return resolved not in {MagicType.CLASS, MagicType.FN}
    if isinstance(resolved, ListType):
        inner = resolved.element
        if isinstance(inner, MagicType):
            if inner == MagicType.CLASS:
                class_name = resolved.element_class
                if class_name is None or class_field_annotations is None:
                    return False
                return _class_fields_send(
                    class_name,
                    class_field_annotations=class_field_annotations,
                    class_field_not_send=class_field_not_send,
                    type_aliases=type_aliases,
                    _seen=_seen,
                )
            return is_send_annotation(
                inner,
                class_field_annotations=class_field_annotations,
                class_field_not_send=class_field_not_send,
                type_aliases=type_aliases,
                _seen=_seen,
            )
        return is_send_annotation(
            inner,
            class_field_annotations=class_field_annotations,
            class_field_not_send=class_field_not_send,
            type_aliases=type_aliases,
            _seen=_seen,
        )
    if isinstance(resolved, FnType):
        # A first-class function may carry an environment. Only sites that
        # know the concrete captures can establish Send for that value.
        return False
    children: tuple[TypeAnnotation, ...] | None = None
    if isinstance(resolved, OptionType):
        children = (resolved.inner,)
    elif isinstance(resolved, ResultType):
        children = (resolved.ok_type, resolved.err_type)
    elif isinstance(resolved, TupleType):
        children = resolved.elements
    elif isinstance(resolved, EnumType):
        children = tuple(ann for variant in resolved.variants for _, ann in variant.fields)
    if children is not None:
        return all(
            is_send_annotation(
                child, class_field_annotations=class_field_annotations,
                class_field_not_send=class_field_not_send, type_aliases=type_aliases,
                _seen=_seen,
            )
            for child in children
        )
    if isinstance(resolved, TypeParam):
        if resolved.name in (type_aliases or {}):
            return is_send_annotation(
                (type_aliases or {})[resolved.name],
                class_field_annotations=class_field_annotations,
                class_field_not_send=class_field_not_send,
                type_aliases=type_aliases,
                _seen=_seen,
            )
        if class_field_annotations is not None and resolved.name in class_field_annotations:
            return _class_fields_send(
                resolved.name,
                class_field_annotations=class_field_annotations,
                class_field_not_send=class_field_not_send,
                type_aliases=type_aliases,
                _seen=_seen,
            )
        return False
    return False


def _class_fields_send(
    class_name: str,
    *,
    class_field_annotations: dict[str, list[tuple[str, TypeAnnotation]]],
    class_field_not_send: dict[str, set[str]] | None = None,
    type_aliases: dict[str, TypeAnnotation] | None,
    _seen: frozenset[str] = frozenset(),
) -> bool:
    if class_name in _seen:
        return True
    fields = class_field_annotations.get(class_name, [])
    for field_name, field_ann in fields:
        if not is_send_annotation(
            field_ann,
            class_field_annotations=class_field_annotations,
            class_field_not_send=class_field_not_send,
            class_name=class_name,
            field_name=field_name,
            type_aliases=type_aliases,
            _seen=_seen | {class_name},
        ):
            return False
    return True


def is_sync_annotation(
    annotation: TypeAnnotation,
    *,
    class_field_annotations: dict[str, list[tuple[str, TypeAnnotation]]] | None = None,
    type_aliases: dict[str, TypeAnnotation] | None = None,
    unsafe_sync_types: set[str] | None = None,
) -> bool:
    """Return True when shared references to T may cross threads (Sync)."""
    from magic.type_registry import resolve_type_annotation

    resolved = resolve_type_annotation(annotation, type_aliases=type_aliases or {})
    if isinstance(resolved, TypeParam):
        if unsafe_sync_types and resolved.name in unsafe_sync_types:
            return True
        if class_field_annotations is not None and resolved.name in class_field_annotations:
            return _class_fields_sync(
                resolved.name,
                class_field_annotations=class_field_annotations,
                type_aliases=type_aliases,
                unsafe_sync_types=unsafe_sync_types,
            )
        if resolved.name in (type_aliases or {}):
            return is_sync_annotation(
                (type_aliases or {})[resolved.name],
                class_field_annotations=class_field_annotations,
                type_aliases=type_aliases,
                unsafe_sync_types=unsafe_sync_types,
            )
        return False
    if isinstance(resolved, RcType) or isinstance(resolved, WeakType):
        return False
    if isinstance(resolved, ArcType):
        inner = resolved.inner
        if isinstance(inner, TypeParam) and inner.name == "Mutex":
            return True
        return is_sync_annotation(
            inner,
            class_field_annotations=class_field_annotations,
            type_aliases=type_aliases,
            unsafe_sync_types=unsafe_sync_types,
        )
    if isinstance(resolved, MagicType):
        if resolved in {MagicType.STR, MagicType.TYPE, MagicType.FN}:
            return True
        if resolved == MagicType.CLASS:
            return False
        return True
    if isinstance(resolved, ListType):
        inner = resolved.element
        if isinstance(inner, MagicType) and inner == MagicType.CLASS:
            class_name = resolved.element_class
            if class_name is None or class_field_annotations is None:
                return False
            return _class_fields_sync(
                class_name,
                class_field_annotations=class_field_annotations,
                type_aliases=type_aliases,
                unsafe_sync_types=unsafe_sync_types,
            )
        return is_sync_annotation(
            inner,
            class_field_annotations=class_field_annotations,
            type_aliases=type_aliases,
            unsafe_sync_types=unsafe_sync_types,
        )
    if isinstance(resolved, FnType):
        return True
    if isinstance(resolved, EnumType):
        for variant in resolved.variants:
            for _, field_ann in variant.fields:
                if not is_sync_annotation(
                    field_ann,
                    class_field_annotations=class_field_annotations,
                    type_aliases=type_aliases,
                    unsafe_sync_types=unsafe_sync_types,
                ):
                    return False
        return True
    return False


def _class_fields_sync(
    class_name: str,
    *,
    class_field_annotations: dict[str, list[tuple[str, TypeAnnotation]]],
    type_aliases: dict[str, TypeAnnotation] | None,
    unsafe_sync_types: set[str] | None,
) -> bool:
    if unsafe_sync_types and class_name in unsafe_sync_types:
        return True
    fields = class_field_annotations.get(class_name, [])
    for _, field_ann in fields:
        if not is_sync_annotation(
            field_ann,
            class_field_annotations=class_field_annotations,
            type_aliases=type_aliases,
            unsafe_sync_types=unsafe_sync_types,
        ):
            return False
    return True


def function_def_to_fn_type(function, *, class_name: str | None = None) -> FnType:
    """Build an FnType from a FunctionDef AST node."""
    params: list[FnParam] = []
    param_items = list(function.params)
    if class_name is not None and param_items and param_items[0].name == "self":
        param_items = param_items[1:]
    for param in param_items:
        params.append(
            FnParam(
                type=param.type or MagicType.INT,
                borrow=param.borrow,
            )
        )
    return FnType(
        params=tuple(params),
        return_type=function.return_type or MagicType.INT,
    )
