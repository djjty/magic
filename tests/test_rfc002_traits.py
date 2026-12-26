"""RFC 002: trait bounds, multi-method dyn, object safety."""

import pytest

from magic.compile import compile_source
from magic.errors import MagicCompileError, MagicTypeError
from magic.jit_runner import run_jit


def test_generic_send_bound():
    source = (
        "trait Send:\n"
        "    pass\n"
        "\n"
        "class Box:\n"
        "    n: int\n"
        "\n"
        "    def __init__(self) -> None:\n"
        "        self.n = 0\n"
        "\n"
        "unsafe impl Send for Box:\n"
        "    pass\n"
        "\n"
        "def id[T: Send](x: T) -> int:\n"
        "    return 0\n"
        "\n"
        "def main() -> int:\n"
        "    b: Box = Box()\n"
        "    return id(b)\n"
    )
    ir = compile_source(source)
    assert "main" in ir


def test_generic_send_bound_rejects_non_send():
    source = (
        "class Holder:\n"
        "    h: Rc[int]\n"
        "\n"
        "    def __init__(self) -> None:\n"
        "        self.h = Rc[int](0)\n"
        "\n"
        "def id[T: Send](x: T) -> int:\n"
        "    return 0\n"
        "\n"
        "def main() -> int:\n"
        "    h: Holder = Holder()\n"
        "    return id(h)\n"
    )
    with pytest.raises(MagicTypeError):
        compile_source(source)


def test_object_unsafe_trait_rejected():
    source = (
        "trait Bad:\n"
        "    def take(self) -> int:\n"
        "        pass\n"
        "\n"
        "class X:\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "impl Bad for X:\n"
        "    def take(self) -> int:\n"
        "        return 1\n"
        "\n"
        "def use_dyn(x: dyn Bad) -> int:\n"
        "    return x.take()\n"
        "\n"
        "def main() -> int:\n"
        "    v: X = X()\n"
        "    return use_dyn(v)\n"
    )
    with pytest.raises(MagicCompileError, match="object-safe"):
        compile_source(source)


def test_multi_method_dyn_vtable_fields():
    source = (
        "trait Both:\n"
        "    def a(ref self) -> int:\n"
        "        pass\n"
        "    def b(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "class T:\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "impl Both for T:\n"
        "    def a(ref self) -> int:\n"
        "        return 1\n"
        "    def b(ref self) -> int:\n"
        "        return 2\n"
        "\n"
        "def sum_dyn(x: dyn Both) -> int:\n"
        "    return x.a() + x.b()\n"
        "\n"
        "def main() -> int:\n"
        "    t: T = T()\n"
        "    return sum_dyn(t)\n"
    )
    ir = compile_source(source)
    assert "vt_a" in ir and "vt_b" in ir
    assert run_jit(ir, "main") == 3


def test_orphan_impl_rejected():
    source = (
        "impl OrphanTrait for OrphanType:\n"
        "    pass\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicCompileError, match="orphan"):
        compile_source(source)


def test_duplicate_impl_rejected():
    source = (
        "trait T:\n"
        "    def f(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "class C:\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "impl T for C:\n"
        "    def f(ref self) -> int:\n"
        "        return 1\n"
        "\n"
        "impl T for C:\n"
        "    def f(ref self) -> int:\n"
        "        return 2\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicCompileError, match="duplicate impl"):
        compile_source(source)


def test_associated_type_impl():
    source = (
        "trait Iterator:\n"
        "    type Item:\n"
        "    def next(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "class Counter:\n"
        "    n: int\n"
        "\n"
        "    def __init__(self) -> None:\n"
        "        self.n = 0\n"
        "\n"
        "impl Iterator for Counter:\n"
        "    type Item = int\n"
        "    def next(ref self) -> int:\n"
        "        self.n = self.n + 1\n"
        "        return self.n\n"
        "\n"
        "def main() -> int:\n"
        "    c: Counter = Counter()\n"
        "    return c.next()\n"
    )
    assert run_jit(compile_source(source), "main") == 1


def test_blanket_impl_overlaps_concrete():
    source = (
        "trait Show:\n"
        "    def show(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "class Box:\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "impl[T] Show for T:\n"
        "    def show(ref self) -> int:\n"
        "        return 0\n"
        "\n"
        "impl Show for Box:\n"
        "    def show(ref self) -> int:\n"
        "        return 1\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicCompileError, match="overlapping impls"):
        compile_source(source)


def test_two_blanket_impls_overlap():
    source = (
        "trait Show:\n"
        "    def show(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "impl[T] Show for T:\n"
        "    def show(ref self) -> int:\n"
        "        return 0\n"
        "\n"
        "impl[U: Send] Show for U:\n"
        "    def show(ref self) -> int:\n"
        "        return 1\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicCompileError, match="overlapping impls"):
        compile_source(source)


def test_non_overlapping_concrete_impls_ok():
    source = (
        "trait Show:\n"
        "    def show(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "class A:\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "class B:\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "impl Show for A:\n"
        "    def show(ref self) -> int:\n"
        "        return 1\n"
        "\n"
        "impl Show for B:\n"
        "    def show(ref self) -> int:\n"
        "        return 2\n"
        "\n"
        "def main() -> int:\n"
        "    a: A = A()\n"
        "    return a.show()\n"
    )
    assert run_jit(compile_source(source), "main") == 1


def test_associated_type_in_param_return_and_let():
    source = (
        "trait Iterator:\n"
        "    type Item:\n"
        "    def next(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "class Counter:\n"
        "    n: int\n"
        "\n"
        "    def __init__(self) -> None:\n"
        "        self.n = 0\n"
        "\n"
        "impl Iterator for Counter:\n"
        "    type Item = int\n"
        "    def next(ref self) -> int:\n"
        "        self.n = self.n + 1\n"
        "        return self.n\n"
        "\n"
        "def take(c: Counter, item: Iterator.Item) -> Iterator.Item:\n"
        "    let v: Iterator.Item = item\n"
        "    return v\n"
        "\n"
        "def main() -> int:\n"
        "    c: Counter = Counter()\n"
        "    return take(c, 5)\n"
    )
    assert run_jit(compile_source(source), "main") == 5


def test_unknown_associated_type_rejected():
    source = (
        "trait Iterator:\n"
        "    type Item:\n"
        "    def next(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "class Counter:\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "impl Iterator for Counter:\n"
        "    type Item = int\n"
        "    def next(ref self) -> int:\n"
        "        return 1\n"
        "\n"
        "def bad(c: Counter) -> Iterator.Missing:\n"
        "    return 0\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicTypeError, match="no associated type"):
        compile_source(source)


def test_associated_type_without_impl_rejected():
    source = (
        "trait Iterator:\n"
        "    type Item:\n"
        "    def next(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "class Plain:\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "def bad(p: Plain) -> Iterator.Item:\n"
        "    return 0\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicTypeError, match="does not implement trait"):
        compile_source(source)


def test_blanket_impl_method_callable():
    source = (
        "trait Greet:\n"
        "    def hello(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "impl[T] Greet for T:\n"
        "    def hello(ref self) -> int:\n"
        "        return 42\n"
        "\n"
        "class A:\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "def main() -> int:\n"
        "    a: A = A()\n"
        "    return a.hello()\n"
    )
    assert run_jit(compile_source(source), "main") == 42


def test_blanket_impl_send_bound_applies():
    source = (
        "trait Send:\n"
        "    pass\n"
        "\n"
        "trait Tag:\n"
        "    def tag(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "class SendBox:\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "unsafe impl Send for SendBox:\n"
        "    pass\n"
        "\n"
        "impl[T: Send] Tag for T:\n"
        "    def tag(ref self) -> int:\n"
        "        return 7\n"
        "\n"
        "def main() -> int:\n"
        "    s: SendBox = SendBox()\n"
        "    return s.tag()\n"
    )
    assert run_jit(compile_source(source), "main") == 7


def test_blanket_impl_send_bound_rejects_non_send():
    source = (
        "trait Send:\n"
        "    pass\n"
        "\n"
        "trait Tag:\n"
        "    def tag(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "class Bad:\n"
        "    h: Rc[int]\n"
        "\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "impl[T: Send] Tag for T:\n"
        "    def tag(ref self) -> int:\n"
        "        return 1\n"
        "\n"
        "def main() -> int:\n"
        "    b: Bad = Bad()\n"
        "    return b.tag()\n"
    )
    with pytest.raises(MagicTypeError, match="blanket impl bounds"):
        compile_source(source)


def test_blanket_impl_two_concrete_types():
    source = (
        "trait Greet:\n"
        "    def hello(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "impl[T] Greet for T:\n"
        "    def hello(ref self) -> int:\n"
        "        return 9\n"
        "\n"
        "class A:\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "class B:\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "def main() -> int:\n"
        "    a: A = A()\n"
        "    b: B = B()\n"
        "    return a.hello() + b.hello()\n"
    )
    assert run_jit(compile_source(source), "main") == 18


def test_type_param_assoc_projection_in_generic():
    source = (
        "trait Iterator:\n"
        "    type Item:\n"
        "    def next(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "class Counter:\n"
        "    n: int\n"
        "\n"
        "    def __init__(self) -> None:\n"
        "        self.n = 0\n"
        "\n"
        "impl Iterator for Counter:\n"
        "    type Item = int\n"
        "    def next(ref self) -> int:\n"
        "        self.n = self.n + 1\n"
        "        return self.n\n"
        "\n"
        "def peek[T: Iterator](it: T) -> T.Item:\n"
        "    let v: T.Item = 5\n"
        "    return v\n"
        "\n"
        "def main() -> int:\n"
        "    c: Counter = Counter()\n"
        "    return peek(c)\n"
    )
    assert run_jit(compile_source(source), "main") == 5


def test_self_assoc_projection_in_impl():
    source = (
        "trait Iter:\n"
        "    type Item:\n"
        "    def get(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "class Counter:\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "impl Iter for Counter:\n"
        "    type Item = int\n"
        "    def get(ref self) -> Self.Item:\n"
        "        let v: Self.Item = 6\n"
        "        return v\n"
        "\n"
        "def main() -> int:\n"
        "    c: Counter = Counter()\n"
        "    return c.get()\n"
    )
    assert run_jit(compile_source(source), "main") == 6


def test_unbounded_type_param_assoc_projection_rejected():
    source = (
        "trait Iterator:\n"
        "    type Item:\n"
        "    def next(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "def bad[T](x: T) -> T.Item:\n"
        "    return 0\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicTypeError, match="unbounded"):
        compile_source(source)


def test_ambiguous_type_param_assoc_projection_rejected():
    source = (
        "trait A:\n"
        "    type Item:\n"
        "    def fa(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "trait B:\n"
        "    type Item:\n"
        "    def fb(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "class Box:\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "impl A for Box:\n"
        "    type Item = int\n"
        "    def fa(ref self) -> int:\n"
        "        return 1\n"
        "\n"
        "impl B for Box:\n"
        "    type Item = int\n"
        "    def fb(ref self) -> int:\n"
        "        return 2\n"
        "\n"
        "def bad[T: A + B](x: T) -> T.Item:\n"
        "    return 0\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicTypeError, match="ambiguous"):
        compile_source(source)
