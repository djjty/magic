"""Tests for Rc[T] shared ownership and weak[T] upgrades."""

from magic.compile import compile_source
from magic.jit_runner import run_jit
from magic.ownership import MagicOwnershipError, check_ownership
from magic.lexer import lex
from magic.parser import Parser
from magic.typechecker import typecheck
import pytest


def _parse(source: str):
    return Parser(lex(source)).parse()


def _main_ir(source: str) -> str:
    ir_text = compile_source(source)
    return ir_text.split('define i32 @"main"')[1].split("\ndefine ")[0]


def test_rc_aliases_share_and_clone():
    source = (
        "class Node:\n"
        "    value: int\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.value = v\n"
        "    def get(self) -> int:\n"
        "        return self.value\n"
        "\n"
        "def main() -> int:\n"
        "    a: Rc[Node] = Node(10)\n"
        "    b: Rc[Node] = a\n"
        "    c: Rc[Node] = a\n"
        "    return a.get() + b.get() + c.get()\n"
    )
    program = _parse(source)
    typecheck(program)
    check_ownership(program)
    ir_text = compile_source(source)
    assert "magic_rc_retain" in ir_text
    assert "magic_rc_release" in ir_text
    assert run_jit(ir_text, "main") == 30


def test_rc_last_release_drops_payload():
    source = (
        "class Box:\n"
        "    n: int\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.n = v\n"
        "\n"
        "def main() -> int:\n"
        "    x: Rc[Box] = Box(1)\n"
        "    y: Rc[Box] = x\n"
        "    return 0\n"
    )
    main = _main_ir(source)
    assert main.count('call void @"magic_rc_release"') == 2
    assert 'call void @"magic_drop_obj"' not in main
    assert run_jit(compile_source(source), "main") == 0


def test_rc_block_scope_release():
    source = (
        "class Item:\n"
        "    v: int\n"
        "    def __init__(self, x: int) -> None:\n"
        "        self.v = x\n"
        "\n"
        "def main() -> int:\n"
        "    if 1:\n"
        "        tmp: Rc[Item] = Item(5)\n"
        "    return 0\n"
    )
    main = _main_ir(source)
    assert main.count('call void @"magic_rc_release"') == 1
    assert run_jit(compile_source(source), "main") == 0


def test_weak_upgrade_while_strong_alive():
    source = (
        "class Node:\n"
        "    value: int\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.value = v\n"
        "    def get(self) -> int:\n"
        "        return self.value\n"
        "\n"
        "def main() -> int:\n"
        "    r: Rc[Node] = Node(7)\n"
        "    w: weak[Node] = r\n"
        "    up: Rc[Node] = __rc_upgrade(w)\n"
        "    return up.get()\n"
    )
    ir_text = compile_source(source)
    assert "magic_weak_upgrade" in ir_text
    assert "magic_weak_increment" in ir_text
    assert run_jit(ir_text, "main") == 7


def test_weak_upgrade_after_strong_gone_is_null():
    source = (
        "class Node:\n"
        "    value: int\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.value = v\n"
        "\n"
        "def main() -> int:\n"
        "    r: Rc[Node] = Node(1)\n"
        "    w: weak[Node] = r\n"
        "    r = Node(2)\n"
        "    dead: Rc[Node] = __rc_upgrade(w)\n"
        "    return 0\n"
    )
    ir_text = compile_source(source)
    assert "magic_weak_upgrade" in ir_text
    assert "magic_weak_drop" in ir_text
    assert run_jit(ir_text, "main") == 0


def test_weak_direct_use_rejected():
    source = (
        "class Node:\n"
        "    value: int\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.value = v\n"
        "    def get(self) -> int:\n"
        "        return self.value\n"
        "\n"
        "def main() -> int:\n"
        "    r: Rc[Node] = Node(1)\n"
        "    w: weak[Node] = r\n"
        "    return w.get()\n"
    )
    program = _parse(source)
    typecheck(program)
    with pytest.raises(MagicOwnershipError, match="must be upgraded"):
        check_ownership(program)


def test_rc_use_after_alias_not_moved():
    source = (
        "class Node:\n"
        "    value: int\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.value = v\n"
        "    def get(self) -> int:\n"
        "        return self.value\n"
        "\n"
        "def main() -> int:\n"
        "    a: Rc[Node] = Node(4)\n"
        "    b: Rc[Node] = a\n"
        "    return a.get() + b.get()\n"
    )
    program = _parse(source)
    typecheck(program)
    check_ownership(program)
    assert run_jit(compile_source(source), "main") == 8
