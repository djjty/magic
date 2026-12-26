"""Tests for generic types in Magic."""

from magic.compile import compile_source, compile_file
from magic.jit_runner import run_jit


def test_generic_function():
    source = (
        "def identity[T](x: T) -> T:\n"
        "    return x\n"
        "\n"
        "def main():\n"
        "    return identity(42)\n"
    )
    ir_text = compile_source(source)
    assert "identity__int" in ir_text
    assert run_jit(ir_text, "main") == 42


def test_generic_function_str():
    source = (
        "def identity[T](x: T) -> T:\n"
        "    return x\n"
        "\n"
        "def main():\n"
        "    s: str = identity(\"hi\")\n"
        "    return str.len(s)\n"
    )
    ir_text = compile_source(source)
    assert "identity__str" in ir_text
    assert run_jit(ir_text, "main") == 2


def test_generic_class():
    source = (
        "class Box[T]:\n"
        "    value: T\n"
        "\n"
        "    def __init__(self, v: T) -> None:\n"
        "        self.value = v\n"
        "\n"
        "    def get(self) -> T:\n"
        "        return self.value\n"
        "\n"
        "def main():\n"
        "    b = Box(42)\n"
        "    return b.get()\n"
    )
    ir_text = compile_source(source)
    assert "Box__int" in ir_text
    assert run_jit(ir_text, "main") == 42


def test_generic_class_str():
    source = (
        "class Box[T]:\n"
        "    value: T\n"
        "\n"
        "    def __init__(self, v: T) -> None:\n"
        "        self.value = v\n"
        "\n"
        "    def get(self) -> T:\n"
        "        return self.value\n"
        "\n"
        "def main():\n"
        "    b = Box(\"hi\")\n"
        "    return str.len(b.get())\n"
    )
    ir_text = compile_source(source)
    assert "Box__str" in ir_text
    assert run_jit(ir_text, "main") == 2


def test_nested_list_substitute():
    source = (
        "class Nest[T]:\n"
        "    items: list[T]\n"
        "\n"
        "    def __init__(self) -> None:\n"
        "        self.items = []\n"
        "\n"
        "    def push(self, v: T) -> None:\n"
        "        append(self.items, v)\n"
        "\n"
        "    def at(self, i: int) -> T:\n"
        "        return self.items[i]\n"
        "\n"
        "def main() -> int:\n"
        "    n = Nest[int]()\n"
        "    n.push(10)\n"
        "    n.push(20)\n"
        "    return n.at(0) + n.at(1)\n"
    )
    ir_text = compile_source(source)
    assert "Nest__int" in ir_text
    assert run_jit(ir_text, "main") == 30


def test_multi_type_param_function():
    source = (
        "def pair[K, V](k: K, v: V) -> int:\n"
        "    if k == v:\n"
        "        return 1\n"
        "    return 0\n"
        "\n"
        "def main() -> int:\n"
        "    if pair(1, 2) != 0:\n"
        "        return 0\n"
        "    if pair(3, 3) != 1:\n"
        "        return 1\n"
        "    return 2\n"
    )
    ir_text = compile_source(source)
    assert "pair__int__int" in ir_text
    assert run_jit(ir_text, "main") == 2


def test_explicit_generic_instantiation():
    source = (
        "class Pair[K, V]:\n"
        "    key: K\n"
        "    val: V\n"
        "\n"
        "    def __init__(self, k: K, v: V) -> None:\n"
        "        self.key = k\n"
        "        self.val = v\n"
        "\n"
        "    def sum_vals(self) -> int:\n"
        "        return self.key + self.val\n"
        "\n"
        "def main() -> int:\n"
        "    p = Pair[int, int](1, 2)\n"
        "    return p.sum_vals()\n"
    )
    ir_text = compile_source(source)
    assert "Pair__int__int" in ir_text
    assert run_jit(ir_text, "main") == 3


def test_collection_generic_kv_resolution():
    from magic.generics import resolve_collection_impl
    from magic.types import MagicType

    assert resolve_collection_impl("HashMap", [MagicType.STR, MagicType.INT]) == "HashMapStrInt"
    assert resolve_collection_impl("HashMap", [MagicType.STR, MagicType.STR]) == "HashMapStrStr"
    assert resolve_collection_impl("HashMap", [MagicType.INT, MagicType.INT]) == "HashMapIntInt"
    assert resolve_collection_impl("HashMap", [MagicType.INT, MagicType.STR]) == "HashMapIntStr"
    assert resolve_collection_impl("HashMap", [MagicType.INT64, MagicType.INT]) == "HashMapIntInt"
    assert resolve_collection_impl("Set", [MagicType.INT]) == "HashSetInt"
    assert resolve_collection_impl("Set", [MagicType.STR]) == "HashSetStr"
    assert resolve_collection_impl("Set", [MagicType.UINT32]) == "HashSetInt"


def test_hashmap_int_int_runtime(tmp_path):
    main = tmp_path / "main.magic"
    main.write_text(
        "import collections\n"
        "\n"
        "def main() -> int:\n"
        "    m: collections.HashMapIntInt = collections.HashMapIntInt()\n"
        "    m.set(1, 10)\n"
        "    m.set(2, 20)\n"
        "    if m.get(1) != 10:\n"
        "        return 0\n"
        "    if m.get(2) != 20:\n"
        "        return 1\n"
        "    if m.len() != 2:\n"
        "        return 2\n"
        "    return 3\n",
        encoding="utf-8",
    )
    assert run_jit(compile_file(main), "main") == 3
