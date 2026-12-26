"""Tests for AST span coverage."""

from magic.ast_nodes import BinOp, Call, Compare, For, FunctionDef, Import, Program, While
from magic.lexer import lex
from magic.parser import Parser


def _parse(source: str) -> Program:
    return Parser(lex(source), source_file="sample.magic").parse()


def test_program_carries_source_file():
    program = _parse("def main() -> int:\n    return 0\n")
    assert program.source_file == "sample.magic"


def test_function_def_has_span():
    program = _parse("def main() -> int:\n    return 0\n")
    assert len(program.functions) == 1
    func = program.functions[0]
    assert isinstance(func, FunctionDef)
    assert func.line == 1
    assert func.col is not None
    assert func.end_line == 1


def test_control_flow_nodes_have_spans():
    source = (
        "def main() -> int:\n"
        "    i: int = 0\n"
        "    while i < 3:\n"
        "        i = i + 1\n"
        "    for x in range(3):\n"
        "        pass\n"
        "    return i\n"
    )
    program = _parse(source)
    body = program.functions[0].body
    while_stmt = next(stmt for stmt in body if isinstance(stmt, While))
    for_stmt = next(stmt for stmt in body if isinstance(stmt, For))
    assert while_stmt.line is not None
    assert while_stmt.end_line is not None
    assert for_stmt.line is not None
    assert for_stmt.end_line is not None


def test_expression_nodes_have_spans():
    source = (
        "def main() -> int:\n"
        "    x: int = 1 + 2\n"
        "    y: bool = x == 2\n"
        "    z: int = len([1, 2])\n"
        "    return z\n"
    )
    program = _parse(source)
    assigns = [stmt for stmt in program.functions[0].body if hasattr(stmt, "value")]
    bin_assign = assigns[0]
    cmp_assign = assigns[1]
    call_assign = assigns[2]
    assert isinstance(bin_assign.value, BinOp)
    assert bin_assign.value.line is not None
    assert isinstance(cmp_assign.value, Compare)
    assert cmp_assign.value.end_line is not None
    assert isinstance(call_assign.value, Call)
    assert call_assign.value.line is not None


def test_import_has_span():
    program = _parse("import math\n\ndef main() -> int:\n    return 0\n")
    assert len(program.imports) == 1
    assert isinstance(program.imports[0], Import)
    assert program.imports[0].line == 1
