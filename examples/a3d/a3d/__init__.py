"""a3d: an agent-friendly procedural 3D modeling toolkit.

Typical Python use::

    from a3d import build_recipe, compile_scene, load_recipe, export_scene

The command-line executable exposes the same functionality without requiring
Python on the target machine.
"""

from .api import build_recipe, build_scene, load_recipe, render_recipe_file
from .errors import A3DError, ExportError, RenderError, SceneError
from .exporters import SUPPORTED_FORMATS, export_scene
from .scene import BuiltScene, Material, WorldMesh, compile_scene
from .version import __version__

__all__ = [
    "__version__",
    "A3DError",
    "ExportError",
    "RenderError",
    "SceneError",
    "BuiltScene",
    "Material",
    "WorldMesh",
    "SUPPORTED_FORMATS",
    "build_recipe",
    "build_scene",
    "compile_scene",
    "export_scene",
    "load_recipe",
    "render_recipe_file",
]
