"""Tests for stdlib csv.magic."""

from magic.compile import compile_file
from magic.jit_runner import run_jit


def _jit(tmp_path, source: str) -> int:
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    return run_jit(compile_file(main_mod), "main")


def test_csv_read_write_rows(tmp_path):
    path_lit = str(tmp_path / "data.csv").replace("\\", "\\\\")
    source = (
        "import csv\n"
        "import str\n\n"
        "def main():\n"
        f'    _: int = csv.write_row("{path_lit}", [\"a\", \"b\"])\n'
        f'    _: int = csv.write_row("{path_lit}", [\"c\", \"d\"])\n'
        f'    rows: list[str] = csv.read_rows("{path_lit}")\n'
        "    if len(rows) != 2:\n"
        "        return 0\n"
        "    ok: int = str.eq(rows[0], \"a,b\")\n"
        "    ok = ok + str.eq(rows[1], \"c,d\")\n"
        "    return ok\n"
    )
    assert _jit(tmp_path, source) == 2


def test_csv_quotes_fields_that_need_it(tmp_path):
    path_lit = str(tmp_path / "quoted.csv").replace("\\", "\\\\")
    source = (
        "import csv\n"
        "import str\n\n"
        "def main():\n"
        f'    _: int = csv.write_row("{path_lit}", ["plain", "has,comma", "has\\"quote"])\n'
        f'    rows: list[str] = csv.read_rows("{path_lit}")\n'
        "    if len(rows) != 1:\n"
        "        return 0\n"
        "    if str.eq(rows[0], \"plain,\\\"has,comma\\\",\\\"has\\\"\\\"quote\\\"\") == 0:\n"
        "        return 0\n"
        f'    fields: list[str] = csv.read_fields("{path_lit}", 0)\n'
        "    if len(fields) != 3:\n"
        "        return 0\n"
        "    if str.eq(fields[0], \"plain\") == 0:\n"
        "        return 0\n"
        "    if str.eq(fields[1], \"has,comma\") == 0:\n"
        "        return 0\n"
        "    if str.eq(fields[2], \"has\\\"quote\") == 0:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_csv_embedded_newline_stays_in_one_record(tmp_path):
    path_lit = str(tmp_path / "multiline.csv").replace("\\", "\\\\")
    source = (
        "import csv\n"
        "import str\n\n"
        "def main():\n"
        f'    _: int = csv.write_row("{path_lit}", ["one\\ntwo", "tail"])\n'
        f'    _: int = csv.write_row("{path_lit}", ["second", "row"])\n'
        f'    if csv.row_count("{path_lit}") != 2:\n'
        "        return 0\n"
        f'    if str.eq(csv.field("{path_lit}", 0, 0), "one\\ntwo") == 0:\n'
        "        return 0\n"
        f'    if str.eq(csv.field("{path_lit}", 0, 1), "tail") == 0:\n'
        "        return 0\n"
        f'    if str.eq(csv.field("{path_lit}", 1, 0), "second") == 0:\n'
        "        return 0\n"
        f'    if str.eq(csv.field("{path_lit}", 5, 0), "") == 0:\n'
        "        return 0\n"
        f'    if str.eq(csv.field("{path_lit}", 0, 9), "") == 0:\n'
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_csv_parse_row_and_format_row(tmp_path):
    source = (
        "import csv\n"
        "import str\n\n"
        "def main():\n"
        "    fields: list[str] = csv.parse_row(\"a,\\\"b,c\\\",\\\"d\\\"\\\"e\\\"\")\n"
        "    if len(fields) != 3:\n"
        "        return 0\n"
        "    if str.eq(fields[0], \"a\") == 0:\n"
        "        return 0\n"
        "    if str.eq(fields[1], \"b,c\") == 0:\n"
        "        return 0\n"
        "    if str.eq(fields[2], \"d\\\"e\") == 0:\n"
        "        return 0\n"
        "    if csv.field_count(\"x,y,z\") != 3:\n"
        "        return 0\n"
        "    line: str = csv.format_row([\"p\", \"q,r\"])\n"
        "    if str.eq(line, \"p,\\\"q,r\\\"\") == 0:\n"
        "        return 0\n"
        "    if str.eq(csv.quote(\"safe\"), \"safe\") == 0:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1
