"""Tests for diagnostic collection modes."""

from magic.diagnostics import DiagnosticSeverity
from magic.lexer import lex
from magic.ownership import check_ownership_with_result
from magic.parser import Parser, parse_source
from magic.typechecker import typecheck, typecheck_with_result


def _parse(source: str, *, recover: bool = False):
    if recover:
        return parse_source(source, recover=True).program
    return Parser(lex(source)).parse()


def test_typecheck_collect_returns_multiple_diagnostics_with_locations():
    source = (
        "def main() -> int:\n"
        "    x: int = 1\n"
        "    y: str = x\n"
        "    z: str = 1\n"
        "    return 0\n"
    )
    program = _parse(source)
    result = typecheck_with_result(program, collect=True)
    assert len(result.diagnostics) >= 2
    assert any("cannot assign int to y" in d.message for d in result.diagnostics)
    assert any("cannot assign int to z" in d.message for d in result.diagnostics)
    assert all(d.line is not None for d in result.diagnostics)
    assert all(d.code == "type-error" for d in result.diagnostics)


def test_typecheck_default_still_raises():
    source = (
        "def main() -> int:\n"
        "    x: int = 1\n"
        "    y: str = x\n"
        "    return 0\n"
    )
    program = _parse(source)
    try:
        typecheck(program)
        raised = False
    except Exception:
        raised = True
    assert raised


def test_ownership_collect_returns_multiple_diagnostics():
    source = (
        "def main() -> int:\n"
        "    s: str = \"hi\"\n"
        "    t: str = s\n"
        "    u: str = s\n"
        "    return __strlen(s)\n"
    )
    program = _parse(source)
    typecheck(program)
    result = check_ownership_with_result(program, collect=True)
    assert len(result.diagnostics) >= 2
    assert all(d.code == "ownership-error" for d in result.diagnostics)
    assert all(d.line is not None for d in result.diagnostics)


def test_parser_recover_collects_syntax_diagnostics():
    source = (
        "def main() -> int:\n"
        "    x: int = 1\n"
        "    y: str = \n"
        "    z: int = 2\n"
        "    return 0\n"
    )
    parsed = parse_source(source, source_file="sample.magic", recover=True)
    assert len(parsed.diagnostics) >= 1
    assert parsed.diagnostics[0].file == "sample.magic"
    assert parsed.diagnostics[0].severity == DiagnosticSeverity.ERROR
