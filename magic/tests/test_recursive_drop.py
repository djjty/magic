"""Tests for recursive drop and list[str] element widening."""

from magic.compile import compile_source
from magic.jit_runner import run_jit


def test_list_str_store_and_drop_ir():
    source = (
        "def main() -> int:\n"
        "    xs: list[str] = [\"a\", \"b\"]\n"
        "    return len(xs)\n"
    )
    ir = compile_source(source)
    assert "magic_drop_list" in ir
    assert "i64" in ir
    assert run_jit(ir, "main") == 2


def test_nested_class_field_drop_ir():
    source = (
        "class Inner:\n"
        "    msg: str\n"
        "    def __init__(self, m: str) -> None:\n"
        "        self.msg = m\n"
        "class Outer:\n"
        "    inner: Inner\n"
        "    def __init__(self, i: Inner) -> None:\n"
        "        self.inner = i\n"
        "def main() -> int:\n"
        "    o = Outer(Inner(\"hi\"))\n"
        "    return __strlen(o.inner.msg)\n"
    )
    ir = compile_source(source)
    assert "magic_drop_obj" in ir
    assert "magic_drop_str" in ir
    assert run_jit(ir, "main") == 2


def test_list_str_field_drop_ir():
    source = (
        "class Holder:\n"
        "    tags: list[str]\n"
        "    def __init__(self, t: list[str]) -> None:\n"
        "        self.tags = t\n"
        "def main() -> int:\n"
        "    h = Holder([\"x\", \"y\"])\n"
        "    return len(h.tags)\n"
    )
    ir = compile_source(source)
    assert "magic_drop_list" in ir
    assert run_jit(ir, "main") == 2
