"""Magic Debug Adapter Protocol server."""

from __future__ import annotations

import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from magic.dap.backend import BreakpointState, DebuggerBackend, create_backend, detect_debugger_backend
from magic.dap.compile import compile_debug_executable, compile_debug_source
from magic.dap.jsonrpc import JsonRpcError, make_error, make_notification, make_response, write_message


@dataclass
class PendingBreakpoint:
    source_path: str
    line: int
    verified: bool = False
    id: int = 0


@dataclass
class DebugSession:
    backend: DebuggerBackend | None = None
    executable: Path | None = None
    source_path: str | None = None
    breakpoints: dict[int, PendingBreakpoint] = field(default_factory=dict)
    stopped: bool = False
    stop_reason: str | None = None
    temp_dir: tempfile.TemporaryDirectory[str] | None = None
    next_bp_id: int = 1
    next_var_ref: int = 1000
    frame_variables: dict[int, list] = field(default_factory=dict)
    frame_var_refs: dict[int, int] = field(default_factory=dict)


class DebugAdapter:
    """JSON-RPC Debug Adapter for Magic programs."""

    def __init__(self, *, backend_factory=create_backend) -> None:
        self._backend_factory = backend_factory
        self._initialized = False
        self._session: DebugSession | None = None
        self._pending_breakpoints: list[PendingBreakpoint] = []
        self._sent_notifications: list[dict[str, Any]] = []
        self._backend_name, self._backend_path = detect_debugger_backend()

    @property
    def sent_notifications(self) -> list[dict[str, Any]]:
        return self._sent_notifications

    @property
    def backend_name(self) -> str | None:
        return self._backend_name

    def dispatch(self, message: dict[str, Any], output: TextIO | None = None) -> Any:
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

    def handle_request(self, method: str | None, params: dict[str, Any]) -> Any:
        if method == "initialize":
            return self._initialize(params)
        if not self._initialized:
            raise JsonRpcError(-32002, "Debug adapter not initialized")
        if method == "launch":
            return self._launch(params)
        if method == "setBreakpoints":
            return self._set_breakpoints(params)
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
        _ = params
        self._initialized = True
        supports_config_done = self._backend_name is not None
        return {
            "supportsConfigurationDoneRequest": supports_config_done,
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
                source_file = params.get("sourcePath") or "program.magic"
                self._emit_output("Compiling in-memory source with debug info...")
                compile_debug_source(params["source"], out_path, source_file=source_file)
                source_path = Path(source_file)
        except Exception as exc:
            temp_dir.cleanup()
            raise JsonRpcError(-32603, f"compile failed: {exc}") from exc

        session = DebugSession(
            backend=backend,
            executable=out_path,
            source_path=source_file,
            temp_dir=temp_dir,
        )
        for pending in self._pending_breakpoints:
            session.breakpoints[pending.id] = pending
        self._pending_breakpoints.clear()
        self._session = session

        args = params.get("args") or []
        backend.launch(str(out_path), args=args)
        for bp in session.breakpoints.values():
            state = backend.set_breakpoint(bp.source_path, bp.line)
            bp.verified = state.verified
        return {"success": True}

    def _set_breakpoints(self, params: dict[str, Any]) -> dict[str, Any]:
        source = params.get("source") or {}
        source_path = source.get("path")
        if not source_path:
            raise JsonRpcError(-32602, "setBreakpoints requires source.path")

        session = self._session
        breakpoints = params.get("breakpoints") or []
        response_breakpoints: list[dict[str, Any]] = []
        next_bp_id = session.next_bp_id if session is not None else len(self._pending_breakpoints) + 1

        for bp in breakpoints:
            line = int(bp["line"])
            bp_id = next_bp_id
            next_bp_id += 1
            pending = PendingBreakpoint(source_path=source_path, line=line, id=bp_id)
            verified = False
            if session is not None:
                session.breakpoints[bp_id] = pending
                session.next_bp_id = next_bp_id
                if session.backend is not None and session.backend.name != "unavailable":
                    state = session.backend.set_breakpoint(source_path, line)
                    verified = state.verified
                    pending.verified = verified
            else:
                self._pending_breakpoints.append(pending)
            response_breakpoints.append(
                {
                    "id": bp_id,
                    "verified": verified,
                    "line": line,
                }
            )
        return {"breakpoints": response_breakpoints}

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
                    "line": frame.line,
                    "column": frame.column,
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
        return {}

    def _ensure_session(self) -> DebugSession:
        if self._session is None:
            raise JsonRpcError(-32002, "no active debug session")
        return self._session

    def _emit_stopped(self, reason: str) -> None:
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
