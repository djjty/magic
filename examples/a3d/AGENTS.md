# AGENTS.md — a3d operating manual for coding agents

You are in the root of **a3d 1.0.0**, a small procedural 3D modeling tool.
Your job is to turn an English or Chinese modeling request into a **JSON scene
recipe**, compile it with the bundled **`a3d.exe`**, check the result, and
deliver the generated file. No Python, Blender, GPU, browser, or internet
connection is needed by the executable.

Read this file before authoring or editing a recipe. The complete field-level
reference is [docs/SCENE_FORMAT.md](docs/SCENE_FORMAT.md); command details are
in [docs/CLI_REFERENCE.md](docs/CLI_REFERENCE.md).

---

## 1. The five-command loop

Run every command from this directory (PowerShell):

```powershell
cd D:\Adoing\magic\examples\a3d

.\a3d.exe --version
.\a3d.exe schema --compact                                       # machine-readable contract
.\a3d.exe validate path\to\recipe.json                           # fast, writes nothing
.\a3d.exe build path\to\recipe.json -o out.glb --report out.report.json --preview out.png
.\a3d.exe render path\to\recipe.json -o out.png --width 900 --height 900 --ssaa 2
```

* **stdout of every successful command is one JSON object.** `build` returns
  `output.path`, `output.bytes`, `output.sha256`, `sidecars`, `preview` and
  `stats` (bounds, vertex/triangle counts, material count). Parse it; do not
  scrape pretty text.
* **Exit codes:** `0` success, `2` invalid recipe/usage/export/render error,
  `1` unexpected I/O error. On `2`/`1`, read stderr (`a3d: error: ...`), fix the
  recipe, do not retry the same bytes blindly.
* `schema`, `validate` and `build` never need the network. There is no hidden
  project state; a build depends only on the recipe JSON and code version.

Start from the closest example instead of an empty file:
[`examples/orange_ball.json`](examples/orange_ball.json) is minimal;
[`models/panda.recipe.json`](models/panda.recipe.json) is a full character;
[`scripts/make_panda.py`](scripts/make_panda.py) shows how to generate
coordinates programmatically with Python.

## 2. Coordinate and composition rules

* Right-handed. **+Y is up, +Z is toward the front/viewer, +X is the viewer's
  right.** Units are meters by convention; a 1.8–2.2 unit character is sensible.
* Build the model so its feet/base touch **y = 0**. The preview auto-frames the
  scene from its bounds; a scene centered far from the origin still works but is
  harder for downstream tools to place.
* Every primitive is centered at its own local origin (`sphere`, `ellipsoid`,
  `box`, `torus`, `cylinder`, `cone`, centered `capsule`). The `capsule`
  `from`/`to` mode is the easy way to draw an arm or leg between two points in
  the parent's coordinates.
* A node's local matrix is **T · Rz · Ry · Rx · S**: `rotate` is `[rx, ry, rz]`
  in **degrees** (X is applied first, then Y, then Z). `scale` is a positive
  number or `[sx, sy, sz]`. The world matrix is `parent_world · local`.
* Use a group node with `transform.translate` as a local coordinate frame.
  The panda's `head_group` is at `[0, 1.66, 0.02]`; its ears, eye patches,
  eyes, cheeks, muzzle, nose and mouth are all expressed in *head-local*
  coordinates. Moving/rotating the head group moves the whole face together.
* **Overlapping closed primitives are the intended modeling technique.** a3d
  has no boolean/CSG, no mesh blending, no automatic fuse. An arm capsule that
  disappears into the torso is fine. Do not try to make every part watertight.
  Exports keep each mesh node separate (the glTF root node has one child per
  mesh node); the recipe groups are authoring conveniences and are flattened.
* Keep face-detail nodes slightly embedded into the head and protruding only a
  few hundredths. All curved primitives have smooth normals analytically, so
  no smoothing modifier is needed.

### Shape cheat-sheet

| Want | Shape | Key fields |
|---|---|---|
| Round head, belly, eye, bean, cheek | `sphere` / `ellipsoid` | `radius` or `radii: [rx,ry,rz]`; `segments` 48, `rings` 24 typical |
| Limb between two points | `capsule` | `from`, `to`, `radius`; or `radius`,`height` (+`axis`) for a centered capsule |
| Torso/box/plinth | `box` | `size: [sx,sy,sz]` |
| Cup, stalk, cone | `cylinder` / `cone` | `radius` (bottom), optional `radius_top`, `height`; `axis`, `segments` |
| Ear rim, handle, ring | `torus` | `major_radius`, `minor_radius` (minor < major) |
| Custom/external geometry | `mesh` | `vertices`, `triangles` (0-based CCW), optional `normals` |

Higher `segments`/`rings` = smoother and more triangles. Characters look fine
at 48–72 longitude segments; tiny beans at 24–32; `segments: 16, rings: 8` is
enough for a draft. Never set values outside the schema ranges.

## 3. Recipe skeleton

```json
{
  "schema": "a3d.scene.v1",
  "name": "My model",
  "description": "Optional notes about the model.",
  "materials": {
    "fur": {"color": "#F2EFE7", "roughness": 0.86},
    "black": {"color": "#23252A", "roughness": 0.78}
  },
  "metadata": {"anything": "free-form notes; ignored by geometry"},
  "root": {
    "name": "root",
    "children": [
      {
        "name": "head_group",
        "transform": {"translate": [0, 1.66, 0.02]},
        "children": [
          {"name": "head", "mesh": {"type": "ellipsoid", "radii": [0.59, 0.5, 0.47]}, "material": "fur"}
        ]
      },
      {
        "name": "ear_L",
        "mesh": {"type": "ellipsoid", "radii": [0.19, 0.19, 0.115], "segments": 48, "rings": 24},
        "material": "black",
        "transform": {"translate": [-0.435, 2.02, 0.0], "rotate": [0, 0, 15]}
      }
    ]
  }
}
```

* Top-level keys allowed: `schema` (required, exactly `"a3d.scene.v1"`), `name`,
  `description`, `materials`, `root` (required), `metadata`.
* Node keys allowed: `name` (required, non-empty, ≤128 chars), `transform`,
  `mesh`, `material`, `children`. Every node needs a mesh, children, or both.
  `material` defaults to `"default"` and is only valid with a mesh. The built-in
  default material is warm clay; define your own colors explicitly.
* `material` values: `color` (sRGB `#RRGGBB` / `#RRGGBBAA` or 3–4 numbers in
  0..1), `roughness` 0..1, `metallic` 0..1, `emissive` `#RRGGBB` or 3 numbers.
* Unknown keys anywhere are errors (good for catching typos). A shape's `type`
  must be one of: `sphere`, `ellipsoid`, `box`, `capsule`, `cylinder`, `cone`,
  `torus`, `mesh`.
* Capsule: use **either** `from` + `to` + `radius` **or** `radius` + `height`
  (total tip-to-tip, must be ≥ `2*radius`) and optional `axis` (`x`/`y`/`z`,
  default `y`). Do not mix both styles. Optional `segments` (default 32) and
  `cap_rings` (default 8).
* `ellipsoid` requires `radii: [rx,ry,rz]`; `sphere` requires `radius`.
  `cylinder` has bottom `radius`, height and optional `radius_top`; `cone` is a
  cone with apex at +Y. `torus` is in the XZ plane around +Y. `box` takes full
  extents. All dimensions are positive finite numbers.
* `mesh`: `vertices` array of `[x,y,z]`, `triangles` array of `[i,j,k]`
  (counter-clockwise seen from outside), optional one normal per vertex. If
  omitted, smooth area-weighted normals are generated. No automatic winding fix.

For every default, range, and edge case see
[docs/SCENE_FORMAT.md](docs/SCENE_FORMAT.md) or
[`schema/a3d-scene.schema.json`](schema/a3d-scene.schema.json).

## 4. Output contract

`a3d build recipe.json -o output.ext [--format fmt] [--preview preview.png] [--report report.json]`

| `--format` / suffix | Files | Notes |
|---|---|---|
| `glb` (default/preferred) | `output.glb` | Binary glTF 2.0; embedded buffers; PBR materials; named mesh nodes |
| `gltf` | `output.gltf` | JSON glTF 2.0 with base64 data-URI buffer; **self-contained, no `.bin`** |
| `ply` | `output.ply` | Binary little-endian; positions/normals + per-vertex sRGB color + faces |
| `obj` | `output.obj` + `output.mtl` | Material library sidecar; report's `sidecars` lists the `.mtl`. Ship both! |

* glTF/GLB colors are converted sRGB → linear per the glTF 2.0 spec. OBJ/PLY and
  the preview keep sRGB-ish colors.
* Output nodes are one root named after the scene (index 0) with one child per
  mesh node, in recipe traversal order. Group-only nodes are flattened, mesh
  node names are preserved. All geometry is baked to world coordinates.
  Normals are baked with the inverse-transpose and normalized. Mirror/zero or
  negative scale is rejected.
* The report JSON is the machine contract. Example:

```json
{
  "ok": true, "generator": "a3d 1.0.0", "scene": "My model", "format": "glb",
  "output": {"path": "...\\out.glb", "bytes": 123456, "sha256": "..."},
  "sidecars": [], "preview": {"width": 900, "height": 900, "...": "..."},
  "stats": {"node_count": 54, "mesh_count": 52, "vertex_count": 41533,
            "triangle_count": 73512, "material_count": 15,
            "bounds_min": [0,0,0], "bounds_max": [1,1,1]}
}
```

`bounding boxes` are world-axis aligned over all mesh vertices and include
accessories such as a bamboo stalk; use them to diagnose scale and centering.

## 5. Visual iteration — do not ship the first guess

The software preview is a first-class feedback tool. It renders the actual
compiled geometry (not a separate illustration), with Z-buffer, smooth normals,
three-point lighting, a soft ground shadow and supersampling.

```powershell
# hero view
.\a3d.exe render recipe.json -o preview.png --width 900 --height 900 --ssaa 2 --azimuth 18 --elevation 8 --zoom 1.0

# rotate around +Y to inspect other sides; negative azimuth looks from the left
.\a3d.exe render recipe.json -o back.png   --width 520 --height 520 --ssaa 1 --azimuth 155 --elevation 8
.\a3d.exe render recipe.json -o right.png  --width 520 --height 520 --ssaa 1 --azimuth 60  --elevation 8
.\a3d.exe render recipe.json -o left.png   --width 520 --height 520 --ssaa 1 --azimuth -55 --elevation 8
```

`--ssaa` is 1–4 (higher is smoother but slower). `--look-at X Y Z` overrides the
automatic bounds-center target; `--no-shadow` hides the studio contact shadow;
`--exposure` scales lighting. The preview fits the scene bounds with 90% margin
automatically, so `--zoom` >1 tightens the crop.

**Workflow:** validate → build a draft GLB + preview → *view the PNG yourself*
if you have image input → fix the largest problem first → repeat. Check, in
order: silhouette/readability, proportions against the request, face/feature
placement, limb attachment (no floating gaps), ground contact, color contrast,
then material details. A good final artifact should survive front-ish, side and
back views without holes/floating facial parts. The included panda was
iterated this way (e.g. the shoulder mantle was enlarged to read as a panda
shoulder band from the front and back).

For larger or repeated edits, generate the JSON with a small Python helper
(see `scripts/make_panda.py`) instead of hand-editing hundreds of coordinates.
Keep the final recipe committed as JSON; it is the source of truth.

## 6. Agent quality checklist

- [ ] Recipe validates (`a3d validate` exit 0); scene stats show a plausible
      node/mesh/vertex/triangle count for the complexity requested.
- [ ] Front, side and back previews inspected; no visible holes, no floating
      parts. Face features are inside the head surface with intentional protrusion.
- [ ] Ground contact: `stats.bounds_min[1]` is near 0 (small negative allowed
      for a rounded sole; panda is `0.007`).
- [ ] Model uses deliberate materials, not the default clay everywhere.
      At least a light/dark contrast for characters; roughness differs for eyes,
      nose, fur and foliage.
- [ ] Final artifact built **with the exe** from the saved recipe and saved
      with `--report`; output file exists and SHA-256 matches the report.
- [ ] If OBJ: the `.mtl` sidecar is kept next to the `.obj`; report `sidecars`
      includes it.
- [ ] Do not edit the binary output; make changes in the recipe and rebuild.
- [ ] Never claim a feature that is not in the schema. Known limits: no
      textures/UVs, no booleans, no subdivision, no animation/skinning, no
      automatic retopology, no true transparency handling in the preview.

## 7. Panda reference numbers (what "good" looks like)

`models/panda.recipe.json` → `models/panda.glb` (built by `a3d.exe`):

* 54 nodes, 52 mesh nodes, 41,533 vertices, 73,512 triangles, 15 materials.
* World bounds: min `[-0.849805, 0.007246, -0.53]`, max
  `[0.86998, 2.21, 0.706331]`; size `[1.719784, 2.202754, 1.236331]`.
* GLB 1,474,548 bytes; SHA-256
  `c7a2503fab38a6471890db1579e380d61c8264d76dd60a9ae4c299f75ad81516`.
* Uses a `head_group` frame: head local origin = world `[0,1.66,0.02]`.
  Eye patches are `[0.145,0.195,0.065]` ellipsoids at x ±0.215, y 0.060, z 0.405,
  rotated ±25° around Z for the characteristic panda slant.
* Material colors: warm-white fur `#F2EFE7`, charcoal fur `#23252A`, warm
  muzzle `#F6EFE2`, blush `#EDC3B8`, bamboo greens `#6F9F4D`/`#4E773B`/`#82B655`.

Use it as a working example, not as a fixed template: copy, rename, replace
parts, and keep the same workflow.

## 8. If something goes wrong

| Symptom (stderr prefix) | Likely cause / fix |
|---|---|
| `unknown top-level field(s)` / `unknown field(s) in ...` | Typo or unsupported option; compare with schema. Remove it. |
| `unknown material 'x'` | Define `x` under top-level `materials` or omit material to use `default`. |
| `missing required field 'radii'` etc. | Read the path in the error, e.g. `root.children[2].mesh (ear)`. Add the field. |
| `capsule 'height' is total height and must be >= 2 * radius` | Use a longer `height` or smaller radius; or use `from`/`to`. |
| `all scale values must be > 0` | Mirroring is not supported; rotate/rebuild instead. |
| `cannot infer output format` | Pass `-o name.glb`/`.gltf`/`.ply`/`.obj`, or add `--format glb`. |
| `a3d: error: ... cannot read recipe` | Path is wrong or not UTF-8 JSON. |
| `a3d: error: ... no such file` for preview | Ensure the output directory is writable. |

Need the machine contract? `.\a3d.exe schema` prints the full JSON Schema; the
same bytes are in [`schema/a3d-scene.schema.json`](schema/a3d-scene.schema.json).
Use `validate` as the authority for diagnostics, not the schema comments.
