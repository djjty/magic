"""Tests for Phase A C-binding intrinsics."""

from magic.compile import compile_source
from magic.jit_runner import run_jit


def test_mod_basic_and_divzero():
    source = (
        "def main() -> int:\n"
        "    return __mod(10, 3) + __mod(10, 0)\n"
    )
    assert run_jit(compile_source(source), "main") == 1


def test_strcmp_and_streq():
    source = (
        "def main() -> int:\n"
        "    lt: int = __strcmp(\"a\", \"b\")\n"
        "    eq: int = __streq(\"x\", \"x\")\n"
        "    ne: int = __streq(\"x\", \"y\")\n"
        "    return lt + eq + ne\n"
    )
    assert run_jit(compile_source(source), "main") == 0


def test_str_to_int():
    source = (
        "def main() -> int:\n"
        "    return __str_to_int(\"-17\")\n"
    )
    assert run_jit(compile_source(source), "main") == -17


def test_int_to_str_roundtrip():
    source = (
        "def main() -> int:\n"
        "    s: str = __int_to_str(12345)\n"
        "    return __str_to_int(s)\n"
    )
    ir_text = compile_source(source)
    assert "magic_drop_str" in ir_text
    assert run_jit(ir_text, "main") == 12345


def test_char_at_and_chr():
    source = (
        "def main() -> int:\n"
        "    c: int = __char_at(\"hello\", 1)\n"
        "    s: str = __chr(65)\n"
        "    return c + __char_at(s, 0)\n"
    )
    ir_text = compile_source(source)
    assert "magic_drop_str" in ir_text
    assert run_jit(ir_text, "main") == 166


def test_rand_with_srand():
    source = (
        "def main() -> int:\n"
        "    seed: int = __srand(42)\n"
        "    a: int = __rand()\n"
        "    seed = __srand(42)\n"
        "    b: int = __rand()\n"
        "    return a - b + seed - 42\n"
    )
    assert run_jit(compile_source(source), "main") == 0


def test_time_returns_positive():
    source = (
        "def main() -> int:\n"
        "    t: int = __time()\n"
        "    if t > 0:\n"
        "        return 1\n"
        "    return 0\n"
    )
    assert run_jit(compile_source(source), "main") == 1


def test_heap_str_intrinsics_drop_on_reassign():
    source = (
        "def main() -> int:\n"
        "    s: str = __int_to_str(42)\n"
        "    s = __chr(90)\n"
        "    return __strlen(s)\n"
    )
    ir_text = compile_source(source)
    assert "magic_drop_str" in ir_text
    assert run_jit(ir_text, "main") == 1


def test_getenv_still_borrowed_not_dropped():
    source = (
        "def main() -> int:\n"
        "    a: str = __getenv(\"PATH\")\n"
        "    b: str = __getenv(\"PATH\")\n"
        "    return __strlen(a) - __strlen(b)\n"
    )
    ir_text = compile_source(source)
    main_ir = ir_text.split('define i32 @"main"')[1].split("\ndefine ")[0]
    assert "magic_drop_str" not in main_ir
    assert run_jit(ir_text, "main") == 0
