"""Tests for Arc[T] atomic shared ownership and Send checking (C-C1)."""

import shutil

import pytest

from magic.compile import compile_source
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.parser import Parser
from magic.typechecker import typecheck

HAS_GCC = shutil.which("gcc") is not None


def _parse(source: str):
    return Parser(lex(source)).parse()


def test_arc_clone_retain_release():
    source = (
        "class Node:\n"
        "    value: int\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.value = v\n"
        "    def get(self) -> int:\n"
        "        return self.value\n"
        "\n"
        "def main() -> int:\n"
        "    a: Arc[Node] = Node(10)\n"
        "    b: Arc[Node] = a\n"
        "    c: Arc[Node] = a\n"
        "    return a.get() + b.get() + c.get()\n"
    )
    ir_text = compile_source(source)
    assert "magic_arc_retain" in ir_text
    assert "magic_arc_release" in ir_text
    assert run_jit(ir_text, "main") == 30


@pytest.mark.skipif(not HAS_GCC, reason="gcc required for magic_sync.c JIT linking")
def test_arc_sync_bump_single_thread():
    source = (
        "class Counter:\n"
        "    count: int\n"
        "    def __init__(self, n: int) -> None:\n"
        "        self.count = n\n"
        "\n"
        "def main() -> int:\n"
        "    shared: Arc[Counter] = Counter(0)\n"
        "    ptr: int64 = __arc_obj_ptr(shared)\n"
        "    _: int = __sync_bump_arc_i32(ptr, 4, 3)\n"
        "    return shared.count\n"
    )
    ir_text = compile_source(source)
    assert "magic_sync_bump_arc_i32" in ir_text
    assert run_jit(ir_text, "main") == 3


@pytest.mark.skipif(not HAS_GCC, reason="gcc required for thread runtime JIT")
def test_arc_clone_survives_concurrent_spawn():
    source = (
        "class Node:\n"
        "    value: int\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.value = v\n"
        "    def get(self) -> int:\n"
        "        return self.value\n"
        "\n"
        "def worker(_: int) -> int:\n"
        "    _: int = __sleep_ms(20)\n"
        "    return 1\n"
        "\n"
        "def main() -> int:\n"
        "    shared: Arc[Node] = Node(7)\n"
        "    clone: Arc[Node] = shared\n"
        "    t1: JoinHandle = spawn worker(0)\n"
        "    t2: JoinHandle = spawn worker(0)\n"
        "    _: int = t1.join()\n"
        "    _: int = t2.join()\n"
        "    return shared.get() + clone.get()\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 14


def test_rc_cannot_assign_to_arc():
    source = (
        "class Node:\n"
        "    v: int\n"
        "    def __init__(self, x: int) -> None:\n"
        "        self.v = x\n"
        "\n"
        "def main() -> int:\n"
        "    r: Rc[Node] = Node(1)\n"
        "    a: Arc[Node] = r\n"
        "    return 0\n"
    )
    program = _parse(source)
    with pytest.raises(MagicTypeError):
        typecheck(program)


def test_rc_cannot_cross_thread_via_channel():
    source = (
        "class Node:\n"
        "    v: int\n"
        "    def __init__(self, x: int) -> None:\n"
        "        self.v = x\n"
        "\n"
        "def main() -> int:\n"
        "    r: Rc[Node] = Node(1)\n"
        "    ch: int64 = __chan_new(int64(8))\n"
        "    _: int = __chan_send(ch, r)\n"
        "    return 0\n"
    )
    program = _parse(source)
    with pytest.raises(MagicTypeError, match="Rc\\[Node\\] cannot be sent"):
        typecheck(program)


def test_rc_spawn_argument_send_check():
    source = (
        "class Node:\n"
        "    v: int\n"
        "    def __init__(self, x: int) -> None:\n"
        "        self.v = x\n"
        "\n"
        "def worker(_: int) -> int:\n"
        "    return 0\n"
        "\n"
        "def main() -> int:\n"
        "    r: Rc[Node] = Node(1)\n"
        "    t: JoinHandle = spawn worker(r)\n"
        "    return 0\n"
    )
    program = _parse(source)
    with pytest.raises(MagicTypeError, match="Rc\\[Node\\] cannot be sent"):
        typecheck(program)
