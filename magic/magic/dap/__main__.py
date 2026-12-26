"""Entry point: python -m magic.dap"""

from __future__ import annotations

from magic.dap.jsonrpc import run_stdio_loop
from magic.dap.server import DebugAdapter


def main() -> int:
    adapter = DebugAdapter()
    handler = _RpcHandler(adapter)
    run_stdio_loop(handler)
    return 0


class _RpcHandler:
    def __init__(self, adapter: DebugAdapter) -> None:
        self.adapter = adapter

    def dispatch(self, message: dict, output, seq: int = 0) -> int:
        self.adapter.dispatch(message, output)
        return seq + 1


if __name__ == "__main__":
    raise SystemExit(main())
