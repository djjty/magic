"""HTTP JSON package registry client for mago.

The default URL is a placeholder, not a hosted service. Override it with
``--registry``, ``MAGO_REGISTRY`` or ``[registry].url`` in TOML configuration.

Index schema
------------

For a base URL ``B`` and package ``foo``, the client fetches ``B/foo.json`` (or
``B`` verbatim when it already ends in ``.json``) and expects::

    {
      "name": "foo",
      "versions": [
        {"version": "1.2.0", "url": "https://.../foo-1.2.0.mpg", "sha256": "<hex>"},
        {"version": "1.1.0", "url": "https://.../foo-1.1.0.mpg", "sha256": "<hex>"}
      ]
    }

``version``, ``url`` and ``sha256`` are all required on every release: an entry
without a checksum cannot be verified after download, so it is rejected rather
than trusted. ``url`` may be relative, in which case it is resolved against the
index URL.

Publishing uploads the ``.mpg`` with ``PUT B/foo/<version>.mpg``, sending the
archive body plus ``X-Mago-Checksum`` and, when configured, a bearer token.

Every failure raises :class:`RegistryError` with the URL and the underlying
cause. Nothing here is called during dependency resolution -- ``mago install``
downloads first, then resolves entirely offline against the local cache.
"""

from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

from magic.errors import MagicCompileError
from magic.mago.archive import sha256_file
from magic.mago.manifest import MANIFEST_FILENAME, read_registry_url
from magic.mago.version import max_satisfying

#: Environment variable naming the registry base URL.
REGISTRY_ENV_VAR = "MAGO_REGISTRY"
#: Environment variable holding the bearer token used by `mago publish`.
REGISTRY_TOKEN_ENV_VAR = "MAGO_REGISTRY_TOKEN"

DEFAULT_REGISTRY_URL = "https://registry.magic-lang.dev"
DEFAULT_TIMEOUT = 15.0
_MAX_INDEX_BYTES = 4 * 1024 * 1024
_MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
_PACKAGE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
_RETRY_HINT = (
    "check connectivity and retry, or override the registry with --registry"
)


class RegistryError(MagicCompileError):
    """A registry request failed, or returned something that is not a valid index."""


@dataclass(frozen=True)
class PackageRelease:
    """One downloadable release of a package."""

    name: str
    version: str
    url: str
    sha256: str


@dataclass(frozen=True)
class PackageIndex:
    """A package's release list, newest-first ordering not assumed."""

    name: str
    releases: tuple[PackageRelease, ...]

    @property
    def versions(self) -> list[str]:
        return [release.version for release in self.releases]

    def release_for(self, version: str) -> PackageRelease | None:
        for release in self.releases:
            if release.version == version:
                return release
        return None


def _configured_url(path: Path) -> str | None:
    try:
        with path.open("rb") as stream:
            return read_registry_url(tomllib.load(stream))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise RegistryError(f"invalid registry configuration in {path}: {exc}") from exc


def registry_base_url(
    explicit: str | None = None, *, project_root: Path | None = None
) -> str:
    """Resolve CLI, environment, project, user, then built-in registry settings."""
    for candidate in (explicit, os.environ.get(REGISTRY_ENV_VAR)):
        if candidate and candidate.strip():
            return candidate.strip()
    if project_root is not None:
        project_url = _configured_url(project_root / MANIFEST_FILENAME)
        if project_url is not None:
            return project_url
    return _configured_url(Path.home() / ".mago" / "config.toml") or DEFAULT_REGISTRY_URL


def require_registry_base_url(explicit: str | None = None) -> str:
    """Compatibility entry point; a built-in fallback is always available."""
    return registry_base_url(explicit)


def _request_error(operation: str, url: str, exc: Exception) -> RegistryError:
    detail = f"HTTP {exc.code} {exc.reason}" if isinstance(exc, HTTPError) else str(exc)
    if not isinstance(exc, HTTPError) or exc.code >= 500 or exc.code in (408, 429):
        detail += f"; {_RETRY_HINT}"
    if url.startswith(DEFAULT_REGISTRY_URL + "/"):
        detail += "; the built-in registry URL is a placeholder (no hosted service)"
    return RegistryError(f"{operation} for {url}: {detail}")


def index_url_for(base_url: str, name: str) -> str:
    """Index document URL for a package under ``base_url``."""
    if not _PACKAGE_NAME.fullmatch(name):
        raise RegistryError(f"invalid registry package name: {name!r}")
    if base_url.endswith(".json"):
        return base_url
    return urljoin(base_url if base_url.endswith("/") else base_url + "/", f"{name}.json")


def _read_url(url: str, *, timeout: float, limit: int) -> bytes:
    try:
        with urlopen(url, timeout=timeout) as response:  # noqa: S310 - URL is operator-supplied
            payload = response.read(limit + 1)
    except (URLError, HTTPException, OSError, ValueError) as exc:
        raise _request_error("registry request failed", url, exc) from exc
    if len(payload) > limit:
        raise RegistryError(f"registry response for {url} exceeds {limit} bytes")
    return payload


def _parse_release(name: str, index_url: str, entry: Any) -> PackageRelease:
    if not isinstance(entry, dict):
        raise RegistryError(f"invalid registry index at {index_url}: version entries must be objects")
    missing = [field for field in ("version", "url", "sha256") if not entry.get(field)]
    if missing:
        raise RegistryError(
            f"invalid registry index at {index_url}: release entry {entry!r} is missing "
            f"{', '.join(missing)}. A release without a checksum cannot be verified."
        )
    return PackageRelease(
        name=name,
        version=str(entry["version"]),
        url=urljoin(index_url, str(entry["url"])),
        sha256=str(entry["sha256"]).lower(),
    )


def _decode_index(index_url: str, payload: bytes) -> dict[str, Any]:
    try:
        data = json.loads(payload.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RegistryError(f"invalid registry index at {index_url}: not valid JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise RegistryError(f"invalid registry index at {index_url}: expected a JSON object")
    return data


def parse_package_index(name: str, index_url: str, payload: bytes) -> PackageIndex:
    """Validate and decode an index document. Raises RegistryError on any deviation."""
    data = _decode_index(index_url, payload)

    index_name = str(data.get("name") or name)
    if index_name != name:
        raise RegistryError(
            f"registry index at {index_url} describes package {index_name!r}, not {name!r}"
        )
    versions = data.get("versions")
    if not isinstance(versions, list):
        raise RegistryError(
            f"invalid registry index at {index_url}: 'versions' must be a list of release objects"
        )
    releases = tuple(_parse_release(name, index_url, entry) for entry in versions)
    return PackageIndex(name=name, releases=releases)


def fetch_package_index(
    name: str,
    *,
    base_url: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> PackageIndex:
    """Fetch and validate the index for one package.

    Raises :class:`RegistryError` when the request fails or when the document
    does not match the documented schema.
    There is no offline fallback: a fabricated package list would be worse than
    an error.
    """
    resolved_base = require_registry_base_url(base_url)
    index_url = index_url_for(resolved_base, name)
    payload = _read_url(index_url, timeout=timeout, limit=_MAX_INDEX_BYTES)
    return parse_package_index(name, index_url, payload)


def search_packages(
    query: str = "", *, base_url: str | None = None, timeout: float = DEFAULT_TIMEOUT
) -> list[tuple[str, str]]:
    """Search the registry's packages.json catalog by name or description."""
    base = registry_base_url(base_url)
    if base.endswith(".json") and not base.endswith("/packages.json"):
        raise RegistryError("search requires a registry base URL, not a per-package .json URL")
    url = base if base.endswith(".json") else urljoin(base.rstrip("/") + "/", "packages.json")
    data = _decode_index(url, _read_url(url, timeout=timeout, limit=_MAX_INDEX_BYTES))
    packages = data.get("packages")
    if not isinstance(packages, list):
        raise RegistryError(f"invalid registry catalog at {url}: 'packages' must be a list")
    matches: dict[str, str] = {}
    needle = query.casefold()
    for entry in packages:
        name = entry.get("name") if isinstance(entry, dict) else None
        description = entry.get("description", "") if isinstance(entry, dict) else None
        if (not isinstance(name, str) or not _PACKAGE_NAME.fullmatch(name)
                or not isinstance(description, str)):
            raise RegistryError(f"invalid registry catalog at {url}: expected name and optional description")
        if needle in name.casefold() or needle in description.casefold():
            matches[name] = description
    return sorted(matches.items())


def select_release(index: PackageIndex, requirements: list[str]) -> PackageRelease:
    """Highest published release satisfying every requirement."""
    chosen = max_satisfying(index.versions, requirements)
    if chosen is None:
        available = ", ".join(index.versions) or "none"
        wanted = ", ".join(requirements) or "*"
        raise RegistryError(
            f"no published version of {index.name} satisfies {wanted} (available: {available})"
        )
    release = index.release_for(chosen)
    assert release is not None
    return release


def download_release(
    release: PackageRelease,
    dest_dir: Path,
    *,
    timeout: float = DEFAULT_TIMEOUT,
) -> Path:
    """Download a release archive into ``dest_dir`` and verify its sha256."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / f"{release.name}-{release.version}.mpg"
    payload = _read_url(release.url, timeout=timeout, limit=_MAX_ARCHIVE_BYTES)
    target.write_bytes(payload)
    actual = sha256_file(target)
    if actual != release.sha256:
        target.unlink(missing_ok=True)
        raise RegistryError(
            f"checksum mismatch for {release.name} {release.version} from {release.url}: "
            f"expected {release.sha256}, got {actual}"
        )
    return target


def upload_release(
    mpg_path: Path,
    name: str,
    version: str,
    *,
    base_url: str | None = None,
    token: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> str:
    """Upload a packed .mpg to the registry and return the URL it was sent to."""
    resolved_base = require_registry_base_url(base_url)
    upload_url = urljoin(
        resolved_base if resolved_base.endswith("/") else resolved_base + "/",
        f"{name}/{version}.mpg",
    )
    payload = mpg_path.read_bytes()
    headers = {
        "Content-Type": "application/octet-stream",
        "X-Mago-Checksum": sha256_file(mpg_path),
        "X-Mago-Package": name,
        "X-Mago-Version": version,
    }
    resolved_token = token or os.environ.get(REGISTRY_TOKEN_ENV_VAR)
    if resolved_token:
        headers["Authorization"] = f"Bearer {resolved_token}"
    request = Request(upload_url, data=payload, headers=headers, method="PUT")  # noqa: S310
    try:
        with urlopen(request, timeout=timeout) as response:  # noqa: S310
            status = getattr(response, "status", None) or response.getcode()
    except (URLError, HTTPException, OSError, ValueError) as exc:
        raise _request_error("registry upload failed", upload_url, exc) from exc
    if status not in (200, 201, 202, 204):
        raise RegistryError(f"upload to {upload_url} returned unexpected status {status}")
    return upload_url
