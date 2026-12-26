"""Magic Language Server."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import unquote, urlparse

from magic._version import __version__
from magic.diagnostics import Diagnostic, DiagnosticSeverity, SymbolInfo, SymbolKind
from magic.errors import MagicCompileError, MagicSyntaxError
from magic.lsp.analysis import AnalysisResult, analyze_source, index_source
from magic.lsp.index import DocumentIndex, SEMANTIC_TOKEN_MODIFIERS, SEMANTIC_TOKEN_TYPES, encode_semantic_tokens
from magic.lsp.jsonrpc import (
    JsonRpcError,
    make_error,
    make_notification,
    make_response,
    write_message,
)
from magic.macro_expand import BUILTIN_MACRO_NAMES
from magic.mago.lockfile import load_lock
from magic.mago.paths import collect_dependency_search_paths, collect_package_map
from magic.mago.resolver import resolve_project
from magic.modules import STDLIB_DIR, ModuleLoader, default_search_paths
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

_STDLIB_MODULES = sorted(path.stem for path in STDLIB_DIR.glob("*.magic"))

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
    SymbolKind.CONST: 14,
    SymbolKind.MACRO: 14,
    SymbolKind.EXTERN: 12,
}

_COMPLETION_KINDS = {
    SymbolKind.FUNCTION: 3, SymbolKind.METHOD: 2, SymbolKind.CLASS: 7,
    SymbolKind.CONST: 21, SymbolKind.MODULE: 9, SymbolKind.ENUM: 13,
    SymbolKind.TRAIT: 8, SymbolKind.EXTERN: 3,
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
    if parsed.scheme == "file" and parsed.netloc and parsed.netloc.lower() != "localhost":
        path = f"//{parsed.netloc}{path}"
    return path.replace("/", "\\") if _is_windows() else path


def path_to_uri(path: str) -> str:
    return Path(path).resolve().as_uri()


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


def _fuzzy_match(query: str, name: str) -> bool:
    letters = iter(name.casefold())
    return all(char in letters for char in query)


class LanguageServer:
    """Magic LSP server with in-memory document store."""

    def __init__(self) -> None:
        self._documents: dict[str, str] = {}
        self._versions: dict[str, int] = {}
        self._analysis: dict[str, AnalysisResult] = {}
        self._workspace_roots: set[Path] = set()
        self._disk_indexes: dict[Path, tuple[tuple[int, int], DocumentIndex]] = {}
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
        elif method == "workspace/didChangeWorkspaceFolders":
            event = params["event"]
            self._workspace_roots.difference_update(self._folder_paths(event["removed"]))
            self._workspace_roots.update(self._folder_paths(event["added"]))

    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        folders = params.get("workspaceFolders")
        if folders is None:
            root_uri = params.get("rootUri")
            folders = [{"uri": root_uri}] if root_uri else []
            if not folders and params.get("rootPath"):
                folders = [{"uri": path_to_uri(params["rootPath"])}]
        self._workspace_roots = self._folder_paths(folders)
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
                "workspace": {
                    "workspaceFolders": {"supported": True, "changeNotifications": True},
                },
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
        result = analyze_source(source, source_file=source_file)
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

        context = self._completion_context(
            self._documents.get(uri, ""),
            params["position"]["line"],
            params["position"]["character"],
        )
        member = re.search(
            r"(?:\b(\w+)\.\s*|^\s*from\s+(\w+)\s+import\s+(?:.*,\s*)?)(\w*)$",
            context,
        )
        prefix = member[3] if member else re.search(r"\w*$", context)[0]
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

        if member:
            alias = member[1] or member[2]
            module = result.index.import_modules.get(alias) if member[1] and result.index else alias
            if module is not None or alias in _STDLIB_MODULES:
                path = self._module_path(uri_to_path(uri), module or alias)
                index = self._index_for_file(path) if path is not None else None
                if index:
                    for symbol in index.top_level:
                        add_item(symbol.name, _COMPLETION_KINDS.get(symbol.kind, 6), symbol.type_name)
                return {"isIncomplete": False, "items": items}

        for kw in _MAGIC_KEYWORDS:
            add_item(kw, 14)
        for mod in _STDLIB_MODULES:
            add_item(mod, 9, "stdlib module")
        if result.index is not None:
            for symbol in result.index.top_level:
                if symbol.kind == SymbolKind.MACRO:
                    add_item(f"{symbol.name}!", 3, "macro")
        for name in BUILTIN_MACRO_NAMES:
            add_item(f"{name}!", 3, "standard macro")
        for symbol in result.symbols:
            # `$` is reserved for unspellable macro temporaries.
            if "$" not in symbol.name:
                add_item(symbol.name, _COMPLETION_KINDS.get(symbol.kind, 6), symbol.type_name)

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
            result = analyze_source(
                self._documents.get(uri, ""),
                source_file=source_file,
            )
            self._analysis[uri] = result
        index = result.index
        if index is None:
            return {"data": []}
        tokens = encode_semantic_tokens(index.semantic_token_spans())
        return {"data": tokens}

    def _document_symbol(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        uri = params["textDocument"]["uri"]
        index = self._index_for_file(Path(uri_to_path(uri)))
        if index is None:
            return []
        declarations = list(index.top_level)
        seen = {(symbol.kind, symbol.name, symbol.container) for symbol in declarations}
        result = self._analysis.get(uri)
        for symbol in result.symbols if result else []:
            if (symbol.kind, symbol.name, symbol.container) not in seen:
                declarations.append(symbol)
        return [
            item for symbol in sorted(declarations, key=lambda s: (s.line or 0, s.col or 0))
            if (item := _symbol_to_document_symbol(symbol)) is not None
        ]

    def _workspace_symbol(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        query = (params.get("query") or "").strip().casefold()
        paths = {
            path.resolve()
            for root in self._workspace_roots
            for path in root.rglob("*.magic")
            if path.is_file()
        }
        paths.update(
            path for uri in self._documents if uri.startswith("file:")
            if (path := Path(uri_to_path(uri)).resolve()).suffix == ".magic"
            and (not self._workspace_roots or any(path.is_relative_to(root) for root in self._workspace_roots))
        )
        items: list[dict[str, Any]] = []
        for path in sorted(paths):
            index = self._index_for_file(path)
            if index is None:
                continue
            uri = path_to_uri(str(path))
            for symbol in index.top_level:
                if not _fuzzy_match(query, symbol.name):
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

    @staticmethod
    def _folder_paths(folders: list[dict[str, str]]) -> set[Path]:
        return {
            Path(uri_to_path(folder["uri"])).resolve() for folder in folders
            if folder["uri"].startswith("file:")
        }

    def _index_for_file(self, path: Path) -> DocumentIndex | None:
        path = path.resolve()
        uri = path_to_uri(str(path))
        for open_uri, source in self._documents.items():
            if open_uri == uri or (
                open_uri.startswith("file:") and Path(uri_to_path(open_uri)).resolve() == path
            ):
                result = self._analysis.get(open_uri)
                return result.index if result else index_source(source, source_file=str(path))
        try:
            stat = path.stat()
            stamp = (stat.st_mtime_ns, stat.st_size)
            cached = self._disk_indexes.get(path)
            if cached is not None and cached[0] == stamp:
                return cached[1]
            index = index_source(path.read_text(encoding="utf-8"), source_file=str(path))
        except (OSError, UnicodeError, MagicCompileError, MagicSyntaxError):
            self._disk_indexes.pop(path, None)
            return None
        self._disk_indexes[path] = (stamp, index)
        return index

    def _module_path(self, source_file: str, module: str) -> Path | None:
        current_dir = Path(source_file).resolve().parent
        root = next((p for p in (current_dir, *current_dir.parents) if (p / "mago.toml").is_file()), None)
        if root is None:
            root = max(
                (p for p in self._workspace_roots if current_dir.is_relative_to(p)),
                key=lambda p: len(p.parts), default=None,
            )
        packages: dict[str, Path] = {}
        if root is not None and (root / "mago.toml").is_file():
            try:
                lock_path = root / "mago.lock"
                lock = load_lock(lock_path) if lock_path.is_file() else None
                if lock is None or lock.is_legacy:
                    packages = resolve_project(root, write_lock=False).dependency_roots
                else:
                    packages = {name: pkg.path for name, pkg in lock.packages.items()}
            except (OSError, MagicCompileError, ValueError):
                pass
        loader = ModuleLoader(
            default_search_paths(current_dir, project_root=root, extra_paths=collect_dependency_search_paths(packages)),
            package_map=collect_package_map(packages),
        )
        try:
            return loader._resolve_module_path(module, current_dir)
        except (OSError, MagicCompileError):
            candidate = current_dir / f"{module}.magic"
            if any(Path(uri_to_path(uri)).resolve() == candidate for uri in self._documents):
                return candidate
            return None

    def _symbol_at(self, uri: str, line: int, col: int) -> SymbolInfo | None:
        result = self._analysis.get(uri)
        if result is None:
            return None
        source_file = uri_to_path(uri)
        if result.index is not None:
            ref = result.index.reference_at(line, col)
            if ref is not None and ref.external_module is not None:
                path = self._module_path(source_file, ref.external_module)
                if path is not None:
                    if ref.external_name is None:
                        return SymbolInfo(
                            name=ref.external_module, kind=SymbolKind.MODULE, file=str(path),
                            line=1, col=1, end_line=1, end_col=1,
                        )
                    index = self._index_for_file(path)
                    if index is not None:
                        return next((decl for decl in index.top_level if decl.name == ref.external_name), None)
                return None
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
    def _completion_context(text: str, lsp_line: int, lsp_col: int) -> str:
        lines = text.splitlines()
        if lsp_line < 0 or lsp_line >= len(lines):
            return ""
        return lines[lsp_line][:lsp_col]

    def _send_notification(self, method: str, params: Any) -> None:
        notification = make_notification(method, params)
        self._sent_notifications.append(notification)
        if self._output is not None:
            write_message(self._output, notification)
