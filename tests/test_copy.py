import pytest

from magic.compile import compile_source
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit


def test_derived_copy_has_independent_value_and_meets_generic_bound():
    source = """
#[derive(Copy)]
class Counter:
    value: int

    def __init__(self, value: int) -> None:
        self.value = value

def identity[T: Copy](x: T) -> T:
    return x

def main() -> int:
    a: Counter = Counter(20)
    b: Counter = identity(a)
    b.value = 22
    return a.value + b.value
"""
    assert run_jit(compile_source(source.lstrip()), "main") == 42


@pytest.mark.parametrize("field", ["s: str", "xs: list[int]", "handle: int64", "n: ref int"])
def test_copy_rejects_resource_or_borrow_fields(field):
    with pytest.raises(MagicTypeError, match="cannot derive Copy"):
        compile_source(f"#[derive(Copy)]\nclass Resource:\n    {field}\n")


def test_copy_bound_rejects_affine_scalar_container():
    source = """
def identity[T: Copy](x: T) -> T:
    return x

def main() -> int:
    s: str = "affine"
    return len(identity(s))
"""
    with pytest.raises(MagicTypeError, match="not Copy"):
        compile_source(source.lstrip())
