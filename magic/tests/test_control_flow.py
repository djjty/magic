"""Tests for control flow parsing and execution."""

from magic.ast_nodes import Assign, BinOp, Compare, Constant, If, Name, Return, While
from magic.compile import compile_source
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.parser import Parser


def _parse(source: str):
    return Parser(lex(source)).parse()


def test_parse_if_else():
    program = _parse(
        "def abs_val(x):\n"
        "    if x < 0:\n"
        "        return -x\n"
        "    else:\n"
        "        return x\n"
    )
    func = program.functions[0]
    assert len(func.body) == 1
    assert isinstance(func.body[0], If)
    assert isinstance(func.body[0].test, Compare)
    assert func.body[0].test.op == "<"


def test_parse_while():
    program = _parse(
        "def f(n):\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        i = i + 1\n"
        "    return i\n"
    )
    func = program.functions[0]
    assert isinstance(func.body[1], While)


def test_abs_val_e2e():
    source = (
        "def abs_val(x):\n"
        "    if x < 0:\n"
        "        return -x\n"
        "    else:\n"
        "        return x\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "abs_val", -3) == 3
    assert run_jit(ir_text, "abs_val", 5) == 5


def test_sum_to_n_e2e():
    source = (
        "def sum_to_n(n):\n"
        "    i = 0\n"
        "    s = 0\n"
        "    while i < n:\n"
        "        s = s + i\n"
        "        i = i + 1\n"
        "    return s\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "sum_to_n", 5) == 10


def test_for_range_e2e():
    source = (
        "def sum_range(n):\n"
        "    s = 0\n"
        "    for i in range(n):\n"
        "        s = s + i\n"
        "    return s\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "sum_range", 5) == 10


def test_for_range_start_stop_e2e():
    source = (
        "def sum_range2(start, stop):\n"
        "    s = 0\n"
        "    for i in range(start, stop):\n"
        "        s = s + i\n"
        "    return s\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "sum_range2", 2, 5) == 9
