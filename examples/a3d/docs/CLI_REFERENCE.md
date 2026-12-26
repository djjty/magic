# a3d CLI and Python API reference

`a3d.exe` is a console application built with PyInstaller `--onefile`. It carries
the Python interpreter and all a3d modules; no install step and no network are
needed. `python -m a3d` exposes the same CLI from the source tree.

## Common behaviour

* One JSON object is printed to **stdout** on success. Diagnostics go to stderr.
* Exit codes: `0` success; `2` recipe/usage/export/render error (`A3DError`);
  `1` unexpected filesystem I/O error; argparse usage errors normally exit `2`.
* All paths are resolved relative to the current working directory. Reports use
  absolute output paths.
* `--version` / `-V` print `a3d 1.0.0`. `--help` works at the root and on each
  subcommand.

```text
a3d [-h] [--version] [-V] COMMAND ...
    build (alias: run) [-h] [-o OUTPUT] [--format {glb,gltf,ply,obj}]
                        [--preview PNG] [--report JSON] recipe
    validate [-h] recipe
    render [-h] -o OUTPUT [--width N] [--height N] [--ssaa N]
               [--azimuth DEG] [--elevation DEG] [--fov DEG] [--zoom F]
               [--look-at X Y Z] [--background-top HEX] [--background-bottom HEX]
               [--no-shadow] [--exposure F] recipe
    schema [-h] [--compact]
```

## `build` (alias `run`)

```powershell
a3d build recipe.json
a3d build recipe.json -o models\panda.glb
a3d build recipe.json -o models\panda.glb --report models\panda.report.json --preview models\panda.preview.png
a3d build recipe.json -o out.gltf --format gltf
```

| Argument | Meaning |
|---|---|
| `recipe` | Input JSON scene. UTF-8 (BOM tolerated). |
| `-o`, `--output` | Output path. If omitted: next to the recipe with the format's extension, default `.glb`. If present without `--format`, the suffix chooses `glb`/`gltf`/`ply`/`obj`; an unknown/missing suffix is an error. |
| `--format` | Explicit format; overrides extension inference. Validated against the four formats. |
| `--preview PNG` | After the model file is written, render a 900×900 preview with the default view (azimuth 18°, elevation 8°, fov 28°, 2× SSAA, shadow). Use `render` for any other view. The preview record is included in the report. |
| `--report JSON` | Write the same JSON object that stdout prints. Parent directories are created. |

A successful build returns:

```json
{
  "ok": true,
  "generator": "a3d 1.0.0",
  "scene": "Panda with Bamboo",
  "format": "glb",
  "output": {"path": "D:\\...\\models\\panda.glb", "bytes": 1474548, "sha256": "c7a2..."},
  "sidecars": [],
  "preview": {"path": "D:\\...\\panda.preview.png", "bytes": 132365,
               "sha256": "99e9...", "width": 900, "height": 900},
  "stats": {"node_count": 54, "mesh_count": 52, "vertex_count": 41533,
             "triangle_count": 73512, "material_count": 15,
             "bounds_min": [-0.849805, 0.007246, -0.53],
             "bounds_max": [0.86998, 2.21, 0.706331],
             "size": [1.719784, 2.202754, 1.236331],
             "center": [0.010087, 1.108623, 0.088165]}
}
```

* `preview` is `null` when `--preview` was not passed.
* For OBJ, `sidecars` contains the `.mtl` record; relative to the main output
  it is the same stem with `.mtl`. All `path` values are absolute.
* `stats.node_count` counts every recipe node (including groups); `mesh_count`
  counts mesh-bearing nodes; vertices/triangles are the sums across meshes after
  tessellation and are exactly the counts exported (duplicate seam vertices in
  UV-style primitives included). `material_count` counts used materials.
* Builds are deterministic for the same recipe, code version and format. To
  verify, compare the report hashes.
* Input validation is strict: unknown fields are rejected, making typos visible.
  The validator stops at the first semantic error with a JSON-path-style
  message such as `root.children[2].mesh (ear_L): missing required field 'radius'`.

## `validate`

```powershell
a3d validate recipe.json
```

Reads, validates and fully compiles the scene (generates all mesh geometry) in
memory without writing files. Prints `ok`, `generator`, `scene`, `stats` and
`used_materials`. Use it after every recipe edit. Exit `2` with stderr message
on invalid input; stdout is empty on failure.

## `render`

```powershell
a3d render recipe.json -o preview.png --width 900 --height 900 --ssaa 2 --azimuth 18 --elevation 8
```

Pure standard-library software rasterizer; no GPU or extra package. It renders
the compiled geometry with perspective projection, Z-buffer, smooth normal
interpolation, a warm key / cool fill / rim light rig, optional soft ground
shadow, linear lighting and sRGB encoding, and writes an RGB PNG.

| Option | Default | Notes |
|---|---|---|
| `-o`, `--output` | required | Output PNG path (parent directories created). |
| `--width`, `--height` | 900, 900 | At least 16; internal buffer is `width*ssaa × height*ssaa`. |
| `--ssaa` | 2 | Integer 1–4. 2 = 4 samples per output pixel; good final quality. |
| `--azimuth` | 18 | Degrees around +Y; 0 is front (+Z toward camera), 90 is the +X side, 155 is back-ish, negative is the other side. |
| `--elevation` | 8 | Degrees above the horizon, clamped to [-85, 85]. |
| `--fov` | 28 | Vertical field of view in degrees, [1, 170). Lower = flatter product shot. |
| `--zoom` | 1.0 | >1 frames tighter, <1 leaves more margin. Fit uses 90% of the frame before zoom. |
| `--look-at X Y Z` | bounds center | Optional camera target override. |
| `--background-top HEX` | `#f8f3e9` | Top of vertical gradient. |
| `--background-bottom HEX` | `#cfdeea` | Bottom of vertical gradient. |
| `--no-shadow` | shadow on | Hides the projected soft contact shadow. |
| `--exposure` | 1.0 | Multiplier applied to shaded linear color. |

Success output:

```json
{"ok": true, "generator": "a3d 1.0.0", "scene": "Panda with Bamboo",
 "preview": {"path": "D:\\...\\preview.png", "bytes": 132365,
              "sha256": "...", "width": 900, "height": 900}}
```

The renderer is a preview aid, not a path tracer: transparent materials are
blended in draw order and there are no textures, reflections or global
illumination. Always also verify the exported file in a real glTF viewer/engine
when appearance is critical.

## `schema`

`a3d schema` prints the embedded JSON Schema (draft 2020-12) for scene recipes.
`--compact` prints one line. The same bytes are in
[`schema/a3d-scene.schema.json`](../schema/a3d-scene.schema.json), generated by
`python scripts/export_schema.py`.

## Formats and exchange details

* **GLB** (`model/gltf-binary`): one binary buffer, one mesh per recipe mesh
  node, PBR metallic-roughness materials, triangle primitive mode 4, unit
  normals. The scene root is node 0; mesh nodes are its children. Accessors are
  float32 VEC3 positions/normals and uint16 (≤65535 verts) or uint32 indices.
  Positions include min/max. No textures/UVs.
* **glTF** (`model/gltf+json`): same document as GLB but the buffer is a
  `data:application/octet-stream;base64,...` URI. Self-contained by design;
  there is no `.bin` sidecar.
* **PLY**: binary little-endian, vertex properties `x y z nx ny nz red green
  blue alpha` (float ×6, uchar ×4), face property `list uchar int vertex_indices`.
  Vertices from all meshes are concatenated; vertex color carries the material's
  sRGB color. Material names/PBR values are not preserved.
* **OBJ**: one `o` per mesh, `v`/`vn`/`f` with shared v/vn indices, `usemtl`
  per mesh, plus a `.mtl` (`Kd`, `Ks`, `Ns`, `d`, `illum`, optional `Ke`) in the
  same directory. Only the `.mtl` is a sidecar. Material names are sanitized
  for MTL; duplicate mesh object names are cosmetic.

## Python API

The package has no runtime dependencies beyond the standard library.

```python
from pathlib import Path
from a3d import build_recipe, build_scene, compile_scene, export_scene, load_recipe
from a3d.api import render_recipe_file
from a3d.schema import SCENE_SCHEMA, schema_text

report = build_recipe("models/panda.recipe.json", "out.glb")
report = build_recipe("out.json", "model.obj", preview_path="preview.png")

scene = compile_scene(load_recipe("models/panda.recipe.json"))
scene.stats()                                  # dict of counts/bounds
export_scene(scene, "model.ply")               # [Path('model.ply')]
export_scene(scene, "model.obj")               # [obj, mtl]

render_recipe_file("recipe.json", "preview.png", width=600, height=600, ssaa=2)
```

Exceptions are `a3d.SceneError`, `a3d.ExportError`, `a3d.RenderError` (all
derive from `a3d.A3DError`). `export_scene` returns the list of files written.
`build_recipe`'s keyword arguments are `fmt`, `preview_path`, `preview_options`;
`build_scene` takes an already compiled `BuiltScene` and the same optional
arguments.

## Rebuilding the executable

`scripts/build_exe.ps1` locates uv, reuses `%TEMP%\a3d-build-venv`, installs
PyInstaller if needed, and invokes:

```text
python -m PyInstaller --onefile --console --clean --noconfirm --name a3d
  --paths <repo> --distpath <repo> --workpath %TEMP%\a3d-pyinstaller-work
  --specpath %TEMP%\a3d-pyinstaller-spec packaging\a3d_entry.py
```

The script is intentionally resilient to Windows PowerShell 5.1 native stderr
behaviour. The resulting `a3d.exe` is the only executable deliverable (plus the
source tree and docs used to reproduce it). `tests/test_a3d.py` contains the
automated contract tests; `pytest tests -q` needs `pytest`, `jsonschema` and
(optionally) `trimesh` from the `dev` extra.
