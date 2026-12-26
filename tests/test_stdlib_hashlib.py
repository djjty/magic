"""Tests for stdlib hashlib.magic."""

from magic.compile import compile_file
from magic.jit_runner import run_jit


def _jit(tmp_path, source: str) -> int:
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    return run_jit(compile_file(main_mod), "main")


def test_hashlib_md5_abc(tmp_path):
    source = (
        "import hashlib\n"
        "import str\n\n"
        "def main():\n"
        "    digest: str = hashlib.md5(\"abc\")\n"
        "    expected: str = \"900150983cd24fb0d6963f7d28e17f72\"\n"
        "    return str.eq(digest, expected)\n"
    )
    assert _jit(tmp_path, source) == 1


def test_hashlib_sha256_abc(tmp_path):
    source = (
        "import hashlib\n"
        "import str\n\n"
        "def main():\n"
        "    digest: str = hashlib.sha256(\"abc\")\n"
        "    expected: str = \"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad\"\n"
        "    return str.eq(digest, expected)\n"
    )
    assert _jit(tmp_path, source) == 1


def test_hashlib_bytes_input_matches_str_input(tmp_path):
    source = (
        "import hashlib\n"
        "import str\n\n"
        "def main():\n"
        "    data: list[byte] = [byte(97), byte(98), byte(99)]\n"
        "    ok: int = 0\n"
        "    if str.eq(hashlib.md5_bytes(data), \"900150983cd24fb0d6963f7d28e17f72\") == 1:\n"
        "        ok = ok + 1\n"
        "    expected: str = \"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad\"\n"
        "    if str.eq(hashlib.sha256_bytes(data), expected) == 1:\n"
        "        ok = ok + 1\n"
        "    empty: list[byte] = []\n"
        "    if str.eq(hashlib.md5_bytes(empty), \"d41d8cd98f00b204e9800998ecf8427e\") == 1:\n"
        "        ok = ok + 1\n"
        "    raw: list[byte] = hashlib.md5_raw(data)\n"
        "    if len(raw) == 16:\n"
        "        ok = ok + 1\n"
        "    if int32(raw[0]) == 144:\n"
        "        ok = ok + 1\n"
        "    if len(hashlib.sha256_raw(data)) == 32:\n"
        "        ok = ok + 1\n"
        "    return ok\n"
    )
    assert _jit(tmp_path, source) == 6


def test_hashlib_bytes_input_hashes_nul_bytes(tmp_path):
    # A str stops at the first 0 byte; the list[byte] path does not, so the two
    # digests must differ.
    source = (
        "import hashlib\n"
        "import str\n\n"
        "def main():\n"
        "    with_nul: list[byte] = [byte(97), byte(0), byte(98)]\n"
        "    just_a: list[byte] = [byte(97)]\n"
        "    full: str = hashlib.md5_bytes(with_nul)\n"
        "    short: str = hashlib.md5_bytes(just_a)\n"
        "    if str.eq(full, short) == 1:\n"
        "        return 0\n"
        "    if str.len(full) != 32:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_hashlib_streaming_hasher(tmp_path):
    source = (
        "import hashlib\n"
        "import str\n\n"
        "def main():\n"
        "    h: hashlib.Hasher = hashlib.new_md5()\n"
        "    if h.is_valid() == false:\n"
        "        return 0\n"
        "    _: int = h.update_str(\"a\")\n"
        "    _: int = h.update_byte(98)\n"
        "    tail: list[byte] = [byte(99)]\n"
        "    _: int = h.update_bytes(tail)\n"
        "    digest: str = hashlib.hexdigest(h)\n"
        "    if str.eq(digest, \"900150983cd24fb0d6963f7d28e17f72\") == 0:\n"
        "        return 0\n"
        "    again: str = hashlib.hexdigest(h)\n"
        "    if str.eq(again, digest) == 0:\n"
        "        return 0\n"
        "    raw: list[byte] = hashlib.digest(h)\n"
        "    if len(raw) != 16:\n"
        "        return 0\n"
        "    if h.free() != 1:\n"
        "        return 0\n"
        "    if h.is_valid():\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_hashlib_streaming_sha256(tmp_path):
    source = (
        "import hashlib\n"
        "import str\n\n"
        "def main():\n"
        "    h: hashlib.Hasher = hashlib.new_sha256()\n"
        "    _: int = h.update_str(\"abc\")\n"
        "    expected: str = \"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad\"\n"
        "    got: str = hashlib.hexdigest(h)\n"
        "    _: int = h.free()\n"
        "    return str.eq(got, expected)\n"
    )
    assert _jit(tmp_path, source) == 1


def test_hashlib_md5_empty(tmp_path):
    source = (
        "import hashlib\n"
        "import str\n\n"
        "def main():\n"
        "    digest: str = hashlib.md5(\"\")\n"
        "    expected: str = \"d41d8cd98f00b204e9800998ecf8427e\"\n"
        "    return str.eq(digest, expected)\n"
    )
    assert _jit(tmp_path, source) == 1
