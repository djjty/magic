"""Tests for Phase 2 Group A stdlib modules: path, str, convert, math, url."""

import sys

import pytest

from magic.compile import compile_file
from magic.jit_runner import run_jit

WIN32 = sys.platform == "win32"


def _jit(source: str, func: str = "main") -> int:
    return run_jit(compile_file(source), func)


def _jit_from_tmp(tmp_path, source: str, func: str = "main") -> int:
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    return run_jit(compile_file(main_mod), func)


# ---------------------------------------------------------------------------
# str
# ---------------------------------------------------------------------------


def test_str_split_join(tmp_path):
    source = (
        "import str\n\n"
        "def main():\n"
        "    parts: list[str] = str.split(\"a,b,c\", \",\")\n"
        "    joined: str = str.join(parts, \"-\")\n"
        "    return str.eq(joined, \"a-b-c\")\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 1


def test_str_trim_and_case(tmp_path):
    source = (
        "import str\n\n"
        "def main():\n"
        "    t: str = str.trim(\"  Hi  \")\n"
        "    lo: str = str.to_lower(\"AbC\")\n"
        "    up: str = str.to_upper(\"AbC\")\n"
        "    ok: int = str.eq(t, \"Hi\")\n"
        "    ok = ok + str.eq(lo, \"abc\")\n"
        "    ok = ok + str.eq(up, \"ABC\")\n"
        "    return ok\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 3


def test_str_lstrip_rstrip(tmp_path):
    source = (
        "import str\n\n"
        "def main():\n"
        "    l: str = str.lstrip(\"  x\")\n"
        "    r: str = str.rstrip(\"x  \")\n"
        "    return str.eq(l, \"x\") + str.eq(r, \"x\")\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 2


def test_str_starts_ends_contains(tmp_path):
    source = (
        "import str\n\n"
        "def main():\n"
        "    s: str = \"hello world\"\n"
        "    a: int = 0\n"
        "    if str.starts_with(s, \"hello\"):\n"
        "        a = a + 1\n"
        "    if str.ends_with(s, \"world\"):\n"
        "        a = a + 1\n"
        "    if str.contains(s, \"lo wo\"):\n"
        "        a = a + 1\n"
        "    return a\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 3


def test_str_slice_replace_index(tmp_path):
    # index_of returns the START byte index of the match (it used to return
    # `start + len(needle) - 1`, which was a bug).
    source = (
        "import str\n\n"
        "def main():\n"
        "    sub: str = str.slice(\"abcdef\", 1, 4)\n"
        "    rep: str = str.replace(\"abaaba\", \"a\", \"z\")\n"
        "    idx: int = str.index_of(\"abcabc\", \"ca\")\n"
        "    ok: int = str.eq(sub, \"bcd\")\n"
        "    ok = ok + str.eq(rep, \"zbzzbz\")\n"
        "    ok = ok + idx\n"
        "    return ok\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 1 + 1 + 2


def test_str_index_of_start_index_and_misses(tmp_path):
    source = (
        "import str\n\n"
        "def main():\n"
        "    ok: int = 0\n"
        "    if str.index_of(\"hello\", \"h\") == 0:\n"
        "        ok = ok + 1\n"
        "    if str.index_of(\"hello\", \"llo\") == 2:\n"
        "        ok = ok + 1\n"
        "    if str.index_of(\"hello\", \"z\") == 0 - 1:\n"
        "        ok = ok + 1\n"
        "    if str.index_of(\"hello\", \"\") == 0:\n"
        "        ok = ok + 1\n"
        "    if str.index_of_from(\"abcabc\", \"abc\", 1) == 3:\n"
        "        ok = ok + 1\n"
        "    if str.last_index_of(\"abcabc\", \"abc\") == 3:\n"
        "        ok = ok + 1\n"
        "    return ok\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 6


def test_str_byte_vs_char_length(tmp_path):
    # "é" is two UTF-8 bytes, one codepoint.
    source = (
        "import str\n\n"
        "def main():\n"
        "    s: str = \"a\u00e9b\"\n"
        "    ok: int = 0\n"
        "    if str.len(s) == 4:\n"
        "        ok = ok + 1\n"
        "    if str.byte_len(s) == 4:\n"
        "        ok = ok + 1\n"
        "    if str.char_len(s) == 3:\n"
        "        ok = ok + 1\n"
        "    if str.char_code_at(s, 1) == 233:\n"
        "        ok = ok + 1\n"
        "    if str.eq(str.char_str_at(s, 1), \"\u00e9\") == 1:\n"
        "        ok = ok + 1\n"
        "    if str.byte_at(s, 0) == 97:\n"
        "        ok = ok + 1\n"
        "    return ok\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 6


def test_str_from_int64_and_float64(tmp_path):
    source = (
        "import str\n\n"
        "def main():\n"
        "    a: str = str.from_int64(int64(424242))\n"
        "    b: str = str.from_float64(float64(2.5))\n"
        "    return str.eq(a, \"424242\") + str.len(b)\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 1 + 3


def test_str_repeat_no_cap(tmp_path):
    source = (
        "import str\n\n"
        "def main():\n"
        "    rep: str = str.repeat(\"ab\", 3)\n"
        "    return str.len(rep)\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 6


# ---------------------------------------------------------------------------
# path
# ---------------------------------------------------------------------------


def test_path_join_basename_ext(tmp_path):
    source = (
        "import path\n"
        "import str\n\n"
        "def main():\n"
        "    p: str = path.join(\"C:\\\\foo\", \"bar\\\\baz.txt\")\n"
        "    base: str = path.basename(p)\n"
        "    ext: str = path.ext(p)\n"
        "    ok: int = str.eq(base, \"baz.txt\")\n"
        "    ok = ok + str.eq(ext, \".txt\")\n"
        "    return ok\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 2


def test_path_dirname_and_is_abs(tmp_path):
    source = (
        "import path\n\n"
        "def main():\n"
        "    d: str = path.dirname(\"C:\\\\a\\\\b\\\\c.txt\")\n"
        "    abs_ok: int = 0\n"
        "    if path.is_abs(\"C:\\\\x\"):\n"
        "        abs_ok = 1\n"
        "    rel_ok: int = 0\n"
        "    if path.is_abs(\"relative\"):\n"
        "        rel_ok = 1\n"
        "    return abs_ok + rel_ok\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 1


def test_path_norm(tmp_path):
    source = (
        "import path\n"
        "import str\n\n"
        "def main():\n"
        "    n: str = path.norm(\"C:\\\\a\\\\./b\\\\..//c\")\n"
        "    return str.eq(n, \"C:\\\\a\\\\c\")\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 1


def test_path_forward_slash_separators(tmp_path):
    source = (
        "import path\n"
        "import str\n\n"
        "def main():\n"
        "    p: str = path.join(\"/tmp\", \"out/data.csv\")\n"
        "    base: str = path.basename(p)\n"
        "    return str.eq(base, \"data.csv\")\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 1


# ---------------------------------------------------------------------------
# convert
# ---------------------------------------------------------------------------


def test_convert_int64_float64_bool_roundtrip(tmp_path):
    source = (
        "import convert\n"
        "import str\n\n"
        "def main():\n"
        "    s64: str = convert.int64_to_str(int64(1234567890))\n"
        "    n64: int64 = convert.str_to_int64(s64)\n"
        "    sf: str = convert.float64_to_str(float64(1.25))\n"
        "    xf: float64 = convert.str_to_float64(sf)\n"
        "    tb: str = convert.bool_to_str(true)\n"
        "    ok: int = 0\n"
        "    if n64 == int64(1234567890):\n"
        "        ok = ok + 1\n"
        "    if xf >= float64(1.2):\n"
        "        if xf <= float64(1.3):\n"
        "            ok = ok + 1\n"
        "    ok = ok + str.eq(tb, \"true\")\n"
        "    return ok\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 3


def test_convert_legacy_int_apis(tmp_path):
    source = (
        "import convert\n"
        "import str\n\n"
        "def main():\n"
        "    s: str = convert.int_to_str(65)\n"
        "    n: int = convert.str_to_int(\"65\")\n"
        "    ch: str = convert.chr(65)\n"
        "    code: int = convert.ord(ch)\n"
        "    return n + code + str.eq(s, \"65\")\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 65 + 65 + 1


# ---------------------------------------------------------------------------
# math
# ---------------------------------------------------------------------------


def test_math_float_trig_and_sqrt(tmp_path):
    source = (
        "import math\n\n"
        "def main():\n"
        "    zero: float64 = float64(0.0)\n"
        "    s: float64 = math.sin(zero)\n"
        "    c: float64 = math.cos(zero)\n"
        "    r: float64 = math.sqrt(float64(9.0))\n"
        "    ok: int = 0\n"
        "    if s <= float64(0.0001):\n"
        "        if s >= float64(-0.0001):\n"
        "            if c >= float64(0.9999):\n"
        "                if r >= float64(2.9999):\n"
        "                    if r <= float64(3.0001):\n"
        "                        ok = 1\n"
        "    return ok\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 1


def test_math_log_exp_floor_ceil_powf(tmp_path):
    source = (
        "import math\n\n"
        "def main():\n"
        "    l: float64 = math.log(math.e())\n"
        "    p: float64 = math.powf(float64(2.0), float64(3.0))\n"
        "    fl: float64 = math.floor(float64(2.9))\n"
        "    ce: float64 = math.ceil(float64(2.1))\n"
        "    ok: int = 0\n"
        "    if l >= float64(0.99):\n"
        "        if l <= float64(1.01):\n"
        "            if p >= float64(7.9999):\n"
        "                if p <= float64(8.0001):\n"
        "                    if fl == float64(2.0):\n"
        "                        if ce == float64(3.0):\n"
        "                            ok = 1\n"
        "    return ok\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 1


def test_math_pi_and_int64_helpers(tmp_path):
    source = (
        "import math\n\n"
        "def main():\n"
        "    p: float64 = math.pi()\n"
        "    g: int64 = math.gcd_int64(int64(48), int64(18))\n"
        "    a: int64 = math.abs64(int64(0) - int64(9))\n"
        "    ok: int = 0\n"
        "    if p >= float64(3.14):\n"
        "        if p <= float64(3.15):\n"
        "            if g == int64(6):\n"
        "                if a == int64(9):\n"
        "                    ok = 1\n"
        "    return ok\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 1


def test_math_legacy_int_apis(tmp_path):
    source = (
        "import math\n\n"
        "def main():\n"
        "    return math.is_even(4) + math.is_odd(4) + math.pow(2, 3)\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 1 + 0 + 8


# ---------------------------------------------------------------------------
# url
# ---------------------------------------------------------------------------


def test_math_libm_wrappers_compile(tmp_path):
    """Ensure math float wrappers emit libm calls even when JIT libm is unavailable."""
    source = (
        "import math\n\n"
        "def main():\n"
        "    _: float64 = math.sin(float64(0.0))\n"
        "    _: float64 = math.log10(float64(2.0))\n"
        "    return 1\n"
    )
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    ir_text = compile_file(main_mod)
    assert "math__sin" in ir_text
    assert "math__log10" in ir_text


def test_url_parse(tmp_path):
    source = (
        "import url\n"
        "import str\n\n"
        "def main():\n"
        "    parts = url.parse(\"http://Example.com:8080/a/b?x=1\")\n"
        "    ok: int = str.eq(parts.scheme, \"http\")\n"
        "    ok = ok + str.eq(parts.host, \"Example.com\")\n"
        "    ok = ok + str.eq(parts.path, \"/a/b\")\n"
        "    ok = ok + str.eq(parts.query, \"x=1\")\n"
        "    if parts.port == 8080:\n"
        "        ok = ok + 1\n"
        "    return ok\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 5


def test_url_encode_decode(tmp_path):
    source = (
        "import url\n"
        "import str\n\n"
        "def main():\n"
        "    enc: str = url.encode(\"a b+c\")\n"
        "    dec: str = url.decode(enc)\n"
        "    ok: int = str.eq(enc, \"a%20b%2Bc\")\n"
        "    ok = ok + str.eq(dec, \"a b+c\")\n"
        "    return ok\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 2


def test_url_default_port(tmp_path):
    source = (
        "import url\n\n"
        "def main():\n"
        "    parts = url.parse(\"https://secure.test/path\")\n"
        "    if parts.port == 443:\n"
        "        return 1\n"
        "    return 0\n"
    )
    assert _jit_from_tmp(tmp_path, source) == 1
