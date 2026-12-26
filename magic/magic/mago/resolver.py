"""Resolve mago.toml dependencies into lockfile entries and search paths.

Resolution is transitive: every package's own ``mago.toml`` is read and its
dependencies enqueued, so the lock and the resulting ``package_map`` describe the
whole graph rather than just the root's direct dependencies. That matters beyond
convenience -- symbol mangling in :mod:`magic.modules` applies a ``package__``
prefix only to modules whose path falls under an entry of ``package_map``, so a
transitive package that never reaches the map would have its submodules mangled
by bare module name and silently collide with a same-named submodule of another
package.

Resolution never touches the network. Fetching missing packages is the job of
``mago install``, which downloads, then re-resolves offline.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from magic.errors import MagicCompileError
from magic.mago.archive import MPG_EXTENSION, _validate_package_root
from magic.mago.lockfile import (
    LOCK_FILENAME,
    LOCK_VERSION,
    LockedPackage,
    MagoLock,
    load_lock,
    save_lock,
)
from magic.mago.manifest import MANIFEST_FILENAME, DependencySpec, MagoManifest, load_manifest
from magic.mago.paths import (
    collect_dependency_search_paths,
    collect_package_map,
    installed_package_dir,
    installed_package_versions,
)
from magic.mago.version import max_satisfying, satisfies

#: Guard against a pathological manifest graph re-triggering selection forever.
_MAX_RESOLUTION_STEPS = 10_000


class MissingPackageError(MagicCompileError):
    """A required package is not present in the local package cache.

    ``mago install`` catches this to decide what to fetch from the registry.
    """

    def __init__(self, name: str, requirements: list[str], installed: list[str]) -> None:
        self.package_name = name
        self.requirements = list(requirements)
        self.installed = list(installed)
        requirement_text = ", ".join(requirements) or "*"
        if installed:
            detail = f"installed versions: {', '.join(installed)}"
        else:
            detail = "no versions installed"
        super().__init__(
            f"dependency {name} {requirement_text} is not installed ({detail}); "
            "run `mago install` first"
        )


class DependencyConflictError(MagicCompileError):
    """Two requirements on the same package cannot be satisfied together."""


@dataclass
class ResolvedProject:
    root: Path
    manifest: MagoManifest
    lock: MagoLock
    dependency_roots: dict[str, Path] = field(default_factory=dict)

    @property
    def search_paths(self) -> list[Path]:
        return collect_dependency_search_paths(self.dependency_roots)

    @property
    def package_map(self) -> dict[str, Path]:
        return collect_package_map(self.dependency_roots)


@dataclass
class _Selection:
    """A package chosen by the resolver, plus how it was chosen."""

    name: str
    version: str
    root: Path
    source: str
    requirements: list[str] = field(default_factory=list)
    requesters: list[str] = field(default_factory=list)
    pinned_by_path: bool = False
    depends_on: list[str] = field(default_factory=list)


def _resolve_local_path(project_root: Path, dep_path: Path) -> tuple[str, str, Path]:
    resolved = dep_path if dep_path.is_absolute() else (project_root / dep_path).resolve()
    if resolved.is_file() and resolved.suffix == MPG_EXTENSION:
        from magic.mago.archive import unpack_mpg
        import shutil
        import tempfile

        with tempfile.TemporaryDirectory(prefix="mago-path-dep-") as tmp:
            tmp_root = Path(tmp)
            unpack_mpg(resolved, tmp_root)
            manifest = load_manifest(tmp_root / MANIFEST_FILENAME)
            install_dir = installed_package_dir(manifest.name, manifest.version)
            if install_dir.exists():
                shutil.rmtree(install_dir)
            shutil.copytree(tmp_root, install_dir)
            return manifest.name, manifest.version, install_dir
    if resolved.is_dir():
        manifest_path = resolved / MANIFEST_FILENAME
        if manifest_path.is_file():
            manifest = load_manifest(manifest_path)
            _validate_package_root(resolved)
            return manifest.name, manifest.version, resolved
        src_dir = resolved / "src"
        if src_dir.is_dir() and any(src_dir.glob("*.magic")):
            name = resolved.name
            return name, "0.0.0-path", resolved
    raise MagicCompileError(f"dependency path not found or invalid: {dep_path}")


def _resolve_installed(name: str, requirements: list[str]) -> tuple[str, Path]:
    """Pick the highest installed version of ``name`` satisfying every requirement."""
    available = installed_package_versions(name)
    chosen = max_satisfying(available, requirements)
    if chosen is None:
        # A legacy layout may have the directory without a parseable version.
        for requirement in requirements:
            legacy = installed_package_dir(name, requirement)
            if legacy.is_dir() and (legacy / MANIFEST_FILENAME).is_file():
                return requirement, legacy.resolve()
        raise MissingPackageError(name, requirements, available)
    install_dir = installed_package_dir(name, chosen)
    if not install_dir.is_dir() or not (install_dir / MANIFEST_FILENAME).is_file():
        raise MissingPackageError(name, requirements, available)
    return chosen, install_dir.resolve()


def _conflict_message(
    name: str,
    requirements: list[str],
    requesters: list[str],
    available: list[str],
    pinned: str | None,
) -> str:
    demands = "\n".join(
        f"  {requester} requires {name} {requirement}"
        for requester, requirement in zip(requesters, requirements)
    )
    if pinned is not None:
        tail = f"but a path dependency pins {name} to {pinned}"
    elif available:
        tail = f"installed versions: {', '.join(available)}"
    else:
        tail = f"no version of {name} is installed"
    return f"conflicting requirements for {name}:\n{demands}\n{tail}"


def _dependency_requirement(dep: DependencySpec) -> str:
    if dep.is_path:
        assert dep.path is not None
        return f"path:{dep.path.as_posix()}"
    return dep.version or "*"


def _topological_order(selections: dict[str, _Selection]) -> list[str]:
    """Dependencies before dependents; ties broken by name for reproducibility."""
    visiting: set[str] = set()
    done: set[str] = set()
    order: list[str] = []

    def visit(name: str, trail: list[str]) -> None:
        if name in done:
            return
        if name in visiting:
            cycle = " -> ".join([*trail, name])
            raise MagicCompileError(f"circular package dependency: {cycle}")
        visiting.add(name)
        selection = selections.get(name)
        if selection is not None:
            for dep in sorted(selection.depends_on):
                if dep in selections:
                    visit(dep, [*trail, name])
        visiting.discard(name)
        done.add(name)
        order.append(name)

    for name in sorted(selections):
        visit(name, [])
    return order


def resolve_dependencies(project_root: Path, manifest: MagoManifest) -> MagoLock:
    """Resolve the transitive dependency graph and return a lockfile snapshot."""
    root = project_root.resolve()
    selections: dict[str, _Selection] = {}

    # (requester name, base directory for relative paths, dependency name, spec)
    queue: deque[tuple[str, Path, str, DependencySpec]] = deque(
        (manifest.name, root, dep_name, dep) for dep_name, dep in manifest.dependencies.items()
    )

    steps = 0
    while queue:
        steps += 1
        if steps > _MAX_RESOLUTION_STEPS:
            raise MagicCompileError(
                "dependency resolution did not converge; check for conflicting version ranges"
            )
        requester, base_dir, dep_name, dep = queue.popleft()
        requirement = _dependency_requirement(dep)

        if dep.is_path:
            assert dep.path is not None
            pkg_name, pkg_version, pkg_root = _resolve_local_path(base_dir, dep.path)
            existing = selections.get(dep_name)
            if existing is not None and existing.pinned_by_path and existing.root != pkg_root:
                raise DependencyConflictError(
                    f"conflicting path dependencies for {dep_name}: "
                    f"{existing.root} (from {existing.requesters[0]}) vs {pkg_root} (from {requester})"
                )
            version_requirements = (
                [req for req in existing.requirements if not req.startswith("path:")]
                if existing is not None
                else []
            )
            unmet = [req for req in version_requirements if not satisfies(req, pkg_version)]
            if unmet:
                raise DependencyConflictError(
                    _conflict_message(
                        dep_name,
                        [*version_requirements, requirement],
                        [*(existing.requesters if existing else []), requester],
                        [],
                        pinned=pkg_version,
                    )
                )
            already_expanded = existing is not None and existing.pinned_by_path
            selection = _Selection(
                name=dep_name,
                version=pkg_version,
                root=pkg_root,
                source="path",
                requirements=[*(existing.requirements if existing else []), requirement],
                requesters=[*(existing.requesters if existing else []), requester],
                pinned_by_path=True,
                depends_on=list(existing.depends_on) if existing else [],
            )
            selections[dep_name] = selection
            if already_expanded:
                continue
        else:
            if dep.version is None:
                raise MagicCompileError(f"dependency {dep_name!r} has no version or path")
            existing = selections.get(dep_name)
            requirements = [*(existing.requirements if existing else []), requirement]
            requesters = [*(existing.requesters if existing else []), requester]

            if existing is not None and existing.pinned_by_path:
                # A path dependency wins over a registry version, but only if it
                # actually satisfies what the other package asked for.
                if not satisfies(requirement, existing.version):
                    raise DependencyConflictError(
                        _conflict_message(
                            dep_name, requirements, requesters, [], pinned=existing.version
                        )
                    )
                existing.requirements = requirements
                existing.requesters = requesters
                continue

            version_requirements = [req for req in requirements if not req.startswith("path:")]
            try:
                pkg_version, pkg_root = _resolve_installed(dep_name, version_requirements)
            except MissingPackageError as exc:
                if existing is not None and exc.installed:
                    # Something is installed, just nothing that satisfies everyone.
                    raise DependencyConflictError(
                        _conflict_message(
                            dep_name, requirements, requesters, exc.installed, pinned=None
                        )
                    ) from exc
                raise

            if existing is not None and existing.version == pkg_version:
                existing.requirements = requirements
                existing.requesters = requesters
                continue

            selections[dep_name] = _Selection(
                name=dep_name,
                version=pkg_version,
                root=pkg_root,
                source="installed",
                requirements=requirements,
                requesters=requesters,
            )
            pkg_name = dep_name

        # Expand the selected package's own dependencies.
        selection = selections[dep_name]
        selection.depends_on = []
        dep_manifest_path = selection.root / MANIFEST_FILENAME
        if not dep_manifest_path.is_file():
            continue
        dep_manifest = load_manifest(dep_manifest_path)
        for sub_name, sub_dep in dep_manifest.dependencies.items():
            selection.depends_on.append(sub_name)
            queue.append((f"{dep_name} {selection.version}", selection.root, sub_name, sub_dep))

    lock = MagoLock(version=LOCK_VERSION)
    for name in _topological_order(selections):
        selection = selections[name]
        lock.packages[name] = LockedPackage(
            name=name,
            version=selection.version,
            path=selection.root,
            source=selection.source,
            depends_on=[dep for dep in selection.depends_on if dep in selections],
            requirements=selection.requirements,
        )
    return lock


def resolve_project(project_root: Path, *, write_lock: bool = False) -> ResolvedProject:
    """Load manifest, resolve dependencies, optionally write mago.lock."""
    root = project_root.resolve()
    manifest_path = root / MANIFEST_FILENAME
    if not manifest_path.is_file():
        raise MagicCompileError(f"missing {MANIFEST_FILENAME} in {root}")
    manifest = load_manifest(manifest_path)
    lock = resolve_dependencies(root, manifest)
    if write_lock:
        save_lock(lock, root / LOCK_FILENAME)
    dependency_roots = {name: pkg.path for name, pkg in lock.packages.items()}
    return ResolvedProject(
        root=root,
        manifest=manifest,
        lock=lock,
        dependency_roots=dependency_roots,
    )


def load_or_resolve_project(project_root: Path) -> ResolvedProject:
    """Prefer mago.lock when present; otherwise resolve from mago.toml."""
    root = project_root.resolve()
    lock_path = root / LOCK_FILENAME
    manifest_path = root / MANIFEST_FILENAME
    if not manifest_path.is_file():
        raise MagicCompileError(f"missing {MANIFEST_FILENAME} in {root}")
    manifest = load_manifest(manifest_path)
    if lock_path.is_file():
        lock = load_lock(lock_path)
        # A v1 lock only recorded direct dependencies, so trusting it would drop
        # transitive packages out of package_map and reintroduce the symbol
        # collision this resolver exists to prevent. Re-resolve and upgrade.
        if not lock.is_legacy:
            dependency_roots = {name: pkg.path for name, pkg in lock.packages.items()}
            return ResolvedProject(
                root=root,
                manifest=manifest,
                lock=lock,
                dependency_roots=dependency_roots,
            )
    return resolve_project(root, write_lock=True)
