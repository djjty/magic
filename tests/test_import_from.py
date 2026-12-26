"""Tests for Magic from-import syntax."""

from pathlib import Path

import pytest

from magic.compile import compile_file, compile_source
from magic.errors import MagicCompileError, MagicTypeError
from magic.jit_runner import run_jit

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_from_import_single_name(tmp_path):
    math_mod = tmp_path / "math.magic"
    math_mod.write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "from math import add\n\n"
        "def main():\n"
        "    return add(3, 4)\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert "math__add" in ir_text
    assert run_jit(ir_text, "main") == 7


def test_from_import_multiple_names(tmp_path):
    math_mod = tmp_path / "math.magic"
    math_mod.write_text(
        "def add(a: int, b: int) -> int:\n"
        "    return a + b\n"
        "\n"
        "def sub(a: int, b: int) -> int:\n"
        "    return a - b\n",
        encoding="utf-8",
    )
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "from math import add, sub\n\n"
        "def main():\n"
        "    return add(10, sub(10, 3))\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 17


def test_from_import_alias(tmp_path):
    math_mod = tmp_path / "math.magic"
    math_mod.write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "from math import add as plus\n\n"
        "def main():\n"
        "    return plus(5, 6)\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 11


def test_from_import_star(tmp_path):
    math_mod = tmp_path / "math.magic"
    math_mod.write_text(
        "def add(a: int, b: int) -> int:\n"
        "    return a + b\n"
        "\n"
        "def sub(a: int, b: int) -> int:\n"
        "    return a - b\n",
        encoding="utf-8",
    )
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "from math import *\n\n"
        "def main():\n"
        "    return add(20, sub(20, 8))\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 32


def test_from_import_missing_export(tmp_path):
    math_mod = tmp_path / "math.magic"
    math_mod.write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "from math import missing\n\n"
        "def main():\n"
        "    return 0\n",
        encoding="utf-8",
    )
    with pytest.raises(MagicTypeError):
        compile_file(main_mod)


def test_regular_import_still_works(tmp_path):
    math_mod = tmp_path / "math.magic"
    math_mod.write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import math\n\n"
        "def main():\n"
        "    return math.add(2, 3)\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 5


def test_from_import_requires_file_path():
    source = "from math import add\ndef main():\n    return add(1, 2)\n"
    with pytest.raises(MagicCompileError):
        compile_source(source)


def test_from_import_example_file():
    source_path = EXAMPLES / "from_import_main.magic"
    ir_text = compile_file(source_path)
    assert run_jit(ir_text, "main") == 42
