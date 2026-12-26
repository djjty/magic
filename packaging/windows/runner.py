"""Command dispatcher used by the bundled Magic launcher executables.

The native launchers (``bin\\magic.exe``, ``bin\\mago.exe``, ...) start the
portable CPython runtime in isolated mode with this file and the requested
command name.  Running through this dispatcher keeps ``sys.argv[0]`` equal to
the command the user typed, so ``--help`` output reads ``usage: magic ...``
rather than exposing the bundled interpreter's path.
"""

from __future__ import annotations

import importlib
import sys

#: command name -> (module, entry point)
COMMANDS = {
    "magic": ("magic.cli", "main"),
    "mago": ("magic.mago.cli", "main"),
    "magic-lsp": ("magic.lsp.__main__", "main"),
    "magic-dap": ("magic.dap.__main__", "main"),
}


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(
            "usage: runner.py <" + "|".join(COMMANDS) + "> [arguments...]",
            file=sys.stderr,
        )
        return 2

    command = sys.argv[1]
    sys.argv = [command, *sys.argv[2:]]

    module_name, attribute = COMMANDS[command]
    module = importlib.import_module(module_name)
    entry = getattr(module, attribute, None)
    if entry is None:
        entry = getattr(module, "main", None)
    if entry is None:
        print(f"error: {module_name} has no {attribute} entry point", file=sys.stderr)
        return 2
    result = entry()
    return result if isinstance(result, int) else 0


if __name__ == "__main__":
    raise SystemExit(main())
