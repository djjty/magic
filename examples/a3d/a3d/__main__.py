"""Allow ``python -m a3d``."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
