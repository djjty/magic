"""Subprocess worker for isolated JIT on Windows."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from magic.errors import MagicCompileError


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 1:
        print("usage: python -m magic.jit_worker <payload.json>", file=sys.stderr)
        return 2

    payload_path = Path(args[0])
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    result_path = Path(payload["result_path"])
    from magic.jit_runner import _run_jit_impl

    try:
        result = _run_jit_impl(
            payload["ir"],
            payload["func"],
            *payload.get("args", []),
            argv=payload.get("argv"),
        )
    except MagicCompileError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"unexpected JIT worker error: {exc}", file=sys.stderr)
        return 1

    result_path.write_text(str(result), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
