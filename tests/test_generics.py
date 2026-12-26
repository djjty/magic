"""Tests for generic types in Magic."""

import pytest

from magic.compile import compile_source, compile_file
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit
from magic.ownership import MagicOwnershipError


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
    assert resolve_collection_impl("HashMap", [MagicType.INT64, MagicType.INT]) is None
    assert resolve_collection_impl("Set", [MagicType.INT]) == "HashSetInt"
    assert resolve_collection_impl("Set", [MagicType.STR]) == "HashSetStr"
    assert resolve_collection_impl("Set", [MagicType.UINT32]) is None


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


def test_hashmap_collection_annotation_and_class_field(tmp_path):
    main = tmp_path / "main.magic"
    main.write_text(
        """\
import collections as coll
from collections import HashMap as Map

type Weight = float32
type Weights = Map[str, Weight]

class Store:
    items: Weights

    def __init__(self) -> None:
        self.items = coll.HashMap[str, Weight]()

    def put(self) -> None:
        key: str = "my" + "key"
        self.items.set(key, float32(2.5))

    def get(self, ref key: str) -> Weight:
        return self.items.get(key)

def main() -> int:
    store = Store()
    m: coll.HashMap[str, Weight] = Map[str, Weight]()
    store.put()
    m.set("mykey", float32(0.5))
    if store.get("mykey") + m.get("mykey") == float32(3.0):
        return store.items.len()
    return 0
""",
        encoding="utf-8",
    )
    ir_text = compile_file(main)
    assert 'define void @"collections__HashMap__str__float32___init__"' in ir_text
    assert run_jit(ir_text, "main") == 1


def test_generic_collection_rejects_moved_string(tmp_path):
    main = tmp_path / "main.magic"
    main.write_text(
        """\
from collections import HashMap

def main() -> int:
    m = HashMap[str, float64]()
    key: str = "new" + "key"
    owner: str = key
    m.set(key, 1.5)
    return m.len()
""",
        encoding="utf-8",
    )
    with pytest.raises(MagicOwnershipError, match="use-after-move"):
        compile_file(main)


def test_generic_collection_rejects_unsupported_type_at_construction(tmp_path):
    main = tmp_path / "main.magic"
    main.write_text(
        """\
from collections import Set

def main() -> int:
    items = Set[list[int]]()
    return 0
""",
        encoding="utf-8",
    )
    with pytest.raises(MagicTypeError, match=r"Set.*built-in.*types"):
        compile_file(main)


@pytest.mark.parametrize(
    "source",
    [
        "def main() -> None:\n    m: HashMap[str, bool] = HashMap[str, float64]()\n",
        "def main() -> HashMap[str, bool]:\n    return HashMap[str, float64]()\n",
        (
            "def take(ref m: HashMap[str, bool]) -> None:\n    pass\n"
            "def main() -> None:\n    take(HashMap[str, float64]())\n"
        ),
        (
            "class Store:\n    items: HashMap[str, bool]\n"
            "    def __init__(self) -> None:\n"
            "        self.items = HashMap[str, float64]()\n"
        ),
    ],
    ids=["local", "return", "parameter", "field"],
)
def test_generic_collection_types_are_not_interchangeable(tmp_path, source):
    main = tmp_path / "main.magic"
    main.write_text("from collections import HashMap\n\n" + source, encoding="utf-8")
    with pytest.raises(MagicTypeError, match="HashMap__str__bool"):
        compile_file(main)
