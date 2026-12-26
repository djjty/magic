"""Tests for stdlib json.magic."""

from magic.compile import compile_file
from magic.jit_runner import run_jit


def _jit(tmp_path, source: str) -> int:
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    return run_jit(compile_file(main_mod), "main")


def test_json_null_bool_number_string_roundtrip(tmp_path):
    source = (
        "import json\n"
        "import str\n\n"
        "def main():\n"
        "    v1: json.JsonValue = json.loads(\"null\")\n"
        "    s1: str = json.dumps(v1)\n"
        "    if str.eq(s1, \"null\") == 0:\n"
        "        return 0\n"
        "    v2: json.JsonValue = json.loads(\"true\")\n"
        "    s2: str = json.dumps(v2)\n"
        "    if str.eq(s2, \"true\") == 0:\n"
        "        return 0\n"
        "    v3: json.JsonValue = json.loads(\"42\")\n"
        "    s3: str = json.dumps(v3)\n"
        "    if str.eq(s3, \"42\") == 0:\n"
        "        return 0\n"
        "    v4: json.JsonValue = json.loads(\"\\\"hi\\\\n\\\"\")\n"
        "    s4: str = json.dumps(v4)\n"
        "    back: json.JsonValue = json.loads(s4)\n"
        "    s5: str = json.dumps(back)\n"
        "    if str.eq(s4, s5) == 0:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1
