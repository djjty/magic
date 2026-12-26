"""Tests for Magic class inheritance."""

import pytest

from magic.compile import compile_source
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit


def test_method_override_e2e():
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
        "        return self.name + 1\n"
        "\n"
        "def main():\n"
        "    d = Dog(5)\n"
        "    return d.speak()\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 6


def test_inherited_field_access():
    source = (
        "class Base:\n"
        "    value: int\n"
        "\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.value = v\n"
        "\n"
        "class Child(Base):\n"
        "    def get(self) -> int:\n"
        "        return self.value\n"
        "\n"
        "def main():\n"
        "    c = Child(10)\n"
        "    return c.get()\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 10


def test_undefined_base_class_error():
    source = (
        "class Missing(Mother):\n"
        "    x: int\n"
    )
    with pytest.raises(MagicTypeError):
        compile_source(source)


def test_multiple_inheritance_fields():
    source = (
        "class Base1:\n"
        "    a: int\n"
        "\n"
        "    def __init__(self, a: int) -> None:\n"
        "        self.a = a\n"
        "\n"
        "class Base2:\n"
        "    b: int\n"
        "\n"
        "    def __init__(self, b: int) -> None:\n"
        "        self.b = b\n"
        "\n"
        "class Child(Base1, Base2):\n"
        "    c: int\n"
        "\n"
        "    def __init__(self, a: int, b: int, c: int) -> None:\n"
        "        self.a = a\n"
        "        self.b = b\n"
        "        self.c = c\n"
        "\n"
        "    def sum(self) -> int:\n"
        "        return self.a + self.b + self.c\n"
        "\n"
        "def main():\n"
        "    x = Child(1, 2, 3)\n"
        "    return x.sum()\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 6


def test_multiple_inheritance_mro_method_resolution():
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
        "        return self.x + 1\n"
        "\n"
        "class C(A):\n"
        "    def get(self) -> int:\n"
        "        return self.x + 2\n"
        "\n"
        "class D(B, C):\n"
        "    pass\n"
        "\n"
        "def main():\n"
        "    d = D(10)\n"
        "    return d.get()\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 11


def test_duplicate_field_in_bases_error():
    source = (
        "class Base1:\n"
        "    x: int\n"
        "\n"
        "class Base2:\n"
        "    x: int\n"
        "\n"
        "class Child(Base1, Base2):\n"
        "    pass\n"
    )
    with pytest.raises(MagicTypeError):
        compile_source(source)
