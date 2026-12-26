"""Tests for Magic static type checking."""

import pytest

from magic.compile import compile_source
from magic.errors import MagicTypeError
from magic.lexer import lex
from magic.parser import Parser
from magic.typechecker import typecheck


def test_typed_add_still_works():
    source = (
        "def add(a: int, b: int) -> int:\n"
        "    return a + b\n"
    )
    ir_text = compile_source(source)
    assert "define i32" in ir_text


def test_type_mismatch_in_return():
    source = (
        "def bad() -> bool:\n"
        "    return 1 + 2\n"
    )
    with pytest.raises(MagicTypeError):
        compile_source(source)


def test_ann_assign_local():
    source = (
        "def f() -> int:\n"
        "    x: int = 10\n"
        "    return x\n"
    )
    program = Parser(lex(source)).parse()
    typecheck(program)
