"""Tests for Magic class support."""

import pytest

from magic.compile import compile_source
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit


def test_counter_class_e2e():
    source = (
        "class Counter:\n"
        "    value: int\n"
        "\n"
        "    def __init__(self, start: int) -> None:\n"
        "        self.value = start\n"
        "\n"
        "    def inc(self) -> int:\n"
        "        self.value = self.value + 1\n"
        "        return self.value\n"
        "\n"
        "def main():\n"
        "    c = Counter(0)\n"
        "    return c.inc()\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 1


def test_undefined_field_error():
    source = (
        "class Box:\n"
        "    value: int\n"
        "\n"
        "    def __init__(self, start: int) -> None:\n"
        "        self.missing = start\n"
    )
    with pytest.raises(MagicTypeError):
        compile_source(source)
