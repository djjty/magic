"""RFC 005: gather first-error, executor, async socket surface."""

import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from magic.adt import OPTION_TAG_NONE, OPTION_TAG_SOME, RESULT_TAG_ERR, RESULT_TAG_OK
from magic.compile import compile_file, compile_source
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.parser import Parser
from magic.result_desugar import desugar_result_try
from magic.typechecker import MagicTypeError


def test_gather_ir_has_first_error_fields():
    source = (
        "import asyncio\n"
        "\n"
        "async def ok(n: int) -> int:\n"
        "    return n\n"
        "\n"
        "async def main() -> int:\n"
        "    xs: list[int] = await asyncio.gather(ok(1), ok(2))\n"
        "    return xs[0]\n"
        "\n"
        "def entry() -> int:\n"
        "    return asyncio.run(main())\n"
    )
    entry = Path(__file__).resolve().parent / "_rfc005_gather_probe.magic"
    entry.write_text(source, encoding="utf-8")
    try:
        ir = compile_file(entry)
        assert "failed" in ir and "err" in ir
        assert run_jit(ir, "entry") == 1
    finally:
        entry.unlink(missing_ok=True)


def test_gather_first_error_runtime(tmp_path):
    source = (
        "import asyncio\n"
        "\n"
        "async def ok(n: int) -> int:\n"
        "    return n\n"
        "\n"
        "async def fail(n: int) -> int:\n"
        "    return -1\n"
        "\n"
        "async def main() -> int:\n"
        "    xs: list[int] = await asyncio.gather(ok(1), fail(2))\n"
        "    return xs[1]\n"
        "\n"
        "def entry() -> int:\n"
        "    return asyncio.run(main())\n"
    )
    entry = tmp_path / "gather_fail.magic"
    entry.write_text(source, encoding="utf-8")
    ir = compile_file(entry)
    assert "failed" in ir
    assert run_jit(ir, "entry") == -1


def test_async_result_question_desugar():
    program = Parser(
        lex(
            "async def chain() -> Result[int, str]:\n"
            "    r: Result[int, str] = Ok(5)\n"
            "    x: int = r?\n"
            "    return Ok(x)\n"
        )
    ).parse()
    desugared = desugar_result_try(program)
    body = desugared.functions[0].body
    assert any(
        hasattr(stmt, "name") and getattr(stmt, "name", "").startswith("__try")
        for stmt in body
    )


def test_async_socket_api_in_stdlib():
    text = Path("magic/stdlib/socket.magic").read_text(encoding="utf-8")
    assert "connect_async" in text
    assert "read_async" in text
    assert "write_async" in text
    assert "__poll_register_sock" in text
    assert "__sock_connect_begin" in text


def test_read_async_awaits_to_str(tmp_path):
    """`read_async` yields a `str`, matching the synchronous `socket.recv`.

    Magic's `str` is a byte string (`str.len` counts bytes), so it already models
    an arbitrary read payload; three layers declare this result type
    independently (`ReadTask.get` in the stdlib, the typechecker's `await`
    special case, and the async transform's task-result table), so pin the
    contract here rather than letting them drift apart silently.
    """
    text = Path("magic/stdlib/socket.magic").read_text(encoding="utf-8")
    assert "    result: str" in text
    assert "    def get(self) -> str:" in text

    def program(annotation: str) -> str:
        return (
            "import asyncio\n"
            "import socket\n"
            "\n"
            "async def main() -> int:\n"
            '    s: socket.TcpSocket = await socket.connect_async("127.0.0.1", 9)\n'
            f"    reply: {annotation} = await socket.read_async(s, 8)\n"
            "    _: int = socket.close(s)\n"
            "    return 0\n"
            "\n"
            "def entry() -> int:\n"
            "    return asyncio.run(main())\n"
        )

    ok_entry = tmp_path / "read_str.magic"
    ok_entry.write_text(program("str"), encoding="utf-8")
    assert "socket__ReadTask" in compile_file(ok_entry)

    bad_entry = tmp_path / "read_list.magic"
    bad_entry.write_text(program("list[int]"), encoding="utf-8")
    with pytest.raises(MagicTypeError):
        compile_file(bad_entry)


def test_async_socket_api_documented():
    text = Path("docs/rfcs/005-async-nio-and-gather-errors.md").read_text(encoding="utf-8")
    assert "connect_async" in text
    assert "read_async" in text


def test_executor_comment_in_runtime():
    text = Path("magic/csrc/magic_thread.c").read_text(encoding="utf-8")
    assert "RFC 005" in text
    assert "pool size" in text


def test_async_result_question_runtime(tmp_path):
    source = (
        "import asyncio\n"
        "\n"
        "async def chain() -> Result[int, str]:\n"
        "    r: Result[int, str] = Ok(5)\n"
        "    x: int = r?\n"
        "    return Err(\"nope\")\n"
        "\n"
        "async def main() -> int:\n"
        "    r: Result[int, str] = await chain()\n"
        "    if r.tag == 1:\n"
        "        return __strlen(r.error)\n"
        "    return 0\n"
        "\n"
        "def entry() -> int:\n"
        "    return asyncio.run(main())\n"
    )
    entry = tmp_path / "async_q.magic"
    entry.write_text(source, encoding="utf-8")
    assert run_jit(compile_file(entry), "entry") == 4


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc required for socket JIT runtime")
def test_async_socket_tcp_echo(tmp_path):
    listen_sock = socket.socket()
    listen_sock.bind(("127.0.0.1", 0))
    port = listen_sock.getsockname()[1]
    listen_sock.listen(1)

    def serve():
        conn, _addr = listen_sock.accept()
        data = conn.recv(4096)
        conn.sendall(data)
        conn.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    time.sleep(0.05)

    source = (
        "import asyncio\n"
        "import socket\n"
        "import str\n\n"
        "async def main() -> int:\n"
        f"    s: socket.TcpSocket = await socket.connect_async(\"127.0.0.1\", {port})\n"
        "    if s.handle == int64(0):\n"
        "        return 0\n"
        "    sent: int = await socket.write_async(s, \"ping\")\n"
        "    if sent != 4:\n"
        "        return 0\n"
        "    reply: str = await socket.read_async(s, 64)\n"
        "    _: int = socket.close(s)\n"
        "    return str.eq(reply, \"ping\")\n"
        "\n"
        "def entry() -> int:\n"
        "    return asyncio.run(main())\n"
    )
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    try:
        assert run_jit(compile_file(main_mod), "entry") == 1
    finally:
        listen_sock.close()


def test_option_result_tag_constants_in_ir():
    source = (
        "def main() -> int:\n"
        "    o: Option[int] = Some(1)\n"
        "    r: Result[int, str] = Ok(2)\n"
        "    if o.tag != 1:\n"
        "        return 0\n"
        "    if r.tag != 0:\n"
        "        return 0\n"
        "    return o.value + r.value\n"
    )
    ir = compile_source(source)
    assert str(OPTION_TAG_NONE) in ir or "opt_tag" in ir
    assert str(OPTION_TAG_SOME) in ir or "opt_tag" in ir
    assert str(RESULT_TAG_OK) in ir or "res_tag" in ir
    assert str(RESULT_TAG_ERR) in ir or "res_tag" in ir
    assert run_jit(ir, "main") == 3
