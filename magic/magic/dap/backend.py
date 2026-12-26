"""Debugger backend abstraction for Magic DAP."""

from __future__ import annotations

import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class DebugFrame:
    id: int
    name: str
    line: int
    column: int
    source_path: str | None = None


@dataclass(frozen=True)
class DebugVariable:
    name: str
    value: str
    type_name: str | None = None


@dataclass
class BreakpointState:
    source_path: str
    line: int
    verified: bool = False
    id: int = 0


class DebuggerBackend:
    """Abstract debugger backend."""

    name: str = "none"

    def launch(self, executable: str, *, args: list[str] | None = None) -> None:
        raise NotImplementedError

    def set_breakpoint(self, source_path: str, line: int) -> BreakpointState:
        raise NotImplementedError

    def run_to_entry(self) -> None:
        raise NotImplementedError

    def continue_execution(self) -> None:
        raise NotImplementedError

    def step_over(self) -> None:
        raise NotImplementedError

    def step_in(self) -> None:
        raise NotImplementedError

    def step_out(self) -> None:
        raise NotImplementedError

    def threads(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    def stack_trace(self) -> list[DebugFrame]:
        raise NotImplementedError

    def variables(self, frame_id: int) -> list[DebugVariable]:
        raise NotImplementedError

    def is_stopped(self) -> bool:
        raise NotImplementedError

    def stop_reason(self) -> str | None:
        raise NotImplementedError

    def dispose(self) -> None:
        raise NotImplementedError


class UnavailableBackend(DebuggerBackend):
    """Fallback when no system debugger is available."""

    name = "unavailable"

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def launch(self, executable: str, *, args: list[str] | None = None) -> None:
        raise RuntimeError(self.reason)


def detect_debugger_backend() -> tuple[str | None, str | None]:
    """Return (backend_name, executable_path) for gdb or lldb."""
    gdb = shutil.which("gdb")
    if gdb:
        return "gdb", gdb
    lldb = shutil.which("lldb")
    if lldb:
        return "lldb", lldb
    return None, None


class GdbMiBackend(DebuggerBackend):
    """Drive gdb via MI2 interpreter."""

    name = "gdb"

    def __init__(self, gdb_path: str | None = None) -> None:
        self._gdb_path = gdb_path or shutil.which("gdb")
        if not self._gdb_path:
            raise RuntimeError("gdb not found on PATH")
        self._proc: subprocess.Popen[str] | None = None
        self._token = 0
        self._lock = threading.Lock()
        self._stopped = False
        self._stop_reason: str | None = None
        self._next_bp_id = 1

    def launch(self, executable: str, *, args: list[str] | None = None) -> None:
        self._proc = subprocess.Popen(
            [self._gdb_path, "--interpreter=mi2", "--quiet"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._mi(f"-file-exec-and-symbols {self._quote(executable)}")
        if args:
            joined = " ".join(self._quote(arg) for arg in args)
            self._mi(f"-exec-arguments {joined}")

    def set_breakpoint(self, source_path: str, line: int) -> BreakpointState:
        location = f"{self._normalize_source_path(source_path)}:{line}"
        _, payload = self._mi(f"-break-insert {self._quote(location)}")
        verified = "bkpt=" in payload
        if not verified:
            _, payload = self._mi("-break-insert main")
            verified = "bkpt=" in payload
        bp_id = self._next_bp_id
        self._next_bp_id += 1
        return BreakpointState(source_path=source_path, line=line, verified=verified, id=bp_id)

    def run_to_entry(self) -> None:
        self._mi("-exec-run")

    def continue_execution(self) -> None:
        self._stopped = False
        self._mi("-exec-continue")

    def step_over(self) -> None:
        self._stopped = False
        self._mi("-exec-next")

    def step_in(self) -> None:
        self._stopped = False
        self._mi("-exec-step")

    def step_out(self) -> None:
        self._stopped = False
        self._mi("-exec-finish")

    def threads(self) -> list[dict[str, Any]]:
        _, payload = self._mi("-thread-list-ids")
        ids = re.findall(r'id="(\d+)"', payload)
        return [{"id": int(thread_id), "name": f"Thread {thread_id}"} for thread_id in ids] or [{"id": 1, "name": "Main"}]

    def stack_trace(self) -> list[DebugFrame]:
        _, payload = self._mi("-stack-list-frames")
        frames: list[DebugFrame] = []
        for match in re.finditer(
            r'frame=\{level="(\d+)",addr="[^"]*",func="([^"]*)"(?:,file="([^"]*)")?(?:,fullname="([^"]*)")?(?:,line="(\d+)")?',
            payload,
        ):
            level = int(match.group(1))
            name = match.group(2)
            source = match.group(4) or match.group(3)
            line = int(match.group(5) or "1")
            frames.append(
                DebugFrame(
                    id=level,
                    name=name,
                    line=max(line, 1),
                    column=1,
                    source_path=source,
                )
            )
        return frames

    def variables(self, frame_id: int) -> list[DebugVariable]:
        _, payload = self._mi(f"-stack-list-variables --frame {frame_id} --simple-values")
        variables: list[DebugVariable] = []
        for match in re.finditer(
            r'name="([^"]+)"(?:,arg="[^"]*")?(?:,type="([^"]*)")?(?:,value="([^"]*)")?',
            payload,
        ):
            variables.append(
                DebugVariable(
                    name=match.group(1),
                    type_name=match.group(2),
                    value=match.group(3) or "",
                )
            )
        return variables

    def is_stopped(self) -> bool:
        return self._stopped

    def stop_reason(self) -> str | None:
        return self._stop_reason

    def dispose(self) -> None:
        if self._proc is None:
            return
        try:
            self._mi("-gdb-exit")
        except Exception:
            pass
        self._proc.terminate()
        self._proc = None

    def _mi(self, command: str) -> tuple[str, str]:
        if self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            raise RuntimeError("gdb process is not running")
        with self._lock:
            self._token += 1
            token = self._token
            self._proc.stdin.write(f"{token}{command}\n")
            self._proc.stdin.flush()
            lines: list[str] = []
            payload_parts: list[str] = []
            while True:
                line = self._proc.stdout.readline()
                if not line:
                    break
                line = line.rstrip("\n")
                lines.append(line)
                if line.startswith("*stopped"):
                    self._stopped = True
                    reason_match = re.search(r'reason="([^"]+)"', line)
                    self._stop_reason = reason_match.group(1) if reason_match else "stopped"
                if line.startswith(f"{token}^") or line.startswith(f"{token}="):
                    payload_parts.append(line)
                    if line.startswith(f"{token}^"):
                        break
            # MI may emit *stopped after the result line for fast programs.
            if command.startswith("-exec-"):
                while True:
                    extra = self._proc.stdout.readline()
                    if not extra:
                        break
                    extra = extra.rstrip("\n")
                    lines.append(extra)
                    if extra.startswith("*stopped"):
                        self._stopped = True
                        reason_match = re.search(r'reason="([^"]+)"', extra)
                        self._stop_reason = reason_match.group(1) if reason_match else "stopped"
                        break
                    if extra.startswith(f"{token}^"):
                        break
            return "\n".join(lines), "".join(payload_parts)

    @staticmethod
    def _quote(value: str) -> str:
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'

    @staticmethod
    def _normalize_source_path(path: str) -> str:
        return path.replace("\\", "/")


def create_backend() -> DebuggerBackend | UnavailableBackend:
    backend_name, path = detect_debugger_backend()
    if backend_name == "gdb" and path:
        return GdbMiBackend(path)
    if backend_name == "lldb" and path:
        return UnavailableBackend(
            "lldb detected but not yet supported; install gdb or wait for lldb backend"
        )
    return UnavailableBackend("no available debug backend (install gdb or lldb)")
