"""Tests for Magic LSP server."""

from __future__ import annotations

import io

from magic.lsp.index import SEMANTIC_TOKEN_MODIFIERS, SEMANTIC_TOKEN_TYPES, encode_semantic_tokens
from magic.lsp.jsonrpc import decode_message, encode_message
from magic.lsp.server import LanguageServer, path_to_uri, uri_to_path


def _ensure_initialized(server: LanguageServer) -> None:
    if server._initialized:
        return
    server.dispatch({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}})
    server.handle_notification("initialized", {})


def _req(server: LanguageServer, method: str, params: dict | None = None, request_id: int = 1):
    if method != "initialize":
        _ensure_initialized(server)
    return server.dispatch(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params or {},
        }
    )


def _notify(server: LanguageServer, method: str, params: dict) -> None:
    server.dispatch({"jsonrpc": "2.0", "method": method, "params": params})


def _open(server: LanguageServer, uri: str, source: str) -> None:
    _notify(
        server,
        "textDocument/didOpen",
        {"textDocument": {"uri": uri, "languageId": "magic", "version": 1, "text": source}},
    )


def _definition(server: LanguageServer, uri: str, line: int, character: int) -> dict | None:
    return _req(
        server,
        "textDocument/definition",
        {
            "textDocument": {"uri": uri},
            "position": {"line": line, "character": character},
        },
    )["result"]


def test_jsonrpc_content_length_roundtrip():
    payload = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    encoded = encode_message(payload)
    stream = io.BytesIO(encoded)
    decoded = decode_message(stream)
    assert decoded == payload


def test_initialize_capabilities():
    server = LanguageServer()
    response = server.dispatch(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    )
    result = response["result"]
    caps = result["capabilities"]
    assert caps["hoverProvider"] is True
    assert caps["definitionProvider"] is True
    assert caps["documentSymbolProvider"] is True
    assert caps["completionProvider"]["triggerCharacters"]
    legend = caps["semanticTokensProvider"]["legend"]
    assert legend["tokenTypes"] == SEMANTIC_TOKEN_TYPES
    assert legend["tokenModifiers"] == SEMANTIC_TOKEN_MODIFIERS
    assert result["serverInfo"]["version"] not in {"", "0.2.0"}


def test_publish_diagnostics_written_to_stdout_on_did_open():
    server = LanguageServer()
    source = (
        "def main() -> int:\n"
        "    x: int = 1\n"
        "    y: str = x\n"
        "    return 0\n"
    )
    uri = path_to_uri("stdout.magic")
    output = io.StringIO()
    server.dispatch(
        {
            "jsonrpc": "2.0",
            "method": "textDocument/didOpen",
            "params": {
                "textDocument": {
                    "uri": uri,
                    "languageId": "magic",
                    "version": 1,
                    "text": source,
                }
            },
        },
        output,
    )
    frame = output.getvalue()
    assert "textDocument/publishDiagnostics" in frame
    assert "cannot assign int to y" in frame


def test_publish_diagnostics_on_did_open():
    server = LanguageServer()
    source = (
        "def main() -> int:\n"
        "    x: int = 1\n"
        "    y: str = x\n"
        "    return 0\n"
    )
    uri = path_to_uri("sample.magic")
    _notify(
        server,
        "textDocument/didOpen",
        {"textDocument": {"uri": uri, "languageId": "magic", "version": 1, "text": source}},
    )
    diag_msgs = [n for n in server.sent_notifications if n["method"] == "textDocument/publishDiagnostics"]
    assert len(diag_msgs) == 1
    diagnostics = diag_msgs[0]["params"]["diagnostics"]
    assert any("cannot assign int to y" in d["message"] for d in diagnostics)
    assert all(d["severity"] == 1 for d in diagnostics)


def test_hover_on_function():
    server = LanguageServer()
    source = (
        "def greet(name: str) -> str:\n"
        "    return name\n"
        "\n"
        "def main() -> int:\n"
        "    msg: str = greet(\"hi\")\n"
        "    return 0\n"
    )
    uri = path_to_uri("hover.magic")
    _notify(
        server,
        "textDocument/didOpen",
        {"textDocument": {"uri": uri, "languageId": "magic", "version": 1, "text": source}},
    )
    hover = _req(
        server,
        "textDocument/hover",
        {
            "textDocument": {"uri": uri},
            "position": {"line": 0, "character": 4},
        },
    )["result"]
    assert hover is not None
    assert "greet" in hover["contents"]["value"]


def test_completion_includes_keywords_symbols_and_stdlib():
    server = LanguageServer()
    source = (
        "def main() -> int:\n"
        "    x: int = 1\n"
        "    return x\n"
    )
    uri = path_to_uri("complete.magic")
    _notify(
        server,
        "textDocument/didOpen",
        {"textDocument": {"uri": uri, "languageId": "magic", "version": 1, "text": source}},
    )
    result = _req(
        server,
        "textDocument/completion",
        {
            "textDocument": {"uri": uri},
            "position": {"line": 1, "character": 7},
        },
    )["result"]
    labels = {item["label"] for item in result["items"]}
    assert "def" in labels
    assert "main" in labels
    assert "json" in labels


def test_definition_jumps_to_symbol():
    server = LanguageServer()
    source = (
        "def helper() -> int:\n"
        "    return 1\n"
        "\n"
        "def main() -> int:\n"
        "    return helper()\n"
    )
    uri = path_to_uri("def.magic")
    _notify(
        server,
        "textDocument/didOpen",
        {"textDocument": {"uri": uri, "languageId": "magic", "version": 1, "text": source}},
    )
    definition = _req(
        server,
        "textDocument/definition",
        {
            "textDocument": {"uri": uri},
            "position": {"line": 4, "character": 11},
        },
    )["result"]
    assert definition["range"]["start"]["line"] == 0


def test_document_symbol_lists_functions():
    server = LanguageServer()
    source = (
        "class Point:\n"
        "    x: int\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    uri = path_to_uri("symbols.magic")
    _notify(
        server,
        "textDocument/didOpen",
        {"textDocument": {"uri": uri, "languageId": "magic", "version": 1, "text": source}},
    )
    symbols = _req(
        server,
        "textDocument/documentSymbol",
        {"textDocument": {"uri": uri}},
    )["result"]
    names = {sym["name"] for sym in symbols}
    assert "Point" in names
    assert "main" in names


def test_uri_helpers_roundtrip(tmp_path):
    file_path = tmp_path / "demo.magic"
    file_path.write_text("def main() -> int:\n    return 0\n", encoding="utf-8")
    uri = path_to_uri(str(file_path))
    assert uri_to_path(uri).endswith("demo.magic")


def test_did_close_clears_diagnostics():
    server = LanguageServer()
    uri = path_to_uri("temp.magic")
    _notify(
        server,
        "textDocument/didOpen",
        {
            "textDocument": {
                "uri": uri,
                "languageId": "magic",
                "version": 1,
                "text": "def main() -> int:\n    return 0\n",
            }
        },
    )
    server.sent_notifications.clear()
    _notify(server, "textDocument/didClose", {"textDocument": {"uri": uri}})
    clear_msg = server.sent_notifications[-1]
    assert clear_msg["method"] == "textDocument/publishDiagnostics"
    assert clear_msg["params"]["diagnostics"] == []


def test_workspace_symbol_query():
    server = LanguageServer()
    source = (
        "def helper() -> int:\n"
        "    return 1\n"
        "\n"
        "def main() -> int:\n"
        "    return helper()\n"
    )
    uri = path_to_uri("ws.magic")
    _notify(
        server,
        "textDocument/didOpen",
        {"textDocument": {"uri": uri, "languageId": "magic", "version": 1, "text": source}},
    )
    response = _req(server, "workspace/symbol", {"query": "help"})
    items = response["result"]
    assert any(item["name"] == "helper" for item in items)


def test_definition_local_variable_and_parameter():
    server = LanguageServer()
    source = (
        "def main(x: int) -> int:\n"
        "    y: int = x\n"
        "    return y\n"
    )
    uri = path_to_uri("locals.magic")
    _open(server, uri, source)
    param_def = _definition(server, uri, 0, 9)
    assert param_def["range"]["start"]["line"] == 0
    assert param_def["range"]["start"]["character"] == 9
    use_x = _definition(server, uri, 1, 13)
    assert use_x["range"]["start"]["line"] == 0
    assert use_x["range"]["start"]["character"] == 9
    use_y = _definition(server, uri, 2, 11)
    assert use_y["range"]["start"]["line"] == 1


def test_definition_same_name_disambiguation():
    server = LanguageServer()
    source = (
        "def alpha() -> int:\n"
        "    x: int = 1\n"
        "    return x\n"
        "\n"
        "def beta() -> int:\n"
        "    x: int = 2\n"
        "    return x\n"
    )
    uri = path_to_uri("disambig.magic")
    _open(server, uri, source)
    first_use = _definition(server, uri, 2, 11)
    second_use = _definition(server, uri, 5, 11)
    assert first_use["range"]["start"]["line"] == 1
    assert second_use["range"]["start"]["line"] == 5


def test_definition_field_vs_local_same_name():
    server = LanguageServer()
    source = (
        "class Widget:\n"
        "    name: str\n"
        "    def label(ref self) -> str:\n"
        "        name: str = \"local\"\n"
        "        _: str = name\n"
        "        return self.name\n"
    )
    uri = path_to_uri("field_local.magic")
    _open(server, uri, source)
    local_use = _definition(server, uri, 4, 17)
    assert local_use["range"]["start"]["line"] == 3
    assert local_use["range"]["start"]["character"] == 8
    field_use = _definition(server, uri, 5, 20)
    assert field_use["range"]["start"]["line"] == 1
    assert field_use["range"]["start"]["character"] == 4


def test_definition_untyped_reassignment_resolves_to_original_binding():
    server = LanguageServer()
    source = (
        "def main():\n"
        "    a = 1\n"
        "    for i in range(10):\n"
        "        a = a + 1\n"
        "    return a\n"
    )
    uri = path_to_uri("reassign.magic")
    _open(server, uri, source)
    rhs_use = _definition(server, uri, 3, 12)
    assert rhs_use["range"]["start"]["line"] == 1
    assert rhs_use["range"]["start"]["character"] == 4
    final_use = _definition(server, uri, 4, 11)
    assert final_use["range"]["start"]["line"] == 1


def test_definition_trait_name_and_assoc_projection():
    server = LanguageServer()
    source = (
        "trait Iterator:\n"
        "    type Item:\n"
        "    def next(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "class Counter:\n"
        "    n: int\n"
        "\n"
        "impl Iterator for Counter:\n"
        "    type Item = int\n"
        "    def next(ref self) -> int:\n"
        "        return self.n\n"
        "\n"
        "def peek[T: Iterator](it: T) -> T.Item:\n"
        "    let v: T.Item = 5\n"
        "    return v\n"
    )
    uri = path_to_uri("trait_assoc.magic")
    _open(server, uri, source)
    trait_in_impl = _definition(server, uri, 8, 6)
    assert trait_in_impl["range"]["start"]["line"] == 0
    trait_in_bound = _definition(server, uri, 13, 12)
    assert trait_in_bound["range"]["start"]["line"] == 0
    assoc_in_let = _definition(server, uri, 14, 13)
    assert assoc_in_let["range"]["start"]["line"] == 1


def test_definition_function_call_at_use_site():
    server = LanguageServer()
    source = (
        "def callee() -> int:\n"
        "    return 1\n"
        "\n"
        "def main() -> int:\n"
        "    return callee()\n"
    )
    uri = path_to_uri("callsite.magic")
    _open(server, uri, source)
    call_def = _definition(server, uri, 4, 11)
    assert call_def["range"]["start"]["line"] == 0
    assert call_def["range"]["start"]["character"] == 4


def test_index_declaration_spans_point_at_name_tokens():
    from magic.lsp.analysis import analyze_source

    source = (
        "type Alias = int\n"
        "class Point:\n"
        "    x: int\n"
        "def main() -> int:\n"
        "    let value: int = 0\n"
        "    return value\n"
    )
    index = analyze_source(source, source_file="spans.magic").index
    assert index is not None
    by_name = {decl.name: decl for decl in index.declarations}
    assert by_name["Alias"].col == 6
    assert by_name["Alias"].end_col == 11
    assert by_name["x"].col == 5
    assert by_name["x"].end_col == 6
    assert by_name["value"].col == 9
    assert by_name["value"].end_col == 14


def test_definition_rich_symbol_sites():
    server = LanguageServer()
    source = (
        "type Alias = int\n"
        "const LIMIT: int = 10\n"
        "enum Color:\n"
        "    Red\n"
        "trait Show:\n"
        "    def show(self) -> int:\n"
        "        return 0\n"
        "class Box:\n"
        "    value: int\n"
        "    def get(ref self) -> int:\n"
        "        return self.value\n"
        "impl Show for Box:\n"
        "    def show(ref self) -> int:\n"
        "        return self.value\n"
        "extern fn ext_fn() -> int\n"
        "\n"
        "def main() -> int:\n"
        "    b: Box = Box()\n"
        "    _: int = b.value\n"
        "    _: int = b.get()\n"
        "    _: int = b.show()\n"
        "    c: Color = Red\n"
        "    _: Alias = LIMIT\n"
        "    _: int = ext_fn()\n"
        "    return 0\n"
    )
    uri = path_to_uri("rich.magic")
    _open(server, uri, source)
    assert _definition(server, uri, 17, 7)["range"]["start"]["line"] == 7
    assert _definition(server, uri, 18, 15)["range"]["start"]["line"] == 8
    assert _definition(server, uri, 19, 16)["range"]["start"]["line"] == 9
    assert _definition(server, uri, 20, 16)["range"]["start"]["line"] == 12
    assert _definition(server, uri, 21, 16)["range"]["start"]["line"] == 3
    assert _definition(server, uri, 22, 10)["range"]["start"]["line"] == 0
    assert _definition(server, uri, 22, 18)["range"]["start"]["line"] == 1
    assert _definition(server, uri, 23, 13)["range"]["start"]["line"] == 14


def test_definition_cross_file(tmp_path):
    util_file = tmp_path / "util.magic"
    main_file = tmp_path / "main.magic"
    util_file.write_text(
        "def helper() -> int:\n"
        "    return 1\n",
        encoding="utf-8",
    )
    main_file.write_text(
        "import util\n"
        "\n"
        "def main() -> int:\n"
        "    return util.helper()\n",
        encoding="utf-8",
    )
    server = LanguageServer()
    main_uri = path_to_uri(str(main_file))
    _open(server, main_uri, main_file.read_text(encoding="utf-8"))
    definition = _definition(server, main_uri, 3, 16)
    assert definition["uri"] == path_to_uri(str(util_file))
    assert definition["range"]["start"]["line"] == 0


def test_definition_stdlib_import(tmp_path):
    main_file = tmp_path / "main.magic"
    main_file.write_text(
        "import json\n"
        "\n"
        "def main() -> int:\n"
        "    v: json__JsonValue = json.loads(\"{}\")\n"
        "    return 0\n",
        encoding="utf-8",
    )
    server = LanguageServer()
    main_uri = path_to_uri(str(main_file))
    _open(server, main_uri, main_file.read_text(encoding="utf-8"))
    definition = _definition(server, main_uri, 3, 30)
    assert "stdlib" in uri_to_path(definition["uri"]).replace("\\", "/")
    assert definition["uri"].endswith("json.magic") or uri_to_path(definition["uri"]).endswith("json.magic")


def test_workspace_symbols_use_unopened_files_and_live_buffers(tmp_path):
    support = tmp_path / "sub folder"
    support.mkdir()
    module = support / "symbols.magic"
    module.write_text(
        "type Count = int\n"
        "const LIMIT: int = 1\n"
        "enum Shape:\n    Point(x: int)\n"
        "trait Area:\n    def area(self) -> int:\n        pass\n"
        "def make_shape() -> int:\n    local = 1\n    return local\n",
        encoding="utf-8",
    )
    (support / "invalid.magic").write_bytes(b"\xff")
    (support / "unfinished.magic").write_text('macro broken(): "unterminated', encoding="utf-8")
    server = LanguageServer()
    root = path_to_uri(str(tmp_path))
    _req(server, "initialize", {"workspaceFolders": [{"uri": root, "name": "root"}]})
    _notify(server, "initialized", {})
    uri = path_to_uri(str(module))
    symbols = _req(server, "workspace/symbol", {"query": ""})["result"]
    assert {s["name"] for s in symbols} == {"Count", "LIMIT", "Shape", "Area", "make_shape"}
    fuzzy = _req(server, "workspace/symbol", {"query": "MkSh"})["result"]
    assert [s["name"] for s in fuzzy] == ["make_shape"]
    assert fuzzy[0]["location"] == {
        "uri": uri,
        "range": {"start": {"line": 7, "character": 4}, "end": {"line": 7, "character": 14}},
    }
    doc = _req(server, "textDocument/documentSymbol", {"textDocument": {"uri": uri}})["result"]
    assert {"Count", "Shape", "Area"} <= {s["name"] for s in doc}
    _open(server, uri, "def unsaved() -> int:\n    return 0\n")
    assert [s["name"] for s in _req(server, "workspace/symbol")["result"]] == ["unsaved"]
    _notify(server, "textDocument/didClose", {"textDocument": {"uri": uri}})
    assert _req(server, "workspace/symbol", {"query": "MkSh"})["result"] == fuzzy


def test_aliased_from_import_and_qualified_calls_follow_current_buffer(tmp_path):
    util = tmp_path / "util.magic"
    source = (
        "import util as u\n"
        "from util import helper as call, other as helper\n"
        "def main() -> int:\n"
        "    return call() + u.helper() + u.helper() + helper()\n"
    )
    util.write_text("def helper() -> int:\n    return 1\n\ndef other() -> int:\n    return 2\n", encoding="utf-8")
    server = LanguageServer()
    uri = path_to_uri(str(tmp_path / "main.magic"))
    target = path_to_uri(str(util))
    _open(server, uri, source)
    rows = source.splitlines()

    def check(line, needle, expected, *, last=False, offset=0):
        column = rows[line].rindex(needle) if last else rows[line].index(needle)
        loc = _definition(server, uri, line, column + offset)
        assert loc["uri"] == target
        assert loc["range"]["start"]["line"] == expected

    check(0, "util", 0)
    check(0, " u", 0, last=True, offset=1)
    check(1, "helper", 0)
    check(1, "call", 0)
    check(1, "helper", 3, last=True)
    check(3, "call", 0)
    check(3, "u.helper", 0, offset=2)
    check(3, "u.helper", 0, last=True, offset=2)
    check(3, "helper()", 3, last=True)
    _open(server, target, "# unsaved\n\n" + util.read_text(encoding="utf-8"))
    check(3, "call", 2)
    _notify(server, "textDocument/didClose", {"textDocument": {"uri": target}})
    util.write_text("\n" + util.read_text(encoding="utf-8"), encoding="utf-8")
    check(3, "call", 1)


def test_stdlib_member_completion_matches_prefix(tmp_path):
    server = LanguageServer()
    uri = path_to_uri(str(tmp_path / "main.magic"))
    source = "import json as j\nfrom json import lo\ndef main() -> int:\n    return j.lo\n"
    _open(server, uri, source)
    for line in (1, 3):
        items = _req(server, "textDocument/completion", {
            "textDocument": {"uri": uri},
            "position": {"line": line, "character": len(source.splitlines()[line])},
        })["result"]["items"]
        assert "loads" in {item["label"] for item in items}
        assert all(item["label"].startswith("lo") for item in items)


def test_semantic_tokens_full_encoding():
    server = LanguageServer()
    source = "def main() -> int:\n    return 0\n"
    uri = path_to_uri("semantic.magic")
    _open(server, uri, source)
    result = _req(server, "textDocument/semanticTokens/full", {"textDocument": {"uri": uri}})["result"]
    assert isinstance(result["data"], list)
    assert len(result["data"]) % 5 == 0
    assert result["data"][0] == 0
    assert result["data"][1] == 4


def test_semantic_tokens_delta_helper_matches_sorted_spans():
    spans = [(1, 5, 4, 9, 1), (1, 12, 6, 7, 1), (2, 4, 6, 9, 1)]
    encoded = encode_semantic_tokens(spans)
    assert encoded == [0, 4, 4, 9, 1, 0, 7, 6, 7, 1, 1, 3, 6, 9, 1]


def test_did_open_survives_missing_import(tmp_path):
    main_file = tmp_path / "main.magic"
    main_file.write_text(
        "import does_not_exist\n\n"
        "def main() -> int:\n"
        "    return 0\n",
        encoding="utf-8",
    )
    server = LanguageServer()
    uri = path_to_uri(str(main_file))
    _open(server, uri, main_file.read_text(encoding="utf-8"))
    definition = _definition(server, uri, 2, 11)
    assert definition["range"]["start"]["line"] == 2
