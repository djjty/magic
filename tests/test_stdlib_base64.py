"""Tests for stdlib base64.magic."""

from magic.compile import compile_file
from magic.jit_runner import run_jit


def _jit(tmp_path, source: str) -> int:
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    return run_jit(compile_file(main_mod), "main")


def test_base64_encode_decode_str(tmp_path):
    source = (
        "import base64\n"
        "import str\n\n"
        "def main():\n"
        "    enc: str = base64.encode(\"Man\")\n"
        "    if str.eq(enc, \"TWFu\") == 0:\n"
        "        return 0\n"
        "    dec: list[byte] = base64.decode(enc)\n"
        "    if len(dec) != 3:\n"
        "        return 0\n"
        "    if int32(dec[0]) != 77:\n"
        "        return 0\n"
        "    if int32(dec[2]) != 110:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_base64_encode_bytes(tmp_path):
    source = (
        "import base64\n"
        "import str\n\n"
        "def main():\n"
        "    data: list[byte] = [byte(0), byte(1), byte(2)]\n"
        "    enc: str = base64.encode_bytes(data)\n"
        "    dec: list[byte] = base64.decode(enc)\n"
        "    if len(dec) != 3:\n"
        "        return 0\n"
        "    if int32(dec[1]) != 1:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1
