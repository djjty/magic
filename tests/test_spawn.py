"""Tests for spawn / JoinHandle.join / par for syntax sugar (C-D1)."""

import shutil
import subprocess
import sys
import pytest

from magic.build import build_executable
from magic.compile import compile_source
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit
from magic.ownership import MagicOwnershipError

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


@pytest.mark.skipif(not HAS_GCC, reason="gcc required for the native thread runtime")
def test_spawn_sends_multiple_arguments_and_a_closure():
    source = """
def worker(xs: list[int], label: str, offset: int) -> int:
    return xs[0] + len(label) + offset

def main() -> int:
    a: int = 20
    b: int = 5
    first = spawn worker([10], "hello", 2)
    second = spawn fn() => a + b
    return first.join() + second.join()
"""
    assert run_jit(compile_source(source.lstrip()), "main") == 42


@pytest.mark.skipif(not HAS_GCC, reason="gcc required for the native thread runtime")
def test_spawn_arc_arguments_and_captures():
    source = """
class Node:
    number: int

    def __init__(self, number: int) -> None:
        self.number = number

def read(node: Arc[Node]) -> int:
    return node.number

def main() -> int:
    node: Arc[Node] = Node(14)
    a = spawn read(node)
    b = spawn fn() => node.number
    return a.join() + b.join() + node.number
"""
    assert run_jit(compile_source(source.lstrip()), "main") == 42


def test_spawn_rejects_rc_hidden_in_a_closure():
    source = """
class Node:
    number: int

    def __init__(self, number: int) -> None:
        self.number = number

def main() -> int:
    node: Rc[Node] = Node(42)
    f: fn() -> int = fn() => node.number
    t = spawn f()
    return t.join()
"""
    with pytest.raises(MagicTypeError, match=r"Rc\[Node\].*cannot be sent"):
        compile_source(source.lstrip())


def test_spawn_owning_argument_is_moved():
    source = """
def worker(xs: list[int]) -> int:
    return xs[0]

def main() -> int:
    xs: list[int] = [42]
    h = spawn worker(xs)
    return h.join() + xs[0]
"""
    with pytest.raises(MagicOwnershipError, match="use-after-move"):
        compile_source(source.lstrip())


def test_spawn_rejects_plain_object_for_arc_parameter():
    source = """
class Node:
    number: int

    def __init__(self, number: int) -> None:
        self.number = number

def read(node: Arc[Node]) -> int:
    return node.number

def main() -> int:
    node: Node = Node(42)
    h = spawn read(node)
    return h.join()
"""
    with pytest.raises(MagicTypeError, match="shared-ownership type"):
        compile_source(source.lstrip())


@pytest.mark.skipif(not HAS_GCC, reason="gcc required for the native thread runtime")
def test_worker_error_state_does_not_leak_into_joining_thread():
    source = """
def worker() -> int:
    raise ValueError("worker only")
    return 0

def main() -> int:
    h = spawn worker()
    result: int = h.join()
    try:
        result = 42
    except ValueError:
        result = -1
    return result
"""
    ir = compile_source(source.lstrip())
    assert "__thread_magic_raise" in ir
    assert run_jit(ir, "main") == 42


@pytest.mark.skipif(not HAS_GCC, reason="gcc required for the native thread runtime")
@pytest.mark.parametrize("aot", [False, True], ids=["jit", "aot"])
def test_join_distinguishes_worker_error_from_negative_result(tmp_path, aot):
    source = """\
def failed() -> int:
    raise ValueError("worker only")
    return 17

def negative() -> int:
    try:
        raise ValueError("caught in worker")
    except ValueError:
        return -1
    return 0

def main() -> int:
    bad = spawn failed()
    good = spawn negative()
    status_before: int = bad.join_status()
    failed_result: int = bad.join()
    good_result: int = good.join()
    if status_before != 2 or failed_result != -1 or good_result != -1:
        return 1
    if bad.join_status() != 1 or good.join_status() != 0:
        return 2
    return 0
"""
    ir_text = compile_source(source, emit_executable=aot)
    if not aot:
        assert run_jit(ir_text, "main") == 0
        return
    executable = tmp_path / ("join_status.exe" if sys.platform == "win32" else "join_status")
    build_executable(ir_text, executable, static=False)
    assert subprocess.run([str(executable)], check=False).returncode == 0
