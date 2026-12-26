"""Tests for automatic drop / free code generation."""

from magic.compile import compile_file, compile_source
from magic.jit_runner import run_jit
from magic.ownership import MagicOwnershipError
import pytest


def test_drop_str_reassign_still_correct():
    source = (
        "def main() -> int:\n"
        "    s: str = \"a\"\n"
        "    s = \"b\" + \"c\"\n"
        "    return __strlen(s)\n"
    )
    ir_text = compile_source(source)
    assert "magic_drop_str" in ir_text
    assert run_jit(ir_text, "main") == 2


def test_drop_list_scope_correctness():
    source = (
        "def main() -> int:\n"
        "    xs: list = [1, 2, 3]\n"
        "    ys: list = [4, 5]\n"
        "    return len(xs) + len(ys)\n"
    )
    ir_text = compile_source(source)
    assert "magic_drop_list" in ir_text
    assert run_jit(ir_text, "main") == 5


def test_drop_class_instance():
    source = (
        "class Box:\n"
        "    value: int\n"
        "\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.value = v\n"
        "\n"
        "    def get(self) -> int:\n"
        "        return self.value\n"
        "\n"
        "def main():\n"
        "    b = Box(7)\n"
        "    return b.get()\n"
    )
    ir_text = compile_source(source)
    assert "magic_drop_obj" in ir_text
    assert run_jit(ir_text, "main") == 7


def test_pipeline_rejects_use_after_move():
    source = (
        "def bad() -> int:\n"
        "    s: str = \"hello\"\n"
        "    t: str = s\n"
        "    return __strlen(s)\n"
    )
    with pytest.raises(MagicOwnershipError, match="use-after-move"):
        compile_source(source)


def test_check_own_can_be_disabled():
    source = (
        "def bad() -> int:\n"
        "    s: str = \"hello\"\n"
        "    t: str = s\n"
        "    return __strlen(s)\n"
    )
    ir_text = compile_source(source, check_own=False)
    assert run_jit(ir_text, "bad") == 5
