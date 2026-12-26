"""P2-5: the `?` operator nested inside a larger expression."""

import pytest

from magic.compile import compile_source
from magic.errors import MagicCompileError
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.parser import Parser
from magic.result_desugar import desugar_result_try


_G = (
    "def g(x: int) -> Result[int, str]:\n"
    "    if x < 0:\n"
    '        return Err("neg")\n'
    "    return Ok(x * 2)\n"
    "\n"
)


def _run(source: str, func: str = "main") -> int:
    return run_jit(compile_source(source), func)


def _desugar(source: str):
    return desugar_result_try(Parser(lex(source)).parse())


def test_try_on_the_right_of_a_binary_operator():
    source = (
        _G + "def f() -> Result[int, str]:\n"
        "    total: int = 1\n"
        "    return Ok(total + g(3)?)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = f()\n"
        "    return r.value\n"
    )
    assert _run(source) == 7


def test_try_as_a_call_argument():
    source = (
        _G + "def h(a: int) -> int:\n"
        "    return a + 100\n"
        "\n"
        "def f() -> Result[int, str]:\n"
        "    return Ok(h(g(2)?))\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = f()\n"
        "    return r.value\n"
    )
    assert _run(source) == 104


def test_two_try_operators_in_one_expression():
    source = (
        _G + "def f() -> Result[int, str]:\n"
        "    return Ok(g(1)? + g(2)?)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = f()\n"
        "    return r.value\n"
    )
    assert _run(source) == 6


def test_nested_try_still_propagates_the_error():
    source = (
        _G + "def f() -> Result[int, str]:\n"
        "    return Ok(1 + g(-5)?)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = f()\n"
        "    if r.tag == 1:\n"
        "        return 7\n"
        "    return -1\n"
    )
    assert _run(source) == 7


def test_try_inside_an_if_condition_comparison():
    source = (
        _G + "def f() -> Result[int, str]:\n"
        "    if g(4)? > 5:\n"
        "        return Ok(1)\n"
        "    return Ok(0)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = f()\n"
        "    return r.value\n"
    )
    assert _run(source) == 1


def test_try_inside_a_subscript_index():
    source = (
        _G + "def f() -> Result[int, str]:\n"
        "    xs: list[int] = [10, 20, 30]\n"
        "    return Ok(xs[g(0)?])\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = f()\n"
        "    return r.value\n"
    )
    assert _run(source) == 10


def test_operands_left_of_the_try_keep_running_first():
    source = (
        _G + "def bump(n: int) -> int:\n"
        "    return n + 1\n"
        "\n"
        "def f() -> Result[int, str]:\n"
        "    return Ok(bump(5) * 100 + g(1)?)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = f()\n"
        "    return r.value\n"
    )
    assert _run(source) == 602


def test_operand_left_of_the_try_is_pinned_to_a_temporary():
    source = (
        _G + "def bump(n: int) -> int:\n"
        "    return n + 1\n"
        "\n"
        "def f() -> Result[int, str]:\n"
        "    return Ok(bump(5) + g(1)?)\n"
    )
    body = _desugar(source).functions[2].body
    # bump(5) is bound before the hoisted tag check so that it still runs first.
    assert body[0].name.startswith("__try_arg")
    assert body[0].value.func == "bump"


def test_try_in_the_right_operand_of_and_is_rejected():
    source = (
        _G + "def f() -> Result[int, str]:\n"
        "    if 1 == 1 and g(4)? > 5:\n"
        "        return Ok(1)\n"
        "    return Ok(0)\n"
    )
    with pytest.raises(MagicCompileError, match="right operand of `and`"):
        compile_source(source + "def main() -> int:\n    return 0\n")


def test_try_in_a_conditional_expression_branch_is_rejected():
    source = (
        _G + "def f() -> Result[int, str]:\n"
        "    v: int = g(1)? if 1 == 1 else 0\n"
        "    return Ok(v)\n"
    )
    with pytest.raises(MagicCompileError, match="conditional-expression branch"):
        compile_source(source + "def main() -> int:\n    return 0\n")


def test_try_in_a_lambda_body_is_rejected():
    source = (
        _G + "def f() -> Result[int, str]:\n"
        "    k: fn(int) -> int = fn(a: int) => g(a)?\n"
        "    return Ok(0)\n"
    )
    with pytest.raises(MagicCompileError, match="lambda body"):
        compile_source(source + "def main() -> int:\n    return 0\n")


def test_try_in_a_while_condition_stays_rejected():
    source = (
        _G + "def f() -> Result[int, str]:\n"
        "    while g(1)? > 0:\n"
        "        return Ok(1)\n"
        "    return Ok(0)\n"
    )
    with pytest.raises(MagicCompileError, match="`while` condition"):
        compile_source(source + "def main() -> int:\n    return 0\n")


def test_try_in_a_match_subject_expression_stays_rejected():
    source = (
        _G + "def f() -> Result[int, str]:\n"
        "    match g(1)? + 1:\n"
        "        case _:\n"
        "            return Ok(0)\n"
        "    return Ok(0)\n"
    )
    with pytest.raises(MagicCompileError, match="`match` subject"):
        compile_source(source + "def main() -> int:\n    return 0\n")
