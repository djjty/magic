"""End-to-end tests for the Magic compiler."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from magic.compile import compile_source
from magic.jit_runner import run_jit

HELLO_MAGIC = Path(__file__).resolve().parents[1] / "examples" / "hello.magic"


def test_magic_calc_e2e():
    source = HELLO_MAGIC.read_text(encoding="utf-8")
    ir_text = compile_source(source)
    assert run_jit(ir_text, "magic_calc", 6, 7) == 42


def test_add_e2e():
    source = HELLO_MAGIC.read_text(encoding="utf-8")
    ir_text = compile_source(source)
    assert run_jit(ir_text, "add", 3, 4) == 7


def test_expression_precedence_e2e():
    source = (
        "def precedence(a, b, c):\n"
        "    return a + b * c\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "precedence", 2, 3, 4) == 14


def test_main_auto_call_chain():
    source = (
        "def double(x):\n"
        "    return x + x\n"
        "\n"
        "def main():\n"
        "    return double(21)\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 42


def test_print_does_not_crash():
    source = (
        "def main():\n"
        "    print(42)\n"
        "    return 0\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 0


@pytest.mark.skipif(
    shutil.which("gcc") is None and shutil.which("cc") is None,
    reason="gcc/cc required for the JIT string-print runtime",
)
def test_jit_forwards_program_stdout(tmp_path):
    source = tmp_path / "hello.magic"
    source.write_text(
        'def main():\n'
        '    print("Hello, magic")\n'
        '    return 0\n',
        encoding="utf-8",
    )
    completed = subprocess.run(
        [sys.executable, "-m", "magic", str(source)],
        cwd=HELLO_MAGIC.parents[1],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert completed.stdout.splitlines() == ["Hello, magic", "0"]


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc required for the arena runtime")
def test_release_smoke_init_and_jit(tmp_path):
    """Run the quick part of scripts/e2e.ps1 without PowerShell or native builds."""
    root = HELLO_MAGIC.parents[1]
    project = tmp_path / "smoke project"

    def magic(*args, expected_exit=0):
        result = subprocess.run(
            [sys.executable, "-m", "magic", *map(str, args)],
            cwd=root, capture_output=True, text=True, timeout=60,
        )
        assert result.returncode == expected_exit, result.stdout + result.stderr
        return result.stdout.splitlines()

    magic("mago", "init", "smoke", "--path", project)
    entry = project / "src" / "smoke.magic"
    shutil.copyfile(root / "scripts" / "e2e.magic", entry)
    assert magic(entry, "--fn", "smoke_value", expected_exit=42) == ["42"]
