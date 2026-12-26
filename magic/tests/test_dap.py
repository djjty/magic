"""Tests for Magic DAP debug adapter."""

from __future__ import annotations

import io
import shutil
from pathlib import Path

import pytest

from magic.dap.backend import UnavailableBackend, create_backend, detect_debugger_backend
from magic.dap.jsonrpc import decode_message, encode_message
from magic.dap.server import DebugAdapter


HAS_GDB = shutil.which("gdb") is not None
HAS_GCC = shutil.which("gcc") is not None


def _req(adapter: DebugAdapter, method: str, params: dict | None = None, request_id: int = 1):
    return adapter.dispatch(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params or {},
        }
    )


def test_jsonrpc_framing_roundtrip():
    payload = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    encoded = encode_message(payload)
    decoded = decode_message(io.BytesIO(encoded))
    assert decoded == payload


def test_initialize_reports_capabilities():
    adapter = DebugAdapter()
    result = _req(adapter, "initialize")["result"]
    assert "supportsConfigurationDoneRequest" in result


def test_launch_without_backend_degrades_gracefully():
    adapter = DebugAdapter(backend_factory=lambda: UnavailableBackend("no debugger in test"))
    _req(adapter, "initialize")
    result = _req(
        adapter,
        "launch",
        {
            "program": "sample.magic",
            "source": "def main() -> int:\n    return 0\n",
            "sourcePath": "sample.magic",
        },
    )["result"]
    assert result["success"] is False
    assert "no debugger" in result["message"]
    outputs = [n for n in adapter.sent_notifications if n["method"] == "output"]
    assert outputs


def test_set_breakpoints_before_launch():
    adapter = DebugAdapter(backend_factory=lambda: UnavailableBackend("no debugger"))
    _req(adapter, "initialize")
    result = _req(
        adapter,
        "setBreakpoints",
        {
            "source": {"path": "bp.magic"},
            "breakpoints": [{"line": 1}],
        },
        request_id=2,
    )["result"]
    assert result["breakpoints"][0]["line"] == 1
    assert result["breakpoints"][0]["verified"] is False


@pytest.mark.skipif(not HAS_GDB or not HAS_GCC, reason="gdb/gcc required for live debug session")
def test_gdb_launch_breakpoint_continue(tmp_path: Path):
    source_path = tmp_path / "debug.magic"
    source_text = (
        "def main() -> int:\n"
        "    x: int = 1\n"
        "    y: int = x + 1\n"
        "    return y\n"
    )
    source_path.write_text(source_text, encoding="utf-8")

    adapter = DebugAdapter()
    _req(adapter, "initialize")
    _req(
        adapter,
        "setBreakpoints",
        {
            "source": {"path": str(source_path.resolve())},
            "breakpoints": [{"line": 2}],
        },
        request_id=2,
    )
    launch = _req(adapter, "launch", {"program": str(source_path)}, request_id=3)["result"]
    assert launch["success"] is True
    _req(adapter, "configurationDone", request_id=4)

    stopped = [n for n in adapter.sent_notifications if n["method"] == "stopped"]
    assert stopped, "expected stopped event after configurationDone"

    threads = _req(adapter, "threads", request_id=5)["result"]
    assert threads["threads"]

    stack = _req(adapter, "stackTrace", {"threadId": 1}, request_id=6)["result"]
    assert stack["stackFrames"]
    assert stack["stackFrames"][0]["name"] == "main"

    _req(adapter, "continue", {"threadId": 1}, request_id=7)
    _req(adapter, "disconnect", request_id=8)


def test_detect_debugger_backend():
    name, path = detect_debugger_backend()
    if HAS_GDB:
        assert name == "gdb"
        assert path is not None
    else:
        assert name is None or name == "lldb"


def test_create_backend_matches_environment():
    backend = create_backend()
    if HAS_GDB:
        assert backend.name == "gdb"
    else:
        assert backend.name == "unavailable"


def test_debug_info_includes_statement_line():
    from magic.codegen import LLVMCodeGen
    from magic.compile import _prepare_program
    from magic.lexer import lex
    from magic.parser import Parser

    source = (
        "def main() -> int:\n"
        "    x: int = 1\n"
        "    return x\n"
    )
    program = Parser(lex(source)).parse()
    program = _prepare_program(program)
    program.source_file = "sample.magic"
    ir = LLVMCodeGen().emit_module(program, emit_debug_info=True)
    assert "DISubprogram" in ir
    assert "!DILocation" in ir
    assert "line: 3" in ir
