"""Tests for private def same-file visibility and export control."""

from pathlib import Path

import pytest

from magic.compile import compile_file
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.parser import Parser
from magic.typechecker import typecheck


def test_private_def_same_file(tmp_path: Path):
    mod = tmp_path / "main.magic"
    mod.write_text(
        "private def helper(x: int) -> int:\n"
        "    return x + 1\n"
        "\n"
        "def main() -> int:\n"
        "    return helper(5)\n",
        encoding="utf-8",
    )
    assert run_jit(compile_file(mod), "main") == 6


def test_private_def_cross_module_error(tmp_path: Path):
    lib = tmp_path / "lib.magic"
    lib.write_text(
        "private def secret() -> int:\n"
        "    return 7\n"
        "\n"
        "def pub() -> int:\n"
        "    return secret()\n",
        encoding="utf-8",
    )
    main = tmp_path / "main.magic"
    main.write_text(
        "import lib\n"
        "\n"
        "def main() -> int:\n"
        "    return lib.secret()\n",
        encoding="utf-8",
    )
    with pytest.raises(MagicTypeError):
        compile_file(main)


def test_private_helper_called_from_public_in_module(tmp_path: Path):
    lib = tmp_path / "lib.magic"
    lib.write_text(
        "private def secret() -> int:\n"
        "    return 7\n"
        "\n"
        "def pub() -> int:\n"
        "    return secret()\n",
        encoding="utf-8",
    )
    main = tmp_path / "main.magic"
    main.write_text(
        "import lib\n"
        "\n"
        "def main() -> int:\n"
        "    return lib.pub()\n",
        encoding="utf-8",
    )
    assert run_jit(compile_file(main), "main") == 7


def test_stdlib_convert_private_helper(tmp_path: Path):
    main = tmp_path / "main.magic"
    main.write_text(
        "import convert\n"
        "import str\n"
        "\n"
        "def main() -> int:\n"
        "    t: str = convert.bool_to_str(true)\n"
        "    f: str = convert.bool_to_str(false)\n"
        "    ok: int = 0\n"
        "    if str.eq(t, \"true\") == 1:\n"
        "        ok = ok + 1\n"
        "    if str.eq(f, \"false\") == 1:\n"
        "        ok = ok + 1\n"
        "    return ok\n",
        encoding="utf-8",
    )
    assert run_jit(compile_file(main), "main") == 2


def test_stdlib_math_private_helper(tmp_path: Path):
    main = tmp_path / "main.magic"
    main.write_text(
        "import math\n"
        "\n"
        "def main() -> int:\n"
        "    return math.abs(0 - 5)\n",
        encoding="utf-8",
    )
    assert run_jit(compile_file(main), "main") == 5


def test_stdlib_collections_private_helper(tmp_path: Path):
    main = tmp_path / "main.magic"
    main.write_text(
        "import collections\n"
        "\n"
        "def main() -> int:\n"
        "    m: collections.HashMapStrInt = collections.HashMapStrInt()\n"
        "    m.set(\"k\", 9)\n"
        "    return m.get(\"k\")\n",
        encoding="utf-8",
    )
    assert run_jit(compile_file(main), "main") == 9
