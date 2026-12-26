"""Tests for Magic numeric types, conversions, strict typing, and list encoding."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from magic.build import build_executable
from magic.compile import compile_source
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit

HAS_GCC = shutil.which("gcc") is not None


def _jit(source: str, func: str = "main", *args: int) -> int:
    return run_jit(compile_source(source), func, *args)


def _ir(source: str) -> str:
    return compile_source(source)


# ---------------------------------------------------------------------------
# Literals and declarations
# ---------------------------------------------------------------------------


def test_int_literal_defaults_to_int32():
    assert _jit("def main():\n    return 42\n") == 42


def test_float_literal_defaults_to_float64():
    source = (
        "def main():\n"
        "    x: float64 = 3.5\n"
        "    return int32(x)\n"
    )
    assert _jit(source) == 3


def test_bool_literals():
    source = (
        "def main():\n"
        "    t: bool = true\n"
        "    f: bool = false\n"
        "    if t:\n"
        "        if f:\n"
        "            return 0\n"
        "        return 1\n"
        "    return 0\n"
    )
    assert _jit(source) == 1


def test_numeric_type_declarations_compile():
    source = (
        "def main() -> int:\n"
        "    a: int8 = int8(1)\n"
        "    b: int16 = int16(2)\n"
        "    c: int32 = 3\n"
        "    d: int64 = int64(4)\n"
        "    e: uint8 = uint8(5)\n"
        "    f: uint16 = uint16(6)\n"
        "    g: uint32 = uint32(7)\n"
        "    h: uint64 = uint64(8)\n"
        "    i: float32 = float32(1.5)\n"
        "    j: float64 = 2.5\n"
        "    k: char = char(65)\n"
        "    l: byte = byte(66)\n"
        "    return int32(a) + int32(b) + c + int32(d) + int32(e) + int32(f) + int32(g) + int32(h) + int32(i) + int32(j) + int32(k) + int32(l)\n"
    )
    # 1+2+3+4+5+6+7+8+1+2+65+66 = 170
    assert _jit(source) == 170


# ---------------------------------------------------------------------------
# Arithmetic (+ - * /)
# ---------------------------------------------------------------------------

INTEGER_ARITH_CASES = [
    ("int8", "int8(12)", "int8(5)", 17, 7, 60, 2),
    ("int16", "int16(12)", "int16(5)", 17, 7, 60, 2),
    ("int32", "12", "5", 17, 7, 60, 2),
    ("int64", "int64(12)", "int64(5)", 17, 7, 60, 2),
    ("uint8", "uint8(12)", "uint8(5)", 17, 7, 60, 2),
    ("uint16", "uint16(12)", "uint16(5)", 17, 7, 60, 2),
    ("uint32", "uint32(12)", "uint32(5)", 17, 7, 60, 2),
    ("uint64", "uint64(12)", "uint64(5)", 17, 7, 60, 2),
]


@pytest.mark.parametrize(
    "type_name,left,right,add,sub,mul,div",
    INTEGER_ARITH_CASES,
    ids=[case[0] for case in INTEGER_ARITH_CASES],
)
def test_integer_arithmetic(type_name, left, right, add, sub, mul, div):
    source = (
        f"def main() -> int:\n"
        f"    a: {type_name} = {left}\n"
        f"    b: {type_name} = {right}\n"
        f"    return int32(a + b) + int32(a - b) + int32(a * b) + int32(a / b)\n"
    )
    assert _jit(source) == add + sub + mul + div


FLOAT_ARITH_CASES = [
    ("float32", "float32(6.0)", "float32(2.0)", 8, 4, 12, 3),
    ("float64", "6.0", "2.0", 8, 4, 12, 3),
]


@pytest.mark.parametrize(
    "type_name,left,right,add,sub,mul,div",
    FLOAT_ARITH_CASES,
    ids=[case[0] for case in FLOAT_ARITH_CASES],
)
def test_float_arithmetic(type_name, left, right, add, sub, mul, div):
    source = (
        f"def main() -> int:\n"
        f"    a: {type_name} = {left}\n"
        f"    b: {type_name} = {right}\n"
        f"    return int32(a + b) + int32(a - b) + int32(a * b) + int32(a / b)\n"
    )
    assert _jit(source) == add + sub + mul + div


def test_signed_integer_division_truncates_toward_zero():
    source = (
        "def main() -> int:\n"
        "    a: int32 = -7\n"
        "    b: int32 = 2\n"
        "    return a / b\n"
    )
    assert _jit(source) == -3


def test_unsigned_integer_division():
    source = (
        "def main() -> int:\n"
        "    a: uint32 = uint32(100)\n"
        "    b: uint32 = uint32(3)\n"
        "    return int32(a / b)\n"
    )
    assert _jit(source) == 33


def test_signed_vs_unsigned_compare_same_bit_pattern():
    """uint8(200) > uint8(100) but int8(-56) < int8(100) for the same 200 byte."""
    source = (
        "def main() -> int:\n"
        "    u: uint8 = uint8(200)\n"
        "    s: int8 = int8(200)\n"
        "    score: int32 = 0\n"
        "    if u > uint8(100):\n"
        "        score = score + 10\n"
        "    if s < int8(100):\n"
        "        score = score + 1\n"
        "    return score\n"
    )
    assert _jit(source) == 11


def test_integer_division_by_zero_raises():
    source = (
        "def main() -> int:\n"
        "    try:\n"
        "        x: int32 = 10 / 0\n"
        "        return x\n"
        "    except:\n"
        "        return 99\n"
    )
    assert _jit(source) == 99


def test_uint_division_by_zero_raises():
    source = (
        "def main() -> int:\n"
        "    try:\n"
        "        x: uint32 = uint32(10) / uint32(0)\n"
        "        return int32(x)\n"
        "    except:\n"
        "        return 88\n"
    )
    assert _jit(source) == 88


def test_float_division_by_zero_does_not_raise():
    source = (
        "def main() -> int:\n"
        "    x: float64 = 1.0 / 0.0\n"
        "    if x > 0.0:\n"
        "        return 1\n"
        "    return 0\n"
    )
    assert _jit(source) == 1


# ---------------------------------------------------------------------------
# Comparisons and control flow
# ---------------------------------------------------------------------------


def test_numeric_comparisons_produce_bool_for_if():
    source = (
        "def main() -> int:\n"
        "    a: int32 = 5\n"
        "    b: int32 = 3\n"
        "    score: int32 = 0\n"
        "    if a == b:\n"
        "        score = score + 1\n"
        "    if a != b:\n"
        "        score = score + 2\n"
        "    if a > b:\n"
        "        score = score + 4\n"
        "    if a >= b:\n"
        "        score = score + 8\n"
        "    if a < b:\n"
        "        score = score + 16\n"
        "    if a <= b:\n"
        "        score = score + 32\n"
        "    return score\n"
    )
    # != (2) + > (4) + >= (8) = 14
    assert _jit(source) == 14


def test_bool_comparisons_in_while():
    source = (
        "def main() -> int:\n"
        "    n: int32 = 3\n"
        "    i: int32 = 0\n"
        "    s: int32 = 0\n"
        "    while i < n:\n"
        "        done: bool = i == n - 1\n"
        "        if done:\n"
        "            s = s + 100\n"
        "        else:\n"
        "            s = s + i\n"
        "        i = i + 1\n"
        "    return s\n"
    )
    # 0 + 1 + 100 = 101
    assert _jit(source) == 101


def test_uint_comparison_ordering():
    source = (
        "def main() -> int:\n"
        "    a: uint16 = uint16(65535)\n"
        "    b: uint16 = uint16(1)\n"
        "    if a > b:\n"
        "        return 1\n"
        "    return 0\n"
    )
    assert _jit(source) == 1


# ---------------------------------------------------------------------------
# print format selection (IR + optional AOT stdout)
# ---------------------------------------------------------------------------

PRINT_FMT_CASES = [
    ("int32", "42", "magic_print_fmt"),
    ("uint32", "uint32(42)", "magic_print_uint_fmt"),
    ("int64", "int64(42)", "magic_print_i64_fmt"),
    ("uint64", "uint64(42)", "magic_print_uint64_fmt"),
    ("float64", "3.25", "magic_print_float_fmt"),
    ("float32", "float32(3.25)", "magic_print_float_fmt"),
    ("bool", "true", "magic_print_fmt"),
]


@pytest.mark.parametrize(
    "type_name,value,fmt_global",
    PRINT_FMT_CASES,
    ids=[case[0] for case in PRINT_FMT_CASES],
)
def test_print_selects_format_global(type_name, value, fmt_global):
    source = (
        f"def main() -> int:\n"
        f"    x: {type_name} = {value}\n"
        f"    print(x)\n"
        f"    return 0\n"
    )
    ir_text = _ir(source)
    assert fmt_global in ir_text


@pytest.mark.skipif(not HAS_GCC, reason="gcc not available on PATH")
def test_print_int_and_uint_stdout(tmp_path: Path):
    source_text = (
        "def main():\n"
        "    print(uint32(7))\n"
        "    print(int64(1000000000))\n"
        "    return 0\n"
    )
    ir_text = compile_source(source_text, emit_executable=True)
    out_exe = tmp_path / "print_num.exe" if sys.platform == "win32" else tmp_path / "print_num"
    build_executable(ir_text, out_exe, static=False)
    completed = subprocess.run([str(out_exe)], capture_output=True, text=True, check=False)
    assert completed.returncode == 0
    lines = completed.stdout.strip().splitlines()
    assert lines[0] == "7"
    assert lines[1] == "1000000000"


# ---------------------------------------------------------------------------
# Conversion functions
# ---------------------------------------------------------------------------

CAST_ROUND_TRIP_CASES = [
    ("int32", "int64", "1000"),
    ("int8", "int32", "int8(42)"),
    ("uint8", "uint32", "uint8(200)"),
    ("int32", "float64", "17"),
    ("float64", "int32", "99.0"),
    ("float32", "float64", "float32(2.5)"),
    ("float64", "float32", "4.75"),
]


CAST_EXPECTED = {
    "1000": 1000,
    "int8(42)": 42,
    "uint8(200)": 200,
    "17": 17,
    "99.0": 99,
    "float32(2.5)": 2,
    "4.75": 4,
}


@pytest.mark.parametrize(
    "from_ty,to_ty,value",
    CAST_ROUND_TRIP_CASES,
    ids=[f"{a}->{b}" for a, b, _ in CAST_ROUND_TRIP_CASES],
)
def test_cast_round_trip(from_ty, to_ty, value):
    source = (
        f"def main() -> int:\n"
        f"    x: {from_ty} = {value}\n"
        f"    y: {to_ty} = {to_ty}(x)\n"
        f"    z: {from_ty} = {from_ty}(y)\n"
        f"    return int32(z)\n"
    )
    expected = CAST_EXPECTED[value]
    if "float" in from_ty or "float" in to_ty:
        result = _jit(source)
        assert abs(result - expected) <= 1
    else:
        assert _jit(source) == expected


def test_bool_cast_from_int_and_back():
    source = (
        "def main() -> int:\n"
        "    x: int32 = 0\n"
        "    b: bool = bool(x)\n"
        "    if b:\n"
        "        return 1\n"
        "    y: int32 = 5\n"
        "    b2: bool = bool(y)\n"
        "    if b2:\n"
        "        return int32(b2) + 10\n"
        "    return 0\n"
    )
    assert _jit(source) == 11


def test_char_byte_cast_round_trip():
    source = (
        "def main() -> int:\n"
        "    c: char = char(65)\n"
        "    b: byte = byte(c)\n"
        "    return int32(char(b))\n"
    )
    assert _jit(source) == 65


def test_signed_to_unsigned_zext():
    source = (
        "def main() -> int:\n"
        "    s: int8 = int8(-1)\n"
        "    u: uint32 = uint32(s)\n"
        "    return int32(u)\n"
    )
    # int8(-1) zext to uint32 => 4294967295; returned via i32 ABI as -1
    assert _jit(source) == -1


def test_unsigned_to_signed_trunc():
    source = (
        "def main() -> int:\n"
        "    u: uint8 = uint8(255)\n"
        "    s: int8 = int8(u)\n"
        "    return int32(s)\n"
    )
    assert _jit(source) == -1


def test_int64_large_value_via_cast():
    source = (
        "def main() -> int:\n"
        "    x: int64 = int64(1000000000)\n"
        "    y: int64 = x + int64(1)\n"
        "    return int32(y - int64(1000000000))\n"
    )
    assert _jit(source) == 1


# ---------------------------------------------------------------------------
# list[T] encode/decode
# ---------------------------------------------------------------------------

LIST_CASES = [
    ("int64", "int64(10)", "int64(20)", "int64(5)", 15),
    ("uint32", "uint32(100)", "uint32(200)", "uint32(50)", 150),
    ("float64", "1.5", "2.5", "0.5", 2),
    ("float32", "float32(1.0)", "float32(2.0)", "float32(3.0)", 4),
    ("int8", "int8(1)", "int8(2)", "int8(3)", 4),
    ("uint8", "uint8(10)", "uint8(20)", "uint8(30)", 40),
]


@pytest.mark.parametrize(
    "elem_ty,a,b,c,expected",
    LIST_CASES,
    ids=[case[0] for case in LIST_CASES],
)
def test_list_store_load_roundtrip(elem_ty, a, b, c, expected):
    source = (
        f"def main() -> int:\n"
        f"    xs: list[{elem_ty}] = [{a}, {b}]\n"
        f"    xs[1] = {c}\n"
        f"    return int32(xs[0] + xs[1])\n"
    )
    assert _jit(source) == expected


def test_list_int32_default_still_works():
    source = (
        "def main():\n"
        "    xs: list[int] = [1, 2, 3]\n"
        "    return xs[0] + xs[1] + xs[2]\n"
    )
    assert _jit(source) == 6


# ---------------------------------------------------------------------------
# Strict type errors
# ---------------------------------------------------------------------------


STRICT_ERROR_SOURCES = [
    ("mixed int32 + int64", "def main():\n    return int32(1) + int64(2)\n"),
    ("mixed int + float64", "def main():\n    return 1 + 3.14\n"),
    ("mixed compare int32 vs uint32", "def main():\n    return int32(1) == uint32(1)\n"),
    ("mixed compare int8 vs uint8", "def main():\n    x: int8 = int8(1)\n    y: uint8 = uint8(1)\n    return x == y\n"),
    ("float32 + int32", "def main():\n    return float32(1.0) + 1\n"),
]


@pytest.mark.parametrize(
    "label,source",
    STRICT_ERROR_SOURCES,
    ids=[case[0] for case in STRICT_ERROR_SOURCES],
)
def test_strict_type_mismatch_errors(label, source):
    with pytest.raises(MagicTypeError):
        compile_source(source)


def test_cast_required_for_cross_type_add():
    source = (
        "def main() -> int:\n"
        "    a: int32 = 10\n"
        "    b: int64 = int64(20)\n"
        "    return int32(a) + int32(b)\n"
    )
    assert _jit(source) == 30
