"""Tests for Magic DAP debug adapter."""

from __future__ import annotations

import io
import shutil
from pathlib import Path

import pytest

from magic.dap.backend import GdbMiBackend, UnavailableBackend, create_backend, detect_debugger_backend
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


def test_gdb_reports_resolved_and_pending_locations(monkeypatch):
    backend = GdbMiBackend("gdb-mock")
    results = iter([
        '1^done,bkpt={number="7",addr="0x1",file="test.magic",line="15"}',
        '2^done,bkpt={number="8",addr="<PENDING>",pending="test.magic:20",line="20"}',
        '3^error,msg="No source file named missing.magic."',
    ])
    commands = []

    def mi(command):
        commands.append(command)
        return "", next(results)

    monkeypatch.setattr(backend, "_mi", mi)
    state = backend.set_breakpoint(r"C:\project space\test.magic", 12)
    assert (state.id, state.line, state.verified) == (7, 15, True)
    state = backend.set_breakpoint("test.magic", 20)
    assert (state.id, state.line, state.verified) == (8, 20, False)
    assert backend.set_breakpoint("missing.magic", 3).verified is False
    assert commands[0] == '-break-insert -f --source "C:/project space/test.magic" --line 12'
    assert len(commands) == 3  # never manufacture a breakpoint at main


def test_wire_breakpoint_locations_without_gdb_and_zero_based_lines(tmp_path):
    path = tmp_path / "source.magic"
    path.write_text("# header\n\ndef main() -> int:\n    # comment\n    return 0\n", encoding="utf-8")
    adapter = DebugAdapter(backend_factory=lambda: UnavailableBackend("no debugger"))
    stream = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
    adapter.dispatch({
        "type": "request", "seq": 10, "command": "initialize",
        "arguments": {"linesStartAt1": False},
    }, stream)
    adapter.dispatch({
        "type": "request", "seq": 11, "command": "breakpointLocations",
        "arguments": {"source": {"path": str(path)}, "line": 0, "endLine": 4},
    }, stream)
    adapter.dispatch({
        "type": "request", "seq": 12, "command": "setBreakpoints",
        "arguments": {"source": {"path": str(path)}, "breakpoints": [{"line": 4}]},
    }, stream)
    stream.flush()
    stream.buffer.seek(0)
    init, locations, breakpoints = [decode_message(stream.buffer) for _ in range(3)]
    assert init["type"] == "response" and init["body"]["supportsBreakpointLocationsRequest"]
    assert locations["request_seq"] == 11 and locations["body"]["breakpoints"] == [{"line": 4}]
    assert breakpoints["request_seq"] == 12
    assert breakpoints["body"]["breakpoints"][0]["line"] == 4
    assert breakpoints["body"]["breakpoints"][0]["verified"] is False


@pytest.mark.skipif(not HAS_GDB or not HAS_GCC, reason="gdb/gcc required for live debug session")
def test_gdb_launch_breakpoint_continue(tmp_path: Path):
    source_path = tmp_path / "debug 源码.magic"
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
            "breakpoints": [{"line": 2}, {"line": 4}],
        },
        request_id=2,
    )
    try:
        wire = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        launch = adapter.dispatch({
            "type": "request", "seq": 3, "command": "launch",
            "arguments": {"program": str(source_path)},
        }, wire)
        assert launch["success"] is True
        wire.buffer.seek(0)
        assert decode_message(wire.buffer) == launch
        events = []
        while (event := decode_message(wire.buffer)) is not None:
            events.append(event["event"])
        assert "initialized" in events and "breakpoint" in events
        bound = [n["params"]["breakpoint"] for n in adapter.sent_notifications if n["method"] == "breakpoint"]
        assert [bp["line"] for bp in bound if bp["verified"]] == [2, 4]
        source = {"path": str(source_path)}
        live_locations = _req(adapter, "breakpointLocations", {
            "source": source, "line": 2, "endLine": 4,
        })["result"]
        assert [bp["line"] for bp in live_locations["breakpoints"]] == [2, 3, 4]
        # Replacing the list for this file must remove both old gdb breakpoints.
        applied = _req(adapter, "setBreakpoints", {
            "source": source, "breakpoints": [{"line": 3}],
        })["result"]["breakpoints"][0]
        assert applied["verified"] and applied["line"] == 3
        missing = _req(adapter, "setBreakpoints", {
            "source": {"path": str(tmp_path / "unknown.magic")}, "breakpoints": [{"line": 1}],
        })["result"]["breakpoints"][0]
        assert not missing["verified"]
        _req(adapter, "configurationDone", request_id=4)
        stopped = [n for n in adapter.sent_notifications if n["method"] == "stopped"]
        assert stopped[0]["params"]["reason"] == "breakpoint"
        assert _req(adapter, "threads", request_id=5)["result"]["threads"]
        frame = _req(adapter, "stackTrace", {"threadId": 1}, request_id=6)["result"]["stackFrames"][0]
        assert frame["name"] == "main" and frame["line"] == 3
        assert Path(frame["source"]["path"]).resolve() == source_path
        _req(adapter, "continue", {"threadId": 1}, request_id=7)
        assert adapter.sent_notifications[-1]["method"] == "terminated"
    finally:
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
