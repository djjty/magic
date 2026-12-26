"""RFC 004: extern fn ABI validation."""

import pytest

from magic.compile import compile_source
from magic.errors import MagicCompileError


def test_extern_accepts_scalars():
    source = (
        "extern fn add(a: int, b: int) -> int\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    ir = compile_source(source)
    assert "declare" in ir and "add" in ir


def test_extern_rejects_result_return():
    source = (
        "extern fn bad() -> Result[int, int]\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicCompileError, match="Option/Result"):
        compile_source(source)


def test_extern_rejects_str_param():
    source = (
        "extern fn bad(s: str) -> int\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicCompileError, match="C-representable"):
        compile_source(source)
