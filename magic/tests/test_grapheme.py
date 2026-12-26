
def test_grapheme_utf8(tmp_path):
    from magic.compile import compile_file
    from magic.jit_runner import run_jit

    main = tmp_path / "main.magic"
    main.write_text(
        "import text\n\n"
        "def main() -> int:\n"
        "    s: str = \"a\u20ac\"\n"
        "    if text.grapheme_len(s) != 2:\n"
        "        return 0\n"
        "    if text.grapheme_at(s, 0) != 97:\n"
        "        return 1\n"
        "    if text.grapheme_at(s, 1) != 8364:\n"
        "        return 2\n"
        "    return 3\n",
        encoding="utf-8",
    )
    assert run_jit(compile_file(main), "main") == 3
