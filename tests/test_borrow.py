"""Tests for ref/mut borrow parameters."""

import pytest

from magic.compile import compile_source
from magic.jit_runner import run_jit
from magic.ownership import MagicOwnershipError


def test_ref_param_caller_keeps_ownership():
    source = (
        "def print_it(ref s: str) -> int:\n"
        "    return __strlen(s)\n"
        "\n"
        "def main() -> int:\n"
        "    s: str = \"hello\"\n"
        "    n: int = print_it(s)\n"
        "    return n + __strlen(s)\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 10


def test_mut_param_mutates_caller_list():
    source = (
        "def push_one(mut xs: list) -> None:\n"
        "    append(xs, 1)\n"
        "\n"
        "def main() -> int:\n"
        "    xs: list = [10]\n"
        "    push_one(xs)\n"
        "    return xs[0] + len(xs)\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 12


def test_borrow_param_not_dropped_in_callee_ir():
    source = (
        "def borrow_only(ref s: str) -> int:\n"
        "    return __strlen(s)\n"
        "\n"
        "def main() -> int:\n"
        "    s: str = \"hi\"\n"
        "    return borrow_only(s)\n"
    )
    ir_text = compile_source(source)
    assert "define" in ir_text and "borrow_only" in ir_text
    callee_start = ir_text.index("borrow_only")
    callee_chunk = ir_text[callee_start : callee_start + 800]
    assert "magic_drop_str" not in callee_chunk
    assert "magic_drop_list" not in callee_chunk
    assert "magic_drop_obj" not in callee_chunk
    assert run_jit(ir_text, "main") == 2


def test_move_ref_param_inside_callee_fails():
    source = (
        "def bad(ref s: str) -> int:\n"
        "    t: str = s\n"
        "    return 0\n"
    )
    with pytest.raises(MagicOwnershipError, match="move shared-borrow parameter"):
        compile_source(source)


def test_parser_parses_borrow_params():
    from magic.ast_nodes import Param
    from magic.lexer import lex
    from magic.parser import Parser
    from magic.types import MagicType

    program = Parser(lex("def f(ref s: str, mut xs: list) -> int:\n    return 0\n")).parse()
    func = program.functions[0]
    assert func.params[0] == Param(name="s", type=MagicType.STR, borrow="ref")
    assert func.params[1].name == "xs"
    assert func.params[1].borrow == "mut"
