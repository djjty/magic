"""Mago package manager for Magic projects."""

from magic.mago.manifest import MagoManifest, load_manifest, save_manifest
from magic.mago.resolver import ResolvedProject, resolve_project

__all__ = [
    "MagoManifest",
    "ResolvedProject",
    "load_manifest",
    "resolve_project",
    "save_manifest",
]
