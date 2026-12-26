"""Tests for stdlib subprocess.magic: argv vectors, redirection and timeouts."""

import shutil
import sys

import pytest

from magic.compile import compile_file
from magic.jit_runner import run_jit

pytestmark = pytest.mark.skipif(
    shutil.which("gcc") is None,
    reason="gcc required for subprocess JIT runtime",
)


def _jit(tmp_path, source: str) -> int:
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    return run_jit(compile_file(main_mod), "main")


def test_subprocess_quote_matches_platform(tmp_path):
    # Magic string literals escape a quote as \" and a backslash as \\.
    if sys.platform == "win32":
        spaced = '\\"a b\\"'
    else:
        spaced = "'a b'"
    source = (
        "import subprocess\n"
        "import str\n\n"
        "def main():\n"
        "    ok: int = 0\n"
        f'    if str.eq(subprocess.quote("a b"), "{spaced}") == 1:\n'
        "        ok = ok + 1\n"
        "    if str.eq(subprocess.quote(\"plain\"), \"plain\") == 1:\n"
        "        ok = ok + 1\n"
        "    if str.eq(subprocess.build_command([\"echo\", \"a b\"]), \"echo " + spaced + "\") == 1:\n"
        "        ok = ok + 1\n"
        "    return ok\n"
    )
    assert _jit(tmp_path, source) == 3


def test_subprocess_argv_vector_keeps_spaced_arguments_intact(tmp_path):
    # A single argv element containing a space must reach the child as one
    # argument, which is what the quoting in build_command buys.
    if sys.platform == "win32":
        argv = '["cmd", "/C", "echo", "one two"]'
    else:
        argv = '["echo", "one two"]'
    source = (
        "import subprocess\n"
        "import str\n\n"
        "def main():\n"
        f"    argv: list[str] = {argv}\n"
        "    out: str = subprocess.run_argv_capture(argv)\n"
        "    if str.contains(out, \"one two\") == false:\n"
        "        return 0\n"
        "    code: int = subprocess.run_argv(argv)\n"
        "    if code != 0:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_subprocess_run_timeout_kills_long_command(tmp_path):
    if sys.platform == "win32":
        quick = "cmd /C exit 3"
        slow = "cmd /C ping -n 8 127.0.0.1"
    else:
        quick = "exit 3"
        slow = "sleep 8"
    source = (
        "import subprocess\n\n"
        "def main():\n"
        f'    fast: int = subprocess.run_timeout("{quick}", 10000)\n'
        "    if fast != 3:\n"
        "        return 0\n"
        f'    slow: int = subprocess.run_timeout("{slow}", 300)\n'
        "    if slow != 0 - 2:\n"
        "        return 0\n"
        f'    no_limit: int = subprocess.run_timeout("{quick}", 0)\n'
        "    if no_limit != 3:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_subprocess_pipes_stdin_stdout_and_stderr(tmp_path):
    in_lit = str(tmp_path / "in.txt").replace("\\", "\\\\")
    out_lit = str(tmp_path / "out.txt").replace("\\", "\\\\")
    scratch_lit = str(tmp_path / "scratch.txt").replace("\\", "\\\\")
    if sys.platform == "win32":
        cat = "cmd /C more"
        echo = "cmd /C echo piped"
    else:
        cat = "cat"
        echo = "echo piped"
    source = (
        "import subprocess\n"
        "import file\n"
        "import str\n\n"
        "def main():\n"
        f'    f: file.File = file.open("{in_lit}", "wb")\n'
        "    _: int = file.write(f, \"from-stdin\\n\")\n"
        "    _: int = file.close(f)\n"
        f'    piped: str = subprocess.capture_with_stdin_file("{cat}", "{in_lit}")\n'
        "    if str.contains(piped, \"from-stdin\") == false:\n"
        "        return 0\n"
        f'    if subprocess.run_with_stdout_file("{echo}", "{out_lit}") != 0:\n'
        "        return 0\n"
        f'    r: file.File = file.open("{out_lit}", "rb")\n'
        "    written: str = file.read_all(r)\n"
        "    _: int = file.close(r)\n"
        "    if str.contains(written, \"piped\") == false:\n"
        "        return 0\n"
        f'    fed: str = subprocess.capture_with_input("{cat}", "inline-input\\n", "{scratch_lit}")\n'
        "    if str.contains(fed, \"inline-input\") == false:\n"
        "        return 0\n"
        f'    combined: str = subprocess.capture_combined("{echo}")\n'
        "    if str.contains(combined, \"piped\") == false:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1
