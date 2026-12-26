# AGENTS.md — a4d operating manual for coding agents

a4d 1.0.0 is an **agent-friendly procedural 3D modeling CLI written entirely in the
Magic language**. You describe a model as a compact `.a4d` text recipe and the
bundled native executable builds real triangle meshes and writes glTF/GLB/PLY/OBJ.
No Python, Node, browser, pip package, or network connection is needed at runtime.

Read this before generating a recipe. Field-level details are in
[docs/RECIPE_FORMAT.md](docs/RECIPE_FORMAT.md); command details are in
[docs/CLI_REFERENCE.md](docs/CLI_REFERENCE.md). `a4d.exe schema` prints a quick
copy of the grammar.

## Five-command loop

Run all commands from this directory in PowerShell:

```powershell
cd D:\Adoing\magic\examples\a4d
.\a4d.exe version
.\a4d.exe schema
.\a4d.exe validate path\to\recipe.a4d
.\a4d.exe build path\to\recipe.a4d -o out.glb --report out.report.json
```

* stdout of a successful command is **one JSON object**. Build report fields:
  `ok`, `scene`, `format`, `output`, `bytes`, `sidecar`, and `stats` with
  `objects`, `vertices`, `triangles`, `materials`, `bounds_min`, `bounds_max`.
* Exit codes: **0** success, **2** invalid recipe/usage, **1** output I/O failure.
  On errors stderr contains `a4d: error: line N: ...`; fix that line.
* `validate` builds all geometry in memory and writes nothing — use it before
  every build and whenever editing.
* `build -o out.glb` picks the format from the extension. `--format glb|gltf|ply|obj`
  overrides it. `-o` and `--report` are optional; default output is next to the
  recipe as `<stem>.glb`.
* `run` is an alias for `build`. There is no `render`/`preview` command in a4d;
  use an external glTF-capable viewer or your environment's image tools to review
  the exported GLB. The repository's `models/elephant.preview.png` is a development
  illustration, not an a4d CLI feature.

Start from [`examples/hello_sphere.a4d`](examples/hello_sphere.a4d) for a minimal
valid recipe, or [`models/elephant.a4d`](models/elephant.a4d) for a full character.

## Recipe rules that matter

* **One record per line**, whitespace separated `key=value` tokens. Example:
  `ellipsoid name=head radii=0.72,0.66,0.62 at=0,2.06,0.72 material=skin segments=64 rings=32`
* **No inline comments** and no quotes/escaping. A line whose first non-space
  character is `#` is a comment. Put all values on the same physical line.
* No spaces around `=` or commas. Lists use commas; `tube` points use `;` between
  `x,y,z` triples (e.g. `points=0,2,1.2;0,1.8,1.5;...`).
* Top-level records: `scene name=...`, `material ...`, and shapes. Define every
  `material` **before** a shape references it. `default` always exists (warm clay).
* Coordinates: right-handed, **+Y up, +Z toward the viewer**, meters by
  convention. Rotate is Euler XYZ in degrees, `R = Rz*Ry*Rx` (X first).
* Every shape sits directly in world space via `at=[x,y,z]` and optional
  `rotate=[rx,ry,rz]`. **There is no group/parent or scale field.** Scale by
  choosing `radii`/`size`/`radius/height`; for limbs use world-space capsule
  `from`/`to` points.
* **Overlap is the modeling technique.** a4d has no boolean/fuse, and every
  primitive is a separate closed overlapping body. An arm embedded in the torso
  or a head ellipsoid embedded in the body is correct. Do not try to remove
  intersections.
* Names and material names are any non-empty token; use `[A-Za-z0-9_.-]`.
  Names are authoring labels only; GLB output is one node + one mesh with one
  primitive per used material. There are no per-part nodes, UVs or textures.
* Unknown keys, missing required fields, out-of-range segment counts, invalid
  numbers and material typos are all errors. Run `validate` and read the line.

### Supported shapes (8)

| Type | Required fields | Useful optional fields | Typical use |
|---|---|---|---|
| `ellipsoid` | `radii=rx,ry,rz` | `segments=48 rings=24 at rotate material` | organic body/head/ears/cheeks |
| `sphere` | `radius` | `segments=48 rings=24 at material` | eyes, highlights, round berries, trunk root |
| `box` | `size=sx,sy,sz` | `at rotate material` | plinths, tiles, boxes |
| `capsule` | `from=x,y,z to=x,y,z radius=r` **or** `radius=r height=total` | `segments=32 cap_rings=8 material` | arms, legs, tails, tusks |
| `cylinder` | `radius=rb height=h` | `radius_top=rb segments=32 capped=true at rotate material` | cups, columns, tapered stalks |
| `cone` | `radius=rb height=h` | `segments=32 capped=true at rotate material` | pointed caps, horns |
| `torus` | `major_radius=R minor_radius=r` | `major_segments=64 minor_segments=24 at rotate material` | rings, hoops; requires `r<R` |
| `tube` | `points=...` and one `radii=r1,r2,...` per point | `segments=24 capped=true at rotate material` | smooth tapered trunk, horns, tails |

`capsule` from/to is already positioned: **omit `at` and `rotate` on that record**.
Its hemispherical caps extend `radius` past each endpoint. The other capsule mode
is centered at its origin and `height` is total tip-to-tip (must be ≥ `2*radius`).
`tube` is a smooth swept circular mesh through the centerline points, with a flat
cap at each end (default); use at least 2 points and with bends use several
dense/smooth points so the centerline is smooth. Ellipsoid/sphere `segments` are
6..256 and `rings` 3..160; tube segments 6..128.

## Visual/geometry iteration without an a4d previewer

1. Build a draft GLB **and** report.
2. Parse the JSON report: check `triangles`/`vertices` are plausible and
   `bounds_min[1]` is near 0 for a grounded model (slight negative is fine).
3. If you have a GLB viewer or a renderer available, inspect front (azimuth 0),
   three-quarter (≈18°), side (≈55°/-55°) and back (≈155°). If you have no
   viewer, reason from bounds, object list and numeric placement; export PLY/OBJ
   as a fallback for another viewer.
4. Change the largest silhouette/proportion issue first, then attachments, then
   facial features/materials. Re-run `validate` and rebuild. Do not hand-edit
   the binary GLB; edit the recipe and rebuild.

Quality checklist:

- [ ] `validate` exits 0; scene has the intended `objects` count.
- [ ] Silhouette reads correctly from front/side/back if a viewer is available;
      eyes/tusks/ears/trunk are attached and not floating.
- [ ] Ground contact: `bounds_min[1]` near 0; overall height/width match intent.
- [ ] Materials: deliberate palette, not the default clay everywhere; roughness
      differs for eyes (0.1–0.2), ivory (≈0.35), skin/fur (≈0.8–0.9).
- [ ] Final output built from the saved recipe with the bundled exe, report saved.
      Compare file size/hash if distributing.
- [ ] Never claim UVs, textures, animation, skinning, CSG booleans, hierarchy or
      per-part GLB node names — a4d does not support them.

## Included elephant reference

`models/elephant.a4d` → `models/elephant.glb` (built with `a4d.exe`):

- 39 primitive records: big blue-grey body/head, pink inner ears, 2 eyes with
  highlights, rosy cheeks, a **single 51-sample `tube` trunk**, two 3-part ivory
  tusks, four legs with ivory toenails on the front feet, tail with tuft and
  three head hairs.
- 27,494 vertices / 48,408 triangles / 11 used materials / 39 objects.
- Bounds min `[-1.312104, 0, -1.169083]`, max `[1.312104, 2.851951, 2.021884]`;
  GLB 1,249,776 bytes.
- Material palette: skin `#8FA8BA`, skin_dark `#7C94A6`, belly `#B7C9D5`,
  ear_inner `#E4B0B8`, ivory `#F5EBD4`, eye_white `#FFFDF7`, iris `#2B211D`,
  cheek `#E9B9B4`, tails/tuft `#586E7E`/`#5F7586`, highlight `#FFFFFF`.
- The long trunk is a **tube**, not a capsule chain: dense Catmull-Rom samples
  were baked as `points=...` into the self-contained recipe (the recipe does not
  need a generator at build time). The smooth tube replaced a visibly ribbed
  sphere/capsule chain during iteration.

## Common errors

| Error | Fix |
|---|---|
| `unknown option '...'` | Remove typo; compare `a4d.exe schema` and docs. |
| `unknown material 'x'` | Declare `material name=x color=#RRGGBB ...` earlier. |
| `capsule from/to is already positioned; omit at/rotate` | Delete `at`/`rotate` on from/to capsule records. |
| `capsule height ... >= 2*radius` | Increase height or reduce radius, or use from/to mode. |
| `tube requires points=... and radii=...` | Give semicolon-separated `x,y,z` triples and one radius per point. |
| `tube points must contain at least two ...` | Point triples are comma-separated inside each point, semicolon between points. |
| `cannot infer format from output path; pass --format` | Name output `.glb`/`.gltf`/`.ply`/`.obj` or add `--format`. |
| `unsupported format` | Use lowercase `glb`, `gltf`, `ply`, or `obj`. |

For every option range/default see [docs/RECIPE_FORMAT.md](docs/RECIPE_FORMAT.md).
For source rebuild: `magic build src/a4d.magic -o a4d.exe --static -O2` with
Magic 0.5.0. The complete implementation is [`src/a4d.magic`](src/a4d.magic).
