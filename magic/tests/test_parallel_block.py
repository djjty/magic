"""Tests for parallel: structured block auto-join (C-D2)."""

import shutil
import pytest

from magic.compile import compile_source
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.ownership import MagicOwnershipError, check_ownership
from magic.parser import Parser
from magic.typechecker import typecheck

HAS_GCC = shutil.which("gcc") is not None


def _parse(source: str):
    return Parser(lex(source)).parse()


@pytest.mark.skipif(not HAS_GCC, reason="gcc required for thread runtime JIT")
def test_parallel_block_auto_joins_spawns():
    source = (
        "def work(n: int) -> int:\n"
        "    return n * n\n"
        "\n"
        "def main() -> int:\n"
        "    parallel:\n"
        "        _: JoinHandle = spawn work(3)\n"
        "        _: JoinHandle = spawn work(4)\n"
        "    return 1\n"
    )
    ir_text = compile_source(source)
    assert ir_text.count("__thread_join") >= 2
    assert run_jit(ir_text, "main") == 1


@pytest.mark.skipif(not HAS_GCC, reason="gcc required for thread runtime JIT")
def test_parallel_block_auto_joins_unjoined_only():
    source = (
        "def work(n: int) -> int:\n"
        "    return n\n"
        "\n"
        "def main() -> int:\n"
        "    a: int = 0\n"
        "    parallel:\n"
        "        t1: JoinHandle = spawn work(10)\n"
        "        _: JoinHandle = spawn work(20)\n"
        "        a = t1.join()\n"
        "    return a\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 10


@pytest.mark.skipif(not HAS_GCC, reason="gcc required for thread runtime JIT")
def test_parallel_block_runs_concurrently():
    """parallel block should finish two sleeps in parallel (in-process timer)."""
    source = (
        "def slow(_: int) -> int:\n"
        "    _: int = __sleep_ms(150)\n"
        "    return 1\n"
        "\n"
        "def main() -> int:\n"
        "    before: int64 = __monotonic_ms()\n"
        "    parallel:\n"
        "        t1: JoinHandle = spawn slow(0)\n"
        "        t2: JoinHandle = spawn slow(0)\n"
        "    after: int64 = __monotonic_ms()\n"
        "    elapsed: int64 = after - before\n"
        "    if elapsed < int64(300):\n"
        "        return 1\n"
        "    return 0\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 1


def test_unjoined_spawn_outside_parallel_rejected():
    source = (
        "def work(_: int) -> int:\n"
        "    return 1\n"
        "\n"
        "def main() -> int:\n"
        "    t: JoinHandle = spawn work(0)\n"
        "    return 0\n"
    )
    program = _parse(source)
    typecheck(program)
    with pytest.raises(MagicOwnershipError, match="must be joined"):
        check_ownership(program)
