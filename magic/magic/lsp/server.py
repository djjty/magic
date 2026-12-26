"""Magic Language Server."""

from __future__ import annotations

from pathlib import Path
from typing import Any, TextIO
from urllib.parse import unquote, urlparse

from magic._version import __version__
from magic.diagnostics import Diagnostic, DiagnosticSeverity, SymbolInfo, SymbolKind
from magic.lsp.analysis import AnalysisResult, analyze_source
from magic.lsp.index import SEMANTIC_TOKEN_MODIFIERS, SEMANTIC_TOKEN_TYPES, encode_semantic_tokens
from magic.lsp.jsonrpc import (
    JsonRpcError,
    make_error,
    make_notification,
    make_response,
    write_message,
)
from magic.tokens import TokenKind

_MAGIC_KEYWORDS = sorted(
    {
        kind.name.lower()
        for kind in TokenKind
        if kind.name
        not in {
            "NUMBER",
            "FLOAT",
            "STRING",
            "NAME",
            "NEWLINE",
            "INDENT",
            "DEDENT",
            "EOF",
            "PLUS",
            "MINUS",
            "STAR",
            "SLASH",
            "ASSIGN",
            "COLON",
            "LPAREN",
            "RPAREN",
            "LBRACKET",
            "RBRACKET",
            "COMMA",
            "DOT",
            "ARROW",
            "LT",
            "LE",
            "GT",
            "GE",
            "EQ",
            "NE",
        }
    }
)

_STDLIB_MODULES = sorted(
    path.stem for path in (Path(__file__).resolve().parent.parent / "stdlib").glob("*.magic")
)

_LSP_SEVERITY = {
    DiagnosticSeverity.ERROR: 1,
    DiagnosticSeverity.WARNING: 2,
    DiagnosticSeverity.INFO: 3,
    DiagnosticSeverity.HINT: 4,
}

_SYMBOL_KIND_TO_LSP = {
    SymbolKind.CLASS: 5,
    SymbolKind.FUNCTION: 12,
    SymbolKind.METHOD: 6,
    SymbolKind.PARAMETER: 13,
    SymbolKind.VARIABLE: 13,
    SymbolKind.TYPE_ALIAS: 13,
    SymbolKind.FIELD: 8,
    SymbolKind.MODULE: 2,
    SymbolKind.ENUM: 10,
    SymbolKind.ENUM_MEMBER: 22,
    SymbolKind.TRAIT: 11,
    SymbolKind.ASSOC_TYPE: 26,
    SymbolKind.CONST: 13,
    SymbolKind.MACRO: 14,
    SymbolKind.EXTERN: 12,
}


def _server_version() -> str:
    # magic/_version.py is the single source of truth that pyproject.toml also
    # reads, so this stays correct in a checkout and in an installed wheel alike.
    return __version__


def uri_to_path(uri: str) -> str:
    parsed = urlparse(uri)
    path = unquote(parsed.path)
    if path.startswith("/") and len(path) > 2 and path[2] == ":":
        path = path[1:]
    return path.replace("/", "\\") if _is_windows() and ":" in path[:3] else path


def path_to_uri(path: str) -> str:
    resolved = Path(path).resolve()
    as_posix = resolved.as_posix()
    if _is_windows() and len(as_posix) > 1 and as_posix[1] == ":":
        return f"file:///{as_posix}"
    return f"file://{as_posix}"


def _is_windows() -> bool:
    import sys

    return sys.platform == "win32"


def _magic_to_lsp(line: int | None, col: int | None) -> tuple[int, int]:
    return max((line or 1) - 1, 0), max((col or 1) - 1, 0)


def _lsp_to_magic(line: int, character: int) -> tuple[int, int]:
    return line + 1, character + 1


def _position_in_span(line: int, col: int, symbol: SymbolInfo) -> bool:
    if symbol.line is None:
        return False
    end_line = symbol.end_line or symbol.line
    end_col = symbol.end_col
    if line < symbol.line or line > end_line:
        return False
    if line == symbol.line and col < (symbol.col or 1):
        return False
    if end_col is not None and line == end_line and col > end_col:
        return False
    return True


def _diagnostic_to_lsp(diag: Diagnostic) -> dict[str, Any]:
    start_line, start_col = _magic_to_lsp(diag.line, diag.col)
    end_line, end_col = _magic_to_lsp(
        diag.end_line or diag.line,
        diag.end_col or ((diag.col or 1) + 1),
    )
    if end_line < start_line or (end_line == start_line and end_col <= start_col):
        end_col = start_col + 1
    payload: dict[str, Any] = {
        "range": {
            "start": {"line": start_line, "character": start_col},
            "end": {"line": end_line, "character": end_col},
        },
        "severity": _LSP_SEVERITY.get(diag.severity, 1),
        "source": "magic",
        "message": diag.message,
    }
    if diag.code:
        payload["code"] = diag.code
    return payload


def _symbol_to_document_symbol(symbol: SymbolInfo) -> dict[str, Any] | None:
    if symbol.line is None:
        return None
    start_line, start_col = _magic_to_lsp(symbol.line, symbol.col)
    end_line, end_col = _magic_to_lsp(
        symbol.end_line or symbol.line,
        symbol.end_col or ((symbol.col or 1) + len(symbol.name)),
    )
    return {
        "name": symbol.name,
        "kind": _SYMBOL_KIND_TO_LSP.get(symbol.kind, 13),
        "range": {
            "start": {"line": start_line, "character": start_col},
            "end": {"line": end_line, "character": end_col},
        },
        "selectionRange": {
            "start": {"line": start_line, "character": start_col},
            "end": {"line": end_line, "character": end_col},
        },
    }


class LanguageServer:
    """Magic LSP server with in-memory document store."""

    def __init__(self) -> None:
        self._documents: dict[str, str] = {}
        self._versions: dict[str, int] = {}
        self._analysis: dict[str, AnalysisResult] = {}
        self._initialized = False
        self._output: TextIO | None = None
        self._sent_notifications: list[dict[str, Any]] = []

    @property
    def sent_notifications(self) -> list[dict[str, Any]]:
        return self._sent_notifications

    def dispatch(self, message: dict[str, Any], output: TextIO | None = None) -> Any:
        self._output = output
        method = message.get("method")
        if "id" in message:
            request_id = message["id"]
            try:
                result = self.handle_request(method, message.get("params") or {})
                response = make_response(request_id, result)
            except JsonRpcError as exc:
                response = make_error(request_id, exc.code, exc.message, exc.data)
            except Exception as exc:  # pragma: no cover - safety net
                response = make_error(request_id, -32603, str(exc))
            if output is not None:
                write_message(output, response)
            return response

        self.handle_notification(method, message.get("params") or {})
        return None

    def handle_request(self, method: str | None, params: dict[str, Any]) -> Any:
        if method == "initialize":
            return self._initialize(params)
        if not self._initialized:
            raise JsonRpcError(-32002, "Server not initialized")
        if method == "shutdown":
            return None
        if method == "textDocument/hover":
            return self._hover(params)
        if method == "textDocument/completion":
            return self._completion(params)
        if method == "textDocument/definition":
            return self._definition(params)
        if method == "textDocument/documentSymbol":
            return self._document_symbol(params)
        if method == "textDocument/semanticTokens/full":
            return self._semantic_tokens_full(params)
        if method == "workspace/symbol":
            return self._workspace_symbol(params)
        raise JsonRpcError(-32601, f"Method not found: {method}")

    def handle_notification(self, method: str | None, params: dict[str, Any]) -> None:
        if method == "initialized":
            self._initialized = True
            return
        if method == "exit":
            return
        if method == "textDocument/didOpen":
            self._did_open(params)
        elif method == "textDocument/didChange":
            self._did_change(params)
        elif method == "textDocument/didClose":
            self._did_close(params)

    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        _ = params
        return {
            "capabilities": {
                "textDocumentSync": {
                    "openClose": True,
                    "change": 2,
                },
                "hoverProvider": True,
                "completionProvider": {
                    "triggerCharacters": [".", ":", " "],
                },
                "definitionProvider": True,
                "documentSymbolProvider": True,
                "workspaceSymbolProvider": True,
                "semanticTokensProvider": {
                    "legend": {
                        "tokenTypes": SEMANTIC_TOKEN_TYPES,
                        "tokenModifiers": SEMANTIC_TOKEN_MODIFIERS,
                    },
                    "full": True,
                },
            },
            "serverInfo": {
                "name": "magic-lsp",
                "version": _server_version(),
            },
        }

    def _did_open(self, params: dict[str, Any]) -> None:
        doc = params["textDocument"]
        uri = doc["uri"]
        self._documents[uri] = doc["text"]
        self._versions[uri] = doc.get("version", 1)
        self._publish_diagnostics(uri)

    def _did_change(self, params: dict[str, Any]) -> None:
        doc = params["textDocument"]
        uri = doc["uri"]
        self._versions[uri] = doc.get("version", self._versions.get(uri, 0) + 1)
        changes = params.get("contentChanges") or []
        if not changes:
            return
        if len(changes) == 1 and changes[0].get("text") is not None and "range" not in changes[0]:
            self._documents[uri] = changes[0]["text"]
        else:
            current = self._documents.get(uri, "")
            for change in changes:
                text = change.get("text", "")
                rng = change.get("range")
                if rng is None:
                    current = text
                    continue
                start = self._offset_at_position(current, rng["start"])
                end = self._offset_at_position(current, rng["end"])
                current = current[:start] + text + current[end:]
            self._documents[uri] = current
        self._publish_diagnostics(uri)

    def _did_close(self, params: dict[str, Any]) -> None:
        uri = params["textDocument"]["uri"]
        self._documents.pop(uri, None)
        self._versions.pop(uri, None)
        self._analysis.pop(uri, None)
        self._send_notification(
            "textDocument/publishDiagnostics",
            {"uri": uri, "diagnostics": []},
        )

    def _publish_diagnostics(self, uri: str) -> None:
        source = self._documents.get(uri, "")
        source_file = uri_to_path(uri)
        buffers = {uri_to_path(u): text for u, text in self._documents.items()}
        result = analyze_source(source, source_file=source_file, buffers=buffers)
        self._analysis[uri] = result
        self._send_notification(
            "textDocument/publishDiagnostics",
            {
                "uri": uri,
                "diagnostics": [_diagnostic_to_lsp(d) for d in result.diagnostics],
            },
        )

    def _hover(self, params: dict[str, Any]) -> dict[str, Any] | None:
        uri = params["textDocument"]["uri"]
        line, col = _lsp_to_magic(
            params["position"]["line"],
            params["position"]["character"],
        )
        symbol = self._symbol_at(uri, line, col)
        if symbol is None:
            return None
        parts = [f"**{symbol.name}**"]
        if symbol.kind:
            parts.append(f"*{symbol.kind.value}*")
        if symbol.type_name:
            parts.append(f"```magic\n{symbol.type_name}\n```")
        if symbol.container:
            parts.append(f"in `{symbol.container}`")
        contents = " — ".join(parts[:2])
        if symbol.type_name:
            contents = f"{contents}\n\n`{symbol.type_name}`"
        return {"contents": {"kind": "markdown", "value": contents}}

    def _completion(self, params: dict[str, Any]) -> dict[str, Any]:
        uri = params["textDocument"]["uri"]
        result = self._analysis.get(uri)
        if result is None:
            result = analyze_source(
                self._documents.get(uri, ""),
                source_file=uri_to_path(uri),
            )
            self._analysis[uri] = result

        prefix = self._completion_prefix(
            self._documents.get(uri, ""),
            params["position"]["line"],
            params["position"]["character"],
        )
        items: list[dict[str, Any]] = []
        seen: set[str] = set()

        def add_item(label: str, kind: int, detail: str | None = None) -> None:
            if not label.startswith(prefix):
                return
            if label in seen:
                return
            seen.add(label)
            item: dict[str, Any] = {"label": label, "kind": kind}
            if detail:
                item["detail"] = detail
            items.append(item)

        for kw in _MAGIC_KEYWORDS:
            add_item(kw, 14)
        for mod in _STDLIB_MODULES:
            add_item(mod, 9, "stdlib module")
        for symbol in result.symbols:
            kind = _SYMBOL_KIND_TO_LSP.get(symbol.kind, 13)
            add_item(symbol.name, kind, symbol.type_name)

        return {"isIncomplete": False, "items": items}

    def _definition(self, params: dict[str, Any]) -> dict[str, Any] | list[dict[str, Any]] | None:
        uri = params["textDocument"]["uri"]
        line, col = _lsp_to_magic(
            params["position"]["line"],
            params["position"]["character"],
        )
        symbol = self._symbol_at(uri, line, col)
        if symbol is None or symbol.line is None:
            return None
        target_uri = path_to_uri(symbol.file or uri_to_path(uri))
        start_line, start_col = _magic_to_lsp(symbol.line, symbol.col)
        end_line, end_col = _magic_to_lsp(
            symbol.end_line or symbol.line,
            symbol.end_col or ((symbol.col or 1) + len(symbol.name)),
        )
        return {
            "uri": target_uri,
            "range": {
                "start": {"line": start_line, "character": start_col},
                "end": {"line": end_line, "character": end_col},
            },
        }

    def _semantic_tokens_full(self, params: dict[str, Any]) -> dict[str, Any]:
        uri = params["textDocument"]["uri"]
        result = self._analysis.get(uri)
        if result is None or result.index is None:
            source_file = uri_to_path(uri)
            buffers = {uri_to_path(u): text for u, text in self._documents.items()}
            result = analyze_source(
                self._documents.get(uri, ""),
                source_file=source_file,
                buffers=buffers,
            )
            self._analysis[uri] = result
        index = result.index
        if index is None:
            return {"data": []}
        tokens = encode_semantic_tokens(index.semantic_token_spans())
        return {"data": tokens}

    def _document_symbol(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        uri = params["textDocument"]["uri"]
        result = self._analysis.get(uri)
        if result is None:
            result = analyze_source(
                self._documents.get(uri, ""),
                source_file=uri_to_path(uri),
            )
            self._analysis[uri] = result
        symbols: list[dict[str, Any]] = []
        for symbol in result.symbols:
            doc_sym = _symbol_to_document_symbol(symbol)
            if doc_sym is not None:
                symbols.append(doc_sym)
        return symbols

    def _workspace_symbol(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        query = (params.get("query") or "").strip().lower()
        items: list[dict[str, Any]] = []
        for uri, text in self._documents.items():
            result = self._analysis.get(uri)
            if result is None:
                result = analyze_source(text, source_file=uri_to_path(uri))
                self._analysis[uri] = result
            for symbol in result.symbols:
                if query and query not in symbol.name.lower():
                    continue
                if symbol.line is None:
                    continue
                start_line, start_col = _magic_to_lsp(symbol.line, symbol.col)
                end_line, end_col = _magic_to_lsp(
                    symbol.end_line or symbol.line,
                    symbol.end_col or ((symbol.col or 1) + len(symbol.name)),
                )
                items.append(
                    {
                        "name": symbol.name,
                        "kind": _SYMBOL_KIND_TO_LSP.get(symbol.kind, 13),
                        "location": {
                            "uri": uri,
                            "range": {
                                "start": {"line": start_line, "character": start_col},
                                "end": {"line": end_line, "character": end_col},
                            },
                        },
                        "containerName": symbol.container or "",
                    }
                )
        return items

    def _symbol_at(self, uri: str, line: int, col: int) -> SymbolInfo | None:
        result = self._analysis.get(uri)
        if result is None:
            return None
        source_file = uri_to_path(uri)
        if result.project is not None:
            resolved = result.project.resolve(source_file, line, col)
            if resolved is not None:
                return resolved
        if result.index is not None:
            resolved = result.index.resolve(line, col)
            if resolved is not None:
                return resolved
        matches = [s for s in result.symbols if _position_in_span(line, col, s)]
        if not matches:
            return None
        matches.sort(
            key=lambda s: (
                (s.end_line or s.line or 0) - (s.line or 0),
                (s.end_col or ((s.col or 1) + len(s.name))) - (s.col or 1),
            )
        )
        return matches[0]

    @staticmethod
    def _offset_at_position(text: str, position: dict[str, int]) -> int:
        target_line = position["line"]
        target_col = position["character"]
        offset = 0
        for line_no, line in enumerate(text.splitlines(keepends=True)):
            if line_no == target_line:
                line_without_nl = line.splitlines()[0] if line else ""
                return offset + min(target_col, len(line_without_nl))
            offset += len(line)
        return len(text)

    @staticmethod
    def _word_at(text: str, line: int, col: int) -> str | None:
        lines = text.splitlines()
        if line < 1 or line > len(lines):
            return None
        row = lines[line - 1]
        index = max(col - 1, 0)
        if index >= len(row):
            index = len(row) - 1
        if index < 0:
            return None
        while index > 0 and (row[index - 1].isalnum() or row[index - 1] == "_"):
            index -= 1
        end = index
        while end < len(row) and (row[end].isalnum() or row[end] == "_"):
            end += 1
        word = row[index:end]
        return word or None

    @staticmethod
    def _completion_prefix(text: str, lsp_line: int, lsp_col: int) -> str:
        lines = text.splitlines()
        if lsp_line < 0 or lsp_line >= len(lines):
            return ""
        row = lines[lsp_line]
        index = min(lsp_col, len(row))
        start = index
        while start > 0 and (row[start - 1].isalnum() or row[start - 1] == "_"):
            start -= 1
        return row[start:index]

    def _send_notification(self, method: str, params: Any) -> None:
        notification = make_notification(method, params)
        self._sent_notifications.append(notification)
        if self._output is not None:
            write_message(self._output, notification)
