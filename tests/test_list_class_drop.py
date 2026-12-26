"""Tests for list[class] type_id propagation and recursive drop."""

from magic.compile import compile_source
from magic.jit_runner import run_jit


def test_list_foo_elements_drop_without_crash():
    source = (
        "class Foo:\n"
        "    value: int\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.value = v\n"
        "def main() -> int:\n"
        "    xs: list[Foo] = [Foo(1), Foo(2), Foo(3)]\n"
        "    return xs[0].value + xs[1].value + xs[2].value\n"
    )
    ir = compile_source(source)
    assert "magic_drop_list" in ir
    assert run_jit(ir, "main") == 6


def test_nested_list_list_foo_drop_without_crash():
    source = (
        "class Foo:\n"
        "    value: int\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.value = v\n"
        "def main() -> int:\n"
        "    outer: list[list[Foo]] = [[Foo(10), Foo(20)], [Foo(30)]]\n"
        "    return outer[0][0].value + outer[0][1].value + outer[1][0].value\n"
    )
    ir = compile_source(source)
    assert "magic_drop_list" in ir
    assert run_jit(ir, "main") == 60


def test_class_field_list_foo_recursive_drop():
    source = (
        "class Foo:\n"
        "    label: str\n"
        "    def __init__(self, s: str) -> None:\n"
        "        self.label = s\n"
        "class Holder:\n"
        "    items: list[Foo]\n"
        "    def __init__(self, xs: list[Foo]) -> None:\n"
        "        self.items = xs\n"
        "def main() -> int:\n"
        "    h = Holder([Foo(\"a\"), Foo(\"b\")])\n"
        "    return __strlen(h.items[0].label) + __strlen(h.items[1].label)\n"
    )
    ir = compile_source(source)
    assert "magic_drop_obj" in ir
    assert "magic_drop_list" in ir
    assert "magic_drop_str" in ir
    assert run_jit(ir, "main") == 2


def test_list_class_generic_still_works():
    source = (
        "class Box:\n"
        "    n: int\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.n = v\n"
        "def main() -> int:\n"
        "    xs: list[class] = [Box(1), Box(2)]\n"
        "    return xs[0].n + xs[1].n\n"
    )
    ir = compile_source(source)
    assert run_jit(ir, "main") == 3
