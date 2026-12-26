"""Tests for Magic standard library modules."""

import shutil
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from magic.compile import compile_file
from magic.jit_runner import run_jit

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_stdlib_math_import(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import math\n\n"
        "def main():\n"
        "    return math.add(8, 9)\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert "math__add" in ir_text
    assert run_jit(ir_text, "main") == 17


def test_stdlib_math_via_compile_file(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import math\n\n"
        "def main():\n"
        "    return math.sub(20, 6)\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 14


def test_stdlib_example():
    source_path = EXAMPLES / "stdlib_main.magic"
    ir_text = compile_file(source_path)
    assert run_jit(ir_text, "main") == 42


def test_stdlib_str_len(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import str\n\n"
        "def main():\n"
        "    return str.len(\"hello\")\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 5


def test_stdlib_sys_exit(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import sys\n\n"
        "def main():\n"
        "    return sys.exit(7)\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    runner = tmp_path / "run_exit.py"
    runner.write_text(
        "from magic.jit_runner import run_jit\n"
        f"run_jit({ir_text!r}, 'main')\n",
        encoding="utf-8",
    )
    completed = subprocess.run(
        [sys.executable, str(runner)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 7


def test_stdlib_os_get_env(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import os\n\n"
        "def main():\n"
        "    s: str = os.get_env(\"MAGIC_MISSING_VAR\")\n"
        "    return 0\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 0


def test_stdlib_math_abs(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import math\n\n"
        "def main():\n"
        "    return math.abs(0 - 15)\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 15


def test_stdlib_math_pow(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import math\n\n"
        "def main():\n"
        "    return math.pow(2, 5)\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 32


def test_stdlib_str_concat(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import str\n\n"
        "def main():\n"
        "    s: str = str.concat(\"ab\", \"cd\")\n"
        "    return str.len(s)\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 4


def test_stdlib_math_gcd_mod_lcm(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import math\n\n"
        "def main():\n"
        "    g: int = math.gcd(12, 8)\n"
        "    m: int = math.mod(10, 3)\n"
        "    l: int = math.lcm(4, 6)\n"
        "    return g + m + l\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 4 + 1 + 12


def test_stdlib_math_factorial_isqrt(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import math\n\n"
        "def main():\n"
        "    f: int = math.factorial(5)\n"
        "    r: int = math.isqrt(26)\n"
        "    return f + r\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 120 + 5


def test_stdlib_math_clamp_parity(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import math\n\n"
        "def main():\n"
        "    c: int = math.clamp(15, 0, 10)\n"
        "    even: int = math.is_even(4)\n"
        "    odd: int = math.is_odd(4)\n"
        "    return c + even + odd\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 10 + 1 + 0


def test_stdlib_str_eq_compare_empty(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import str\n\n"
        "def main():\n"
        "    eq_ok: int = str.eq(\"ab\", \"ab\")\n"
        "    cmp: int = str.compare(\"a\", \"b\")\n"
        "    empty: int = str.is_empty(\"\")\n"
        "    return eq_ok + empty\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 2


def test_stdlib_str_repeat_char_at(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import str\n\n"
        "def main():\n"
        "    rep: str = str.repeat(\"ab\", 3)\n"
        "    rep_len: int = str.len(rep)\n"
        "    code: int = str.char_at(\"hi\", 0)\n"
        "    return rep_len + code\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 6 + ord("h")


def test_stdlib_str_to_int_from_int(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import str\n\n"
        "def main():\n"
        "    n: int = str.to_int(\"42\")\n"
        "    s: str = str.from_int(42)\n"
        "    eq_ok: int = str.eq(s, \"42\")\n"
        "    return n + eq_ok\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 43


def test_stdlib_random_randint_range(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import random\n\n"
        "def main():\n"
        "    _: int = random.seed(4242)\n"
        "    i: int = 0\n"
        "    ok: int = 1\n"
        "    while i < 30:\n"
        "        v: int = random.randint(5, 10)\n"
        "        if v < 5:\n"
        "            ok = 0\n"
        "        if v > 10:\n"
        "            ok = 0\n"
        "        i = i + 1\n"
        "    return ok\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 1


def test_stdlib_list_ops(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import list\n\n"
        "def main():\n"
        "    xs: list[int] = [1, 2, 3, 4]\n"
        "    s: int = list.sum(xs)\n"
        "    hi: int = list.maximum(xs)\n"
        "    lo: int = list.minimum(xs)\n"
        "    has: int = list.contains(xs, 3)\n"
        "    idx: int = list.index_of(xs, 3)\n"
        "    rev: list[int] = list.reverse(xs)\n"
        "    rev_head: int = rev[0]\n"
        "    return s + hi + lo + has + idx + rev_head\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 10 + 4 + 1 + 1 + 2 + 4


def test_stdlib_convert(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import convert\n"
        "import str\n\n"
        "def main():\n"
        "    s: str = convert.int_to_str(65)\n"
        "    n: int = convert.str_to_int(\"65\")\n"
        "    ch: str = convert.chr(65)\n"
        "    code: int = convert.ord(ch)\n"
        "    eq_ok: int = str.eq(s, \"65\")\n"
        "    return n + code + eq_ok\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 65 + 65 + 1


def test_stdlib_io(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import io\n\n"
        "def main():\n"
        "    a: int = io.println(\"magic-io\")\n"
        "    b: int = io.print_int(99)\n"
        "    return a + b\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 0


def test_stdlib_os_has_env(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import os\n\n"
        "def main():\n"
        "    missing: int = os.has_env(\"MAGIC_MISSING_VAR\")\n"
        "    return missing\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 0


class _MagicOkHandler(BaseHTTPRequestHandler):
    body = b"magic-ok"

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, format, *args):
        pass


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc required for HTTP JIT runtime")
def test_stdlib_requests_get(tmp_path):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    server = HTTPServer(("127.0.0.1", port), _MagicOkHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        main_mod = tmp_path / "main.magic"
        main_mod.write_text(
            "import requests\n"
            "import str\n\n"
            "def main():\n"
            f'    body: str = requests.get("http://127.0.0.1:{port}/")\n'
            '    return str.eq(body, "magic-ok")\n',
            encoding="utf-8",
        )
        ir_text = compile_file(main_mod)
        assert run_jit(ir_text, "main") == 1
    finally:
        server.shutdown()


def test_stdlib_tour_example():
    source_path = EXAMPLES / "stdlib_tour.magic"
    ir_text = compile_file(source_path)
    result = run_jit(ir_text, "main")
    assert isinstance(result, int)


def test_stdlib_http_get_example_compiles():
    source_path = EXAMPLES / "http_get.magic"
    ir_text = compile_file(source_path)
    assert "__http_get" in ir_text
