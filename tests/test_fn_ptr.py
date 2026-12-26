"""Tests for function pointer / first-class function support (C-A1)."""

from magic.compile import compile_source
from magic.jit_runner import run_jit


def test_fn_type_annotation_and_address():
    source = (
        "def add(a: int, b: int) -> int:\n"
        "    return a + b\n"
        "\n"
        "def main() -> int:\n"
        "    fp: fn(int, int) -> int = add\n"
        "    return fp(2, 3)\n"
    )
    ir_text = compile_source(source)
    assert "add" in ir_text
    assert run_jit(ir_text, "main") == 5


def test_higher_order_parameter():
    source = (
        "def double(x: int) -> int:\n"
        "    return x + x\n"
        "\n"
        "def call_twice(f: fn(int) -> int, x: int) -> int:\n"
        "    return f(x) + f(x)\n"
        "\n"
        "def main() -> int:\n"
        "    return call_twice(double, 7)\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 28


def test_return_fn_pointer():
    source = (
        "def inc(x: int) -> int:\n"
        "    return x + 1\n"
        "\n"
        "def pick() -> fn(int) -> int:\n"
        "    return inc\n"
        "\n"
        "def main() -> int:\n"
        "    f: fn(int) -> int = pick()\n"
        "    return f(41)\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 42


def test_parenthesized_indirect_call():
    source = (
        "def square(x: int) -> int:\n"
        "    return x * x\n"
        "\n"
        "def main() -> int:\n"
        "    fp: fn(int) -> int = square\n"
        "    y: int = (fp)(5)\n"
        "    return y\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 25


def test_fn_in_class_field():
    source = (
        "def triple(x: int) -> int:\n"
        "    return x * 3\n"
        "\n"
        "class Handler:\n"
        "    cb: fn(int) -> int\n"
        "\n"
        "    def __init__(self, f: fn(int) -> int) -> None:\n"
        "        self.cb = f\n"
        "\n"
        "    def run(self, x: int) -> int:\n"
        "        return self.cb(x)\n"
        "\n"
        "def main() -> int:\n"
        "    h: Handler = Handler(triple)\n"
        "    return h.run(4)\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 12


def test_fn_in_list():
    source = (
        "def one(x: int) -> int:\n"
        "    return 1\n"
        "\n"
        "def two(x: int) -> int:\n"
        "    return 2\n"
        "\n"
        "def main() -> int:\n"
        "    fns: list[fn(int) -> int] = [one, two]\n"
        "    first: fn(int) -> int = fns[0]\n"
        "    second: fn(int) -> int = fns[1]\n"
        "    return first(0) + second(0)\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 3


def test_type_alias_fn():
    source = (
        "type IntFn = fn(int) -> int\n"
        "\n"
        "def negate(x: int) -> int:\n"
        "    return 0 - x\n"
        "\n"
        "def main() -> int:\n"
        "    fp: IntFn = negate\n"
        "    return fp(10)\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == -10


def test_c_callback_poc():
    source = (
        "def add(a: int, b: int) -> int:\n"
        "    return a + b\n"
        "\n"
        "def main() -> int:\n"
        "    fp: fn(int, int) -> int = add\n"
        "    return __apply_fn_i32_i32(fp, 20, 22)\n"
    )
    ir_text = compile_source(source)
    assert "__apply_fn_i32_i32" in ir_text
    assert run_jit(ir_text, "main") == 42


def test_fn_copy_semantics():
    source = (
        "def id(x: int) -> int:\n"
        "    return x\n"
        "\n"
        "def use_twice(f: fn(int) -> int, x: int) -> int:\n"
        "    a: int = f(x)\n"
        "    b: int = f(x)\n"
        "    return a + b\n"
        "\n"
        "def main() -> int:\n"
        "    return use_twice(id, 5)\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 10
