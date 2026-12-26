"""Tests for the Magic linter."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from magic.diagnostics import DiagnosticSeverity
from magic.linter import format_diagnostic, has_errors, lint_source
from magic.linter.config import LintConfig


def _codes(source: str) -> set[str]:
    return {d.code for d in lint_source(source, "sample.magic")}


def _messages(source: str) -> list[str]:
    return [d.message for d in lint_source(source, "sample.magic")]


def test_unused_variable():
    source = (
        "def main() -> int:\n"
        "    used: int = 1\n"
        "    unused: int = 2\n"
        "    return used\n"
    )
    assert "unused-variable" in _codes(source)
    assert any("unused" in msg and "unused" in msg for msg in _messages(source))


def test_unused_parameter():
    source = (
        "def main(x: int, y: int) -> int:\n"
        "    return x\n"
    )
    assert "unused-parameter" in _codes(source)


def test_unused_resource_warning_only_for_unobserved_owners():
    source = """
import file

def probe() -> int:
    if true:
        used = file.open("source", "r")
        file.close(used)
        unused = file.open("source", "r")
        scalar: int = 0
    abandoned: list[int] = [1, 2]
    return 0
"""
    warnings = [d for d in lint_source(source) if d.code == "value-never-consumed"]
    assert len(warnings) == 2
    assert "unused" in warnings[0].message
    assert "abandoned" in warnings[1].message


def test_unused_import():
    source = (
        "import math\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    assert "unused-import" in _codes(source)


def test_shadowed_name():
    source = (
        "def main() -> int:\n"
        "    x: int = 1\n"
        "    if true:\n"
        "        x: int = 2\n"
        "    return x\n"
    )
    assert "shadowed-name" in _codes(source)


def test_naming_convention():
    source = (
        "def BadName() -> int:\n"
        "    return 0\n"
    )
    cfg = LintConfig(check_pascal_case=False)
    diags = lint_source(source, "sample.magic", config=cfg)
    assert any(d.code == "naming-convention" for d in diags)


def test_unreachable_code():
    source = (
        "def main() -> int:\n"
        "    return 1\n"
        "    x: int = 2\n"
        "    return x\n"
    )
    assert "unreachable-code" in _codes(source)


def test_ownership_hint_on_move():
    source = (
        "def main() -> int:\n"
        "    s: str = \"hi\"\n"
        "    t: str = s\n"
        "    _: int = __strlen(s)\n"
        "    return 0\n"
    )
    diags = lint_source(source, "sample.magic")
    assert any(d.code == "ownership-hint" for d in diags)


def test_ownership_lint_warns_on_reused_rhs_and_by_value_arguments():
    source = (
        "def take(value: str) -> int:\n"
        "    return len(value)\n"
        "def main() -> int:\n"
        "    first = \"first\"\n"
        "    second = first\n"
        "    third = first\n"
        "    result = take(second)\n"
        "    return result + len(second)\n"
    )
    warnings = [d for d in lint_source(source) if d.code == "use-after-move"]
    assert [(d.severity.value, d.line) for d in warnings] == [("warning", 6), ("warning", 8)]
    assert "`first`" in warnings[0].message and "`second`" in warnings[1].message


def test_ownership_lint_distinguishes_storage_from_borrow_and_copy():
    source = (
        "def observe(ref text: str) -> int:\n"
        "    return len(text)\n"
        "def sample(ref text: str, ref number: int) -> int:\n"
        "    n = number\n"
        "    seen = observe(text)\n"
        "    saved = text\n"
        "    return seen + n\n"
    )
    warnings = [d for d in lint_source(source) if d.code in {"borrowed-value-store", "use-after-move"}]
    assert [(d.code, d.severity.value, d.line) for d in warnings] == [
        ("borrowed-value-store", "warning", 6),
    ]


def test_ownership_lint_does_not_assume_conditional_move_or_warn_on_reinitialization():
    source = (
        "def test(flag: bool) -> int:\n"
        "    s = \"first\"\n"
        "    if flag:\n"
        "        moved = s\n"
        "    before = len(s)\n"
        "    s = \"second\"\n"
        "    saved = s\n"
        "    s = \"third\"\n"
        "    return before + len(s)\n"
    )
    assert "use-after-move" not in _codes(source)


def test_empty_except():
    source = (
        "def main() -> int:\n"
        "    try:\n"
        "        return 1\n"
        "    except Error:\n"
        "        pass\n"
        "    return 0\n"
    )
    diags = lint_source(source, "sample.magic")
    assert not any(d.code == "empty-except" for d in diags)

    from magic.ast_nodes import ExceptHandler, FunctionDef, Program, Return, Try
    from magic.linter.rules import run_lint_rules
    from magic.types import MagicType

    handler = ExceptHandler(line=4, col=5, exc_type="Error", body=[])
    try_stmt = Try(line=2, col=5, body=[Return(line=3, col=9, value=None)], handlers=[handler], finalbody=[])
    func = FunctionDef(
        line=1,
        col=1,
        name="main",
        type_params=[],
        params=[],
        return_type=MagicType.INT,
        body=[try_stmt, Return(line=6, col=5, value=None)],
    )
    program = Program(functions=[func])
    rule_diags = run_lint_rules(program, source_file="sample.magic")
    assert any(d.code == "empty-except" for d in rule_diags)


def test_collects_type_errors():
    source = (
        "def main() -> int:\n"
        "    x: str = 1\n"
        "    return 0\n"
    )
    diags = lint_source(source, "sample.magic")
    assert any(d.code == "type-error" for d in diags)
    assert has_errors(diags)


def test_collects_parser_diagnostics():
    source = (
        "def main() -> int:\n"
        "    x: int = \n"
        "    return 0\n"
    )
    diags = lint_source(source, "sample.magic")
    assert any(d.severity == DiagnosticSeverity.ERROR for d in diags)


def test_format_diagnostic_shape():
    source = "def main() -> int:\n    x: str = 1\n    return 0\n"
    diag = lint_source(source, "sample.magic")[0]
    rendered = format_diagnostic(diag)
    assert rendered.startswith("sample.magic:")
    assert ": error " in rendered or ": warning " in rendered


def test_import_used_only_inside_impl_is_not_reported_unused():
    source = (
        "import math\n"
        "\n"
        "trait Area:\n"
        "    def area(ref self) -> int:\n"
        "        return 0\n"
        "\n"
        "class Box:\n"
        "    n: int\n"
        "\n"
        "impl Area for Box:\n"
        "    def area(ref self) -> int:\n"
        "        return math\n"
    )
    assert "unused-import" not in _codes(source)


def test_lints_reach_into_match_and_unsafe_blocks():
    source = (
        "enum Shape:\n"
        "    Square\n"
        "    Circle\n"
        "\n"
        "def main(s: Shape) -> int:\n"
        "    match s:\n"
        "        case Shape.Square:\n"
        "            unsafe:\n"
        "                dead: int = 1\n"
        "        case Shape.Circle:\n"
        "            pass\n"
        "    return 0\n"
    )
    assert "unused-variable" in _codes(source)


def test_const_and_unsafe_impl_buckets_are_visited():
    from magic.ast_walk import iter_top_level_items
    from magic.parser import parse_source

    source = (
        "const LIMIT: int = 10\n"
        "\n"
        "class Box:\n"
        "    n: int\n"
        "\n"
        "unsafe impl Send for Box:\n"
        "    pass\n"
    )
    program = parse_source(source, source_file="sample.magic", recover=True).program
    kinds = {kind for _, _, kind, _ in iter_top_level_items(program)}
    assert {"const", "unsafe_impl", "class"} <= kinds
    lint_source(source, "sample.magic")


def test_cli_module_runs(tmp_path: Path):
    path = tmp_path / "bad.magic"
    path.write_text("def main() -> int:\n    x: str = 1\n    return 0\n", encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-m", "magic.linter", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    assert "bad.magic:" in proc.stdout
