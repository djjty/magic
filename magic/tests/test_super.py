"""Tests for Magic super() calls."""

from magic.compile import compile_source
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit
import pytest


def test_super_single_inheritance():
    source = (
        "class Animal:\n"
        "    name: int\n"
        "\n"
        "    def __init__(self, n: int) -> None:\n"
        "        self.name = n\n"
        "\n"
        "    def speak(self) -> int:\n"
        "        return self.name\n"
        "\n"
        "class Dog(Animal):\n"
        "    def speak(self) -> int:\n"
        "        return super().speak() + 1\n"
        "\n"
        "def main():\n"
        "    d = Dog(5)\n"
        "    return d.speak()\n"
    )
    ir_text = compile_source(source)
    assert "Animal_speak" in ir_text
    assert run_jit(ir_text, "main") == 6


def test_super_multiple_inheritance():
    source = (
        "class A:\n"
        "    x: int\n"
        "\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.x = v\n"
        "\n"
        "    def get(self) -> int:\n"
        "        return self.x\n"
        "\n"
        "class B(A):\n"
        "    def get(self) -> int:\n"
        "        return super().get() + 10\n"
        "\n"
        "class C(A):\n"
        "    def get(self) -> int:\n"
        "        return super().get() + 100\n"
        "\n"
        "class D(B, C):\n"
        "    def get(self) -> int:\n"
        "        return super().get() + 1000\n"
        "\n"
        "def main():\n"
        "    d = D(1)\n"
        "    return d.get()\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 1011


def test_super_outside_class_error():
    source = (
        "def main():\n"
        "    return super().speak()\n"
    )
    with pytest.raises(MagicTypeError):
        compile_source(source)
