"""Error types shared by the a3d library and CLI."""

from __future__ import annotations


class A3DError(Exception):
    """Base exception for expected, user-facing a3d errors."""


class SceneError(A3DError):
    """The scene recipe is malformed or semantically invalid."""


class ExportError(A3DError):
    """A mesh could not be written in the requested format."""


class RenderError(A3DError):
    """A preview image could not be rendered."""
