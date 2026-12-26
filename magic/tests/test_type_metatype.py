"""Tests for Magic type metatype: reflection, aliases, isinstance, typeid."""

from __future__ import annotations

import pytest

from magic.compile import compile_source
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit
from magic.type_registry import PRIMITIVE_NAME_TO_ID

INT32_TYPE_ID = PRIMITIVE_NAME_TO_ID["int32"]
STR_TYPE_ID = PRIMITIVE_NAME_TO_ID["str"]


def _jit(source: str, func: str = "main", *args: int) -> int:
    return run_jit(compile_source(source), func, *args)


def _ir(source: str) -> str:
    return compile_source(source)


def test_type_value_annotation():
    source = (
        "def main() -> int:\n"
        "    t: type = int32\n"
        "    u: type = int32\n"
        "    if t == u:\n"
        "        return 1\n"
        "    return 0\n"
    )
    assert _jit(source) == 1


def test_type_value_inequality():
    source = (
        "def main() -> int:\n"
        "    if int32 == str:\n"
        "        return 1\n"
        "    return 0\n"
    )
    assert _jit(source) == 0


def test_type_reflects_static_type():
    source = (
        "def main() -> int:\n"
        "    x: int32 = 10\n"
        "    if type(x) == int32:\n"
        "        return x\n"
        "    return 0\n"
    )
    assert _jit(source) == 10


def test_typeid_returns_numeric_id():
    source = (
        "def main() -> int:\n"
        "    t: type = int32\n"
        "    return typeid(t)\n"
    )
    assert _jit(source) == INT32_TYPE_ID


def test_typeid_matches_type_reflect():
    source = (
        "def main() -> int:\n"
        "    x: int32 = 7\n"
        "    return typeid(type(x))\n"
    )
    assert _jit(source) == INT32_TYPE_ID


def test_print_type_uses_name_table():
    source = (
        "def main() -> int:\n"
        "    print(int32)\n"
        "    return 0\n"
    )
    ir_text = _ir(source)
    assert "magic_type_names" in ir_text
    assert "magic_print_str_fmt" in ir_text


def test_type_alias_resolves_in_annotation_and_value():
    source = (
        "type MyInt = int32\n"
        "\n"
        "def main() -> int:\n"
        "    x: MyInt = 25\n"
        "    t: type = MyInt\n"
        "    if type(x) == t:\n"
        "        return x\n"
        "    return 0\n"
    )
    assert _jit(source) == 25


def test_type_alias_chain():
    source = (
        "type A = int32\n"
        "type B = A\n"
        "\n"
        "def main() -> int:\n"
        "    x: B = 11\n"
        "    if type(x) == B:\n"
        "        return x\n"
        "    return 0\n"
    )
    assert _jit(source) == 11


def test_isinstance_non_class_compile_time_true():
    source = (
        "def main() -> int:\n"
        "    x: int32 = 5\n"
        "    if isinstance(x, int32):\n"
        "        return 1\n"
        "    return 0\n"
    )
    assert _jit(source) == 1


def test_isinstance_non_class_compile_time_false():
    source = (
        "def main() -> int:\n"
        "    x: int32 = 5\n"
        "    if isinstance(x, str):\n"
        "        return 1\n"
        "    return 0\n"
    )
    assert _jit(source) == 0


def test_isinstance_inheritance_true():
    source = (
        "class Animal:\n"
        "    v: int\n"
        "\n"
        "    def __init__(self, n: int) -> None:\n"
        "        self.v = n\n"
        "\n"
        "class Dog(Animal):\n"
        "    pass\n"
        "\n"
        "def main() -> int:\n"
        "    d = Dog(3)\n"
        "    if isinstance(d, Animal):\n"
        "        return 1\n"
        "    return 0\n"
    )
    assert _jit(source) == 1


def test_isinstance_inheritance_false():
    source = (
        "class Animal:\n"
        "    v: int\n"
        "\n"
        "    def __init__(self, n: int) -> None:\n"
        "        self.v = n\n"
        "\n"
        "class Dog(Animal):\n"
        "    pass\n"
        "\n"
        "def main() -> int:\n"
        "    a = Animal(1)\n"
        "    if isinstance(a, Dog):\n"
        "        return 1\n"
        "    return 0\n"
    )
    assert _jit(source) == 0


def test_isinstance_exact_class():
    source = (
        "class Box:\n"
        "    n: int\n"
        "\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.n = v\n"
        "\n"
        "def main() -> int:\n"
        "    b = Box(9)\n"
        "    if isinstance(b, Box):\n"
        "        return b.n\n"
        "    return 0\n"
    )
    assert _jit(source) == 9


def test_type_value_for_str():
    source = (
        "def main() -> int:\n"
        "    return typeid(str)\n"
    )
    assert _jit(source) == STR_TYPE_ID


def test_duplicate_type_alias_error():
    source = (
        "type X = int32\n"
        "type X = int64\n"
        "def main():\n"
        "    return 0\n"
    )
    with pytest.raises(MagicTypeError, match="duplicate type alias"):
        compile_source(source)
