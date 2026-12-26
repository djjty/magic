"""PyInstaller entry point for the single-file a3d executable."""

from a3d.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
