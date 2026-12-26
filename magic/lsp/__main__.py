"""Entry point: python -m magic.lsp"""

from __future__ import annotations

from magic.lsp.jsonrpc import run_stdio_loop
from magic.lsp.server import LanguageServer


def main() -> int:
    server = LanguageServer()
    handler = _RpcHandler(server)
    run_stdio_loop(handler)
    return 0


class _RpcHandler:
    def __init__(self, server: LanguageServer) -> None:
        self.server = server

    def dispatch(self, message: dict, output) -> None:
        self.server.dispatch(message, output)


if __name__ == "__main__":
    raise SystemExit(main())
