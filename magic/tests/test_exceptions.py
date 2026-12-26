"""Tests for Magic try/except/raise."""

from magic.compile import compile_source
from magic.jit_runner import run_jit


def test_safe_div():
    source = (
        "def safe_div(a: int, b: int) -> int:\n"
        "    try:\n"
        "        return a / b\n"
        "    except:\n"
        "        return -1\n"
        "\n"
        "def main():\n"
        "    return safe_div(10, 0)\n"
    )
    ir_text = compile_source(source)
    assert "magic_raise" in ir_text
    assert run_jit(ir_text, "main") == -1


def test_safe_div_success():
    source = (
        "def safe_div(a: int, b: int) -> int:\n"
        "    try:\n"
        "        return a / b\n"
        "    except:\n"
        "        return -1\n"
        "\n"
        "def main():\n"
        "    return safe_div(20, 4)\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 5


def test_raise_in_try():
    source = (
        "def main():\n"
        "    try:\n"
        "        raise 42\n"
        "        return 0\n"
        "    except:\n"
        "        return 1\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 1


def test_div_by_zero_in_main():
    source = (
        "def main():\n"
        "    try:\n"
        "        x = 1 / 0\n"
        "    except:\n"
        "        print(0)\n"
        "        return 0\n"
        "    return x\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 0


def test_typed_except_value_error():
    source = (
        "class ValueError:\n"
        "    code: int\n"
        "\n"
        "def main():\n"
        "    try:\n"
        "        raise ValueError(7)\n"
        "    except ValueError:\n"
        "        return 1\n"
        "    except:\n"
        "        return 0\n"
    )
    ir_text = compile_source(source)
    assert "magic_get_error_type" in ir_text
    assert run_jit(ir_text, "main") == 1


def test_typed_except_zero_division():
    source = (
        "def main():\n"
        "    try:\n"
        "        x = 1 / 0\n"
        "    except ZeroDivisionError:\n"
        "        return 2\n"
        "    except:\n"
        "        return 0\n"
        "    return 0\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 2


def test_finally_runs_on_return():
    source = (
        "def main():\n"
        "    result: int = 0\n"
        "    try:\n"
        "        result = 5\n"
        "        return 42\n"
        "    except:\n"
        "        return -1\n"
        "    finally:\n"
        "        result = 99\n"
        "    return result\n"
    )
    ir_text = compile_source(source)
    assert "try.finally" in ir_text
    assert run_jit(ir_text, "main") == 42


def test_finally_runs_on_exception():
    source = (
        "def main():\n"
        "    cleaned: int = 0\n"
        "    try:\n"
        "        raise 1\n"
        "    except:\n"
        "        cleaned = 1\n"
        "    finally:\n"
        "        cleaned = 2\n"
        "    return cleaned\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 2


def test_finally_runs_normally():
    source = (
        "def main():\n"
        "    flag: int = 0\n"
        "    try:\n"
        "        flag = 1\n"
        "    except:\n"
        "        flag = -1\n"
        "    finally:\n"
        "        flag = 3\n"
        "    return flag\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 3


def test_raise_value_error_with_message():
    source = (
        "def main():\n"
        "    try:\n"
        "        raise ValueError(\"bad value\")\n"
        "    except ValueError:\n"
        "        return 1\n"
        "    return 0\n"
    )
    ir_text = compile_source(source)
    assert "magic_get_error_message" in ir_text
    assert run_jit(ir_text, "main") == 1


def test_except_as_binding_message():
    source = (
        "def main():\n"
        "    code: int = 0\n"
        "    try:\n"
        "        raise ValueError(\"oops\")\n"
        "    except ValueError as e:\n"
        "        code = e.code\n"
        "    return code\n"
    )
    ir_text = compile_source(source)
    assert "magic_get_error_message" in ir_text
    assert run_jit(ir_text, "main") == 1
