"""Tests for numeric literal type inference."""

import pytest

from magic.compile import compile_source
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.numeric import infer_int_literal
from magic.parser import Parser
from magic.typechecker import typecheck
from magic.types import MagicType


def _parse(source: str):
    return Parser(lex(source)).parse()


def test_infer_int32_boundary():
    assert infer_int_literal(0) == MagicType.INT
    assert infer_int_literal(2_147_483_647) == MagicType.INT
    assert infer_int_literal(-2_147_483_648) == MagicType.INT


def test_infer_int64_outside_int32():
    assert infer_int_literal(2_147_483_648) == MagicType.INT64
    assert infer_int_literal(-2_147_483_649) == MagicType.INT64


def test_small_literal_defaults_int32():
    source = (
        "def main() -> int:\n"
        "    x = 42\n"
        "    return x\n"
    )
    assert run_jit(compile_source(source), "main") == 42


def test_large_literal_inferred_int64():
    source = (
        "def main() -> int:\n"
        "    x: int64 = 3000000000\n"
        "    return int32(x / int64(1000000000))\n"
    )
    assert run_jit(compile_source(source), "main") == 3


def test_float_literal_inferred_float64():
    source = (
        "def main() -> int:\n"
        "    x = 3.5\n"
        "    return int32(x)\n"
    )
    assert run_jit(compile_source(source), "main") == 3


def test_literal_annotation_mismatch_rejected():
    source = (
        "def main() -> int:\n"
        "    x: int8 = 1000\n"
        "    return x\n"
    )
    program = _parse(source)
    with pytest.raises(MagicTypeError, match="cannot assign"):
        typecheck(program)


def test_int_alias_compatible_with_int32_literal():
    source = (
        "def main() -> int:\n"
        "    x: int = 7\n"
        "    return x\n"
    )
    assert run_jit(compile_source(source), "main") == 7
