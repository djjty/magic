"""Tests for stdlib logging.magic."""

from magic.compile import compile_file
from magic.jit_runner import run_jit


def _jit(tmp_path, source: str) -> int:
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    return run_jit(compile_file(main_mod), "main")


def test_logging_levels_return_zero(tmp_path):
    source = (
        "import logging\n\n"
        "def main():\n"
        "    _: int = logging.info(\"hello\")\n"
        "    _: int = logging.warn(\"careful\")\n"
        "    _: int = logging.error(\"bad\")\n"
        "    _: int = logging.info_at(\"quiet\", 0)\n"
        "    _: int = logging.warn_at(\"loud\", 3)\n"
        "    return 0\n"
    )
    assert _jit(tmp_path, source) == 0


def test_logging_global_level_filters_records(tmp_path):
    source = (
        "import logging\n\n"
        "def main():\n"
        "    if logging.get_level() != logging.level_info():\n"
        "        return 0\n"
        "    _: int = logging.set_level(logging.level_warn())\n"
        "    if logging.get_level() != 2:\n"
        "        return 0\n"
        "    if logging.debug(\"suppressed\") != 0:\n"
        "        return 0\n"
        "    if logging.info(\"suppressed\") != 0:\n"
        "        return 0\n"
        "    if logging.warn(\"shown\") <= 0:\n"
        "        return 0\n"
        "    if logging.error(\"shown\") <= 0:\n"
        "        return 0\n"
        "    _: int = logging.set_level(logging.level_off())\n"
        "    if logging.error(\"suppressed\") != 0:\n"
        "        return 0\n"
        "    _: int = logging.set_level(logging.level_debug())\n"
        "    if logging.debug(\"shown\") <= 0:\n"
        "        return 0\n"
        "    _: int = logging.set_level(logging.level_info())\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_logging_file_handler_receives_records(tmp_path):
    log_lit = str(tmp_path / "app.log").replace("\\", "\\\\")
    source = (
        "import logging\n"
        "import file\n"
        "import str\n\n"
        "def main():\n"
        f'    if logging.set_file("{log_lit}") != 0:\n'
        "        return 0\n"
        "    if logging.has_file() == false:\n"
        "        return 0\n"
        "    _: int = logging.info(\"to-file\")\n"
        "    _: int = logging.set_level(logging.level_error())\n"
        "    _: int = logging.info(\"filtered-out\")\n"
        "    _: int = logging.set_level(logging.level_info())\n"
        "    _: int = logging.close_file()\n"
        "    if logging.has_file():\n"
        "        return 0\n"
        f'    r: file.File = file.open("{log_lit}", "rb")\n'
        "    lines: list[str] = file.read_lines(r)\n"
        "    _: int = file.close(r)\n"
        "    if len(lines) != 1:\n"
        "        return 0\n"
        "    if str.eq(lines[0], \"[INFO] to-file\") == 0:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1
