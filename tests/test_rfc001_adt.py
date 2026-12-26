"""RFC 001: ADT enums, match, exhaustiveness."""

import pytest

from magic.compile import compile_source
from magic.errors import MagicCompileError, MagicTypeError
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.parser import Parser
from magic.enum_check import check_enum_exhaustiveness


def test_payload_enum_construct_and_match():
    source = (
        "enum Shape:\n"
        "    Circle(r: float64)\n"
        "    Rect(w: float64, h: float64)\n"
        "\n"
        "def area(s: Shape) -> float64:\n"
        "    match s:\n"
        "        case Shape.Circle(r):\n"
        "            return r * r\n"
        "        case Shape.Rect(w, h):\n"
        "            return w * h\n"
        "\n"
        "def main() -> int:\n"
        "    s: Shape = Shape.Circle(3.0)\n"
        "    a: float64 = area(s)\n"
        "    _: float64 = a\n"
        "    return 9\n"
    )
    assert run_jit(compile_source(source), "main") == 9


def test_match_wildcard_and_guard():
    source = (
        "enum Color:\n"
        "    Red\n"
        "    Green\n"
        "\n"
        "def label(c: Color, strict: bool) -> int:\n"
        "    match c:\n"
        "        case Color.Red if strict:\n"
        "            return 1\n"
        "        case Color.Red:\n"
        "            return 2\n"
        "        case _:\n"
        "            return 0\n"
        "\n"
        "def main() -> int:\n"
        "    c: Color = Color.Red\n"
        "    return label(c, false)\n"
    )
    assert run_jit(compile_source(source), "main") == 2


def test_exhaustiveness_is_compile_error():
    source = (
        "enum Color:\n"
        "    Red\n"
        "    Green\n"
        "\n"
        "def main() -> int:\n"
        "    c: Color = Color.Red\n"
        "    match c:\n"
        "        case Color.Red:\n"
        "            return 1\n"
    )
    with pytest.raises(MagicCompileError, match="Green"):
        compile_source(source)


def test_option_result_enum_types_registered():
    source = (
        "def main() -> int:\n"
        "    o: Option[int] = Some(1)\n"
        "    r: Result[int, str] = Ok(2)\n"
        "    return o.value + r.value\n"
    )
    ir = compile_source(source)
    assert "Option" in ir or "opt_tag" in ir
    assert "Result" in ir or "res_tag" in ir
    assert run_jit(ir, "main") == 3


def test_option_match_exhaustive():
    source = (
        "def unwrap(o: Option[int]) -> int:\n"
        "    match o:\n"
        "        case None():\n"
        "            return 0\n"
        "        case Some(x):\n"
        "            return x\n"
        "\n"
        "def main() -> int:\n"
        "    o: Option[int] = Some(7)\n"
        "    return unwrap(o)\n"
    )
    assert run_jit(compile_source(source), "main") == 7


def test_result_match_err_arm():
    source = (
        "def code(r: Result[int, str]) -> int:\n"
        "    match r:\n"
        "        case Ok(v):\n"
        "            return v\n"
        "        case Err(e):\n"
        "            return __strlen(e)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = Err(\"ab\")\n"
        "    return code(r)\n"
    )
    assert run_jit(compile_source(source), "main") == 2


def test_option_match_missing_variant_error():
    source = (
        "def main() -> int:\n"
        "    o: Option[int] = Some(1)\n"
        "    match o:\n"
        "        case Some(x):\n"
        "            return x\n"
    )
    with pytest.raises(MagicTypeError, match="None"):
        compile_source(source)


def test_enum_check_pre_lowering():
    program = Parser(lex(
        "enum E:\n"
        "    A\n"
        "    B\n"
        "\n"
        "def main() -> int:\n"
        "    x: E = E.A\n"
        "    match x:\n"
        "        case E.A:\n"
        "            return 0\n"
    )).parse()
    msgs = check_enum_exhaustiveness(program)
    assert any("B" in m for m in msgs)
