"""MVP scaffolding tests for Gen2/Gen3 compiler passes."""

from magic.ast_nodes import Program
from magic.enum_check import check_enum_exhaustiveness
from magic.lexer import lex
from magic.macro_expand import expand_macros
from magic.parser import Parser


def test_macro_expand_identity():
    program = Parser(lex("def main() -> int:\n    return 1\n")).parse()
    expanded = expand_macros(program)
    assert expanded.functions[0].body[0].value.value == 1


def test_enum_check_stub_empty():
    program = Program()
    assert check_enum_exhaustiveness(program) == []
