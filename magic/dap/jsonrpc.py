"""Minimal JSON-RPC 2.0 with DAP Content-Length framing (stdio)."""

from __future__ import annotations

import json
import sys
from typing import Any, BinaryIO, TextIO


class JsonRpcError(Exception):
    def __init__(self, code: int, message: str, data: Any | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def encode_message(payload: dict[str, Any]) -> bytes:
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    return header + body


def decode_message(stream: BinaryIO) -> dict[str, Any] | None:
    header_lines: list[str] = []
    while True:
        line = stream.readline()
        if not line:
            return None
        decoded = line.decode("ascii", errors="replace").rstrip("\r\n")
        if decoded == "":
            break
        header_lines.append(decoded)

    content_length = None
    for header in header_lines:
        name, _, value = header.partition(":")
        if name.strip().lower() == "content-length":
            content_length = int(value.strip())
    if content_length is None:
        raise JsonRpcError(-32700, "Missing Content-Length header")

    body = stream.read(content_length)
    if len(body) != content_length:
        return None
    return json.loads(body.decode("utf-8"))


def write_message(stream: TextIO, payload: dict[str, Any]) -> None:
    data = encode_message(payload)
    buffer = getattr(stream, "buffer", None)
    if buffer is not None:
        buffer.write(data)
        buffer.flush()
    else:
        stream.write(data.decode("utf-8"))
        stream.flush()


def make_response(request_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def make_error(request_id: Any, code: int, message: str, data: Any | None = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def make_notification(method: str, params: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "method": method, "params": params}


def make_event(event: str, body: Any) -> dict[str, Any]:
    return {"type": "event", "seq": 0, "event": event, "body": body}


def run_stdio_loop(
    handler: Any,
    *,
    input_stream: BinaryIO | None = None,
    output_stream: TextIO | None = None,
) -> None:
    inp = input_stream or sys.stdin.buffer
    out = output_stream or sys.stdout
    seq = 0
    while True:
        message = decode_message(inp)
        if message is None:
            break
        seq = handler.dispatch(message, out, seq)
