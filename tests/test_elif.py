"""Tests for `elif` parsing, lowering, formatting and linting.

`elif` desugars to a single nested `If` in the enclosing `If.orelse`, so a chain
is a right-leaning spine. Every downstream pass treats `orelse` as an opaque
statement list, so these tests pin both the AST shape and the runtime behaviour.
"""

from __future__ import annotations

from magic.ast_nodes import Assign, If, Program, Return
from magic.compile import compile_file, compile_source
from magic.formatter import format_source
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.linter import lint_source
from magic.parser import Parser


def _parse(source: str) -> Program:
    return Parser(lex(source)).parse()


def _chain(stmt: If) -> list[If]:
    """Return the `if`/`elif` spine of ``stmt``, outermost first."""
    spine = [stmt]
    while len(stmt.orelse) == 1 and isinstance(stmt.orelse[0], If):
        stmt = stmt.orelse[0]
        spine.append(stmt)
    return spine


def test_single_elif_parses_to_nested_if():
    program = _parse(
        "def f(n: int) -> int:\n"
        "    if n == 0:\n"
        "        return 10\n"
        "    elif n == 1:\n"
        "        return 20\n"
        "    return 30\n"
    )
    body = program.functions[0].body
    outer = body[0]
    assert isinstance(outer, If)
    assert len(outer.orelse) == 1
    inner = outer.orelse[0]
    assert isinstance(inner, If)
    assert inner.orelse == []
    assert inner.test.right.value == 1
    # The `elif` clause owns its own span, starting at the `elif` keyword.
    assert inner.line == 4


def test_chained_elif_builds_right_leaning_spine():
    program = _parse(
        "def f(n: int) -> int:\n"
        "    if n == 0:\n"
        "        return 0\n"
        "    elif n == 1:\n"
        "        return 1\n"
        "    elif n == 2:\n"
        "        return 2\n"
        "    elif n == 3:\n"
        "        return 3\n"
        "    return -1\n"
    )
    spine = _chain(program.functions[0].body[0])
    assert len(spine) == 4
    assert [node.test.right.value for node in spine] == [0, 1, 2, 3]
    assert spine[-1].orelse == []


def test_elif_with_trailing_else():
    program = _parse(
        "def f(n: int) -> int:\n"
        "    if n == 0:\n"
        "        return 0\n"
        "    elif n == 1:\n"
        "        return 1\n"
        "    else:\n"
        "        return 9\n"
    )
    spine = _chain(program.functions[0].body[0])
    assert len(spine) == 2
    assert len(spine[-1].orelse) == 1
    assert isinstance(spine[-1].orelse[0], Return)


def test_elif_without_else_leaves_empty_orelse():
    program = _parse(
        "def f(n: int) -> int:\n"
        "    out: int = 0\n"
        "    if n == 0:\n"
        "        out = 1\n"
        "    elif n == 1:\n"
        "        out = 2\n"
        "    return out\n"
    )
    spine = _chain(program.functions[0].body[1])
    assert len(spine) == 2
    assert spine[-1].orelse == []


def test_elif_chain_runs_end_to_end():
    source = (
        "def classify(n: int) -> int:\n"
        "    if n < 0:\n"
        "        return -1\n"
        "    elif n == 0:\n"
        "        return 0\n"
        "    elif n < 10:\n"
        "        return 1\n"
        "    elif n < 100:\n"
        "        return 2\n"
        "    else:\n"
        "        return 3\n"
    )
    ir = compile_source(source)
    assert run_jit(ir, "classify", -5) == -1
    assert run_jit(ir, "classify", 0) == 0
    assert run_jit(ir, "classify", 5) == 1
    assert run_jit(ir, "classify", 50) == 2
    assert run_jit(ir, "classify", 500) == 3


def test_elif_without_else_falls_through_at_runtime():
    source = (
        "def f(n: int) -> int:\n"
        "    out: int = 7\n"
        "    if n == 0:\n"
        "        out = 1\n"
        "    elif n == 1:\n"
        "        out = 2\n"
        "    return out\n"
    )
    ir = compile_source(source)
    assert run_jit(ir, "f", 0) == 1
    assert run_jit(ir, "f", 1) == 2
    assert run_jit(ir, "f", 5) == 7


def test_elif_inside_while_loop():
    source = (
        "def f(n: int) -> int:\n"
        "    total: int = 0\n"
        "    i: int = 0\n"
        "    while i < n:\n"
        "        if i == 0:\n"
        "            total = total + 1000\n"
        "        elif i == 1:\n"
        "            total = total + 100\n"
        "        elif i == 2:\n"
        "            total = total + 10\n"
        "        else:\n"
        "            total = total + 1\n"
        "        i = i + 1\n"
        "    return total\n"
    )
    ir = compile_source(source)
    assert run_jit(ir, "f", 0) == 0
    assert run_jit(ir, "f", 3) == 1110
    assert run_jit(ir, "f", 5) == 1112


def test_elif_inside_for_loop_with_continue():
    source = (
        "def f(n: int) -> int:\n"
        "    total: int = 0\n"
        "    for i in range(n):\n"
        "        if i == 0:\n"
        "            continue\n"
        "        elif i == 1:\n"
        "            total = total + 100\n"
        "        else:\n"
        "            total = total + 1\n"
        "    return total\n"
    )
    ir = compile_source(source)
    assert run_jit(ir, "f", 4) == 102


def test_elif_returning_from_some_branches_only():
    source = (
        "def f(n: int) -> int:\n"
        "    out: int = 0\n"
        "    if n == 0:\n"
        "        return 100\n"
        "    elif n == 1:\n"
        "        out = 1\n"
        "    elif n == 2:\n"
        "        return 200\n"
        "    else:\n"
        "        out = out + 5\n"
        "    return out\n"
    )
    ir = compile_source(source)
    assert run_jit(ir, "f", 0) == 100
    assert run_jit(ir, "f", 1) == 1
    assert run_jit(ir, "f", 2) == 200
    assert run_jit(ir, "f", 9) == 5


def test_elif_lowers_identically_to_nested_else_if():
    """`elif` is pure sugar: both spellings must reach codegen as the same IR."""
    elif_source = (
        "def f(n: int) -> int:\n"
        "    if n == 0:\n"
        "        return 0\n"
        "    elif n == 1:\n"
        "        return 1\n"
        "    else:\n"
        "        return 2\n"
    )
    nested_source = (
        "def f(n: int) -> int:\n"
        "    if n == 0:\n"
        "        return 0\n"
        "    else:\n"
        "        if n == 1:\n"
        "            return 1\n"
        "        else:\n"
        "            return 2\n"
    )
    assert compile_source(elif_source) == compile_source(nested_source)


def test_elif_inside_class_method():
    source = (
        "class Grader:\n"
        "    bonus: int\n"
        "\n"
        "    def __init__(self) -> None:\n"
        "        self.bonus = 1\n"
        "\n"
        "    def grade(ref self, score: int) -> int:\n"
        "        if score >= 90:\n"
        "            return 4 + self.bonus\n"
        "        elif score >= 80:\n"
        "            return 3 + self.bonus\n"
        "        elif score >= 70:\n"
        "            return 2 + self.bonus\n"
        "        return self.bonus\n"
        "\n"
        "def main() -> int:\n"
        "    g: Grader = Grader()\n"
        "    return g.grade(85)\n"
    )
    assert run_jit(compile_source(source), "main") == 4


def test_nested_elif_in_async_body(tmp_path):
    source = (
        "async def double(n: int) -> int:\n"
        "    return n + n\n"
        "\n"
        "async def classify(n: int) -> int:\n"
        "    doubled: int = await double(n)\n"
        "    if n < 0:\n"
        "        return 1\n"
        "    elif n == 0:\n"
        "        return 2\n"
        "    else:\n"
        "        if n == 1:\n"
        "            return 3\n"
        "        elif n == 2:\n"
        "            return doubled\n"
        "        else:\n"
        "            return 5\n"
        "\n"
        "def main(n: int) -> int:\n"
        "    task = classify(n)\n"
        "    while task.poll() == 0:\n"
        "        pass\n"
        "    return task.get()\n"
    )
    entry = tmp_path / "main.magic"
    entry.write_text(source, encoding="utf-8")
    ir = compile_file(entry)
    assert [run_jit(ir, "main", n) for n in range(-1, 4)] == [1, 2, 3, 4, 5]


def test_formatter_round_trips_elif():
    source = (
        "def classify(n: int) -> int:\n"
        "    if n < 0:\n"
        "        return -1\n"
        "    elif n == 0:\n"
        "        return 0\n"
        "    elif n < 10:\n"
        "        return 1\n"
        "    else:\n"
        "        return 2\n"
    )
    formatted = format_source(source)
    assert formatted == source
    assert format_source(formatted) == formatted
    assert formatted.count("elif ") == 2
    assert "else:\n        if " not in formatted


def test_formatter_normalizes_nested_else_if_to_elif():
    source = (
        "def f(n: int) -> int:\n"
        "    if n == 0:\n"
        "        return 0\n"
        "    else:\n"
        "        if n == 1:\n"
        "            return 1\n"
        "        return 2\n"
    )
    formatted = format_source(source)
    # The trailing `return 2` keeps the `else` block from being a lone `if`.
    assert "elif " not in formatted
    assert format_source(formatted) == formatted


def test_formatter_keeps_statements_after_a_nested_if_in_else():
    source = (
        "def f(n: int) -> int:\n"
        "    out: int = 0\n"
        "    if n == 0:\n"
        "        out = 1\n"
        "    else:\n"
        "        if n == 1:\n"
        "            out = 2\n"
        "        out = out + 10\n"
        "    return out\n"
    )
    formatted = format_source(source)
    assert "out = out + 10" in formatted
    reparsed = _parse(formatted)
    outer = reparsed.functions[0].body[1]
    assert isinstance(outer, If)
    assert len(outer.orelse) == 2
    assert isinstance(outer.orelse[0], If)
    assert isinstance(outer.orelse[1], Assign)


def test_linter_treats_elif_like_nested_else_if():
    elif_source = (
        "def f(n: int) -> int:\n"
        "    if n == 0:\n"
        "        return 0\n"
        "    elif n == 1:\n"
        "        return 1\n"
        "    elif n == 2:\n"
        "        return 2\n"
        "    return -1\n"
    )
    nested_source = (
        "def f(n: int) -> int:\n"
        "    if n == 0:\n"
        "        return 0\n"
        "    else:\n"
        "        if n == 1:\n"
        "            return 1\n"
        "        else:\n"
        "            if n == 2:\n"
        "                return 2\n"
        "    return -1\n"
    )
    elif_codes = {d.code for d in lint_source(elif_source, "sample.magic")}
    nested_codes = {d.code for d in lint_source(nested_source, "sample.magic")}
    assert elif_codes == nested_codes
    assert "syntax-error" not in elif_codes
    assert "unused-variable" not in elif_codes


def test_elif_at_statement_start_is_a_syntax_error():
    program = _parse("def f(n: int) -> int:\n    return n\n")
    assert program.functions
    try:
        _parse("def f(n: int) -> int:\n    elif n == 0:\n        return 1\n")
    except Exception as exc:
        assert "ELIF" in str(exc) or "elif" in str(exc)
    else:
        raise AssertionError("a dangling `elif` must not parse")
