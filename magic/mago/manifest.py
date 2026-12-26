"""Parse and write mago.toml project manifests."""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


MANIFEST_FILENAME = "mago.toml"


@dataclass
class DependencySpec:
    """A dependency entry: version string or local path."""

    name: str
    version: str | None = None
    path: Path | None = None

    @property
    def is_path(self) -> bool:
        return self.path is not None


@dataclass
class MagoManifest:
    name: str
    version: str
    dependencies: dict[str, DependencySpec] = field(default_factory=dict)
    native: dict[str, str] = field(default_factory=dict)
    entry: str | None = None
    registry_url: str | None = None

    def add_dependency(self, name: str, *, version: str | None = None, path: Path | None = None) -> None:
        self.dependencies[name] = DependencySpec(name=name, version=version, path=path)

    def entry_path(self, project_root: Path) -> Path:
        if self.entry:
            return (project_root / self.entry).resolve()
        src_dir = project_root / "src"
        default_entry = src_dir / f"{self.name}.magic"
        if default_entry.is_file():
            return default_entry.resolve()
        if src_dir.is_dir():
            magic_files = sorted(src_dir.glob("*.magic"))
            if magic_files:
                return magic_files[0].resolve()
        root_entry = project_root / f"{self.name}.magic"
        if root_entry.is_file():
            return root_entry.resolve()
        raise FileNotFoundError(
            f"no entry point found for project {self.name!r}; set entry in {MANIFEST_FILENAME}"
        )


def _parse_dependency(name: str, value: Any) -> DependencySpec:
    if isinstance(value, str):
        return DependencySpec(name=name, version=value)
    if isinstance(value, dict):
        if "path" in value:
            return DependencySpec(name=name, path=Path(str(value["path"])))
        if "version" in value:
            return DependencySpec(name=name, version=str(value["version"]))
    raise ValueError(f"invalid dependency {name!r}: {value!r}")


def read_registry_url(data: dict[str, Any]) -> str | None:
    section = data.get("registry", {})
    if not isinstance(section, dict):
        raise ValueError("[registry] must be a TOML table")
    url = section.get("url")
    if url is not None and (not isinstance(url, str) or not url.strip()):
        raise ValueError("[registry] url must be a non-empty string")
    return url.strip() if url is not None else None


def load_manifest(path: Path) -> MagoManifest:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    name = str(data["name"])
    version = str(data["version"])
    dependencies: dict[str, DependencySpec] = {}
    for dep_name, dep_value in data.get("dependencies", {}).items():
        dependencies[str(dep_name)] = _parse_dependency(str(dep_name), dep_value)
    native = {str(k): str(v) for k, v in data.get("native", {}).items()}
    entry = data.get("entry")
    return MagoManifest(
        name=name,
        version=version,
        dependencies=dependencies,
        native=native,
        entry=str(entry) if entry is not None else None,
        registry_url=read_registry_url(data),
    )


def save_manifest(manifest: MagoManifest, path: Path) -> None:
    lines = [
        f'name = "{manifest.name}"',
        f'version = "{manifest.version}"',
    ]
    if manifest.entry:
        lines.append(f'entry = "{manifest.entry}"')
    if manifest.dependencies:
        lines.append("")
        lines.append("[dependencies]")
        for name, dep in sorted(manifest.dependencies.items()):
            if dep.path is not None:
                lines.append(f'{name} = {{ path = "{dep.path.as_posix()}" }}')
            elif dep.version is not None:
                lines.append(f'{name} = "{dep.version}"')
    if manifest.native:
        lines.append("")
        lines.append("[native]")
        for name, source in sorted(manifest.native.items()):
            lines.append(f'{name} = "{source}"')
    if manifest.registry_url is not None:
        lines.extend(("", "[registry]", f"url = {json.dumps(manifest.registry_url, ensure_ascii=False)}"))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def default_manifest(name: str, *, version: str = "0.1.0") -> MagoManifest:
    return MagoManifest(
        name=name,
        version=version,
        entry=f"src/{name}.magic",
    )
