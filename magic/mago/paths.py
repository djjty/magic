"""Filesystem paths for the mago package manager."""

from __future__ import annotations

import os
from pathlib import Path


def magic_home() -> Path:
    """Return ~/.magic (or $MAGO_HOME), creating it when needed."""
    override = os.environ.get("MAGO_HOME")
    home = Path(override).resolve() if override else Path.home() / ".magic"
    home.mkdir(parents=True, exist_ok=True)
    return home


def packages_cache_dir() -> Path:
    """Return ~/.magic/packages/."""
    cache = magic_home() / "packages"
    cache.mkdir(parents=True, exist_ok=True)
    return cache


def installed_package_dir(name: str, version: str) -> Path:
    """Return the canonical install directory for a package."""
    return packages_cache_dir() / f"{name}-{version}"


def installed_package_versions(name: str) -> list[str]:
    """Versions of ``name`` present in the package cache.

    Install directories are ``{name}-{version}``. Splitting on the known package
    name rather than on the last ``-`` keeps names that themselves contain a
    hyphen (``demo-app-0.1.0``) unambiguous.
    """
    from magic.mago.manifest import MANIFEST_FILENAME

    cache = packages_cache_dir()
    if not cache.is_dir():
        return []
    prefix = f"{name}-"
    versions: list[str] = []
    for entry in sorted(cache.iterdir()):
        if not entry.is_dir() or not entry.name.startswith(prefix):
            continue
        if not (entry / MANIFEST_FILENAME).is_file():
            continue
        version = entry.name[len(prefix) :]
        if version:
            versions.append(version)
    return versions


def collect_dependency_search_paths(resolved_packages: dict[str, Path]) -> list[Path]:
    """Collect src/ directories from installed dependency packages."""
    paths: list[Path] = []
    for package_src in resolved_packages.values():
        src_dir = package_src / "src" if (package_src / "src").is_dir() else package_src
        if src_dir.is_dir():
            paths.append(src_dir.resolve())
    return paths


def collect_package_map(resolved_packages: dict[str, Path]) -> dict[str, Path]:
    """Map dependency names to their src/ roots for namespaced resolution."""
    package_map: dict[str, Path] = {}
    for name, root in resolved_packages.items():
        src_dir = root / "src" if (root / "src").is_dir() else root
        if src_dir.is_dir():
            package_map[name] = src_dir.resolve()
    return package_map
