"""RFC 003: Send, Sync, unsafe blocks."""

import pytest

from magic.compile import compile_source
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit


def test_unsafe_impl_sync():
    source = (
        "class Raw:\n"
        "    p: int64\n"
        "\n"
        "    def __init__(self) -> None:\n"
        "        self.p = int64(0)\n"
        "\n"
        "unsafe impl Sync for Raw:\n"
        "    pass\n"
        "\n"
        "def main() -> int:\n"
        "    r: Raw = Raw()\n"
        "    return 0\n"
    )
    assert run_jit(compile_source(source), "main") == 0


def test_unsafe_block_compiles():
    source = (
        "extern fn noop() -> int\n"
        "\n"
        "def main() -> int:\n"
        "    unsafe:\n"
        "        return noop()\n"
        "    return 0\n"
    )
    ir = compile_source(source)
    assert "declare" in ir and "noop" in ir


def test_spawn_rejects_non_send_class_field():
    source = (
        "class NotSend:\n"
        "    h: Rc[int]\n"
        "\n"
        "    def __init__(self) -> None:\n"
        "        self.h = Rc[int](0)\n"
        "\n"
        "def worker(x: NotSend) -> int:\n"
        "    return 0\n"
        "\n"
        "def main() -> int:\n"
        "    v: NotSend = NotSend()\n"
        "    h: JoinHandle = spawn worker(v)\n"
        "    return h.join()\n"
    )
    with pytest.raises(MagicTypeError):
        compile_source(source)


def test_not_send_field_blocks_spawn():
    source = (
        "class Cell:\n"
        "    token: !Send int\n"
        "\n"
        "    def __init__(self) -> None:\n"
        "        self.token = 0\n"
        "\n"
        "def worker(c: Cell) -> int:\n"
        "    return 0\n"
        "\n"
        "def main() -> int:\n"
        "    c: Cell = Cell()\n"
        "    h: JoinHandle = spawn worker(c)\n"
        "    return h.join()\n"
    )
    with pytest.raises(MagicTypeError, match="Send"):
        compile_source(source)


def test_unsafe_fn_requires_unsafe_block():
    source = (
        "unsafe def touch() -> int:\n"
        "    return 1\n"
        "\n"
        "def main() -> int:\n"
        "    return touch()\n"
    )
    with pytest.raises(MagicTypeError, match="unsafe"):
        compile_source(source)


def test_unsafe_fn_call_inside_unsafe_block():
    source = (
        "unsafe def touch() -> int:\n"
        "    return 9\n"
        "\n"
        "def main() -> int:\n"
        "    unsafe:\n"
        "        return touch()\n"
        "    return 0\n"
    )
    assert run_jit(compile_source(source), "main") == 9
