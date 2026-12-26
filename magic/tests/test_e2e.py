"""End-to-end tests for the Magic compiler."""

from pathlib import Path

from magic.compile import compile_source
from magic.jit_runner import run_jit

HELLO_MAGIC = Path(__file__).resolve().parents[1] / "examples" / "hello.magic"


def test_magic_calc_e2e():
    source = HELLO_MAGIC.read_text(encoding="utf-8")
    ir_text = compile_source(source)
    assert run_jit(ir_text, "magic_calc", 6, 7) == 42


def test_add_e2e():
    source = HELLO_MAGIC.read_text(encoding="utf-8")
    ir_text = compile_source(source)
    assert run_jit(ir_text, "add", 3, 4) == 7


def test_expression_precedence_e2e():
    source = (
        "def precedence(a, b, c):\n"
        "    return a + b * c\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "precedence", 2, 3, 4) == 14


def test_main_auto_call_chain():
    source = (
        "def double(x):\n"
        "    return x + x\n"
        "\n"
        "def main():\n"
        "    return double(21)\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 42


def test_print_does_not_crash():
    source = (
        "def main():\n"
        "    print(42)\n"
        "    return 0\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 0
