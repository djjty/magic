"""Single source of truth for the Magic version.

``pyproject.toml`` reads this literal via ``[tool.hatch.version]``, so the
distribution metadata, ``magic.__version__`` and ``magic --version`` can never
drift apart.
"""

from __future__ import annotations

__version__ = "0.5.0"
