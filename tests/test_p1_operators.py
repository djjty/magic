"""Tests for the P1 operator, literal and control-flow additions."""

from __future__ import annotations

import pytest

from magic.ast_nodes import (
    AugAssign,
    BinOp,
    BoolOp,
    Break,
    Constant,
    Continue,
    FormattedString,
    IfExpr,
    ListComp,
    SliceExpr,
    TryExpr,
    UnaryOp,
)
from magic.compile import compile_source
from magic.errors import MagicCompileError, MagicSyntaxError, MagicTypeError
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.parser import Parser
from magic.tokens import TokenKind


def _parse(source: str):
    return Parser(lex(source)).parse()


def _expr(source: str):
    """Parse `source` as the right-hand side of a top-level annotated assignment."""
    program = _parse(f"v: int = {source}\n")
    return program.top_level[0].value


def _run(body: str, *, name: str = "main") -> int:
    source = f"def {name}() -> int:\n{body}\n"
    return run_jit(compile_source(source), name)


# --------------------------------------------------------------------------
# P1-1 precedence chain
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "shape"),
    [
        # Multiplicative binds tighter than additive.
        ("1 + 2 * 3", ("+", "1", ("*", "2", "3"))),
        ("1 * 2 + 3", ("+", ("*", "1", "2"), "3")),
        # Shifts sit between bitwise-and and additive.
        ("1 << 2 + 3", ("<<", "1", ("+", "2", "3"))),
        ("1 & 2 << 3", ("&", "1", ("<<", "2", "3"))),
        # Bitwise or < xor < and.
        ("1 | 2 ^ 3", ("|", "1", ("^", "2", "3"))),
        ("1 ^ 2 & 3", ("^", "1", ("&", "2", "3"))),
        # `**` is right associative and binds tighter than unary minus.
        ("2 ** 3 ** 2", ("**", "2", ("**", "3", "2"))),
        ("2 ** 3 * 4", ("*", ("**", "2", "3"), "4")),
    ],
)
def test_binary_precedence_shapes(source, shape):
    def flatten(node):
        if isinstance(node, Constant):
            return str(node.value)
        assert isinstance(node, BinOp), node
        return (node.op, flatten(node.left), flatten(node.right))

    assert flatten(_expr(source)) == shape


def test_unary_minus_binds_looser_than_power():
    # `-2 ** 2` is -(2 ** 2), matching Python, so the negation wraps the power.
    node = _expr("-2 ** 2")
    assert isinstance(node, BinOp) and node.op == "-"
    assert isinstance(node.left, Constant) and node.left.value == 0
    assert isinstance(node.right, BinOp) and node.right.op == "**"


def test_negative_exponent_parses():
    node = _expr("2 ** -1")
    assert isinstance(node, BinOp) and node.op == "**"
    assert isinstance(node.right, Constant) and node.right.value == -1


def test_negative_literal_still_folds_to_one_constant():
    node = _expr("-5")
    assert isinstance(node, Constant) and node.value == -5


def test_logical_operators_precedence():
    # or < and < not < comparison
    node = _expr("a < b and c or not d")
    assert isinstance(node, BoolOp) and node.op == "or"
    assert isinstance(node.left, BoolOp) and node.left.op == "and"
    assert isinstance(node.right, UnaryOp) and node.right.op == "not"


def test_not_applies_to_whole_comparison():
    node = _expr("not a == b")
    assert isinstance(node, UnaryOp) and node.op == "not"
    assert type(node.operand).__name__ == "Compare"


def test_ternary_is_right_associative():
    node = _expr("a if b else c if d else e")
    assert isinstance(node, IfExpr)
    assert isinstance(node.orelse, IfExpr)


def test_ternary_does_not_swallow_match_case_guard():
    program = _parse(
        "def main() -> int:\n"
        "    match v:\n"
        "        case Some(x) if x > 0:\n"
        "            return 1\n"
        "    return 0\n"
    )
    case = program.functions[0].body[0].cases[0]
    assert case.guard is not None


# --------------------------------------------------------------------------
# P1-1 `?` moved onto the postfix chain
# --------------------------------------------------------------------------


def test_try_operator_binds_tighter_than_addition():
    """`foo()? + 1` must be `(foo()?) + 1`, not `(foo() + 1)?`."""
    node = _expr("foo()? + 1")
    assert isinstance(node, BinOp) and node.op == "+"
    assert isinstance(node.left, TryExpr)
    assert isinstance(node.right, Constant) and node.right.value == 1


def test_try_operator_on_bare_call_still_parses():
    node = _expr("foo()?")
    assert isinstance(node, TryExpr)
    assert type(node.value).__name__ == "Call"


def test_try_operator_applies_to_each_operand_separately():
    node = _expr("f()? == g()?")
    assert type(node).__name__ == "Compare"
    assert isinstance(node.left, TryExpr)
    assert isinstance(node.right, TryExpr)


@pytest.mark.parametrize(
    "source",
    [
        "f().y",
        "f().y()",
        "f()[0]",
        '"ab".len()',
        "[1, 2][0]",
        "g(1)?.h",
    ],
)
def test_postfix_chains_after_a_direct_call(source):
    """Direct-call atoms used to bypass the postfix chain entirely."""
    _expr(source)


# --------------------------------------------------------------------------
# P1-2 / P1-8 lexer additions
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("literal", "value"),
    [
        ("0xFF", 255),
        ("0XfF", 255),
        ("0b1010", 10),
        ("0o755", 493),
        ("1_000_000", 1000000),
        ("0xDEAD_BEEF", 0xDEADBEEF),
    ],
)
def test_base_literals_and_digit_separators(literal, value):
    node = _expr(literal)
    assert isinstance(node, Constant) and node.value == value


def test_float_digit_separators():
    node = _expr("1_0.2_5")
    assert isinstance(node, Constant) and node.value == pytest.approx(10.25)


def test_multi_character_operators_win_over_their_prefixes():
    kinds = [token.kind for token in lex("a **= b //= c <<= d >>= e\n")]
    assert TokenKind.DOUBLESTAR_ASSIGN in kinds
    assert TokenKind.DOUBLESLASH_ASSIGN in kinds
    assert TokenKind.LSHIFT_ASSIGN in kinds
    assert TokenKind.RSHIFT_ASSIGN in kinds
    assert TokenKind.STAR not in kinds
    assert TokenKind.SLASH not in kinds


def test_triple_quoted_string_spans_lines():
    program = _parse('s: str = """one\ntwo"""\nn: int = 1\n')
    assert program.top_level[0].value.value == "one\ntwo"
    # The following statement keeps its own line number.
    assert program.top_level[1].line == 3


def test_triple_quoted_string_absorbs_comment_and_blank_lines():
    program = _parse('s: str = """a\n\n# not a comment\nb"""\n')
    assert program.top_level[0].value.value == "a\n\n# not a comment\nb"


def test_raw_string_keeps_backslashes():
    program = _parse('s: str = r"a\\nb"\n')
    assert program.top_level[0].value.value == "a\\nb"


def test_unterminated_triple_quote_is_reported():
    with pytest.raises(MagicSyntaxError):
        lex('s: str = """oops\n')


# --------------------------------------------------------------------------
# P1-9 f-strings
# --------------------------------------------------------------------------


def test_fstring_splits_literals_and_holes():
    node = _expr('f"a{b + 1}c"')
    assert isinstance(node, FormattedString)
    assert node.parts[0] == "a"
    assert isinstance(node.parts[1], BinOp)
    assert node.parts[2] == "c"


def test_fstring_doubled_braces_are_literal():
    node = _expr('f"{{x}}"')
    assert node.parts == ["{x}"]


def test_fstring_decodes_escapes_in_literal_segments():
    node = _expr('f"a\\nb{c}"')
    assert node.parts[0] == "a\nb"


def test_fstring_format_specifier_is_rejected_not_ignored():
    with pytest.raises(MagicSyntaxError, match="format specifiers"):
        _expr('f"{x:.2f}"')


def test_fstring_conversion_is_rejected():
    with pytest.raises(MagicSyntaxError, match="conversions"):
        _expr('f"{x!r}"')


def test_fstring_empty_hole_is_rejected():
    with pytest.raises(MagicSyntaxError, match="empty expression"):
        _expr('f"{}"')


def test_fstring_slice_hole_is_not_mistaken_for_a_format_spec():
    node = _expr('f"{a[1:2]}"')
    assert isinstance(node.parts[0], SliceExpr)


def test_fstring_rejects_unsupported_interpolation_type():
    source = (
        "class Box:\n"
        "    n: int\n"
        "\n"
        "    def __init__(self) -> None:\n"
        "        self.n = 0\n"
        "\n"
        "def main() -> int:\n"
        "    b: Box = Box()\n"
        '    s: str = f"{b}"\n'
        "    return 0\n"
    )
    with pytest.raises(MagicTypeError, match="interpolate"):
        compile_source(source)


# --------------------------------------------------------------------------
# P1-5 augmented assignment
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "target", ["x", "o.f", "a[i]"]
)
def test_aug_assign_parses_for_each_target_kind(target):
    program = _parse(f"{target} += 1\n")
    assert isinstance(program.top_level[0], AugAssign)


def test_aug_assign_with_side_effecting_index_is_rejected():
    source = (
        "def idx() -> int:\n"
        "    return 0\n"
        "\n"
        "def main() -> int:\n"
        "    a: list[int] = [1, 2]\n"
        "    a[idx()] += 1\n"
        "    return a[0]\n"
    )
    with pytest.raises(MagicCompileError, match="side effects"):
        compile_source(source)


def test_aug_assign_evaluates_index_once():
    assert (
        _run(
            "    a: list[int] = [1, 2, 3]\n"
            "    i: int = 1\n"
            "    a[i] += 10\n"
            "    return a[1]"
        )
        == 12
    )


# --------------------------------------------------------------------------
# P1-6 break / continue / while...else
# --------------------------------------------------------------------------


def test_break_outside_loop_is_a_syntax_error():
    with pytest.raises(MagicSyntaxError, match="outside of a loop"):
        _parse("break\n")


def test_continue_outside_loop_is_a_syntax_error():
    with pytest.raises(MagicSyntaxError, match="outside of a loop"):
        _parse("def main() -> int:\n    continue\n")


def test_break_inside_par_for_is_rejected():
    with pytest.raises(MagicSyntaxError, match="par for"):
        _parse("par for x in xs:\n    break\n")


def test_break_and_continue_parse_inside_loops():
    program = _parse(
        "def main() -> int:\n"
        "    for i in range(3):\n"
        "        if i == 0:\n"
        "            continue\n"
        "        break\n"
        "    return 0\n"
    )
    loop = program.functions[0].body[0]
    assert isinstance(loop.body[0].body[0], Continue)
    assert isinstance(loop.body[1], Break)


def test_continue_in_range_for_does_not_skip_the_increment():
    """A `continue` must reach the latch, or the index never advances."""
    assert (
        _run(
            "    s: int = 0\n"
            "    for i in range(5):\n"
            "        if i == 2:\n"
            "            continue\n"
            "        s = s + i\n"
            "    return s"
        )
        == 8
    )


def test_continue_in_list_for_does_not_skip_the_increment():
    assert (
        _run(
            "    xs: list[int] = [1, 2, 3, 4]\n"
            "    s: int = 0\n"
            "    for x in xs:\n"
            "        if x == 2:\n"
            "            continue\n"
            "        s = s + x\n"
            "    return s"
        )
        == 8
    )


def test_break_exits_the_loop():
    assert (
        _run(
            "    s: int = 0\n"
            "    for i in range(10):\n"
            "        if i == 3:\n"
            "            break\n"
            "        s = s + i\n"
            "    return s"
        )
        == 3
    )


def test_nested_loop_break_only_exits_the_inner_loop():
    assert (
        _run(
            "    s: int = 0\n"
            "    for i in range(3):\n"
            "        for j in range(3):\n"
            "            if j == 1:\n"
            "                break\n"
            "            s = s + 1\n"
            "    return s"
        )
        == 3
    )


def test_while_else_runs_on_normal_exit():
    assert (
        _run(
            "    i: int = 0\n"
            "    r: int = 0\n"
            "    while i < 3:\n"
            "        i = i + 1\n"
            "    else:\n"
            "        r = 7\n"
            "    return r"
        )
        == 7
    )


def test_while_else_is_skipped_by_break():
    assert (
        _run(
            "    i: int = 0\n"
            "    r: int = 0\n"
            "    while i < 3:\n"
            "        break\n"
            "    else:\n"
            "        r = 7\n"
            "    return r"
        )
        == 0
    )


@pytest.mark.parametrize("keyword", ["break", "continue"])
def test_async_loop_cannot_mix_await_and_loop_control(keyword):
    """Refuse rather than emit control flow the state machine cannot express."""
    source = (
        "async def inner() -> int:\n"
        "    return 1\n"
        "\n"
        "async def worker() -> int:\n"
        "    i: int = 0\n"
        "    while i < 2:\n"
        "        i = i + 1\n"
        "        v: int = await inner()\n"
        f"        {keyword}\n"
        "    return 1\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicCompileError, match="both `await`"):
        compile_source(source)


def test_async_loop_guard_is_specific_to_the_await_plus_control_combination():
    """A loop that breaks without suspending, or suspends without breaking, is fine.

    Exercised against the guard directly: async functions containing any control
    flow hit a separate, pre-existing frame-layout limitation further down the
    pipeline, which would mask what this is checking.
    """
    from magic.async_transform import _reject_await_with_loop_control

    break_only = _parse(
        "async def worker() -> int:\n"
        "    i: int = 0\n"
        "    while i < 2:\n"
        "        i = i + 1\n"
        "        break\n"
        "    return i\n"
    ).functions[0]
    _reject_await_with_loop_control(break_only.body)

    await_only = _parse(
        "async def worker() -> int:\n"
        "    i: int = 0\n"
        "    while i < 2:\n"
        "        v: int = await inner()\n"
        "    return i\n"
    ).functions[0]
    _reject_await_with_loop_control(await_only.body)

    both = _parse(
        "async def worker() -> int:\n"
        "    i: int = 0\n"
        "    while i < 2:\n"
        "        v: int = await inner()\n"
        "        break\n"
        "    return i\n"
    ).functions[0]
    with pytest.raises(MagicCompileError, match="both `await`"):
        _reject_await_with_loop_control(both.body)


def test_async_loop_guard_ignores_break_belonging_to_an_inner_loop():
    """An inner loop's `break` does not implicate the awaiting outer loop."""
    from magic.async_transform import _reject_await_with_loop_control

    function = _parse(
        "async def worker() -> int:\n"
        "    i: int = 0\n"
        "    while i < 2:\n"
        "        v: int = await inner()\n"
        "        for j in range(2):\n"
        "            break\n"
        "    return i\n"
    ).functions[0]
    _reject_await_with_loop_control(function.body)


# --------------------------------------------------------------------------
# P1-4 arithmetic and bitwise semantics
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ("17 % 5", 2),
        ("17 // 5", 3),
        ("2 ** 10", 1024),
        ("5 ** 0", 1),
        ("12 & 10", 8),
        ("12 | 10", 14),
        ("12 ^ 10", 6),
        ("3 << 4", 48),
        ("48 >> 4", 3),
    ],
)
def test_integer_operator_results(expr, expected):
    assert _run(f"    return {expr}") == expected


@pytest.mark.parametrize(
    ("lhs", "rhs"),
    [(17, 5), (-17, 5), (17, -5), (-17, -5), (-15, 5), (15, -5)],
)
def test_floor_division_and_remainder_for_negative_operands(lhs, rhs):
    """`//` floors like Python rather than truncating toward zero like sdiv.

    `%` has to match, because the two must satisfy
    ``(a // b) * b + a % b == a``. A flooring `//` beside a C-style truncating
    `srem` would break that identity for mixed-sign operands.
    """
    prelude = f"    a: int = {lhs}\n    b: int = {rhs}\n"
    quotient = _run(prelude + "    return a // b")
    remainder = _run(prelude + "    return a % b")
    assert quotient == lhs // rhs
    assert remainder == lhs % rhs
    assert quotient * rhs + remainder == lhs


def test_bitwise_not():
    assert _run("    a: int = 5\n    return ~a") == -6


def test_arithmetic_right_shift_preserves_sign():
    assert _run("    a: int = 0 - 48\n    return a >> 4") == -3


def test_division_by_zero_still_raises():
    source = (
        "def main() -> int:\n"
        "    d: int = 0\n"
        "    try:\n"
        "        v: int = 1 // d\n"
        "        return 1\n"
        "    except ZeroDivisionError:\n"
        "        return 42\n"
    )
    assert run_jit(compile_source(source), "main") == 42


def test_modulo_by_zero_raises():
    source = (
        "def main() -> int:\n"
        "    d: int = 0\n"
        "    try:\n"
        "        v: int = 1 % d\n"
        "        return 1\n"
        "    except ZeroDivisionError:\n"
        "        return 42\n"
    )
    assert run_jit(compile_source(source), "main") == 42


def test_negative_exponent_raises_value_error():
    source = (
        "def main() -> int:\n"
        "    e: int = 0 - 1\n"
        "    try:\n"
        "        v: int = 2 ** e\n"
        "        return 1\n"
        "    except ValueError:\n"
        "        return 42\n"
    )
    assert run_jit(compile_source(source), "main") == 42


def test_oversized_shift_raises_value_error():
    source = (
        "def main() -> int:\n"
        "    n: int = 64\n"
        "    try:\n"
        "        v: int = 1 << n\n"
        "        return 1\n"
        "    except ValueError:\n"
        "        return 42\n"
    )
    assert run_jit(compile_source(source), "main") == 42


def test_float_modulo_and_power():
    source = (
        "def main() -> int:\n"
        "    a: float64 = 7.5\n"
        "    b: float64 = 2.0\n"
        "    m: float64 = a % b\n"
        "    p: float64 = b ** 3.0\n"
        "    if m > 1.4 and m < 1.6 and p > 7.9 and p < 8.1:\n"
        "        return 1\n"
        "    return 0\n"
    )
    assert run_jit(compile_source(source), "main") == 1


def test_floor_division_rejects_floats():
    source = (
        "def main() -> int:\n"
        "    a: float64 = 7.5\n"
        "    b: float64 = a // 2.0\n"
        "    return 0\n"
    )
    with pytest.raises(MagicTypeError, match="integer operands"):
        compile_source(source)


def test_bitwise_operators_reject_bool_with_a_pointer_to_logic_ops():
    source = "def main() -> int:\n    b: bool = true & false\n    return 0\n"
    with pytest.raises(MagicTypeError, match="use `and`"):
        compile_source(source)


# --------------------------------------------------------------------------
# P1-3 short-circuit evaluation
# --------------------------------------------------------------------------


def test_and_does_not_evaluate_its_right_operand():
    """The right operand would divide by zero; reaching it would raise."""
    source = (
        "def main() -> int:\n"
        "    d: int = 0\n"
        "    try:\n"
        "        b: bool = false and (10 // d) > 0\n"
        "        if b:\n"
        "            return 1\n"
        "        return 42\n"
        "    except ZeroDivisionError:\n"
        "        return 9\n"
    )
    assert run_jit(compile_source(source), "main") == 42


def test_or_does_not_evaluate_its_right_operand():
    source = (
        "def main() -> int:\n"
        "    d: int = 0\n"
        "    try:\n"
        "        b: bool = true or (10 // d) > 0\n"
        "        if b:\n"
        "            return 42\n"
        "        return 1\n"
        "    except ZeroDivisionError:\n"
        "        return 9\n"
    )
    assert run_jit(compile_source(source), "main") == 42


def test_and_does_evaluate_the_right_operand_when_needed():
    source = (
        "def main() -> int:\n"
        "    d: int = 0\n"
        "    try:\n"
        "        b: bool = true and (10 // d) > 0\n"
        "        return 1\n"
        "    except ZeroDivisionError:\n"
        "        return 42\n"
    )
    assert run_jit(compile_source(source), "main") == 42


def test_logical_operators_require_bool_operands():
    source = "def main() -> int:\n    b: bool = 1 and true\n    return 0\n"
    with pytest.raises(MagicTypeError, match="requires bool operands"):
        compile_source(source)


def test_not_requires_a_bool_operand():
    source = "def main() -> int:\n    b: bool = not 1\n    return 0\n"
    with pytest.raises(MagicTypeError, match="requires a bool operand"):
        compile_source(source)


# --------------------------------------------------------------------------
# P1-7 conditional expression
# --------------------------------------------------------------------------


def test_ternary_selects_each_branch():
    assert _run("    a: int = 5\n    return 1 if a > 3 else 2") == 1
    assert _run("    a: int = 1\n    return 1 if a > 3 else 2") == 2


def test_ternary_only_evaluates_the_taken_branch():
    source = (
        "def main() -> int:\n"
        "    d: int = 0\n"
        "    try:\n"
        "        v: int = 42 if true else 10 // d\n"
        "        return v\n"
        "    except ZeroDivisionError:\n"
        "        return 9\n"
    )
    assert run_jit(compile_source(source), "main") == 42


def test_ternary_branches_must_agree_on_type():
    source = 'def main() -> int:\n    v: int = 1 if true else "x"\n    return 0\n'
    with pytest.raises(MagicTypeError, match="same type"):
        compile_source(source)


# --------------------------------------------------------------------------
# P1-10 / P1-11 surface syntax that is parsed but not yet lowered
# --------------------------------------------------------------------------


def test_slice_parses_all_bound_combinations():
    for source in ("a[1:2]", "a[:2]", "a[1:]", "a[:]", "a[1:2:3]", "a[::2]"):
        assert isinstance(_expr(source), SliceExpr)


def _slice_sum(bounds: str, values: str = "[10, 20, 30, 40, 50]") -> int:
    return _run(
        f"    xs: list[int] = {values}\n"
        f"    ys: list[int] = xs{bounds}\n"
        "    s: int = 0\n"
        "    for y in ys:\n"
        "        s = s + y\n"
        "    return s"
    )


def _slice_len(bounds: str, values: str = "[10, 20, 30, 40, 50]") -> int:
    return _run(
        f"    xs: list[int] = {values}\n"
        f"    ys: list[int] = xs{bounds}\n"
        "    return len(ys)"
    )


@pytest.mark.parametrize(
    "bounds",
    ["[0:2]", "[1:4]", "[:3]", "[2:]", "[:]", "[1:4:2]", "[::2]", "[3:1]", "[10:20]"],
)
def test_list_slicing_matches_python(bounds):
    values = [10, 20, 30, 40, 50]
    expected = eval(f"values{bounds}")  # noqa: S307 - fixed literal test input
    assert _slice_len(bounds) == len(expected)
    assert _slice_sum(bounds) == sum(expected)


@pytest.mark.parametrize("bounds", ["[-2:]", "[:-1]", "[-3:-1]"])
def test_list_slicing_handles_negative_bounds(bounds):
    values = [10, 20, 30, 40, 50]
    expected = eval(f"values{bounds}")  # noqa: S307 - fixed literal test input
    assert _slice_len(bounds) == len(expected)
    assert _slice_sum(bounds) == sum(expected)


def test_slicing_does_not_alias_the_source_list():
    assert (
        _run(
            "    xs: list[int] = [1, 2, 3]\n"
            "    ys: list[int] = xs[0:2]\n"
            "    ys[0] = 99\n"
            "    return xs[0]"
        )
        == 1
    )


def test_slice_with_non_positive_step_raises_value_error():
    source = (
        "def main() -> int:\n"
        "    xs: list[int] = [1, 2, 3]\n"
        "    k: int = 0\n"
        "    try:\n"
        "        ys: list[int] = xs[0:3:k]\n"
        "        return 1\n"
        "    except ValueError:\n"
        "        return 42\n"
    )
    assert run_jit(compile_source(source), "main") == 42


def test_string_slicing_copies_a_byte_range():
    source = (
        "def main() -> int:\n"
        '    s: str = "hello"\n'
        "    t: str = s[0:2]\n"
        "    return __strlen(t)\n"
    )
    assert run_jit(compile_source(source), "main") == 2


def test_list_comprehension_parses():
    node = _expr("[x * 2 for x in xs if x > 0]")
    assert isinstance(node, ListComp)
    assert node.target == "x"
    assert node.condition is not None


def test_list_comprehension_builds_a_new_list():
    source = (
        "def main() -> int:\n"
        "    xs: list[int] = [1, 2]\n"
        "    ys: list[int] = [x for x in xs]\n"
        "    return len(ys)\n"
    )
    assert run_jit(compile_source(source), "main") == 2


def test_default_parameter_is_recorded_on_the_signature():
    program = _parse("def f(a: int, b: int = 2) -> int:\n    return a + b\n")
    params = program.functions[0].params
    assert params[1].default is not None


def test_parameter_without_default_after_one_with_is_rejected():
    with pytest.raises(MagicSyntaxError, match="without a default"):
        _parse("def f(a: int = 1, b: int) -> int:\n    return a\n")


def test_vararg_must_be_last_and_annotated():
    with pytest.raises(MagicSyntaxError, match="last parameter"):
        _parse("def f(*xs: int, b: int) -> int:\n    return b\n")
    with pytest.raises(MagicSyntaxError, match="element type annotation"):
        _parse("def f(*xs) -> int:\n    return 0\n")


def test_extern_fn_rejects_varargs():
    with pytest.raises(MagicSyntaxError, match="varargs ABI"):
        _parse("extern fn f(*xs: int) -> int = c_f\n")


def test_keyword_argument_parses_into_kwargs():
    program = _parse("v: int = f(1, k=2)\n")
    call = program.top_level[0].value
    assert call.args and call.kwargs == [("k", call.kwargs[0][1])]


def test_positional_after_keyword_is_rejected():
    with pytest.raises(MagicSyntaxError, match="follows keyword argument"):
        _parse("v: int = f(k=2, 1)\n")


def test_default_parameter_is_filled_in_at_the_call_site():
    source = (
        "def add(a: int, b: int = 2) -> int:\n"
        "    return a + b\n"
        "\n"
        "def main() -> int:\n"
        "    return add(1)\n"
    )
    assert run_jit(compile_source(source), "main") == 3


def test_explicit_argument_overrides_the_default():
    source = (
        "def add(a: int, b: int = 2) -> int:\n"
        "    return a + b\n"
        "\n"
        "def main() -> int:\n"
        "    return add(1, 10)\n"
    )
    assert run_jit(compile_source(source), "main") == 11


def test_keyword_argument_is_reordered_into_position():
    source = (
        "def sub(a: int, b: int) -> int:\n"
        "    return a - b\n"
        "\n"
        "def main() -> int:\n"
        "    return sub(b=1, a=10)\n"
    )
    assert run_jit(compile_source(source), "main") == 9


def test_keyword_argument_combines_with_a_default():
    source = (
        "def calc(a: int, b: int = 2, c: int = 3) -> int:\n"
        "    return a * 100 + b * 10 + c\n"
        "\n"
        "def main() -> int:\n"
        "    return calc(1, c=9)\n"
    )
    assert run_jit(compile_source(source), "main") == 129


def test_unknown_keyword_argument_is_rejected():
    source = (
        "def add(a: int, b: int = 2) -> int:\n"
        "    return a + b\n"
        "\n"
        "def main() -> int:\n"
        "    return add(1, z=3)\n"
    )
    with pytest.raises(MagicCompileError, match="no parameter named"):
        compile_source(source)


def test_argument_given_twice_is_rejected():
    source = (
        "def add(a: int, b: int) -> int:\n"
        "    return a + b\n"
        "\n"
        "def main() -> int:\n"
        "    return add(1, a=2)\n"
    )
    with pytest.raises(MagicCompileError, match="both by position"):
        compile_source(source)


def test_constructor_default_argument():
    source = (
        "class Box:\n"
        "    n: int\n"
        "\n"
        "    def __init__(self, n: int = 7) -> None:\n"
        "        self.n = n\n"
        "\n"
        "def main() -> int:\n"
        "    b: Box = Box()\n"
        "    return b.n\n"
    )
    assert run_jit(compile_source(source), "main") == 7


def test_vararg_is_lowered_to_a_list_parameter():
    source = (
        "def total(*xs: int) -> int:\n"
        "    s: int = 0\n"
        "    for x in xs:\n"
        "        s = s + x\n"
        "    return s\n"
        "\n"
        "def main() -> int:\n"
        "    return total(1, 2, 3, 4)\n"
    )
    assert run_jit(compile_source(source), "main") == 10


def test_vararg_with_no_arguments_passes_an_empty_list():
    source = (
        "def count(*xs: int) -> int:\n"
        "    return len(xs)\n"
        "\n"
        "def main() -> int:\n"
        "    return count()\n"
    )
    assert run_jit(compile_source(source), "main") == 0


def test_vararg_after_fixed_parameters():
    source = (
        "def offset(base: int, *xs: int) -> int:\n"
        "    s: int = base\n"
        "    for x in xs:\n"
        "        s = s + x\n"
        "    return s\n"
        "\n"
        "def main() -> int:\n"
        "    return offset(100, 1, 2)\n"
    )
    assert run_jit(compile_source(source), "main") == 103


def test_method_default_parameter_is_rejected():
    source = (
        "class Box:\n"
        "    n: int\n"
        "\n"
        "    def __init__(self) -> None:\n"
        "        self.n = 0\n"
        "\n"
        "    def bump(self, by: int = 1) -> int:\n"
        "        return self.n + by\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicCompileError, match="not supported on method"):
        compile_source(source)
