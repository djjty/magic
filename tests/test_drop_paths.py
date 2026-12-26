"""Tests for drop insertion on early-return and exception paths."""

from magic.compile import compile_source
from magic.jit_runner import run_jit


def test_early_return_drops_prior_owned_locals():
    source = (
        "def f() -> int:\n"
        "    extra: str = \"ab\" + \"c\"\n"
        "    result: str = \"x\"\n"
        "    return __strlen(result)\n"
        "\n"
        "def main() -> int:\n"
        "    return f()\n"
    )
    ir_text = compile_source(source)
    assert "magic_drop_str" in ir_text
    assert run_jit(ir_text, "main") == 1


def test_try_body_unwind_drops_owned_local():
    source = (
        "def f() -> int:\n"
        "    s: str = \"xy\" + \"z\"\n"
        "    try:\n"
        "        raise ValueError(\"boom\")\n"
        "    except ValueError:\n"
        "        pass\n"
        "    return 0\n"
        "\n"
        "def main() -> int:\n"
        "    return f()\n"
    )
    ir_text = compile_source(source)
    assert "magic_drop_str" in ir_text
    assert run_jit(ir_text, "main") == 0


def test_handler_active_error_dropped():
    source = (
        "def f() -> int:\n"
        "    try:\n"
        "        raise ValueError(\"oops\")\n"
        "    except ValueError as e:\n"
        "        return 1\n"
        "    return 0\n"
        "\n"
        "def main() -> int:\n"
        "    return f()\n"
    )
    ir_text = compile_source(source)
    assert "magic_drop_obj" in ir_text
    assert run_jit(ir_text, "main") == 1
