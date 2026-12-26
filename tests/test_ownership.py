"""Tests for Magic ownership static analysis."""

import pytest

from magic.lexer import lex
from magic.compile import compile_source
from magic.ownership import MagicOwnershipError, check_ownership
from magic.parser import Parser


def _parse(source: str):
    return Parser(lex(source)).parse()


def test_clean_counter_program_passes():
    source = (
        "class Counter:\n"
        "    value: int\n"
        "\n"
        "    def __init__(self, start: int) -> None:\n"
        "        self.value = start\n"
        "\n"
        "    def inc(self) -> int:\n"
        "        self.value = self.value + 1\n"
        "        return self.value\n"
        "\n"
        "def main():\n"
        "    c = Counter(0)\n"
        "    return c.inc()\n"
    )
    program = _parse(source)
    check_ownership(program)


def test_clean_string_borrow_program_passes():
    source = (
        "def greet() -> int:\n"
        "    s: str = \"hi\"\n"
        "    print(s)\n"
        "    return __strlen(s)\n"
        "\n"
        "def main():\n"
        "    return greet()\n"
    )
    program = _parse(source)
    check_ownership(program)


def test_use_after_move_on_assign():
    source = (
        "def bad() -> int:\n"
        "    s: str = \"hello\"\n"
        "    t: str = s\n"
        "    return __strlen(s)\n"
    )
    program = _parse(source)
    with pytest.raises(MagicOwnershipError, match="use-after-move"):
        check_ownership(program)


def test_double_move_via_reassignment():
    source = (
        "def bad() -> int:\n"
        "    s: str = \"hello\"\n"
        "    t: str = s\n"
        "    u: str = s\n"
        "    return 0\n"
    )
    program = _parse(source)
    with pytest.raises(MagicOwnershipError, match="use-after-move"):
        check_ownership(program)


def test_string_concat_moves_operands():
    source = (
        "def bad() -> int:\n"
        "    s: str = \"a\"\n"
        "    t: str = s + s\n"
        "    return 0\n"
    )
    program = _parse(source)
    with pytest.raises(MagicOwnershipError, match="use-after-move"):
        check_ownership(program)


def test_conflicting_borrow_append_and_subscript():
    source = (
        "def bad(xs: list) -> int:\n"
        "    append(xs, xs[0])\n"
        "    return 0\n"
    )
    program = _parse(source)
    with pytest.raises(MagicOwnershipError, match="mutably borrowed"):
        check_ownership(program)


def test_for_loop_prevents_moving_iterator_list():
    source = (
        "def bad() -> int:\n"
        "    xs: list = [1, 2]\n"
        "    for x in xs:\n"
        "        ys: list = xs\n"
        "        return 0\n"
        "    return 0\n"
    )
    program = _parse(source)
    with pytest.raises(MagicOwnershipError, match="for-loop"):
        check_ownership(program)


def test_pipeline_use_after_move_via_compile_source():
    source = (
        "def bad() -> int:\n"
        "    s: str = \"hello\"\n"
        "    t: str = s\n"
        "    return __strlen(s)\n"
    )
    with pytest.raises(MagicOwnershipError, match="use-after-move"):
        compile_source(source)
