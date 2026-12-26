"""Tests for extended stdlib requests.magic."""

import shutil
import socket
import threading

import pytest
from http.server import BaseHTTPRequestHandler, HTTPServer

from magic.compile import compile_file
from magic.jit_runner import run_jit


class _PostHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("X-Test") == "magic":
            body = b"header-ok"
        else:
            body = b"ok"
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length > 0 else b""
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc required for HTTP JIT runtime")
def test_requests_post(tmp_path):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    server = HTTPServer(("127.0.0.1", port), _PostHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        main_mod = tmp_path / "main.magic"
        main_mod.write_text(
            "import requests\n"
            "import str\n\n"
            "def main():\n"
            f'    body: str = requests.post("http://127.0.0.1:{port}/", "payload")\n'
            '    return str.eq(body, "payload")\n',
            encoding="utf-8",
        )
        assert run_jit(compile_file(main_mod), "main") == 1
    finally:
        server.shutdown()


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc required for HTTP JIT runtime")
def test_requests_get_with_headers(tmp_path):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    server = HTTPServer(("127.0.0.1", port), _PostHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        main_mod = tmp_path / "main.magic"
        main_mod.write_text(
            "import requests\n"
            "import str\n\n"
            "def main():\n"
            "    hdrs: list[str] = []\n"
            '    append(hdrs, "X-Test: magic")\n'
            f'    body: str = requests.get_with_headers("http://127.0.0.1:{port}/", hdrs)\n'
            '    return str.eq(body, "header-ok")\n',
            encoding="utf-8",
        )
        assert run_jit(compile_file(main_mod), "main") == 1
    finally:
        server.shutdown()


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc required for HTTP JIT runtime")
def test_requests_get_timeout(tmp_path):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    server = HTTPServer(("127.0.0.1", port), _PostHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        main_mod = tmp_path / "main.magic"
        main_mod.write_text(
            "import requests\n"
            "import str\n\n"
            "def main():\n"
            f'    body: str = requests.get_timeout("http://127.0.0.1:{port}/", 5000)\n'
            '    return str.eq(body, "ok")\n',
            encoding="utf-8",
        )
        assert run_jit(compile_file(main_mod), "main") == 1
    finally:
        server.shutdown()
