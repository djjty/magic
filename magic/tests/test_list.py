"""Tests for Magic list/array support."""

from magic.compile import compile_source
from magic.jit_runner import run_jit


def test_list_literal_and_index():
    source = (
        "def main():\n"
        "    xs: list = [1, 2, 3]\n"
        "    return xs[0] + xs[1] + xs[2]\n"
    )
    ir_text = compile_source(source)
    assert "__list_new" in ir_text
    assert run_jit(ir_text, "main") == 6


def test_list_typed_annotation_and_assign():
    source = (
        "def main():\n"
        "    xs: list[int] = [10, 20]\n"
        "    xs[1] = 5\n"
        "    return xs[0] + xs[1]\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 15


def test_list_len():
    source = (
        "def main():\n"
        "    xs: list = [1, 2, 3, 4]\n"
        "    return len(xs)\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 4


def test_list_append():
    source = (
        "def main():\n"
        "    xs: list = [1]\n"
        "    append(xs, 2)\n"
        "    append(xs, 3)\n"
        "    return len(xs) + xs[0]\n"
    )
    ir_text = compile_source(source)
    assert "__list_append_impl" in ir_text
    assert run_jit(ir_text, "main") == 4
