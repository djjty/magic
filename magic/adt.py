"""Built-in Option[T] and Result[T, E] ADT helpers (Gen1 bootstrap)."""

from __future__ import annotations

from magic.types import MagicType, OptionType, ResultType, TupleType, TypeAnnotation, TypeParam

OPTION_TAG_NONE = 0
OPTION_TAG_SOME = 1
RESULT_TAG_OK = 0
RESULT_TAG_ERR = 1


def _type_key(annotation: TypeAnnotation) -> str:
    if isinstance(annotation, MagicType):
        return annotation.value
    if isinstance(annotation, TypeParam):
        return annotation.name
    if isinstance(annotation, OptionType):
        return f"Option[{_type_key(annotation.inner)}]"
    if isinstance(annotation, ResultType):
        return (
            f"Result[{_type_key(annotation.ok_type)},{_type_key(annotation.err_type)}]"
        )
    return str(annotation)


def option_type_key(annotation: OptionType) -> str:
    return _type_key(annotation)


def result_type_key(annotation: ResultType) -> str:
    return _type_key(annotation)


def option_types_compatible(expected: OptionType, actual: OptionType) -> bool:
    return _type_key(expected.inner) == _type_key(actual.inner)


def result_types_compatible(expected: ResultType, actual: ResultType) -> bool:
    return (
        _type_key(expected.ok_type) == _type_key(actual.ok_type)
        and _type_key(expected.err_type) == _type_key(actual.err_type)
    )


VARIANT_CONSTRUCTORS = frozenset({"Some", "None", "Ok", "Err"})


def tuple_type_key(annotation: TupleType) -> str:
    return "(" + ",".join(_type_key(element) for element in annotation.elements) + ")"


def tuple_types_compatible(expected: TupleType, actual: TupleType) -> bool:
    if len(expected.elements) != len(actual.elements):
        return False
    return all(
        _type_key(left) == _type_key(right)
        for left, right in zip(expected.elements, actual.elements, strict=True)
    )
