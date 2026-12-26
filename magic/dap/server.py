"""Magic Debug Adapter Protocol server."""

from __future__ import annotations

import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from magic.ast_nodes import ErrorStmt, Pass, Stmt
from magic.ast_walk import iter_stmt_body_owners, map_stmts
from magic.dap.backend import BreakpointState, DebuggerBackend, create_backend, detect_debugger_backend
from magic.dap.compile import compile_debug_executable, compile_debug_source
from magic.dap.jsonrpc import JsonRpcError, make_error, make_notification, make_response, write_message
from magic.errors import MagicError
from magic.parser import parse_source


@dataclass
class PendingBreakpoint:
    source_path: str
    line: int
    id: int
    state: BreakpointState | None = None


@dataclass
class DebugSession:
    backend: DebuggerBackend | None = None
    executable: Path | None = None
    source_path: str | None = None
    source_text: str | None = None
    stopped: bool = False
    stop_reason: str | None = None
    temp_dir: tempfile.TemporaryDirectory[str] | None = None
    next_var_ref: int = 1000
    frame_variables: dict[int, list] = field(default_factory=dict)
    frame_var_refs: dict[int, int] = field(default_factory=dict)


class DebugAdapter:
    """JSON-RPC Debug Adapter for Magic programs."""

    def __init__(self, *, backend_factory=create_backend) -> None:
        self._backend_factory = backend_factory
        self._initialized = False
        self._session: DebugSession | None = None
        self._breakpoints: dict[Path, list[PendingBreakpoint]] = {}
        self._next_bp_id = 1
        self._next_seq = 1
        self._line_offset = 0
        self._column_offset = 0
        self._sent_notifications: list[dict[str, Any]] = []
        self._backend_name, self._backend_path = detect_debugger_backend()

    @property
    def sent_notifications(self) -> list[dict[str, Any]]:
        return self._sent_notifications

    @property
    def backend_name(self) -> str | None:
        return self._backend_name

    def dispatch(self, message: dict[str, Any], output: TextIO | None = None) -> Any:
        if message.get("type") == "request":
            return self._dispatch_dap(message, output)
        if "id" in message:
            request_id = message["id"]
            try:
                result = self.handle_request(message.get("method"), message.get("params") or {})
                response = make_response(request_id, result)
            except JsonRpcError as exc:
                response = make_error(request_id, exc.code, exc.message, exc.data)
            except Exception as exc:  # pragma: no cover
                response = make_error(request_id, -32603, str(exc))
            if output is not None:
                write_message(output, response)
            return response

        self.handle_notification(message.get("method"), message.get("params") or {})
        return None

    def _dispatch_dap(self, message: dict[str, Any], output: TextIO | None) -> dict[str, Any]:
        command = message["command"]
        response = {
            "type": "response", "seq": self._next_seq, "request_seq": message["seq"],
            "command": command, "success": True,
        }
        self._next_seq += 1
        notification_start = len(self._sent_notifications)
        try:
            result = self.handle_request(command, message.get("arguments") or {})
            if command == "launch":
                if not result["success"]:
                    raise JsonRpcError(-32603, result["message"])
                self._send_notification("initialized", {})
                result = {}
            response["body"] = result
        except Exception as exc:
            response.update(success=False, message=str(exc))
        if output is not None:
            write_message(output, response)
            for notification in self._sent_notifications[notification_start:]:
                write_message(output, {
                    "type": "event", "seq": self._next_seq,
                    "event": notification["method"], "body": notification["params"],
                })
                self._next_seq += 1
        return response

    def handle_request(self, method: str | None, params: dict[str, Any]) -> Any:
        if method == "initialize":
            return self._initialize(params)
        if not self._initialized:
            raise JsonRpcError(-32002, "Debug adapter not initialized")
        if method == "launch":
            return self._launch(params)
        if method == "setBreakpoints":
            return self._set_breakpoints(params)
        if method == "breakpointLocations":
            return self._breakpoint_locations(params)
        if method == "configurationDone":
            return self._configuration_done()
        if method == "threads":
            return self._threads()
        if method == "stackTrace":
            return self._stack_trace(params)
        if method == "scopes":
            return self._scopes(params)
        if method == "variables":
            return self._variables(params)
        if method == "continue":
            return self._continue(params)
        if method == "next":
            return self._next(params)
        if method == "stepIn":
            return self._step_in(params)
        if method == "stepOut":
            return self._step_out(params)
        if method == "disconnect":
            return self._disconnect(params)
        raise JsonRpcError(-32601, f"Method not found: {method}")

    def handle_notification(self, method: str | None, params: dict[str, Any]) -> None:
        _ = params
        if method == "terminate":
            self._disconnect({})

    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        self._line_offset = 0 if params.get("linesStartAt1", True) else 1
        self._column_offset = 0 if params.get("columnsStartAt1", True) else 1
        self._initialized = True
        return {
            "supportsConfigurationDoneRequest": True,
            "supportsBreakpointLocationsRequest": True,
            "supportsEvaluateForHovers": False,
            "supportsSetVariable": False,
            "supportsRestartRequest": False,
            "supportsStepBack": False,
        }

    def _launch(self, params: dict[str, Any]) -> dict[str, Any]:
        program = params.get("program")
        if not program and not params.get("source"):
            raise JsonRpcError(-32602, "launch requires program (path to .magic) or source")

        backend = self._backend_factory()
        if backend.name == "unavailable":
            reason = getattr(backend, "reason", "no available debug backend")
            self._emit_output(f"Warning: {reason}", category="console")
            return {"success": False, "message": reason}

        temp_dir = tempfile.TemporaryDirectory(prefix="magic-dap-")
        out_path = Path(temp_dir.name) / ("program.exe" if sys.platform == "win32" else "program")

        try:
            if program:
                source_path = Path(program).resolve()
                self._emit_output(f"Compiling {source_path} with debug info...")
                compile_debug_executable(source_path, out_path)
                source_file = str(source_path)
            else:
                source_file = str(Path(params.get("sourcePath") or "program.magic").resolve())
                self._emit_output("Compiling in-memory source with debug info...")
                compile_debug_source(params["source"], out_path, source_file=source_file)
        except Exception as exc:
            temp_dir.cleanup()
            raise JsonRpcError(-32603, f"compile failed: {exc}") from exc

        session = DebugSession(
            backend=backend,
            executable=out_path,
            source_path=source_file,
            source_text=None if program else params["source"],
            temp_dir=temp_dir,
        )
        try:
            backend.launch(str(out_path), args=[str(arg) for arg in params.get("args") or []])
            for breakpoints in self._breakpoints.values():
                for bp in breakpoints:
                    self._bind_breakpoint(backend, bp)
        except Exception:
            backend.dispose()
            temp_dir.cleanup()
            for breakpoints in self._breakpoints.values():
                for bp in breakpoints:
                    bp.state = None
            raise
        self._session = session
        for breakpoints in self._breakpoints.values():
            for bp in breakpoints:
                self._send_notification("breakpoint", {
                    "reason": "changed", "breakpoint": self._breakpoint_response(bp),
                })
        return {"success": True}

    def _set_breakpoints(self, params: dict[str, Any]) -> dict[str, Any]:
        path = self._request_source_path(params)
        requested = params.get("breakpoints")
        if requested is None:
            requested = [{"line": line} for line in params.get("lines") or []]
        lines = [int(bp["line"]) + self._line_offset for bp in requested]
        backend = self._session.backend if self._session is not None else None
        old = self._breakpoints.pop(path, [])
        if backend is not None:
            for bp in old:
                if bp.state is not None and bp.state.id:
                    backend.remove_breakpoint(bp.state.id)
        current: list[PendingBreakpoint] = []
        if lines:
            self._breakpoints[path] = current
        for line in lines:
            bp = PendingBreakpoint(str(path), line, self._next_bp_id)
            self._next_bp_id += 1
            current.append(bp)
            if backend is not None:
                self._bind_breakpoint(backend, bp)
        return {"breakpoints": [self._breakpoint_response(bp) for bp in current]}

    @staticmethod
    def _request_source_path(params: dict[str, Any]) -> Path:
        source_path = (params.get("source") or {}).get("path")
        if not source_path:
            raise JsonRpcError(-32602, "breakpoint request requires source.path")
        return Path(source_path).resolve()

    @staticmethod
    def _bind_breakpoint(backend: DebuggerBackend, bp: PendingBreakpoint) -> None:
        if bp.line > 0:
            bp.state = backend.set_breakpoint(bp.source_path, bp.line)

    def _breakpoint_response(self, bp: PendingBreakpoint) -> dict[str, Any]:
        state = bp.state
        response = {
            "id": bp.id,
            "verified": state.verified if state else False,
            "line": (state.line if state and state.verified else bp.line) - self._line_offset,
        }
        message = state.message if state else (
            "Line is outside the source file" if bp.line < 1 else "Awaiting a debugger binding"
        )
        if message:
            response["message"] = message
        return response

    def _breakpoint_locations(self, params: dict[str, Any]) -> dict[str, Any]:
        path = self._request_source_path(params)
        start = int(params["line"]) + self._line_offset
        end = int(params.get("endLine", params["line"])) + self._line_offset
        session = self._session
        lines = session.backend.breakpoint_lines(str(path)) if session and session.backend else None
        if lines is None:
            # Candidate locations only; verification requires a native line table.
            lines = set()
            try:
                text = session.source_text if session and session.source_path == str(path) else None
                if text is None:
                    text = path.read_text(encoding="utf-8")
                program = parse_source(text, source_file=str(path), recover=True).program
                def collect(stmt: Stmt) -> list[Stmt]:
                    if stmt.line is not None and not isinstance(stmt, (ErrorStmt, Pass)):
                        lines.add(stmt.line)
                    return [stmt]
                for owner, attr in iter_stmt_body_owners(program):
                    map_stmts(getattr(owner, attr), collect)
            except (OSError, UnicodeError, MagicError):
                pass
        return {"breakpoints": [{"line": line - self._line_offset} for line in sorted(lines) if start <= line <= end]}

    def _configuration_done(self) -> dict[str, Any]:
        session = self._ensure_session()
        if session.backend is None or session.backend.name == "unavailable":
            return {}
        session.backend.run_to_entry()
        if session.backend.is_stopped():
            session.stopped = True
            session.stop_reason = session.backend.stop_reason() or "entry"
            self._emit_stopped(session.stop_reason)
        return {}

    def _threads(self) -> dict[str, Any]:
        session = self._ensure_session()
        if session.backend is None or session.backend.name == "unavailable":
            return {"threads": [{"id": 1, "name": "Main"}]}
        threads = session.backend.threads()
        return {"threads": threads}

    def _stack_trace(self, params: dict[str, Any]) -> dict[str, Any]:
        _ = params.get("threadId", 1)
        session = self._ensure_session()
        if session.backend is None or session.backend.name == "unavailable":
            return {"stackFrames": [], "totalFrames": 0}
        frames = session.backend.stack_trace()
        session.frame_variables.clear()
        session.frame_var_refs.clear()
        stack_frames: list[dict[str, Any]] = []
        for frame in frames:
            var_ref = session.next_var_ref
            session.next_var_ref += 1
            variables = session.backend.variables(frame.id)
            session.frame_variables[var_ref] = variables
            session.frame_var_refs[frame.id] = var_ref
            stack_frames.append(
                {
                    "id": frame.id,
                    "name": frame.name,
                    "line": frame.line - self._line_offset,
                    "column": frame.column - self._column_offset,
                    "source": {
                        "path": frame.source_path or session.source_path,
                    },
                }
            )
        return {"stackFrames": stack_frames, "totalFrames": len(stack_frames)}

    def _scopes(self, params: dict[str, Any]) -> dict[str, Any]:
        session = self._ensure_session()
        frame_id = int(params.get("frameId", 0))
        var_ref = session.frame_var_refs.get(frame_id, frame_id + 1000)
        return {
            "scopes": [
                {
                    "name": "Locals",
                    "variablesReference": var_ref,
                    "expensive": False,
                }
            ]
        }

    def _variables(self, params: dict[str, Any]) -> dict[str, Any]:
        session = self._ensure_session()
        ref = int(params.get("variablesReference", 0))
        frame_id = ref - 1000
        variables = []
        if session.backend is not None and session.backend.name != "unavailable":
            for var in session.backend.variables(frame_id):
                variables.append(
                    {
                        "name": var.name,
                        "value": var.value,
                        "type": var.type_name or "",
                        "variablesReference": 0,
                    }
                )
        stored = session.frame_variables.get(ref, [])
        for var in stored:
            variables.append(
                {
                    "name": var.name,
                    "value": var.value,
                    "type": var.type_name or "",
                    "variablesReference": 0,
                }
            )
        return {"variables": variables}

    def _continue(self, params: dict[str, Any]) -> dict[str, Any]:
        _ = params.get("threadId", 1)
        session = self._ensure_session()
        if session.backend is None or session.backend.name == "unavailable":
            raise JsonRpcError(-32603, "no available debug backend")
        session.backend.continue_execution()
        session.stopped = session.backend.is_stopped()
        if session.stopped:
            session.stop_reason = session.backend.stop_reason() or "breakpoint"
            self._emit_stopped(session.stop_reason)
        else:
            self._emit_continued()
        return {"allThreadsContinued": True}

    def _next(self, params: dict[str, Any]) -> dict[str, Any]:
        _ = params.get("threadId", 1)
        session = self._ensure_session()
        if session.backend is None or session.backend.name == "unavailable":
            raise JsonRpcError(-32603, "no available debug backend")
        session.backend.step_over()
        session.stopped = session.backend.is_stopped()
        if session.stopped:
            session.stop_reason = session.backend.stop_reason() or "step"
            self._emit_stopped(session.stop_reason)
        return {}

    def _step_in(self, params: dict[str, Any]) -> dict[str, Any]:
        _ = params.get("threadId", 1)
        session = self._ensure_session()
        if session.backend is None or session.backend.name == "unavailable":
            raise JsonRpcError(-32603, "no available debug backend")
        session.backend.step_in()
        session.stopped = session.backend.is_stopped()
        if session.stopped:
            session.stop_reason = session.backend.stop_reason() or "step"
            self._emit_stopped(session.stop_reason)
        return {}

    def _step_out(self, params: dict[str, Any]) -> dict[str, Any]:
        _ = params.get("threadId", 1)
        session = self._ensure_session()
        if session.backend is None or session.backend.name == "unavailable":
            raise JsonRpcError(-32603, "no available debug backend")
        session.backend.step_out()
        session.stopped = session.backend.is_stopped()
        if session.stopped:
            session.stop_reason = session.backend.stop_reason() or "step"
            self._emit_stopped(session.stop_reason)
        return {}

    def _disconnect(self, params: dict[str, Any]) -> dict[str, Any]:
        _ = params
        if self._session is not None:
            if self._session.backend is not None:
                self._session.backend.dispose()
            if self._session.temp_dir is not None:
                self._session.temp_dir.cleanup()
            self._session = None
        self._breakpoints.clear()
        return {}

    def _ensure_session(self) -> DebugSession:
        if self._session is None:
            raise JsonRpcError(-32002, "no active debug session")
        return self._session

    def _emit_stopped(self, reason: str) -> None:
        if reason in {"exited", "exited-normally", "exited-signalled"}:
            self._send_notification("terminated", {})
            return
        reason = {
            "breakpoint-hit": "breakpoint", "end-stepping-range": "step",
            "function-finished": "step", "signal-received": "exception",
        }.get(reason, reason)
        self._send_notification(
            "stopped",
            {
                "reason": reason,
                "threadId": 1,
                "allThreadsStopped": True,
            },
        )

    def _emit_continued(self) -> None:
        self._send_notification("continued", {"threadId": 1, "allThreadsContinued": True})

    def _emit_output(self, text: str, *, category: str = "stdout") -> None:
        self._send_notification("output", {"category": category, "output": text + "\n"})

    def _send_notification(self, method: str, params: Any) -> None:
        self._sent_notifications.append(make_notification(method, params))
