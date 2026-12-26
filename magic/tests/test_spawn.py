"""Tests for spawn / JoinHandle.join / par for syntax sugar (C-D1)."""

import shutil
import pytest

from magic.compile import compile_source
from magic.jit_runner import run_jit

HAS_GCC = shutil.which("gcc") is not None


def test_spawn_and_join_syntax():
    source = (
        "def heavy(n: int) -> int:\n"
        "    return n * n\n"
        "\n"
        "def main() -> int:\n"
        "    t1 = spawn heavy(10)\n"
        "    t2 = spawn heavy(20)\n"
        "    a: int = t1.join()\n"
        "    b: int = t2.join()\n"
        "    return a + b\n"
    )
    ir_text = compile_source(source)
    assert "__thread_spawn" in ir_text
    assert "__thread_join" in ir_text
    assert run_jit(ir_text, "main") == 500


def test_spawn_parallel_speedup():
    source = (
        "def work(_: int) -> int:\n"
        "    _: int = __sleep_ms(150)\n"
        "    return 1\n"
        "\n"
        "def main() -> int:\n"
        "    before: int64 = __monotonic_ms()\n"
        "    t1 = spawn work(0)\n"
        "    t2 = spawn work(0)\n"
        "    _: int = t1.join()\n"
        "    _: int = t2.join()\n"
        "    after: int64 = __monotonic_ms()\n"
        "    elapsed: int64 = after - before\n"
        "    if elapsed < int64(300):\n"
        "        return 1\n"
        "    return 0\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 1


def test_par_for_sum_squares():
    source = (
        "def square(x: int) -> int:\n"
        "    return x * x\n"
        "\n"
        "def main() -> int:\n"
        "    xs: list[int] = [1, 2, 3, 4, 5]\n"
        "    total: int = 0\n"
        "    par for x in xs:\n"
        "        total = total + square(x)\n"
        "    return total\n"
    )
    ir_text = compile_source(source)
    assert "__par_for_sum_i32" in ir_text
    assert run_jit(ir_text, "main") == 55


def test_par_for_identity_sum():
    source = (
        "def main() -> int:\n"
        "    xs: list[int] = [10, 20, 30]\n"
        "    total: int = 0\n"
        "    par for x in xs:\n"
        "        total = total + x\n"
        "    return total\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 60


@pytest.mark.skipif(not HAS_GCC, reason="gcc required for stdlib thread module JIT")
def test_stdlib_thread_wrapper():
    source = (
        "import thread\n"
        "\n"
        "def worker(n: int) -> int:\n"
        "    return n + 1\n"
        "\n"
        "def main() -> int:\n"
        "    h: int64 = thread.spawn_raw(worker, 41)\n"
        "    r: int64 = thread.join_raw(h)\n"
        "    if r == int64(42):\n"
        "        return 1\n"
        "    return 0\n"
    )
    from magic.compile import compile_file
    from pathlib import Path

    entry = Path(__file__).resolve().parent / "_spawn_stdlib_probe.magic"
    entry.write_text(source, encoding="utf-8")
    try:
        ir_text = compile_file(entry)
        assert run_jit(ir_text, "main") == 1
    finally:
        entry.unlink(missing_ok=True)
