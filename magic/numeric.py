"""Numeric type metadata shared by typechecker and codegen."""

from __future__ import annotations

from dataclasses import dataclass

from magic.types import MagicType


@dataclass(frozen=True)
class NumericInfo:
    bit_width: int
    is_signed: bool
    is_float: bool


NUMERIC_TYPES: dict[MagicType, NumericInfo] = {
    MagicType.INT8: NumericInfo(8, True, False),
    MagicType.INT16: NumericInfo(16, True, False),
    MagicType.INT: NumericInfo(32, True, False),
    MagicType.INT64: NumericInfo(64, True, False),
    MagicType.UINT8: NumericInfo(8, False, False),
    MagicType.UINT16: NumericInfo(16, False, False),
    MagicType.UINT32: NumericInfo(32, False, False),
    MagicType.UINT64: NumericInfo(64, False, False),
    MagicType.FLOAT32: NumericInfo(32, False, True),
    MagicType.FLOAT64: NumericInfo(64, False, True),
}

CAST_FUNCTION_TARGETS: dict[str, MagicType] = {
    "int8": MagicType.INT8,
    "int16": MagicType.INT16,
    "int32": MagicType.INT,
    "int64": MagicType.INT64,
    "uint8": MagicType.UINT8,
    "uint16": MagicType.UINT16,
    "uint32": MagicType.UINT32,
    "uint64": MagicType.UINT64,
    "float32": MagicType.FLOAT32,
    "float64": MagicType.FLOAT64,
    "bool": MagicType.BOOL,
    "char": MagicType.UINT8,
    "byte": MagicType.UINT8,
}


def is_numeric_type(magic_type: MagicType) -> bool:
    return magic_type in NUMERIC_TYPES


def is_integer_type(magic_type: MagicType) -> bool:
    info = NUMERIC_TYPES.get(magic_type)
    return info is not None and not info.is_float


def is_cast_function(name: str) -> bool:
    return name in CAST_FUNCTION_TARGETS


def cast_target_type(name: str) -> MagicType | None:
    return CAST_FUNCTION_TARGETS.get(name)


def infer_int_literal(value: int) -> MagicType:
    """Infer int32 vs int64 from an integer literal value."""
    if value < -2_147_483_648 or value > 2_147_483_647:
        return MagicType.INT64
    return MagicType.INT


def infer_float_literal(_value: float) -> MagicType:
    """Unannotated float literals default to float64."""
    return MagicType.FLOAT64


def numeric_info(magic_type: MagicType) -> NumericInfo | None:
    return NUMERIC_TYPES.get(magic_type)
