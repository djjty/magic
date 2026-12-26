"""Tests for built-in Option[T] and Result[T, E] ADT types."""

from magic.compile import compile_source
from magic.jit_runner import run_jit


def test_option_some():
    source = (
        "def main() -> int:\n"
        "    x: Option[int] = Some(42)\n"
        "    if x.tag == 1:\n"
        "        return x.value\n"
        "    return 0\n"
    )
    assert run_jit(compile_source(source), "main") == 42


def test_option_none():
    source = (
        "def main() -> int:\n"
        "    x: Option[int] = None()\n"
        "    if x.tag == 0:\n"
        "        return 1\n"
        "    return 0\n"
    )
    assert run_jit(compile_source(source), "main") == 1


def test_result_ok():
    source = (
        "def main() -> int:\n"
        "    r: Result[int, str] = Ok(7)\n"
        "    if r.tag == 0:\n"
        "        return r.value\n"
        "    return 0\n"
    )
    assert run_jit(compile_source(source), "main") == 7


def test_result_err():
    source = (
        "def main() -> int:\n"
        "    r: Result[int, str] = Err(\"fail\")\n"
        "    if r.tag == 1:\n"
        "        return __strlen(r.error)\n"
        "    return 0\n"
    )
    assert run_jit(compile_source(source), "main") == 4


def test_result_move_between_vars():
    source = (
        "def main() -> int:\n"
        "    a: Result[int, str] = Ok(99)\n"
        "    b: Result[int, str] = a\n"
        "    if b.tag == 0:\n"
        "        return b.value\n"
        "    return 0\n"
    )
    assert run_jit(compile_source(source), "main") == 99
