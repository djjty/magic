"""Tests for field-level borrows."""

import pytest

from magic.compile import compile_source
from magic.jit_runner import run_jit
from magic.ownership import MagicOwnershipError, check_ownership
from magic.lexer import lex
from magic.parser import Parser
from magic.typechecker import typecheck


def _parse(source: str):
    return Parser(lex(source)).parse()


def test_field_borrow_from_param_compiles():
    source = (
        "class Holder:\n"
        "    label: ref str\n"
        "    def __init__(self, ref s: str) -> None:\n"
        "        self.label = s\n"
        "def main() -> int:\n"
        "    msg: str = \"hi\"\n"
        "    h = Holder(msg)\n"
        "    return __strlen(h.label)\n"
    )
    ir = compile_source(source)
    assert run_jit(ir, "main") == 2


def test_return_object_with_borrow_field_rejected():
    source = (
        "class Holder:\n"
        "    label: ref str\n"
        "    def __init__(self, ref s: str) -> None:\n"
        "        self.label = s\n"
        "def make(ref s: str) -> Holder:\n"
        "    return Holder(s)\n"
        "def main() -> int:\n"
        "    msg: str = \"hi\"\n"
        "    h = make(msg)\n"
        "    return __strlen(h.label)\n"
    )
    program = _parse(source)
    typecheck(program)
    with pytest.raises(MagicOwnershipError, match="contains borrow fields"):
        check_ownership(program)


def test_field_borrow_from_local_rejected():
    source = (
        "class Holder:\n"
        "    label: ref str\n"
        "    def __init__(self) -> None:\n"
        "        tmp: str = \"x\"\n"
        "        self.label = tmp\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    program = _parse(source)
    typecheck(program)
    with pytest.raises(MagicOwnershipError, match="cannot borrow from"):
        check_ownership(program)
