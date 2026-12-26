"""Write schema/a3d-scene.schema.json from the embedded schema definition."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from a3d.schema import schema_text  # noqa: E402


def main() -> None:
    target = ROOT / "schema" / "a3d-scene.schema.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(schema_text(), encoding="utf-8", newline="\n")
    print(target)


if __name__ == "__main__":
    main()
