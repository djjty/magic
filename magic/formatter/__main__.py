"""CLI entry point for the Magic formatter."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from magic.formatter import format_file, format_source


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m magic.formatter", description="Format Magic source files")
    parser.add_argument("files", nargs="+", help="Magic source files to format")
    parser.add_argument("--write", action="store_true", help="Write formatted output back to files")
    args = parser.parse_args(argv)

    for file_arg in args.files:
        path = Path(file_arg)
        if path.is_file():
            formatted = format_file(path, write=args.write)
            if not args.write:
                sys.stdout.write(formatted)
        else:
            formatted = format_source(file_arg)
            sys.stdout.write(formatted)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
