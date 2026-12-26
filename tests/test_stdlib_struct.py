"""Tests for stdlib struct.magic."""

from magic.compile import compile_file
from magic.jit_runner import run_jit


def _jit(tmp_path, source: str) -> int:
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    return run_jit(compile_file(main_mod), "main")


def test_struct_i32_le_roundtrip(tmp_path):
    source = (
        "import struct\n\n"
        "def main():\n"
        "    packed: list[byte] = struct.pack_i32_le(16909060)\n"
        "    if len(packed) != 4:\n"
        "        return 0\n"
        "    if int32(packed[0]) != 4:\n"
        "        return 0\n"
        "    if int32(packed[1]) != 3:\n"
        "        return 0\n"
        "    if int32(packed[2]) != 2:\n"
        "        return 0\n"
        "    if int32(packed[3]) != 1:\n"
        "        return 0\n"
        "    n: int = struct.unpack_i32_le(packed)\n"
        "    if n != 16909060:\n"
        "        return 0\n"
        "    via_fmt: list[byte] = struct.pack(\"i\", n)\n"
        "    n2: int = struct.unpack_i32(\"i\", via_fmt)\n"
        "    if n2 != n:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_struct_endian_prefixes(tmp_path):
    source = (
        "import struct\n\n"
        "def main():\n"
        "    le: list[byte] = struct.pack(\"<i\", 16909060)\n"
        "    be: list[byte] = struct.pack(\">i\", 16909060)\n"
        "    net: list[byte] = struct.pack(\"!i\", 16909060)\n"
        "    if int32(le[0]) != 4:\n"
        "        return 0\n"
        "    if int32(be[0]) != 1:\n"
        "        return 0\n"
        "    if int32(net[0]) != 1:\n"
        "        return 0\n"
        "    if int32(be[3]) != 4:\n"
        "        return 0\n"
        "    if struct.unpack_i32(\">i\", be) != 16909060:\n"
        "        return 0\n"
        "    if struct.unpack_i32(\"<i\", le) != 16909060:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_struct_signed_and_unsigned_widths(tmp_path):
    source = (
        "import struct\n\n"
        "def main():\n"
        "    signed: list[byte] = struct.pack(\"b\", 0 - 56)\n"
        "    if len(signed) != 1:\n"
        "        return 0\n"
        "    if int32(signed[0]) != 200:\n"
        "        return 0\n"
        "    if struct.unpack_i32(\"b\", signed) != 0 - 56:\n"
        "        return 0\n"
        "    if struct.unpack_i32(\"B\", signed) != 200:\n"
        "        return 0\n"
        "    h: list[byte] = struct.pack(\">h\", 0 - 2)\n"
        "    if int32(h[0]) != 255:\n"
        "        return 0\n"
        "    if struct.unpack_i32(\">h\", h) != 0 - 2:\n"
        "        return 0\n"
        "    if struct.unpack_i32(\">H\", h) != 65534:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_struct_calcsize_and_multi_field(tmp_path):
    source = (
        "import struct\n\n"
        "def main():\n"
        "    if struct.calcsize(\"<bhiq\") != 15:\n"
        "        return 0\n"
        "    if struct.calcsize(\">xxd\") != 10:\n"
        "        return 0\n"
        "    values: list[int64] = [int64(1), int64(258), int64(70000)]\n"
        "    packed: list[byte] = struct.pack_ints(\"<bhi\", values)\n"
        "    if len(packed) != 7:\n"
        "        return 0\n"
        "    back: list[int64] = struct.unpack_ints(\"<bhi\", packed)\n"
        "    if len(back) != 3:\n"
        "        return 0\n"
        "    if back[0] != int64(1):\n"
        "        return 0\n"
        "    if back[1] != int64(258):\n"
        "        return 0\n"
        "    if back[2] != int64(70000):\n"
        "        return 0\n"
        "    bevals: list[int64] = [int64(0) - int64(3), int64(1000000)]\n"
        "    bepacked: list[byte] = struct.pack_ints(\">qi\", bevals)\n"
        "    if len(bepacked) != 12:\n"
        "        return 0\n"
        "    beback: list[int64] = struct.unpack_ints(\">qi\", bepacked)\n"
        "    if beback[0] != int64(0) - int64(3):\n"
        "        return 0\n"
        "    if beback[1] != int64(1000000):\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_struct_float64_bit_layout_and_roundtrip(tmp_path):
    # 1.0 is 0x3FF0000000000000; little-endian that is 00 00 00 00 00 00 F0 3F.
    source = (
        "import struct\n\n"
        "def main():\n"
        "    one: list[byte] = struct.pack_f64(float64(1.0))\n"
        "    if len(one) != 8:\n"
        "        return 0\n"
        "    if int32(one[7]) != 63:\n"
        "        return 0\n"
        "    if int32(one[6]) != 240:\n"
        "        return 0\n"
        "    if int32(one[0]) != 0:\n"
        "        return 0\n"
        "    if struct.unpack_f64(one) != float64(1.0):\n"
        "        return 0\n"
        "    neg: list[byte] = struct.pack_f64(float64(0.0) - float64(2.5))\n"
        "    if int32(neg[7]) != 192:\n"
        "        return 0\n"
        "    if struct.unpack_f64(neg) != float64(0.0) - float64(2.5):\n"
        "        return 0\n"
        "    zero: list[byte] = struct.pack_f64(float64(0.0))\n"
        "    if struct.unpack_f64(zero) != float64(0.0):\n"
        "        return 0\n"
        "    tiny: list[byte] = struct.pack_f64(float64(0.1))\n"
        "    if struct.unpack_f64(tiny) != float64(0.1):\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_struct_float32_roundtrip_and_big_endian(tmp_path):
    # 1.0f is 0x3F800000.
    source = (
        "import struct\n\n"
        "def main():\n"
        "    one: list[byte] = struct.pack_f32(float64(1.0))\n"
        "    if len(one) != 4:\n"
        "        return 0\n"
        "    if int32(one[3]) != 63:\n"
        "        return 0\n"
        "    if int32(one[2]) != 128:\n"
        "        return 0\n"
        "    if struct.unpack_f32(one) != float64(1.0):\n"
        "        return 0\n"
        "    be: list[byte] = struct.pack_float(\">d\", float64(2.5))\n"
        "    if int32(be[0]) != 64:\n"
        "        return 0\n"
        "    if struct.unpack_float(\">d\", be) != float64(2.5):\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_struct_mixed_record_via_append(tmp_path):
    # A record mixing ints and floats is built incrementally, then read back
    # with unpack_ints for the integers and unpack_float_at for the floats.
    source = (
        "import struct\n\n"
        "def main():\n"
        "    buf: list[byte] = []\n"
        "    _: int = struct.append_int(buf, \">i\", int64(7))\n"
        "    _: int = struct.append_float(buf, \">d\", float64(1.5))\n"
        "    _: int = struct.append_float(buf, \">f\", float64(0.0) - float64(0.25))\n"
        "    if len(buf) != 16:\n"
        "        return 0\n"
        "    if struct.calcsize(\">idf\") != 16:\n"
        "        return 0\n"
        "    ints: list[int64] = struct.unpack_ints(\">idf\", buf)\n"
        "    if len(ints) != 1:\n"
        "        return 0\n"
        "    if ints[0] != int64(7):\n"
        "        return 0\n"
        "    if struct.unpack_float_at(\">idf\", buf, 0) != float64(1.5):\n"
        "        return 0\n"
        "    if struct.unpack_float_at(\">idf\", buf, 1) != float64(0.0) - float64(0.25):\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_struct_i64_le_roundtrip(tmp_path):
    source = (
        "import struct\n\n"
        "def main():\n"
        "    v: int64 = int64(305419896)\n"
        "    packed: list[byte] = struct.pack_i64_le(v)\n"
        "    if len(packed) != 8:\n"
        "        return 0\n"
        "    back: int64 = struct.unpack_i64_le(packed)\n"
        "    if back != v:\n"
        "        return 0\n"
        "    via_fmt: list[byte] = struct.pack(\"q\", int32(305419896))\n"
        "    back2: int64 = struct.unpack_i64(\"q\", via_fmt)\n"
        "    if back2 != v:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1
