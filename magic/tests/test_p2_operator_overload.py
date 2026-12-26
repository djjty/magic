"""P2-6: built-in operator traits resolved in the type checker."""

import pytest

from magic.compile import compile_source
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit


def _run(source: str, func: str = "main") -> int:
    return run_jit(compile_source(source), func)


_VEC2 = (
    "class Vec2:\n"
    "    x: int\n"
    "    y: int\n"
    "    def __init__(self, x: int, y: int):\n"
    "        self.x = x\n"
    "        self.y = y\n"
    "\n"
)


def _with_impl(trait: str, method: str, body: str) -> str:
    return (
        _VEC2 + f"impl {trait} for Vec2:\n"
        f"    def {method}(ref self, ref other: Vec2) -> Vec2:\n"
        f"        return {body}\n"
        "\n"
    )


def test_add_overload():
    source = _with_impl(
        "Add", "add", "Vec2(self.x + other.x, self.y + other.y)"
    ) + (
        "def main() -> int:\n"
        "    a: Vec2 = Vec2(1, 2)\n"
        "    b: Vec2 = Vec2(10, 20)\n"
        "    c: Vec2 = a + b\n"
        "    return c.x * 100 + c.y\n"
    )
    assert _run(source) == 1122


def test_sub_overload():
    source = _with_impl(
        "Sub", "sub", "Vec2(self.x - other.x, self.y - other.y)"
    ) + (
        "def main() -> int:\n"
        "    a: Vec2 = Vec2(10, 20)\n"
        "    b: Vec2 = Vec2(1, 2)\n"
        "    c: Vec2 = a - b\n"
        "    return c.x * 100 + c.y\n"
    )
    assert _run(source) == 918


def test_mul_overload():
    source = _with_impl(
        "Mul", "mul", "Vec2(self.x * other.x, self.y * other.y)"
    ) + (
        "def main() -> int:\n"
        "    a: Vec2 = Vec2(3, 4)\n"
        "    b: Vec2 = Vec2(2, 5)\n"
        "    c: Vec2 = a * b\n"
        "    return c.x * 100 + c.y\n"
    )
    assert _run(source) == 620


def test_div_overload():
    source = _with_impl(
        "Div", "div", "Vec2(self.x / other.x, self.y / other.y)"
    ) + (
        "def main() -> int:\n"
        "    a: Vec2 = Vec2(9, 8)\n"
        "    b: Vec2 = Vec2(3, 2)\n"
        "    c: Vec2 = a / b\n"
        "    return c.x * 100 + c.y\n"
    )
    assert _run(source) == 304


def test_neg_overload_uses_unary_minus():
    source = (
        "class Vec1:\n"
        "    x: int\n"
        "    def __init__(self, x: int):\n"
        "        self.x = x\n"
        "\n"
        "impl Neg for Vec1:\n"
        "    def neg(ref self) -> Vec1:\n"
        "        return Vec1(0 - self.x)\n"
        "\n"
        "def main() -> int:\n"
        "    a: Vec1 = Vec1(7)\n"
        "    b: Vec1 = -a\n"
        "    return b.x\n"
    )
    assert _run(source) == -7


_MONEY = (
    "class Money:\n"
    "    cents: int\n"
    "    def __init__(self, cents: int):\n"
    "        self.cents = cents\n"
    "\n"
    "impl Ord for Money:\n"
    "    def cmp(ref self, ref other: Money) -> int:\n"
    "        return self.cents - other.cents\n"
    "\n"
)


@pytest.mark.parametrize(
    ("comparison", "expected"),
    [
        ("a < b", 1),
        ("a > b", 0),
        ("a <= b", 1),
        ("a >= b", 0),
        ("a == b", 0),
        ("a != b", 1),
    ],
)
def test_ord_overload_drives_every_comparison(comparison, expected):
    source = _MONEY + (
        "def main() -> int:\n"
        "    a: Money = Money(5)\n"
        "    b: Money = Money(9)\n"
        f"    if {comparison}:\n"
        "        return 1\n"
        "    return 0\n"
    )
    assert _run(source) == expected


def test_index_overload():
    source = (
        "class Bag:\n"
        "    items: list[int]\n"
        "    def __init__(self, items: list[int]):\n"
        "        self.items = items\n"
        "\n"
        "impl Index for Bag:\n"
        "    def index(ref self, i: int) -> int:\n"
        "        return self.items[i]\n"
        "\n"
        "def main() -> int:\n"
        "    b: Bag = Bag([4, 5, 6])\n"
        "    return b[1]\n"
    )
    assert _run(source) == 5


def test_missing_impl_names_the_trait_to_add():
    source = (
        "class P:\n"
        "    v: int\n"
        "    def __init__(self, v: int):\n"
        "        self.v = v\n"
        "\n"
        "def main() -> int:\n"
        "    a: P = P(1)\n"
        "    b: P = P(2)\n"
        "    c: P = a + b\n"
        "    return 0\n"
    )
    with pytest.raises(MagicTypeError, match=r"impl Add for P"):
        compile_source(source)


def test_overload_leaves_numeric_operators_untouched():
    source = (
        _with_impl("Add", "add", "Vec2(self.x + other.x, self.y + other.y)")
        + "def main() -> int:\n"
        "    return 2 + 3 * 4\n"
    )
    assert _run(source) == 14


def test_ord_impl_must_return_an_integer_ordering():
    source = (
        "class Bad:\n"
        "    v: int\n"
        "    def __init__(self, v: int):\n"
        "        self.v = v\n"
        "\n"
        "impl Ord for Bad:\n"
        "    def cmp(ref self, ref other: Bad) -> float64:\n"
        "        return 0.0\n"
        "\n"
        "def main() -> int:\n"
        "    a: Bad = Bad(1)\n"
        "    b: Bad = Bad(2)\n"
        "    if a < b:\n"
        "        return 1\n"
        "    return 0\n"
    )
    with pytest.raises(MagicTypeError, match="integer ordering"):
        compile_source(source)
