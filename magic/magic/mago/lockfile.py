"""Read and write mago.lock dependency lockfiles.

Lock format v2 records the resolved dependency graph, not just a flat list:
``depends_on`` captures the edges so a reader can reproduce the build order
without re-reading every package manifest, and ``checksum``/``url`` record where
a package came from and let ``mago install`` detect tampering.

v1 files (no ``depends_on``/``checksum``/``url``, and only direct dependencies)
are still readable; they simply resolve to packages with empty edges.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path


LOCK_FILENAME = "mago.lock"
LOCK_VERSION = 2
SUPPORTED_LOCK_VERSIONS = (1, 2)


def _toml_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


@dataclass
class LockedPackage:
    name: str
    version: str
    path: Path
    source: str = "local"
    #: Names of the packages this one depends on, in resolution order.
    depends_on: list[str] = field(default_factory=list)
    #: sha256 of the .mpg archive this package was installed from, when known.
    checksum: str | None = None
    #: Registry URL the archive was downloaded from, when known.
    url: str | None = None
    #: The requirement string(s) that selected this version, for diagnostics.
    requirements: list[str] = field(default_factory=list)


@dataclass
class MagoLock:
    version: int = LOCK_VERSION
    packages: dict[str, LockedPackage] = field(default_factory=dict)

    @property
    def is_legacy(self) -> bool:
        """True when this lock was read from a pre-v2 file."""
        return self.version < LOCK_VERSION

    def ordered_names(self) -> list[str]:
        """Package names in insertion (topological) order."""
        return list(self.packages)


def load_lock(path: Path) -> MagoLock:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    version = int(data.get("version", 1))
    if version not in SUPPORTED_LOCK_VERSIONS:
        from magic.errors import MagicCompileError

        supported = ", ".join(str(candidate) for candidate in SUPPORTED_LOCK_VERSIONS)
        raise MagicCompileError(
            f"unsupported {LOCK_FILENAME} version {version} in {path}; "
            f"this mago understands version {supported}. Delete the lockfile and re-run `mago install`."
        )
    lock = MagoLock(version=version)
    for name, info in data.get("packages", {}).items():
        lock.packages[str(name)] = LockedPackage(
            name=str(name),
            version=str(info["version"]),
            path=Path(str(info["path"])).resolve(),
            source=str(info.get("source", "local")),
            depends_on=[str(dep) for dep in info.get("depends_on", [])],
            checksum=str(info["checksum"]) if info.get("checksum") else None,
            url=str(info["url"]) if info.get("url") else None,
            requirements=[str(req) for req in info.get("requirements", [])],
        )
    return lock


def save_lock(lock: MagoLock, path: Path) -> None:
    lines = [f"version = {lock.version}"]
    # Preserve resolution order so the file doubles as a build order.
    for name in lock.ordered_names():
        pkg = lock.packages[name]
        lines.append("")
        lines.append(f"[packages.{name}]")
        lines.append(f'version = "{_toml_escape(pkg.version)}"')
        lines.append(f'path = "{_toml_escape(pkg.path.as_posix())}"')
        lines.append(f'source = "{_toml_escape(pkg.source)}"')
        if lock.version >= 2:
            deps = ", ".join(f'"{_toml_escape(dep)}"' for dep in pkg.depends_on)
            lines.append(f"depends_on = [{deps}]")
            if pkg.requirements:
                reqs = ", ".join(f'"{_toml_escape(req)}"' for req in pkg.requirements)
                lines.append(f"requirements = [{reqs}]")
            if pkg.checksum:
                lines.append(f'checksum = "{_toml_escape(pkg.checksum)}"')
            if pkg.url:
                lines.append(f'url = "{_toml_escape(pkg.url)}"')
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
