"""HTTPS/TLS seam and out-of-band HTTP request status.

The default build links no TLS backend, so https:// URLs must fail with an
explicit MAGIC_HTTP_ERR_TLS_UNAVAILABLE (3) rather than silently downgrading to
plaintext. These tests also cover requests.last_error(), which is what lets a
caller tell a diagnostic string apart from a real response body.
"""

import shutil
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from magic.compile import compile_file
from magic.jit_runner import run_jit

CSRC = Path(__file__).resolve().parents[1] / "magic" / "csrc"

requires_gcc = pytest.mark.skipif(
    shutil.which("gcc") is None,
    reason="gcc required for HTTP JIT runtime",
)

# Error codes mirrored from magic_http.c.
HTTP_ERR_UNSUPPORTED_SCHEME = 2
HTTP_ERR_TLS_UNAVAILABLE = 3


class _OkHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"status-ok"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


class _NotFoundHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format, *args):
        pass


def _jit(tmp_path, source: str) -> int:
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    return run_jit(compile_file(main_mod), "main")


def _serve(handler):
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    server = HTTPServer(("127.0.0.1", port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def test_tls_seam_declares_both_backends():
    text = (CSRC / "magic_tls.h").read_text(encoding="utf-8")
    assert "MAGIC_TLS_OPENSSL" in text
    assert "magic_tls_connect" in text
    # The disabled branch must exist so an OpenSSL-less build still compiles.
    assert "#else /* !MAGIC_TLS_OPENSSL */" in text


def test_http_source_no_longer_rejects_https_outright():
    text = (CSRC / "magic_http.c").read_text(encoding="utf-8")
    assert 'strncmp(url, "https://", 8) == 0' in text
    assert "HTTP_SCHEME_TLS" in text
    assert "TLS not available in this build" in text


@requires_gcc
def test_https_without_tls_backend_reports_clear_error(tmp_path):
    """Port 9 (discard) is closed locally, so no request can succeed there."""
    source = (
        "import requests\n"
        "import str\n\n"
        "def main():\n"
        "    avail: int = requests.tls_available()\n"
        '    body: str = requests.get("https://127.0.0.1:9/")\n'
        "    err: int = requests.last_error()\n"
        '    if str.starts_with(body, "magic-http-error: ") == false:\n'
        "        return 90\n"
        "    if avail == 0:\n"
        f"        if err != {HTTP_ERR_TLS_UNAVAILABLE}:\n"
        "            return 91\n"
        "        return 1\n"
        "    if err == 0:\n"
        "        return 92\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


@requires_gcc
def test_unsupported_scheme_reports_clear_error(tmp_path):
    source = (
        "import requests\n\n"
        "def main():\n"
        '    _: str = requests.get("ftp://127.0.0.1/x")\n'
        f"    if requests.last_error() != {HTTP_ERR_UNSUPPORTED_SCHEME}:\n"
        "        return 90\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


@requires_gcc
def test_successful_request_reports_ok_and_status(tmp_path):
    server, port = _serve(_OkHandler)
    try:
        source = (
            "import requests\n"
            "import str\n\n"
            "def main():\n"
            f'    body: str = requests.get("http://127.0.0.1:{port}/")\n'
            "    if requests.last_error() != 0:\n"
            "        return 90\n"
            "    if requests.last_status() != 200:\n"
            "        return 91\n"
            '    return str.eq(body, "status-ok")\n'
        )
        assert _jit(tmp_path, source) == 1
    finally:
        server.shutdown()


@requires_gcc
def test_error_status_is_reported_without_request_failure(tmp_path):
    """A 404 is a successful exchange: last_error() stays 0, status is 404."""
    server, port = _serve(_NotFoundHandler)
    try:
        source = (
            "import requests\n\n"
            "def main():\n"
            f'    _: str = requests.get("http://127.0.0.1:{port}/missing")\n'
            "    if requests.last_error() != 0:\n"
            "        return 90\n"
            "    if requests.last_status() != 404:\n"
            "        return 91\n"
            "    if requests.ok() == false:\n"
            "        return 92\n"
            "    return 1\n"
        )
        assert _jit(tmp_path, source) == 1
    finally:
        server.shutdown()
