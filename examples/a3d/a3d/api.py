"""High-level Python API used by the CLI and embedders."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .errors import ExportError, SceneError
from .exporters import SUPPORTED_FORMATS, export_scene
from .scene import BuiltScene, compile_scene
from .version import __version__

DEFAULT_PREVIEW: dict[str, Any] = {
    "width": 900,
    "height": 900,
    "ssaa": 2,
    "azimuth": 18.0,
    "elevation": 8.0,
    "fov": 28.0,
    "zoom": 1.0,
    "shadow": True,
    "background_top": "#f8f3e9",
    "background_bottom": "#cfdeea",
}


def load_recipe(path: str | Path) -> dict[str, Any]:
    recipe_path = Path(path)
    try:
        text = recipe_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise SceneError(f"cannot read recipe {recipe_path}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SceneError(
            f"{recipe_path}: invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc
    if not isinstance(data, dict):
        raise SceneError(f"{recipe_path}: the recipe root must be a JSON object")
    return data


def _file_record(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    return {
        "path": str(path.resolve()),
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def resolve_output(recipe_path: str | Path, output: str | Path | None, fmt: str | None) -> tuple[Path, str]:
    recipe = Path(recipe_path)
    if fmt is not None:
        chosen = fmt.lower()
    elif output is not None and Path(output).suffix:
        chosen = Path(output).suffix.lstrip(".").lower()
    else:
        chosen = "glb"
    if chosen not in SUPPORTED_FORMATS:
        raise ExportError(
            f"cannot infer output format {chosen!r}; pass --format with one of: {', '.join(SUPPORTED_FORMATS)}"
        )
    path = Path(output) if output is not None else recipe.with_suffix("." + chosen)
    return path, chosen


def build_recipe(
    recipe_path: str | Path,
    output_path: str | Path | None = None,
    *,
    fmt: str | None = None,
    preview_path: str | Path | None = None,
    preview_options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compile a recipe JSON file to GLB/glTF/PLY/OBJ and return a report."""
    recipe = load_recipe(recipe_path)
    scene = compile_scene(recipe)
    if output_path is None or (fmt is None and not Path(output_path).suffix):
        output, chosen = resolve_output(recipe_path, output_path, fmt)
    else:
        output = Path(output_path)
        chosen = (fmt or output.suffix.lstrip(".")).lower()
    return build_scene(
        scene,
        output,
        fmt=chosen,
        preview_path=preview_path,
        preview_options=preview_options,
    )


def build_scene(
    scene: BuiltScene,
    output_path: str | Path,
    *,
    fmt: str | None = None,
    preview_path: str | Path | None = None,
    preview_options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    output = Path(output_path)
    chosen = (fmt or output.suffix.lstrip(".")).lower()
    files = export_scene(scene, output, chosen)
    report: dict[str, Any] = {
        "ok": True,
        "generator": f"a3d {__version__}",
        "scene": scene.name,
        "format": chosen,
        "output": _file_record(files[0]),
        "sidecars": [_file_record(path) for path in files[1:]],
        "preview": None,
        "stats": scene.stats(),
    }
    if preview_path is not None:
        from .render import write_preview

        options = dict(DEFAULT_PREVIEW)
        if preview_options:
            options.update(preview_options)
        out_preview = write_preview(scene, preview_path, **options)
        record = _file_record(out_preview)
        record["width"] = int(options["width"])
        record["height"] = int(options["height"])
        report["preview"] = record
    return report


def render_recipe_file(
    recipe_path: str | Path, output_path: str | Path, **options: Any
) -> dict[str, Any]:
    """Render a preview PNG from a recipe file and return a small report."""
    scene = compile_scene(load_recipe(recipe_path))
    from .render import write_preview

    merged = dict(DEFAULT_PREVIEW)
    merged.update(options)
    out = write_preview(scene, output_path, **merged)
    record = _file_record(out)
    record["width"] = int(merged["width"])
    record["height"] = int(merged["height"])
    return {"ok": True, "generator": f"a3d {__version__}", "scene": scene.name, "preview": record}
