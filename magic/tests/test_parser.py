"""Tests for the Magic parser."""

from magic.ast_nodes import Assign, BinOp, Constant, FunctionDef, Name, Param, Program, Return
from magic.lexer import lex
from magic.parser import Parser


def _parse(source: str) -> Program:
    return Parser(lex(source)).parse()


def test_multi_statement_function_body():
    program = _parse(
        "def magic_calc(x, y):\n"
        "    z = x * y\n"
        "    return z\n"
    )
    assert len(program.functions) == 1
    func = program.functions[0]
    assert func.name == "magic_calc"
    assert func.params == [Param(name="x"), Param(name="y")]
    assert len(func.body) == 2
    assert isinstance(func.body[0], Assign)
    assert isinstance(func.body[1], Return)


def test_expression_precedence():
    program = _parse(
        "def f(a, b, c):\n"
        "    return a + b * c\n"
    )
    func = program.functions[0]
    assert isinstance(func.body[0], Return)
    expr = func.body[0].value
    assert isinstance(expr, BinOp)
    assert expr.op == "+"
    assert isinstance(expr.left, Name)
    assert expr.left.id == "a"
    assert isinstance(expr.right, BinOp)
    assert expr.right.op == "*"


def test_two_functions():
    program = _parse(
        "def magic_calc(x, y):\n"
        "    z = x * y\n"
        "    return z\n"
        "\n"
        "def add(a, b):\n"
        "    return a + b\n"
    )
    assert len(program.functions) == 2
    assert program.functions[0].name == "magic_calc"
    assert program.functions[1].name == "add"
