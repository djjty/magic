"""Tests for module-level const bindings."""

from magic.compile import compile_source
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.parser import Parser
from magic.typechecker import typecheck


def _run(source: str, func: str = "main") -> int:
    return run_jit(compile_source(source), func)


def test_const_int_inline():
    source = (
        "const MAX: int = 100\n"
        "\n"
        "def main() -> int:\n"
        "    return MAX + 1\n"
    )
    assert _run(source) == 101


def test_const_arithmetic():
    source = (
        "const BASE: int = 10\n"
        "const STEP: int = 5\n"
        "const TOTAL: int = BASE + STEP\n"
        "\n"
        "def main() -> int:\n"
        "    return TOTAL\n"
    )
    assert _run(source) == 15


def test_const_reassign_error():
    source = (
        "const X: int = 1\n"
        "\n"
        "def main() -> int:\n"
        "    X = 2\n"
        "    return X\n"
    )
    with __import__("pytest").raises(MagicTypeError):
        typecheck(Parser(lex(source)).parse())
