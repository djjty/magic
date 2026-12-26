"""Tests for Magic module imports."""

from pathlib import Path

import pytest

from magic.compile import compile_file, compile_source
from magic.errors import MagicCompileError
from magic.jit_runner import run_jit

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "modules"


def test_import_and_call_function():
    source_path = EXAMPLES / "main.magic"
    ir_text = compile_file(source_path)
    assert "math__add" in ir_text
    assert run_jit(ir_text, "main") == 7


def test_import_as_alias():
    source_path = EXAMPLES / "alias_main.magic"
    ir_text = compile_file(source_path)
    assert "utils__double" in ir_text
    assert run_jit(ir_text, "main") == 10


def test_import_requires_file_path():
    source = "import math\ndef main():\n    return 0\n"
    with pytest.raises(MagicCompileError):
        compile_source(source)


def test_missing_module_error():
    source_path = EXAMPLES / "missing_import.magic"
    with pytest.raises(MagicCompileError):
        compile_file(source_path)


def test_top_level_script_execution():
    source_path = EXAMPLES / "script.magic"
    ir_text = compile_file(source_path)
    assert "__magic_script" in ir_text
    assert run_jit(ir_text, "__magic_script") == 0
