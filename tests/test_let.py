"""Tests for immutable `let` bindings."""

import pytest

from magic.compile import compile_source
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.ownership import MagicOwnershipError, check_ownership
from magic.parser import Parser
from magic.typechecker import typecheck


def _parse(source: str):
    return Parser(lex(source)).parse()


def test_let_binding_runs():
    source = (
        "def main() -> int:\n"
        "    let x: int = 10\n"
        "    return x + 1\n"
    )
    assert run_jit(compile_source(source), "main") == 11


def test_let_reassignment_type_error():
    source = (
        "def main() -> int:\n"
        "    let x: int = 10\n"
        "    x = 20\n"
        "    return x\n"
    )
    program = _parse(source)
    with pytest.raises(MagicTypeError, match="immutable `let` binding"):
        typecheck(program)


def test_let_rebind_ann_assign_rejected():
    source = (
        "def main() -> int:\n"
        "    let x: int = 10\n"
        "    x: int = 20\n"
        "    return x\n"
    )
    program = _parse(source)
    with pytest.raises(MagicTypeError, match="immutable `let` binding"):
        typecheck(program)


def test_mutable_binding_still_assignable():
    source = (
        "def main() -> int:\n"
        "    x: int = 10\n"
        "    x = 20\n"
        "    return x\n"
    )
    assert run_jit(compile_source(source), "main") == 20


def test_let_with_ref_borrow():
    source = (
        "def main() -> int:\n"
        "    s: str = \"hi\"\n"
        "    let ref y: str = s\n"
        "    return __strlen(y) + __strlen(s)\n"
    )
    assert run_jit(compile_source(source), "main") == 4


def test_let_reassignment_blocked_at_compile():
    source = (
        "def main() -> int:\n"
        "    let x: int = 10\n"
        "    x = 20\n"
        "    return x\n"
    )
    program = _parse(source)
    with pytest.raises(MagicTypeError, match="immutable `let` binding"):
        typecheck(program)
