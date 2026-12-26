"""Tests for for-in iteration over lists."""

from magic.compile import compile_source
from magic.jit_runner import run_jit


def test_for_in_list():
    source = (
        "def sum_list(xs: list) -> int:\n"
        "    total: int = 0\n"
        "    for x in xs:\n"
        "        total = total + x\n"
        "    return total\n"
        "\n"
        "def main():\n"
        "    xs: list = [1, 2, 3, 4]\n"
        "    return sum_list(xs)\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 10


def test_for_range_still_works():
    source = (
        "def main():\n"
        "    total: int = 0\n"
        "    for i in range(4):\n"
        "        total = total + i\n"
        "    return total\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 6
