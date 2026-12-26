"""Tests for compile error source locations."""

import pytest

from magic.errors import MagicTypeError
from magic.ownership import MagicOwnershipError
from magic.compile import compile_source
from magic.ownership import check_ownership
from magic.lexer import lex
from magic.parser import Parser


def _parse(source: str):
    return Parser(lex(source)).parse()
from magic.typechecker import typecheck


def test_type_error_includes_line_number():
    source = (
        "def main() -> int:\n"
        "    x: int = 1\n"
        "    y: str = x\n"
        "    return 0\n"
    )
    program = _parse(source)
    with pytest.raises(MagicTypeError, match=r"line 3: cannot assign int to y"):
        typecheck(program)


def test_use_after_move_includes_line_number():
    source = (
        "def main() -> int:\n"
        "    s: str = \"hi\"\n"
        "    t: str = s\n"
        "    return __strlen(s)\n"
    )
    program = _parse(source)
    typecheck(program)
    with pytest.raises(MagicOwnershipError, match=r"line 4: use-after-move"):
        check_ownership(program)


def test_pipeline_type_error_line_via_compile_source():
    source = (
        "def main() -> int:\n"
        "    return \"oops\"\n"
    )
    with pytest.raises(MagicTypeError, match=r"line 2:"):
        compile_source(source)
