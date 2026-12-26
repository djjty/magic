# a3d Scene Recipe v1 — complete reference

A recipe is a UTF-8 JSON object with `schema: "a3d.scene.v1"` and a `root` node.
The JSON Schema is checked in at
[`schema/a3d-scene.schema.json`](../schema/a3d-scene.schema.json); the
executable prints the same schema with `a3d schema`.

> **Authority:** `a3d validate` implements a few semantic rules the schema
> cannot express (e.g. material names must exist, `material` is invalid on a
> group-only node, capsule `height >= 2*radius`). If the schema and the
> validator ever disagree, the validator wins.

## Coordinate system

* Right-handed, **+Y up**, **+Z front** (toward the viewer), +X to the viewer's
  right. Units are meters by convention; the preview/exporters preserve units.
* Every primitive mesh is centered on its local origin, except `capsule` in
  `from`→`to` mode (its mesh spans the two points in the parent's coordinates).
* Triangle winding is counter-clockwise seen from outside. Curved primitives
  emit smooth unit-length normals; box faces and cylinder/cone caps use flat
  face normals.

## Top level

| Field | Type | Required | Notes |
|---|---|---|---|
| `schema` | string | yes | Exactly `"a3d.scene.v1"`. |
| `root` | node | yes | Root of the node tree. |
| `name` | string | no | Scene name; default `"Untitled scene"`, ≤128 chars. Becomes the glTF root node and `scene.name` in reports. |
| `description` | string | no | Human/agent notes. Not exported. |
| `materials` | object | no | Map of material name → material object. A built-in `default` material always exists. |
| `metadata` | object | no | Arbitrary JSON notes; never interpreted by a3d. |

Unknown top-level fields are errors. The built-in `default` material is warm
clay: color `#d1c5b4`, roughness 0.75, metallic 0. A user material named
`default` overrides it.

## Node

```json
{
  "name": "ear_L",
  "transform": {"translate": [-0.435, 0.36, -0.02], "rotate": [0, 0, 15]},
  "mesh": {"type": "ellipsoid", "radii": [0.19, 0.19, 0.115]},
  "material": "fur_black",
  "children": []
}
```

| Field | Required | Notes |
|---|---|---|
| `name` | yes | Non-empty string, ≤128 chars. Preserved as the glTF mesh node name; used in reports and diagnostics. Duplicate names are permitted but unique names are strongly recommended. |
| `transform` | no | Local affine transform, defaults to identity. See below. |
| `mesh` | no* | Shape object. *A node needs either `mesh` or a non-empty `children` array (both are allowed). |
| `material` | no | Key into top-level `materials`; default `"default"`. **Only valid when `mesh` is present.** |
| `children` | no | Array of child nodes. Their transforms are relative to this node. |

The hierarchy is only an authoring convenience: each unique mesh node is
compiled to world space and exported as one node. Group-only nodes are not
exported. Maximum nesting depth is 32.

### Transform

A local transform is composed as **T · Rz · Ry · Rx · S** (column vectors):

* `translate`: `[x, y, z]`, default `[0, 0, 0]`.
* `rotate`: Euler angles `[rx, ry, rz]` in **degrees**, default `[0, 0, 0]`.
  Rotation about local/world X is applied first, then Y, then Z.
* `scale`: one positive number (uniform) or `[sx, sy, sz]` (positive), default 1.
  Zero or negative scale is rejected (no mirroring).
* World = parent world · local. Normals are transformed by the inverse
  transpose (cofactor) and normalized, so non-uniform scale is handled.

Example: a head group translated to `[0, 1.66, 0.02]` and all face details at
small head-local coordinates (see `models/panda.recipe.json`). A child group
can itself be rotated/translated to form a localized pivot.

## Materials

```json
"materials": {
  "fur_white": {"color": "#F2EFE7", "roughness": 0.86},
  "iris": {"color": "#30231E", "roughness": 0.10},
  "nose": {"color": [0.09, 0.094, 0.11], "roughness": 0.20, "metallic": 0.0},
  "highlight": {"color": "#FFFFFF", "roughness": 0.12, "emissive": "#555555"}
}
```

| Field | Default | Notes |
|---|---|---|
| `color` | `#d1c5b4` | sRGB. `#RRGGBB`, `#RRGGBBAA`, or 3–4 numbers in 0..1. Alpha <1 sets glTF `alphaMode: BLEND`; the preview does a simple unsorted blend and does not approximate transparency effects. |
| `roughness` | 0.75 | 0..1; lower = sharper highlight. Eyes/nose use 0.1–0.2; fur 0.78–0.9. |
| `metallic` | 0.0 | 0..1; exported as glTF metallicFactor. The software preview does not simulate full metals. |
| `emissive` | `#000000` | `#RRGGBB` or 3 numbers in 0..1, sRGB; exported as linear glTF emissiveFactor and added in the preview. |

Material names are non-empty strings ≤64 chars. Unknown material fields are
errors. glTF/GLB export converts sRGB base color and emissive to linear as the
glTF 2.0 spec requires. OBJ/PLY carry sRGB-style colors. Only materials actually
used by a mesh are exported; `stats.material_count` counts used materials.

## Shapes

Every shape object has `"type"` plus its parameters. **Unknown fields are
errors.** Defaults are applied when a field is omitted. Segment counts are
integers in the listed closed range; geometry dimensions must be finite > 0.

### `sphere`

| Field | Default | Range / notes |
|---|---|---|
| `radius` | required | > 0 |
| `segments` | 48 | 6..256 longitude segments |
| `rings` | 24 | 3..160 latitude rings |

### `ellipsoid`

| Field | Default | Notes |
|---|---|---|
| `radii` | required | `[rx, ry, rz]`, each > 0, aligned to local X/Y/Z |
| `segments` | 48 | 6..256 |
| `rings` | 24 | 3..160 |

### `box`

`size: [sx, sy, sz]` required, all > 0. Full edge lengths; 24 vertices / 12
triangles, flat face normals.

### `capsule`

Two mutually exclusive modes:

**A. Between two points** (best for limbs, tails, handles):

| Field | Notes |
|---|---|
| `from` | `[x,y,z]` start of the axis, in current parent coordinates |
| `to` | `[x,y,z]` end of the axis; must differ from `from` |
| `radius` | > 0 |
| `segments` | around the circumference, default 32, 6..256 |
| `cap_rings` | rings per hemispherical cap, default 8, 2..64 |

The overall capsule extends `radius` beyond each endpoint (hemispherical caps).
Do not combine `from`/`to` with `height`/`axis`.

**B. Centered along an axis**:

| Field | Default | Notes |
|---|---|---|
| `radius` | required | > 0 |
| `height` | required | **total** tip-to-tip length; must be ≥ `2*radius` |
| `axis` | `"y"` | `"x"`, `"y"`, or `"z"` |
| `segments` | 32 | 6..256 |
| `cap_rings` | 8 | 2..64 |

The mesh is centered at its local origin.

### `cylinder`

| Field | Default | Notes |
|---|---|---|
| `radius` | required | bottom radius > 0 |
| `radius_top` | same as `radius` | ≥ 0; use a different value for a frustum/tapered stalk. 0 gives an open cone-like top handled as a cone. |
| `height` | required | > 0, centered at local origin |
| `segments` | 32 | 3..256 |
| `axis` | `"y"` | `"x"`, `"y"`, or `"z"`; +axis is the top |
| `capped` | `true` | boolean; flat cap normals |

### `cone`

A cylinder with a zero-radius top (apex at +axis). Fields: `radius` (bottom,
>0), `height` (>0), optional `segments` (32, 3..256), `axis` (`"y"`),
`capped` (`true`). `radius_top` is not accepted on this type.

### `torus`

| Field | Default | Notes |
|---|---|---|
| `major_radius` | required | > 0 |
| `minor_radius` | required | > 0 and **< major_radius** |
| `major_segments` | 64 | 6..256 around the main ring |
| `minor_segments` | 24 | 3..128 around the tube |
| `axis` | `"y"` | hole axis; `"x"`, `"y"`, or `"z"` |

The default torus lies in the XZ plane with its hole along Y.

### `mesh`

| Field | Notes |
|---|---|
| `vertices` | 3..500,000 `[x,y,z]` points |
| `triangles` | non-empty array of `[i,j,k]` zero-based vertex indices; maximum 1,000,000 |
| `normals` | optional; exactly one `[nx,ny,nz]` per vertex. Omit to generate smooth area-weighted normals |

Winding is CCW from outside (`[0,1,2]` viewed from the front normal side).
For an example of a raw mesh see the tests; for most models prefer primitives.

## Composition idioms

* **Chibi/character proportions:** large head ellipsoid, smaller body ellipsoid,
  capsules for arms/legs, small ellipsoids for eyes/ears. The included panda is
  2.20 units tall, ~1.72 wide including waving arm/tail.
* **Face kit:** place a `head_group` translate, then local coordinates:
  black eye patches (tilted ellipsoids), warm sclera, dark iris, small bright
  highlight; a protruding muzzle ellipsoid; nose; two thin capsule “smile”
  lines; low-opacity-looking blush ellipsoids (use soft pink material).
* **Plant/nature:** tapered cylinder or capsule stem, dark flattened ellipsoid
  nodes, flattened ellipsoids as leaves. Rotate leaf ellipsoids around Z (or
  another axis) so their long axis points along the leaf.
* **Feet/paws:** large ellipsoid limb/foot + smaller `paw_pad` material
  ellipsoids for a central pad and 3 toe beans. View from the front to check
  they sit on the surface, not floating.
* **Accessory in hand:** run the accessory geometry through the grip point of
  the paw ellipsoid; overlap is fine. The panda's bamboo stalk is a capsule
  from `[-0.667,0.055,0.410]` to `[-0.427,1.600,0.490]` with radius 0.048, plus
  darker ellipsoids as nodes.
* **Ground contact:** subtract the lowest extent so `bounds_min[1]` is near 0.
  The preview draws a soft ground shadow at the scene's minimum Y.
* **Do not use negative scale**; there is no mirroring operation.

## Worked minimal recipe

See [`examples/orange_ball.json`](../examples/orange_ball.json) for a full file.
The essential shape is:

```json
{
  "schema": "a3d.scene.v1",
  "name": "Orange ball on a tile",
  "materials": {"orange": {"color": "#f28b30", "roughness": 0.55}},
  "root": {
    "name": "scene",
    "children": [
      {"name": "tile", "mesh": {"type": "box", "size": [2.2, 0.12, 2.2]},
       "transform": {"translate": [0, -0.06, 0]}},
      {"name": "ball", "mesh": {"type": "sphere", "radius": 0.55, "segments": 48, "rings": 24},
       "material": "orange", "transform": {"translate": [0, 0.55, 0]}}
    ]
  }
}
```

For a real character, read [`models/panda.recipe.json`](../models/panda.recipe.json)
and the generator [`scripts/make_panda.py`](../scripts/make_panda.py).
