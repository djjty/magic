"""Tests for super() with arguments."""

from magic.compile import compile_source
from magic.jit_runner import run_jit


def test_super_init_with_args():
    source = (
        "class Animal:\n"
        "    name: int\n"
        "\n"
        "    def __init__(self, n: int) -> None:\n"
        "        self.name = n\n"
        "\n"
        "class Dog(Animal):\n"
        "    bonus: int\n"
        "\n"
        "    def __init__(self, n: int, b: int) -> None:\n"
        "        super().__init__(n)\n"
        "        self.bonus = b\n"
        "\n"
        "    def score(self) -> int:\n"
        "        return self.name + self.bonus\n"
        "\n"
        "def main():\n"
        "    d = Dog(5, 7)\n"
        "    return d.score()\n"
    )
    ir_text = compile_source(source)
    assert "Animal___init__" in ir_text
    assert run_jit(ir_text, "main") == 12


def test_super_method_with_args():
    source = (
        "class Base:\n"
        "    def combine(self, a: int, b: int) -> int:\n"
        "        return a + b\n"
        "\n"
        "class Child(Base):\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "    def combine(self, a: int, b: int) -> int:\n"
        "        return super().combine(a, b) + 1\n"
        "\n"
        "def main():\n"
        "    c = Child()\n"
        "    return c.combine(3, 4)\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 8
