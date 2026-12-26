"""Tests for local borrow bindings (`ref` / `mut`)."""

import pytest

from magic.compile import compile_source
from magic.jit_runner import run_jit
from magic.ownership import MagicOwnershipError, check_ownership
from magic.lexer import lex
from magic.parser import Parser
from magic.typechecker import typecheck


def _parse(source: str):
    return Parser(lex(source)).parse()


def test_ref_local_alias_works():
    source = (
        "def main() -> int:\n"
        "    s: str = \"hi\"\n"
        "    ref y: str = s\n"
        "    return __strlen(y) + __strlen(s)\n"
    )
    ir = compile_source(source)
    assert "magic_drop_str" in ir
    assert run_jit(ir, "main") == 4


def test_move_lender_while_borrow_active_rejected():
    source = (
        "def main() -> int:\n"
        "    s: str = \"hi\"\n"
        "    ref y: str = s\n"
        "    t: str = s\n"
        "    return 0\n"
    )
    program = _parse(source)
    typecheck(program)
    with pytest.raises(MagicOwnershipError, match="borrow bindings are active"):
        check_ownership(program)


def test_borrow_local_not_double_dropped_in_ir():
    source = (
        "def main() -> int:\n"
        "    s: str = \"h\" + \"i\"\n"
        "    ref y: str = s\n"
        "    return __strlen(y)\n"
    )
    ir = compile_source(source)
    main = ir.split('define i32 @"main"')[1].split("\ndefine ")[0]
    assert main.count('call void @"magic_drop_str"') == 1


def test_borrow_local_block_scope_lender_movable_after():
    source = (
        "def main() -> int:\n"
        "    s: str = \"hi\"\n"
        "    if 1:\n"
        "        ref y: str = s\n"
        "        _ = __strlen(y)\n"
        "    t: str = s\n"
        "    return __strlen(t)\n"
    )
    program = _parse(source)
    typecheck(program)
    check_ownership(program)
    ir = compile_source(source)
    assert run_jit(ir, "main") == 2
