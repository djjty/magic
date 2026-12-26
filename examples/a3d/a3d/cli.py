"""Command-line interface for a3d."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .api import DEFAULT_PREVIEW, build_recipe, render_recipe_file
from .errors import A3DError
from .exporters import SUPPORTED_FORMATS
from .schema import schema_text
from .scene import compile_scene
from .version import __version__

_DESCRIPTION = """\
a3d - agent-friendly procedural 3D modeling.

Write a JSON scene recipe, then compile it to GLB, glTF, PLY or OBJ.
Coordinates are right-handed, +Y up, +Z front; units are meters by convention.
Every successful command prints one JSON object to stdout.
"""

_EPILOG = """\
Examples:
  a3d schema > schema.json
  a3d validate panda.recipe.json
  a3d build panda.recipe.json -o panda.glb --report panda.report.json
  a3d build panda.recipe.json -o panda.gltf
  a3d build panda.recipe.json -o panda.ply
  a3d build panda.recipe.json -o panda.obj
  a3d render panda.recipe.json -o panda.png --width 1200 --height 1200 --ssaa 2
"""


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _cmd_build(args: argparse.Namespace) -> int:
    report = build_recipe(
        args.recipe,
        args.output,
        fmt=args.format,
        preview_path=args.preview,
    )
    if args.report is not None:
        _write_json(args.report, report)
    _print_json(report)
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    from .api import load_recipe

    scene = compile_scene(load_recipe(args.recipe))
    _print_json(
        {
            "ok": True,
            "generator": f"a3d {__version__}",
            "scene": scene.name,
            "stats": scene.stats(),
            "used_materials": scene.used_material_names(),
        }
    )
    return 0


def _cmd_schema(args: argparse.Namespace) -> int:
    sys.stdout.write(schema_text(compact=args.compact))
    if args.compact:
        sys.stdout.write("\n")
    return 0


def _cmd_render(args: argparse.Namespace) -> int:
    options: dict[str, Any] = {
        "width": args.width,
        "height": args.height,
        "ssaa": args.ssaa,
        "azimuth": args.azimuth,
        "elevation": args.elevation,
        "fov": args.fov,
        "zoom": args.zoom,
        "shadow": not args.no_shadow,
        "background_top": args.background_top,
        "background_bottom": args.background_bottom,
        "exposure": args.exposure,
    }
    if args.look_at is not None:
        options["look_at"] = list(args.look_at)
    report = render_recipe_file(args.recipe, args.output, **options)
    _print_json(report)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="a3d",
        description=_DESCRIPTION,
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"a3d {__version__}")
    parser.add_argument("-V", action="version", version=f"a3d {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)

    build_p = sub.add_parser(
        "build",
        aliases=["run"],
        help="compile a recipe to GLB, glTF, PLY or OBJ",
        description="Compile a scene recipe to an output file. Prints a JSON build report.",
    )
    build_p.add_argument("recipe", type=Path, help="path to a .json scene recipe")
    build_p.add_argument("-o", "--output", type=Path, help="output path (default: beside recipe, .glb)")
    build_p.add_argument(
        "--format",
        choices=SUPPORTED_FORMATS,
        help="output format (default: inferred from --output; else glb)",
    )
    build_p.add_argument(
        "--preview",
        type=Path,
        metavar="PNG",
        help="also render a 900x900 preview PNG (use `a3d render` for control over the view)",
    )
    build_p.add_argument("--report", type=Path, metavar="JSON", help="also write the JSON build report here")
    build_p.set_defaults(handler=_cmd_build)

    validate_p = sub.add_parser("validate", help="validate a recipe without writing any model")
    validate_p.add_argument("recipe", type=Path)
    validate_p.set_defaults(handler=_cmd_validate)

    render_p = sub.add_parser("render", help="render a PNG preview of a recipe")
    render_p.add_argument("recipe", type=Path)
    render_p.add_argument("-o", "--output", type=Path, required=True, help="output PNG path")
    render_p.add_argument("--width", type=int, default=DEFAULT_PREVIEW["width"])
    render_p.add_argument("--height", type=int, default=DEFAULT_PREVIEW["height"])
    render_p.add_argument("--ssaa", type=int, default=DEFAULT_PREVIEW["ssaa"], help="supersampling factor 1-4")
    render_p.add_argument("--azimuth", type=float, default=DEFAULT_PREVIEW["azimuth"], help="degrees around +Y")
    render_p.add_argument("--elevation", type=float, default=DEFAULT_PREVIEW["elevation"], help="degrees above horizon")
    render_p.add_argument("--fov", type=float, default=DEFAULT_PREVIEW["fov"], help="vertical field of view in degrees")
    render_p.add_argument("--zoom", type=float, default=DEFAULT_PREVIEW["zoom"], help=">1 frames tighter")
    render_p.add_argument("--look-at", nargs=3, type=float, metavar=("X", "Y", "Z"), help="camera target (default: bounds center)")
    render_p.add_argument("--background-top", default=DEFAULT_PREVIEW["background_top"])
    render_p.add_argument("--background-bottom", default=DEFAULT_PREVIEW["background_bottom"])
    render_p.add_argument("--no-shadow", action="store_true", help="omit the studio contact shadow")
    render_p.add_argument("--exposure", type=float, default=1.0)
    render_p.set_defaults(handler=_cmd_render)

    schema_p = sub.add_parser("schema", help="print the JSON Schema for scene recipes")
    schema_p.add_argument("--compact", action="store_true", help="print single-line JSON")
    schema_p.set_defaults(handler=_cmd_schema)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except A3DError as exc:
        print(f"a3d: error: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0
    except OSError as exc:
        print(f"a3d: error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
