"""Statement coverage for the postfix `?` operator (plan item P2-5).

`?` used to expand only inside `return` / annotated assignment / assignment / `if`.
These tests pin down the loop, `try`, `match`, `parallel` and `unsafe` positions,
and the positions that are deliberately rejected instead of mis-compiled.
"""

import pytest

from magic.compile import compile_source
from magic.errors import MagicCompileError
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.parser import Parser
from magic.result_desugar import desugar_result_try

STEP = (
    "def step(v: int) -> Result[int, str]:\n"
    "    if v == 0:\n"
    "        return Err(\"boom\")\n"
    "    return Ok(v)\n"
    "\n"
)


def _run(source: str, func: str = "main") -> int:
    return run_jit(compile_source(source), func)


def _desugared_body(source: str, index: int = 0):
    return desugar_result_try(Parser(lex(source)).parse()).functions[index].body


def _flatten(stmts):
    """Yield every statement in a desugared body, descending into nested bodies."""
    for stmt in stmts:
        yield stmt
        for field_name in ("body", "orelse", "finalbody"):
            nested = getattr(stmt, field_name, None)
            if isinstance(nested, list):
                yield from _flatten(nested)
        for group_name in ("handlers", "cases"):
            group = getattr(stmt, group_name, None)
            if isinstance(group, list):
                for member in group:
                    yield from _flatten(member.body)


def _temp_names(stmts):
    return [
        stmt.name
        for stmt in _flatten(stmts)
        if getattr(stmt, "name", "") and str(stmt.name).startswith("__try")
    ]


def test_question_in_for_body_exits_whole_function():
    source = (
        STEP + "def loop() -> Result[int, str]:\n"
        "    total: int = 0\n"
        "    for i in range(4):\n"
        "        got: int = step(i)?\n"
        "        total = total + got\n"
        "    return Ok(total)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = loop()\n"
        "    if r.tag == 1:\n"
        "        return 77\n"
        "    return r.value\n"
    )
    # range(4) starts at 0, so the first iteration fails and the error must leave
    # `loop` entirely rather than merely breaking out of the loop.
    assert _run(source) == 77


def test_question_in_for_body_runs_every_iteration_when_ok():
    source = (
        STEP + "def loop() -> Result[int, str]:\n"
        "    total: int = 0\n"
        "    for i in range(5):\n"
        "        got: int = step(i + 1)?\n"
        "        total = total + got\n"
        "    return Ok(total)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = loop()\n"
        "    if r.tag == 1:\n"
        "        return -1\n"
        "    return r.value\n"
    )
    assert _run(source) == 15


def test_question_in_while_body():
    source = (
        STEP + "def loop() -> Result[int, str]:\n"
        "    i: int = 3\n"
        "    total: int = 0\n"
        "    while i > -3:\n"
        "        got: int = step(i)?\n"
        "        total = total + got\n"
        "        i = i - 1\n"
        "    return Ok(total)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = loop()\n"
        "    if r.tag == 1:\n"
        "        return 55\n"
        "    return r.value\n"
    )
    assert _run(source) == 55


def test_question_nested_in_if_inside_for():
    source = (
        STEP + "def loop() -> Result[int, str]:\n"
        "    total: int = 0\n"
        "    for i in range(6):\n"
        "        if i > 0:\n"
        "            got: int = step(i)?\n"
        "            total = total + got\n"
        "    return Ok(total)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = loop()\n"
        "    if r.tag == 1:\n"
        "        return -1\n"
        "    return r.value\n"
    )
    assert _run(source) == 15


def test_question_in_match_case_body():
    source = (
        "enum Shape:\n"
        "    Dot\n"
        "    Line(n: int)\n"
        "\n" + STEP + "def pick(s: Shape) -> Result[int, str]:\n"
        "    match s:\n"
        "        case Shape.Dot:\n"
        "            a: int = step(0)?\n"
        "            return Ok(a)\n"
        "        case Shape.Line(n):\n"
        "            b: int = step(n)?\n"
        "            return Ok(b)\n"
        "    return Ok(-1)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = pick(Shape.Line(6))\n"
        "    if r.tag == 1:\n"
        "        return -1\n"
        "    return r.value\n"
    )
    assert _run(source) == 6


def test_question_in_match_case_body_propagates_err():
    source = (
        "enum Shape:\n"
        "    Dot\n"
        "    Line(n: int)\n"
        "\n" + STEP + "def pick(s: Shape) -> Result[int, str]:\n"
        "    match s:\n"
        "        case Shape.Dot:\n"
        "            a: int = step(0)?\n"
        "            return Ok(a)\n"
        "        case Shape.Line(n):\n"
        "            b: int = step(n)?\n"
        "            return Ok(b)\n"
        "    return Ok(-1)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = pick(Shape.Dot)\n"
        "    if r.tag == 1:\n"
        "        return 41\n"
        "    return r.value\n"
    )
    assert _run(source) == 41


def test_question_in_unsafe_block():
    source = (
        STEP + "def wrapped(v: int) -> Result[int, str]:\n"
        "    unsafe:\n"
        "        got: int = step(v)?\n"
        "        return Ok(got)\n"
        "    return Ok(-1)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = wrapped(0)\n"
        "    if r.tag == 1:\n"
        "        return 23\n"
        "    return r.value\n"
    )
    assert _run(source) == 23


def test_question_in_parallel_block():
    source = (
        STEP + "def wrapped(v: int) -> Result[int, str]:\n"
        "    parallel:\n"
        "        got: int = step(v)?\n"
        "        return Ok(got)\n"
        "    return Ok(-1)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = wrapped(0)\n"
        "    if r.tag == 1:\n"
        "        return 23\n"
        "    return r.value\n"
    )
    assert _run(source) == 23


def test_bare_question_expression_statement_propagates():
    source = (
        STEP + "def caller(v: int) -> Result[int, str]:\n"
        "    step(v)?\n"
        "    return Ok(5)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = caller(0)\n"
        "    if r.tag == 1:\n"
        "        return 66\n"
        "    return r.value\n"
    )
    assert _run(source) == 66


# --- `?` inside try/except/finally -------------------------------------------
#
# `?` propagates a Result, which is a distinct mechanism from raise/except.
# An `Err` therefore leaves the function through the `finally` path and is never
# observed by an `except` handler.


def test_question_in_try_body_is_not_caught_by_except():
    source = (
        STEP + "def guarded(v: int) -> Result[int, str]:\n"
        "    out: int = 0\n"
        "    try:\n"
        "        got: int = step(v)?\n"
        "        out = got\n"
        "    except Exception:\n"
        "        out = -9\n"
        "    return Ok(out)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = guarded(0)\n"
        "    if r.tag == 1:\n"
        "        return 31\n"
        "    return r.value\n"
    )
    assert _run(source) == 31


def test_question_in_try_body_still_runs_finally():
    source = (
        STEP + "def guarded(v: int) -> Result[int, str]:\n"
        "    out: int = 0\n"
        "    try:\n"
        "        got: int = step(v)?\n"
        "        out = got\n"
        "    except Exception:\n"
        "        out = -9\n"
        "    finally:\n"
        "        return Ok(404)\n"
        "    return Ok(out)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = guarded(0)\n"
        "    if r.tag == 1:\n"
        "        return -1\n"
        "    return r.value\n"
    )
    # The `?` error return is buffered in the try return slot, the `finally`
    # body runs, and its own return wins -- proof that `finally` is not skipped.
    assert _run(source) == 404


def test_question_in_try_body_routes_through_finally_block():
    source = (
        STEP + "def guarded(v: int) -> Result[int, str]:\n"
        "    out: int = 0\n"
        "    try:\n"
        "        got: int = step(v)?\n"
        "        out = got\n"
        "    except Exception:\n"
        "        out = -9\n"
        "    finally:\n"
        "        out = out + 100\n"
        "    return Ok(out)\n"
    )
    ir = compile_source(source)
    assert "try.has_ret" in ir
    assert 'br label %"try.finally"' in ir


def test_question_in_except_handler_body():
    source = (
        STEP + "def guarded() -> Result[int, str]:\n"
        "    out: int = 0\n"
        "    try:\n"
        "        raise Exception(\"x\")\n"
        "    except Exception:\n"
        "        got: int = step(0)?\n"
        "        out = got\n"
        "    return Ok(out)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = guarded()\n"
        "    if r.tag == 1:\n"
        "        return 31\n"
        "    return r.value\n"
    )
    assert _run(source) == 31


def test_question_expands_in_all_try_sections():
    source = (
        STEP + "def guarded() -> Result[int, str]:\n"
        "    out: int = 0\n"
        "    try:\n"
        "        a: int = step(1)?\n"
        "        out = a\n"
        "    except Exception:\n"
        "        b: int = step(2)?\n"
        "        out = b\n"
        "    finally:\n"
        "        c: int = step(3)?\n"
        "        out = out + c\n"
        "    return Ok(out)\n"
    )
    assert len(_temp_names(_desugared_body(source, index=1))) == 3


# --- positions that are rejected rather than mis-compiled --------------------


def test_question_requires_result_return_type_inside_for_body():
    source = (
        STEP + "def loop() -> int:\n"
        "    for i in range(2):\n"
        "        got: int = step(i)?\n"
        "    return 0\n"
    )
    with pytest.raises(MagicCompileError) as excinfo:
        compile_source(source)
    message = str(excinfo.value)
    assert "`?` requires the enclosing function to return Result[T, E]" in message
    assert "line 8" in message


def test_question_requires_result_return_type_inside_match_case():
    source = (
        "enum Shape:\n"
        "    Dot\n"
        "\n" + STEP + "def pick(s: Shape) -> int:\n"
        "    match s:\n"
        "        case Shape.Dot:\n"
        "            got: int = step(1)?\n"
        "            return got\n"
        "    return 0\n"
    )
    with pytest.raises(MagicCompileError) as excinfo:
        compile_source(source)
    assert "`?` requires the enclosing function to return Result[T, E]" in str(excinfo.value)


def test_question_rejected_in_while_condition():
    source = (
        "def flag() -> Result[bool, str]:\n"
        "    return Ok(False)\n"
        "\n"
        "def loop() -> Result[int, str]:\n"
        "    while flag()?:\n"
        "        return Ok(1)\n"
        "    return Ok(0)\n"
    )
    with pytest.raises(MagicCompileError) as excinfo:
        compile_source(source)
    message = str(excinfo.value)
    assert "`?` is not supported in a `while` condition" in message
    assert "line 5" in message


def test_question_rejected_in_match_subject():
    source = (
        "enum Shape:\n"
        "    Dot\n"
        "\n"
        "def wrap() -> Result[Shape, str]:\n"
        "    return Ok(Shape.Dot)\n"
        "\n"
        "def pick() -> Result[int, str]:\n"
        "    match wrap()?:\n"
        "        case Shape.Dot:\n"
        "            return Ok(1)\n"
        "    return Ok(0)\n"
    )
    with pytest.raises(MagicCompileError) as excinfo:
        compile_source(source)
    assert "`?` is not supported in a `match` subject" in str(excinfo.value)


def test_previously_supported_positions_still_work():
    source = (
        STEP + "def chain(v: int) -> Result[int, str]:\n"
        "    a: int = step(v)?\n"
        "    if a > 0:\n"
        "        b: int = step(a)?\n"
        "        return Ok(b)\n"
        "    return Ok(a)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = chain(8)\n"
        "    if r.tag == 1:\n"
        "        return -1\n"
        "    return r.value\n"
    )
    assert _run(source) == 8


def test_desugar_preserves_source_spans():
    source = (
        STEP + "def loop() -> Result[int, str]:\n"
        "    for i in range(2):\n"
        "        got: int = step(i)?\n"
        "    return Ok(0)\n"
    )
    body = _desugared_body(source, index=1)
    for_stmt = next(stmt for stmt in body if hasattr(stmt, "iter_expr"))
    temps = [stmt for stmt in for_stmt.body if getattr(stmt, "name", "") == "__try1"]
    assert len(temps) == 1
    assert temps[0].line == 8
