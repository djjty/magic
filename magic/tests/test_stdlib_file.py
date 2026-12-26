"""Tests for stdlib file.magic."""

from magic.compile import compile_file
from magic.jit_runner import run_jit


def _jit(tmp_path, source: str) -> int:
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    return run_jit(compile_file(main_mod), "main")


def test_file_write_read_close(tmp_path):
    path_lit = str(tmp_path / "hello.txt").replace("\\", "\\\\")
    source = (
        "import file\n"
        "import str\n\n"
        "def main():\n"
        f'    f: file.File = file.open("{path_lit}", "wb")\n'
        "    _: int = file.write(f, \"hello\")\n"
        "    _: int = file.close(f)\n"
        f'    r: file.File = file.open("{path_lit}", "rb")\n'
        "    body: str = file.read_all(r)\n"
        "    _: int = file.close(r)\n"
        "    return str.eq(body, \"hello\")\n"
    )
    assert _jit(tmp_path, source) == 1


def test_file_read_line(tmp_path):
    path_lit = str(tmp_path / "lines.txt").replace("\\", "\\\\")
    source = (
        "import file\n"
        "import str\n\n"
        "def main():\n"
        f'    f: file.File = file.open("{path_lit}", "wb")\n'
        "    _: int = file.write(f, \"a\\nb\\n\")\n"
        "    _: int = file.close(f)\n"
        f'    r: file.File = file.open("{path_lit}", "rb")\n'
        "    l1: str = file.read_line(r)\n"
        "    l2: str = file.read_line(r)\n"
        "    _: int = file.close(r)\n"
        "    ok: int = str.eq(l1, \"a\")\n"
        "    ok = ok + str.eq(l2, \"b\")\n"
        "    return ok\n"
    )
    assert _jit(tmp_path, source) == 2


def test_file_read_write_bytes(tmp_path):
    path_lit = str(tmp_path / "bytes.bin").replace("\\", "\\\\")
    source = (
        "import file\n\n"
        "def main():\n"
        f'    f: file.File = file.open("{path_lit}", "wb")\n'
        "    data: list[byte] = [byte(1), byte(2), byte(3)]\n"
        "    _: int = file.write_bytes(f, data)\n"
        "    _: int = file.close(f)\n"
        f'    r: file.File = file.open("{path_lit}", "rb")\n'
        "    got: list[byte] = file.read_bytes(r)\n"
        "    _: int = file.close(r)\n"
        "    if len(got) != 3:\n"
        "        return 0\n"
        "    if int32(got[0]) != 1:\n"
        "        return 0\n"
        "    if int32(got[2]) != 3:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_file_read_line_streams_and_reports_eof(tmp_path):
    # read_line used to slurp the whole file into a buffer on the first call;
    # it now consumes exactly one line, so the stream position advances with it.
    path_lit = str(tmp_path / "stream.txt").replace("\\", "\\\\")
    source = (
        "import file\n"
        "import str\n\n"
        "def main():\n"
        f'    f: file.File = file.open("{path_lit}", "wb")\n'
        "    _: int = file.write(f, \"alpha\\nbeta\\n\\ngamma\")\n"
        "    _: int = file.close(f)\n"
        f'    r: file.File = file.open("{path_lit}", "rb")\n'
        "    l1: str = file.read_line(r)\n"
        "    pos: int64 = file.tell(r)\n"
        "    l2: str = file.read_line(r)\n"
        "    l3: str = file.read_line(r)\n"
        "    l4: str = file.read_line(r)\n"
        "    ok: int = 0\n"
        "    if str.eq(l1, \"alpha\") == 1:\n"
        "        ok = ok + 1\n"
        "    if pos == int64(6):\n"
        "        ok = ok + 1\n"
        "    if str.eq(l2, \"beta\") == 1:\n"
        "        ok = ok + 1\n"
        "    if str.eq(l3, \"\") == 1:\n"
        "        ok = ok + 1\n"
        "    if str.eq(l4, \"gamma\") == 1:\n"
        "        ok = ok + 1\n"
        "    if file.at_eof(r):\n"
        "        ok = ok + 1\n"
        "    tail: str = file.read_line(r)\n"
        "    if str.eq(tail, \"\") == 1:\n"
        "        ok = ok + 1\n"
        "    _: int = file.close(r)\n"
        "    return ok\n"
    )
    assert _jit(tmp_path, source) == 7


def test_file_read_lines_and_crlf(tmp_path):
    path_lit = str(tmp_path / "crlf.txt").replace("\\", "\\\\")
    source = (
        "import file\n"
        "import str\n\n"
        "def main():\n"
        f'    f: file.File = file.open("{path_lit}", "wb")\n'
        # Magic string literals have no \\r escape, so write CR by code.
        "    _: int = file.write(f, \"one\")\n"
        "    _: int = file.write_byte(f, 13)\n"
        "    _: int = file.write_byte(f, 10)\n"
        "    _: int = file.write(f, \"two\")\n"
        "    _: int = file.write_byte(f, 13)\n"
        "    _: int = file.write_byte(f, 10)\n"
        "    _: int = file.close(f)\n"
        f'    r: file.File = file.open("{path_lit}", "rb")\n'
        "    lines: list[str] = file.read_lines(r)\n"
        "    _: int = file.close(r)\n"
        "    if len(lines) != 2:\n"
        "        return 0\n"
        "    if str.eq(lines[0], \"one\") == 0:\n"
        "        return 0\n"
        "    if str.eq(lines[1], \"two\") == 0:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_file_bytes_roundtrip_preserves_nul(tmp_path):
    # The old str-based path truncated at the first 0 byte in both directions.
    path_lit = str(tmp_path / "nul.bin").replace("\\", "\\\\")
    source = (
        "import file\n\n"
        "def main():\n"
        f'    f: file.File = file.open("{path_lit}", "wb")\n'
        "    data: list[byte] = [byte(7), byte(0), byte(9), byte(255)]\n"
        "    n: int = file.write_bytes(f, data)\n"
        "    _: int = file.close(f)\n"
        "    if n != 4:\n"
        "        return 0\n"
        f'    r: file.File = file.open("{path_lit}", "rb")\n'
        "    got: list[byte] = file.read_bytes(r)\n"
        "    _: int = file.close(r)\n"
        "    if len(got) != 4:\n"
        "        return 0\n"
        "    if int32(got[0]) != 7:\n"
        "        return 0\n"
        "    if int32(got[1]) != 0:\n"
        "        return 0\n"
        "    if int32(got[2]) != 9:\n"
        "        return 0\n"
        "    if int32(got[3]) != 255:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_file_seek_tell_and_flush(tmp_path):
    path_lit = str(tmp_path / "seek.bin").replace("\\", "\\\\")
    source = (
        "import file\n\n"
        "def main():\n"
        f'    f: file.File = file.open("{path_lit}", "wb")\n'
        "    _: int = file.write(f, \"0123456789\")\n"
        "    if file.flush(f) != 0:\n"
        "        return 0\n"
        "    _: int = file.close(f)\n"
        f'    r: file.File = file.open("{path_lit}", "rb")\n'
        "    if file.seek_start(r, int64(4)) != 0:\n"
        "        return 0\n"
        "    if file.tell(r) != int64(4):\n"
        "        return 0\n"
        "    if file.read_byte(r) != 52:\n"
        "        return 0\n"
        "    if file.seek_current(r, int64(2)) != 0:\n"
        "        return 0\n"
        "    if file.read_byte(r) != 55:\n"
        "        return 0\n"
        "    if file.seek_end(r, int64(0)) != 0:\n"
        "        return 0\n"
        "    if file.tell(r) != int64(10):\n"
        "        return 0\n"
        "    if file.at_eof(r) == false:\n"
        "        return 0\n"
        "    if file.rewind(r) != 0:\n"
        "        return 0\n"
        "    if file.read_byte(r) != 48:\n"
        "        return 0\n"
        "    some: list[byte] = file.read_bytes_upto(r, 3)\n"
        "    if len(some) != 3:\n"
        "        return 0\n"
        "    _: int = file.close(r)\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_file_drop_closes_handle(tmp_path):
    path_lit = str(tmp_path / "drop.txt").replace("\\", "\\\\")
    source = (
        "import file\n\n"
        "def main():\n"
        f'    f: file.File = file.open("{path_lit}", "wb")\n'
        "    _: int = file.write(f, \"x\")\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1
    reopen = (
        "import file\n\n"
        "def main():\n"
        f'    f: file.File = file.open("{path_lit}", "ab\")\n'
        "    if f.handle == int64(0):\n"
        "        return 0\n"
        "    _: int = file.close(f)\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, reopen) == 1
