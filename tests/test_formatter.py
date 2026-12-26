"""Tests for the Magic formatter."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from magic.ast_nodes import ExprStmt, Program
from magic.ast_walk import fingerprint_top_level, iter_top_level_items
from magic.formatter import _is_idempotent, format_file, format_source
from magic.formatter.printer import UnsupportedNode, format_program
from magic.lexer import lex
from magic.parser import Parser

ALL_DECLARATIONS_SOURCE = (
    "import math\n"
    "\n"
    "type Count = int\n"
    "\n"
    "const LIMIT: int = 10\n"
    "\n"
    "enum Shape:\n"
    "    Square\n"
    "    Circle(r: float64)\n"
    "\n"
    "trait Area:\n"
    "    def area(ref self) -> float64:\n"
    "        return 0.0\n"
    "\n"
    "class Box:\n"
    "    n: int\n"
    "\n"
    "    def __init__(self) -> None:\n"
    "        self.n = 0\n"
    "\n"
    "impl Area for Box:\n"
    "    def area(ref self) -> float64:\n"
    "        return 1.0\n"
    "\n"
    "unsafe impl Send for Box:\n"
    "    pass\n"
    "\n"
    "extern fn c_abs(x: int) -> int = abs\n"
    "\n"
    "def main() -> int:\n"
    "    return LIMIT\n"
)


def _parse(source: str) -> Program:
    return Parser(lex(source)).parse()


def test_format_normalizes_spacing_and_indent():
    source = "def main()->int:\n x=1+2\n return x\n"
    formatted = format_source(source)
    assert "def main() -> int:" in formatted
    assert "    x = 1 + 2" in formatted
    assert "    return x" in formatted


def test_format_preserves_comments_and_blank_lines():
    source = (
        "# header\n"
        "\n"
        "def main() -> int:\n"
        "    # inner\n"
        "    return 0\n"
    )
    formatted = format_source(source)
    assert "# header" in formatted
    assert "# inner" in formatted
    assert "\n\ndef main()" in formatted or formatted.startswith("# header\n\n")


def test_format_idempotent():
    source = (
        "def add(a: int, b: int) -> int:\n"
        "    return a + b\n"
        "\n"
        "def main() -> int:\n"
        "    return add(1, 2)\n"
    )
    once = format_source(source)
    twice = format_source(once)
    assert once == twice


def test_format_skips_inline_comments():
    source = "def main() -> int:\n    x: int = 1  # keep\n    return x\n"
    assert format_source(source) == source


def test_format_macro_body_and_invocation_are_idempotent():
    source = (
        "macro scale(x): x*2\n"
        "macro show(x):\n"
        "  if true:\n"
        "    if true:\n"
        "      print(scale!(x+1))\n"
        "      # comment belongs to the inner block\n"
        "    # comment belongs to the outer block\n"
        "  # comment belongs to the macro\n"
        "def main()->int:\n"
        "  show!(1)\n"
        "  return scale!(factory().item([1,2]).value)\n"
    )
    formatted = format_source(source)
    assert formatted != source
    assert "macro scale(x): x * 2\n" in formatted
    assert "            print(scale!(x + 1))\n" in formatted
    assert "            # comment belongs to the inner block\n" in formatted
    assert "        # comment belongs to the outer block\n" in formatted
    assert "    # comment belongs to the macro\ndef main()" in formatted
    assert "    return scale!(factory().item([1, 2]).value)\n" in formatted
    assert format_source(formatted) == formatted


def test_format_leaves_unsupported_multiline_collection_intact():
    source = "def main() -> int:\n    items = [\n        1,\n        2,\n    ]\n    return 0\n"
    formatted = format_source(source)
    # When the parser cannot handle continuation syntax, do not rewrite it.
    assert formatted == source
    assert format_source(formatted) == formatted


def test_format_skips_on_parse_error():
    source = "def main( -> int:\n    return 0\n"
    assert format_source(source) == source


def test_format_control_flow():
    source = (
        "def main() -> int:\n"
        "    i: int = 0\n"
        "    while i < 3:\n"
        "        i = i + 1\n"
        "    for x in range(3):\n"
        "        pass\n"
        "    return i\n"
    )
    formatted = format_source(source)
    assert "while i < 3:" in formatted
    assert "for x in range(3):" in formatted


def test_format_file_write(tmp_path: Path):
    path = tmp_path / "sample.magic"
    original = "def main()->int:\n return 0\n"
    path.write_text(original, encoding="utf-8")
    formatted = format_file(path, write=True)
    assert path.read_text(encoding="utf-8") == formatted
    assert formatted != original


def test_format_keeps_every_top_level_declaration():
    formatted = format_source(ALL_DECLARATIONS_SOURCE)
    for declaration in (
        "import math",
        "type Count = int",
        "const LIMIT: int = 10",
        "enum Shape:",
        "trait Area:",
        "class Box:",
        "impl Area for Box:",
        "unsafe impl Send for Box:",
        "extern fn c_abs(x: int) -> int = abs",
        "def main() -> int:",
    ):
        assert declaration in formatted, f"formatter dropped: {declaration}"


def test_format_preserves_top_level_fingerprint():
    before = fingerprint_top_level(_parse(ALL_DECLARATIONS_SOURCE))
    after = fingerprint_top_level(_parse(format_source(ALL_DECLARATIONS_SOURCE)))
    assert after == before


def test_format_preserves_declaration_order():
    formatted = format_source(ALL_DECLARATIONS_SOURCE)
    kinds = [kind for _, _, kind, _ in iter_top_level_items(_parse(formatted))]
    assert kinds == [
        "import",
        "type_alias",
        "const",
        "enum",
        "trait",
        "class",
        "impl",
        "unsafe_impl",
        "extern_fn",
        "function",
    ]


def test_format_renders_unsafe_impl_body():
    source = (
        "class Box:\n"
        "    n: int\n"
        "\n"
        "unsafe impl Send for Box:\n"
        "    pass\n"
    )
    formatted = format_source(source)
    program = _parse(formatted)
    assert len(program.unsafe_impls) == 1
    assert program.unsafe_impls[0].body


def test_format_renders_match_and_unsafe_block():
    source = (
        "enum Shape:\n"
        "    Square\n"
        "    Circle\n"
        "\n"
        "def main() -> int:\n"
        "    s: Shape = Shape.Square\n"
        "    match s:\n"
        "        case Shape.Square:\n"
        "            unsafe:\n"
        "                pass\n"
        "        case Shape.Circle if true:\n"
        "            pass\n"
        "    return 0\n"
    )
    formatted = format_source(source)
    assert "match s:" in formatted
    assert "case Shape.Square:" in formatted
    assert "case Shape.Circle if true:" in formatted
    assert "unsafe:" in formatted


def test_format_renders_try_tuple_and_lambda_expressions():
    source = (
        "def pick() -> Result[int, str]:\n"
        "    return Ok(1)\n"
        "\n"
        "def main() -> Result[int, str]:\n"
        "    v: int = pick()?\n"
        "    f: fn(int) -> int = fn(x: int) => x + 1\n"
        "    return Ok(f(v))\n"
    )
    formatted = format_source(source)
    assert "pick()?" in formatted
    assert "fn(x: int) => x + 1" in formatted
    assert "-> Result[int, str]:" in formatted


def _function_body_ast(source: str):
    return _parse(source).functions[0].body


def test_format_preserves_derived_copy_and_spawn_lambda_boundaries():
    source = (
        "#[derive(Copy)]\n"
        "class Point:\n"
        "    x: int\n"
        "\n"
        "def main() -> int:\n"
        "    a = spawn fn() => 20\n"
        "    b = spawn (fn(x: int) => x + 1)(21)\n"
        "    return a.join() + b.join()\n"
    )
    formatted = format_source(source)
    assert _parse(formatted).classes[0].derive_copy
    assert _function_body_ast(formatted) == _function_body_ast(format_source(formatted))
    assert "spawn fn() => 20\n" in formatted
    assert "spawn (fn(x: int) => x + 1)(21)" in formatted


@pytest.mark.parametrize(
    "expression",
    [
        # Parentheses that the tree depends on: dropping them re-associates.
        "1 + (2 + 3)",
        "1 - (2 - 3)",
        "(1 + 2) * 3",
        "1 * (2 + 3)",
        "(1 | 2) & 3",
        "(1 << 2) + 3",
        "1 << (2 + 3)",
        "(2 ** 3) ** 2",
        "2 ** (3 ** 2)",
        "(7 // 2) % 3",
        "0 - (1 + 2)",
        "~(1 + 2)",
    ],
)
def test_format_preserves_expression_grouping(expression):
    """Re-parsing formatted output must give back the identical expression tree.

    `print_expr` used to render `BinOp` without any parentheses at all, so
    `1 + (2 + 3)` came back out as `1 + 2 + 3`. Neither the structure fingerprint
    nor the idempotency check notices that, because both the wrong output and its
    reformatting are perfectly stable.
    """
    source = f"def main() -> int:\n    v: int = {expression}\n    return v\n"
    formatted = format_source(source)
    assert formatted != source or "(" in formatted
    assert _function_body_ast(formatted) == _function_body_ast(source)


@pytest.mark.parametrize(
    "expression",
    [
        "a and (b or c)",
        "(a and b) or c",
        "not (a and b)",
        "(1 if a else 2) + 3",
        "1 if a else 2 if b else 3",
        "(a + b)?",
        "a?",
    ],
)
def test_format_preserves_logical_and_conditional_grouping(expression):
    source = (
        "def main() -> int:\n"
        "    a: bool = true\n"
        "    b: bool = true\n"
        "    c: bool = true\n"
        f"    v: int = {expression}\n"
        "    return 0\n"
    )
    formatted = format_source(source)
    assert _function_body_ast(formatted) == _function_body_ast(source)


def test_format_round_trips_new_p1_syntax():
    source = (
        "def main() -> int:\n"
        "    n: int = 0\n"
        "    n += 1\n"
        "    n //= 2\n"
        "    s: str = f\"n={n}\"\n"
        "    while n < 3:\n"
        "        if n == 1:\n"
        "            continue\n"
        "        break\n"
        "    else:\n"
        "        n = 9\n"
        "    m: int = 0xFF & 0b1010\n"
        "    return n\n"
    )
    formatted = format_source(source)
    assert "n += 1" in formatted
    assert "n //= 2" in formatted
    assert 'f"n={n}"' in formatted
    assert "continue" in formatted
    assert "break" in formatted
    assert "else:" in formatted
    assert _function_body_ast(formatted) == _function_body_ast(source)


def test_format_round_trips_default_and_vararg_parameters():
    source = (
        "def add(a: int, b: int = 2) -> int:\n"
        "    return a + b\n"
        "\n"
        "def total(*xs: int) -> int:\n"
        "    return 0\n"
        "\n"
        "def main() -> int:\n"
        "    return add(1, b=3)\n"
    )
    formatted = format_source(source)
    assert "b: int = 2" in formatted
    assert "*xs: int" in formatted
    assert "add(1, b=3)" in formatted
    assert _parse(formatted) == _parse(source)


def test_printer_raises_on_unknown_expression_node():
    class Mystery:
        line = 1
        col = 1

    program = Program(functions=[], top_level=[ExprStmt(line=1, col=1, expr=Mystery())])
    with pytest.raises(UnsupportedNode):
        format_program("mystery\n", program)


def test_format_source_returns_original_when_printer_raises(monkeypatch):
    def boom(source: str, program: Program) -> str:
        raise UnsupportedNode(object())

    monkeypatch.setattr("magic.formatter.format_program", boom)
    source = "def main()->int:\n return 0\n"
    assert format_source(source) == source


def test_format_source_returns_original_when_declarations_are_dropped(monkeypatch):
    """The pre-fix bug: a printer that skips buckets produces stable output.

    Idempotence is blind to it, so only the structure fingerprint can refuse it.
    """
    truncated = "import math\n\ntype Count = int\n\ndef main() -> int:\n    return LIMIT\n"
    assert _is_idempotent(truncated, source_file=None)

    def lossy(source: str, program: Program) -> str:
        return truncated

    monkeypatch.setattr("magic.formatter.format_program", lossy)
    assert format_source(ALL_DECLARATIONS_SOURCE) == ALL_DECLARATIONS_SOURCE


def test_cli_module_prints_formatted(tmp_path: Path):
    path = tmp_path / "sample.magic"
    path.write_text("def main()->int:\n return 0\n", encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-m", "magic.formatter", str(path)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "def main() -> int:" in proc.stdout
