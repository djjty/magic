"""Tests for Magic string support."""

import pytest

from magic.compile import compile_source
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit


def test_string_literal_in_function():
    source = (
        "def greet() -> int:\n"
        "    msg: str = \"hello\"\n"
        "    return 1\n"
        "\n"
        "def main():\n"
        "    return greet()\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 1
    assert "magic.str." in ir_text


def test_string_concatenation_returns_marker():
    source = (
        "def main() -> int:\n"
        "    s: str = \"a\" + \"b\"\n"
        "    return 42\n"
    )
    ir_text = compile_source(source)
    assert "strlen" in ir_text
    assert run_jit(ir_text, "main") == 42


def test_print_string_does_not_crash():
    source = (
        "def main():\n"
        "    print(\"hi\")\n"
        "    return 0\n"
    )
    ir_text = compile_source(source)
    assert "magic_print_str_fmt" in ir_text
    assert run_jit(ir_text, "main") == 0


def test_string_plus_int_type_error():
    source = (
        "def bad() -> int:\n"
        "    x: str = \"a\" + 1\n"
        "    return 0\n"
    )
    with pytest.raises(MagicTypeError):
        compile_source(source)


def test_string_escape_sequences():
    source = (
        "def main() -> int:\n"
        "    s: str = \"line\\n\"\n"
        "    return 0\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 0
