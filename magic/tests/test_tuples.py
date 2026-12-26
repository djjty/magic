"""Tests for tuple types, destructuring, and multi-return."""

from magic.compile import compile_source
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.parser import Parser
from magic.typechecker import typecheck


def _run(source: str, func: str = "main") -> int:
    return run_jit(compile_source(source), func)


def test_tuple_literal_and_field_access_via_unpack():
    source = (
        "def main() -> int:\n"
        "    pair: (int, int) = (3, 4)\n"
        "    a: int = 0\n"
        "    b: int = 0\n"
        "    (a, b) = pair\n"
        "    return a + b\n"
    )
    assert _run(source) == 7


def test_multi_return():
    source = (
        "def split(n: int) -> (int, int):\n"
        "    return n, n + 1\n"
        "\n"
        "def main() -> int:\n"
        "    x: int = 0\n"
        "    y: int = 0\n"
        "    (x, y) = split(10)\n"
        "    return x + y\n"
    )
    assert _run(source) == 21


def test_tuple_arity_mismatch_type_error():
    source = (
        "def main() -> int:\n"
        "    pair: (int, int) = (1, 2)\n"
        "    (a, b, c) = pair\n"
        "    return a\n"
    )
    with __import__("pytest").raises(MagicTypeError):
        typecheck(Parser(lex(source)).parse())


def test_tuple_type_annotation_parse():
    program = Parser(lex("def f() -> (int, str):\n    return 1, \"x\"\n")).parse()
    assert program.functions[0].return_type is not None
