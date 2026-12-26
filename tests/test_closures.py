import pytest

from magic.compile import compile_source
from magic.jit_runner import run_jit
from magic.ownership import MagicOwnershipError


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("""
def make(a: int, b: int) -> fn(int) -> int:
    return fn(x: int) => a * x + b

def main() -> int:
    first: fn(int) -> int = make(2, 1)
    second: fn(int) -> int = make(3, 5)
    return first(10) + second(10)
""", 56),
        ("""
class Box:
    value: int

    def __init__(self, value: int) -> None:
        self.value = value

def make() -> fn(int) -> int:
    box: Box = Box(5)
    values: list[int] = [7, 11]
    return fn(i: int) => box.value + values[i]

def main() -> int:
    f: fn(int) -> int = make()
    return f(0) + f(1)
""", 28),
        ("""
def make(a: int) -> fn(int) -> fn(int) -> int:
    return fn(b: int) => fn(c: int) => a + b + c

def main() -> int:
    f: fn(int) -> fn(int) -> int = make(10)
    g: fn(int) -> int = f(20)
    return g(12)
""", 42),
        ("""
def main() -> int:
    a: int = 20
    b: str = "magic"
    f: fn(int) -> int = fn(x: int) => x + a + len(b)
    g: fn(int) -> int = fn(x: int) => f(x)
    return g(17)
""", 42),
    ],
)
def test_closure_capture(source, expected):
    assert run_jit(compile_source(source.lstrip()), "main") == expected


def test_move_capture_invalidates_original_binding():
    with pytest.raises(MagicOwnershipError, match="use-after-move"):
        compile_source("""
def main() -> int:
    values: list[int] = [42]
    f: fn() -> int = fn() => values[0]
    return f() + values[0]
""".lstrip())


def test_nested_closure_retains_parent_owning_environment():
    source = """
def build() -> fn(int) -> fn(int) -> int:
    items: list[int] = [30, 21]
    return fn(offset: int) => fn(i: int) => items[i] + offset

def make() -> fn(int) -> int:
    build_inner: fn(int) -> fn(int) -> int = build()
    return build_inner(12)

def main() -> int:
    inner: fn(int) -> int = make()
    return inner(0)
"""
    assert run_jit(compile_source(source.lstrip()), "main") == 42


def test_typed_closure_environment_respects_native_alignment():
    source = """
def main() -> int:
    small: uint8 = uint8(2)
    wide: float64 = 10.5
    check: fn() -> int = fn() => int32(wide * float64(4)) + int32(small)
    return check()
"""
    assert run_jit(compile_source(source.lstrip()), "main") == 44


def test_conditional_move_capture_is_tracked_after_the_branch():
    source = """
def main() -> int:
    items: list[int] = [42]
    if true:
        f: fn() -> int = fn() => items[0]
    return items[0]
"""
    with pytest.raises(MagicOwnershipError, match="use-after-move"):
        compile_source(source.lstrip())
