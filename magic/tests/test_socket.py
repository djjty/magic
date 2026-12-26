"""Tests for stdlib socket.magic (client, TCP server, UDP)."""

import shutil
import socket
import threading
import time

import pytest

from magic.compile import compile_file
from magic.jit_runner import run_jit

# Ports are never hardcoded: every listener binds port 0 and the assigned port is
# read back with socket.local_port, so parallel runs cannot collide.
requires_gcc = pytest.mark.skipif(
    shutil.which("gcc") is None,
    reason="gcc required for socket JIT runtime",
)


def _jit(tmp_path, source: str, func: str = "main") -> int:
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    return run_jit(compile_file(main_mod), func)


def _reserve_port() -> int:
    probe = socket.socket()
    try:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]
    finally:
        probe.close()


@requires_gcc
def test_socket_tcp_echo(tmp_path):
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

    source = (
        "import socket\n"
        "import str\n\n"
        "def main():\n"
        f"    s: socket.TcpSocket = socket.connect(\"127.0.0.1\", {port})\n"
        "    if s.handle == int64(0):\n"
        "        return 0\n"
        "    msg: str = \"ping\"\n"
        "    sent: int = socket.send(s, msg)\n"
        "    if sent != 4:\n"
        "        return 0\n"
        "    reply: str = socket.recv(s, 64)\n"
        "    _: int = socket.close(s)\n"
        "    return str.eq(reply, \"ping\")\n"
    )
    try:
        assert _jit(tmp_path, source) == 1
    finally:
        listen_sock.close()


@requires_gcc
def test_socket_listen_assigns_ephemeral_port(tmp_path):
    source = (
        "import socket\n\n"
        "def main():\n"
        "    srv: socket.TcpListener = socket.listen(\"127.0.0.1\", 0, 4)\n"
        "    if srv.handle == int64(0):\n"
        "        return 90\n"
        "    port: int = socket.local_port(srv)\n"
        "    _: int = socket.listener_close(srv)\n"
        "    if port <= 0:\n"
        "        return 91\n"
        "    if port > 65535:\n"
        "        return 92\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


@requires_gcc
def test_socket_server_echo_in_process(tmp_path):
    """Listener, client and accepted connection all live in one Magic program."""
    source = (
        "import socket\n"
        "import str\n\n"
        "def main():\n"
        "    srv: socket.TcpListener = socket.listen(\"127.0.0.1\", 0, 4)\n"
        "    if srv.handle == int64(0):\n"
        "        return 90\n"
        "    port: int = socket.local_port(srv)\n"
        "    client: socket.TcpSocket = socket.connect(\"127.0.0.1\", port)\n"
        "    if client.handle == int64(0):\n"
        "        return 91\n"
        "    conn: socket.TcpSocket = socket.accept_timeout(srv, 10000)\n"
        "    if conn.handle == int64(0):\n"
        "        return 92\n"
        "    _a: int = socket.set_timeout(conn, 10000)\n"
        "    _b: int = socket.set_timeout(client, 10000)\n"
        "    msg: str = \"ping\"\n"
        "    sent: int = socket.send(client, msg)\n"
        "    if sent != 4:\n"
        "        return 93\n"
        "    got: str = socket.recv(conn, 64)\n"
        "    echoed: int = socket.send(conn, got)\n"
        "    if echoed != 4:\n"
        "        return 94\n"
        "    back: str = socket.recv(client, 64)\n"
        "    _c: int = socket.close(conn)\n"
        "    _d: int = socket.close(client)\n"
        "    _e: int = socket.listener_close(srv)\n"
        "    if str.eq(got, \"ping\") == 0:\n"
        "        return 95\n"
        "    return str.eq(back, \"ping\")\n"
    )
    assert _jit(tmp_path, source) == 1


@requires_gcc
def test_socket_server_serves_external_client(tmp_path):
    """A Magic echo server answering a real Python client."""
    port = _reserve_port()
    seen: list[bytes] = []
    failures: list[str] = []

    def client():
        deadline = time.monotonic() + 30.0
        conn = None
        while conn is None and time.monotonic() < deadline:
            try:
                conn = socket.create_connection(("127.0.0.1", port), timeout=5.0)
            except OSError:
                time.sleep(0.05)
        if conn is None:
            failures.append("client could not reach the Magic server")
            return
        try:
            conn.sendall(b"magic-echo")
            conn.settimeout(15.0)
            seen.append(conn.recv(64))
        except OSError as exc:
            failures.append(f"client failed: {exc}")
        finally:
            conn.close()

    thread = threading.Thread(target=client, daemon=True)
    thread.start()

    source = (
        "import socket\n"
        "import str\n\n"
        "def main():\n"
        f"    srv: socket.TcpListener = socket.listen(\"127.0.0.1\", {port}, 4)\n"
        "    if srv.handle == int64(0):\n"
        "        return 90\n"
        "    conn: socket.TcpSocket = socket.accept_timeout(srv, 25000)\n"
        "    if conn.handle == int64(0):\n"
        "        _t: int = socket.listener_close(srv)\n"
        "        return 91\n"
        "    _a: int = socket.set_timeout(conn, 15000)\n"
        "    request: str = socket.recv(conn, 64)\n"
        "    _b: int = socket.send(conn, request)\n"
        "    _c: int = socket.close(conn)\n"
        "    _d: int = socket.listener_close(srv)\n"
        "    return str.eq(request, \"magic-echo\")\n"
    )
    try:
        assert _jit(tmp_path, source) == 1
    finally:
        thread.join(timeout=30)

    assert not failures, failures
    assert seen == [b"magic-echo"]


@requires_gcc
def test_socket_accept_timeout_returns_empty_handle(tmp_path):
    source = (
        "import socket\n\n"
        "def main():\n"
        "    srv: socket.TcpListener = socket.listen(\"127.0.0.1\", 0, 4)\n"
        "    if srv.handle == int64(0):\n"
        "        return 90\n"
        "    conn: socket.TcpSocket = socket.accept_timeout(srv, 50)\n"
        "    ready: int = socket.accept_ready(srv)\n"
        "    _: int = socket.listener_close(srv)\n"
        "    if conn.handle != int64(0):\n"
        "        return 91\n"
        "    if ready != 0:\n"
        "        return 92\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


@requires_gcc
def test_socket_accept_task_polls_to_completion(tmp_path):
    """AcceptTask is driven by explicit poll() calls.

    `await socket.accept_async(...)` is not wired up yet: the typechecker
    resolves awaited task types from a hardcoded table of async socket methods.
    """
    source = (
        "import socket\n"
        "import str\n\n"
        "def main():\n"
        "    srv: socket.TcpListener = socket.listen(\"127.0.0.1\", 0, 4)\n"
        "    if srv.handle == int64(0):\n"
        "        return 90\n"
        "    port: int = socket.local_port(srv)\n"
        "    client: socket.TcpSocket = socket.connect(\"127.0.0.1\", port)\n"
        "    if client.handle == int64(0):\n"
        "        return 91\n"
        "    task: socket.AcceptTask = socket.accept_async(srv)\n"
        "    ready: int = 0\n"
        "    tries: int = 0\n"
        "    while ready == 0:\n"
        "        ready = task.poll()\n"
        "        tries = tries + 1\n"
        "        if tries > 2000:\n"
        "            ready = 1\n"
        "    accepted: int64 = task.get_handle()\n"
        "    conn: socket.TcpSocket = socket.from_handle(accepted)\n"
        "    if conn.handle == int64(0):\n"
        "        return 92\n"
        "    _a: int = socket.set_timeout(conn, 10000)\n"
        "    _b: int = socket.set_timeout(client, 10000)\n"
        "    msg: str = \"task-ping\"\n"
        "    _c: int = socket.send(client, msg)\n"
        "    got: str = socket.recv(conn, 64)\n"
        "    _d: int = socket.close(conn)\n"
        "    _e: int = socket.close(client)\n"
        "    _f: int = socket.listener_close(srv)\n"
        "    return str.eq(got, \"task-ping\")\n"
    )
    assert _jit(tmp_path, source) == 1


@requires_gcc
def test_socket_udp_roundtrip(tmp_path):
    source = (
        "import socket\n"
        "import str\n\n"
        "def main():\n"
        "    server: socket.UdpSocket = socket.udp_open(\"127.0.0.1\", 0)\n"
        "    client: socket.UdpSocket = socket.udp_open(\"127.0.0.1\", 0)\n"
        "    if server.handle == int64(0):\n"
        "        return 90\n"
        "    if client.handle == int64(0):\n"
        "        return 91\n"
        "    server_port: int = socket.udp_local_port(server)\n"
        "    client_port: int = socket.udp_local_port(client)\n"
        "    _a: int = socket.udp_set_timeout(server, 10000)\n"
        "    _b: int = socket.udp_set_timeout(client, 10000)\n"
        "    sent: int = socket.sendto(client, \"127.0.0.1\", server_port, \"udp-ping\")\n"
        "    if sent != 8:\n"
        "        return 92\n"
        "    got: str = socket.recvfrom(server, 64)\n"
        "    sender: int = socket.udp_peer_port(server)\n"
        "    ip: int64 = socket.udp_peer_ip4(server)\n"
        "    back: int = socket.sendto(server, \"127.0.0.1\", sender, \"udp-pong\")\n"
        "    if back != 8:\n"
        "        return 93\n"
        "    reply: str = socket.recvfrom(client, 64)\n"
        "    _c: int = socket.udp_close(server)\n"
        "    _d: int = socket.udp_close(client)\n"
        "    if str.eq(got, \"udp-ping\") == 0:\n"
        "        return 94\n"
        "    if sender != client_port:\n"
        "        return 95\n"
        "    if ip != int64(2130706433):\n"
        "        return 96\n"
        "    return str.eq(reply, \"udp-pong\")\n"
    )
    assert _jit(tmp_path, source) == 1


@requires_gcc
def test_socket_udp_connect_then_send(tmp_path):
    source = (
        "import socket\n"
        "import str\n\n"
        "def main():\n"
        "    server: socket.UdpSocket = socket.udp_open(\"127.0.0.1\", 0)\n"
        "    client: socket.UdpSocket = socket.udp_open(\"127.0.0.1\", 0)\n"
        "    if server.handle == int64(0):\n"
        "        return 90\n"
        "    if client.handle == int64(0):\n"
        "        return 91\n"
        "    server_port: int = socket.udp_local_port(server)\n"
        "    _a: int = socket.udp_set_timeout(server, 10000)\n"
        "    if socket.udp_connect(client, \"127.0.0.1\", server_port) != 0:\n"
        "        return 92\n"
        "    payload: str = \"connected-datagram\"\n"
        "    if socket.udp_send(client, payload) != 18:\n"
        "        return 93\n"
        "    got: str = socket.recvfrom(server, 64)\n"
        "    _c: int = socket.udp_close(server)\n"
        "    _d: int = socket.udp_close(client)\n"
        "    return str.eq(got, \"connected-datagram\")\n"
    )
    assert _jit(tmp_path, source) == 1


@requires_gcc
def test_socket_udp_receives_from_python_client(tmp_path):
    port = _reserve_port()
    replies: list[bytes] = []
    failures: list[str] = []

    def client():
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # Datagrams sent before the Magic server binds are simply dropped, so
        # retry on a short per-attempt timeout instead of blocking on the first.
        sender.settimeout(0.5)
        try:
            deadline = time.monotonic() + 25.0
            while time.monotonic() < deadline:
                sender.sendto(b"from-python", ("127.0.0.1", port))
                try:
                    data, _addr = sender.recvfrom(64)
                except OSError:
                    continue
                replies.append(data)
                return
            failures.append("no reply from the Magic UDP server")
        finally:
            sender.close()

    thread = threading.Thread(target=client, daemon=True)
    thread.start()

    source = (
        "import socket\n"
        "import str\n\n"
        "def main():\n"
        f"    server: socket.UdpSocket = socket.udp_open(\"127.0.0.1\", {port})\n"
        "    if server.handle == int64(0):\n"
        "        return 90\n"
        "    _a: int = socket.udp_set_timeout(server, 20000)\n"
        "    got: str = socket.recvfrom(server, 64)\n"
        "    sender: int = socket.udp_peer_port(server)\n"
        "    if sender <= 0:\n"
        "        _t: int = socket.udp_close(server)\n"
        "        return 91\n"
        "    _b: int = socket.sendto(server, \"127.0.0.1\", sender, \"from-magic\")\n"
        "    _c: int = socket.udp_close(server)\n"
        "    return str.eq(got, \"from-python\")\n"
    )
    try:
        assert _jit(tmp_path, source) == 1
    finally:
        thread.join(timeout=30)

    assert not failures, failures
    assert replies == [b"from-magic"]
