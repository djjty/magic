"""CLI entry point for the Magic linter."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from magic.linter import format_diagnostic, has_errors, lint_file, lint_source


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m magic.linter", description="Lint Magic source files")
    parser.add_argument("files", nargs="+", help="Magic source files to lint")
    args = parser.parse_args(argv)

    exit_code = 0
    for file_arg in args.files:
        path = Path(file_arg)
        if path.is_file():
            diagnostics = lint_file(path)
        else:
            diagnostics = lint_source(file_arg, file=file_arg)
        for diag in diagnostics:
            print(format_diagnostic(diag))
        if has_errors(diagnostics):
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
