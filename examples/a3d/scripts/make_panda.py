"""Generate the canonical panda recipe.

This script is a convenience authoring helper, not part of the a3d runtime.
The generated JSON is self-contained and is what a3d.exe consumes.

Run from anywhere:
    python scripts/make_panda.py
"""

from __future__ import annotations

import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "models" / "panda.recipe.json"


def eye_patch(side: int):
    """Left eye is negative X. Patches tilt outward at the top."""
    return {
        "name": "eye_patch_L" if side < 0 else "eye_patch_R",
        "mesh": {
            "type": "ellipsoid",
            "radii": [0.145, 0.195, 0.065],
            "segments": 48,
            "rings": 24,
        },
        "material": "fur_black",
        "transform": {
            "translate": [side * 0.215, 0.060, 0.405],
            "rotate": [0, 0, -side * 25],
        },
    }


def build_recipe() -> dict:
    materials = {
        "fur_white": {"color": "#F2EFE7", "roughness": 0.86},
        "belly": {"color": "#FBF7EC", "roughness": 0.90},
        "fur_black": {"color": "#23252A", "roughness": 0.78},
        "muzzle": {"color": "#F6EFE2", "roughness": 0.88},
        "eye_white": {"color": "#FFFDF7", "roughness": 0.16},
        "iris": {"color": "#30231E", "roughness": 0.10},
        "highlight": {"color": "#FFFFFF", "roughness": 0.12, "emissive": "#555555"},
        "nose": {"color": "#17181C", "roughness": 0.20},
        "ear_inner": {"color": "#65575E", "roughness": 0.86},
        "blush": {"color": "#EDC3B8", "roughness": 0.95},
        "paw_pad": {"color": "#63575A", "roughness": 0.68},
        "bamboo_green": {"color": "#6F9F4D", "roughness": 0.56},
        "bamboo_dark": {"color": "#4E773B", "roughness": 0.60},
        "bamboo_leaf": {"color": "#82B655", "roughness": 0.62},
        "bamboo_leaf_light": {"color": "#9BCB6C", "roughness": 0.62},
    }

    head_children = [
        {
            "name": "head",
            "mesh": {"type": "ellipsoid", "radii": [0.59, 0.50, 0.47], "segments": 72, "rings": 36},
            "material": "fur_white",
        }
    ]

    # Ears sit on top of the head; the inner ears are a slightly lighter inset oval.
    for side, suffix in ((-1, "L"), (1, "R")):
        tilt = -side * 15
        head_children.extend(
            [
                {
                    "name": f"ear_{suffix}",
                    "mesh": {"type": "ellipsoid", "radii": [0.19, 0.19, 0.115], "segments": 48, "rings": 24},
                    "material": "fur_black",
                    "transform": {"translate": [side * 0.435, 0.360, -0.020], "rotate": [0, 0, tilt]},
                },
                {
                    "name": f"ear_inner_{suffix}",
                    "mesh": {"type": "ellipsoid", "radii": [0.095, 0.10, 0.04], "segments": 40, "rings": 20},
                    "material": "ear_inner",
                    "transform": {"translate": [side * 0.435, 0.360, 0.075], "rotate": [0, 0, tilt]},
                },
            ]
        )

    # Signatures: black, tilted eye patches; warm sclera; dark pupils; bright catch-lights.
    for side, suffix in ((-1, "L"), (1, "R")):
        head_children.extend(
            [
                eye_patch(side),
                {
                    "name": f"eye_white_{suffix}",
                    "mesh": {"type": "ellipsoid", "radii": [0.056, 0.069, 0.035], "segments": 40, "rings": 20},
                    "material": "eye_white",
                    "transform": {"translate": [side * 0.200, 0.065, 0.447]},
                },
                {
                    "name": f"iris_{suffix}",
                    "mesh": {"type": "ellipsoid", "radii": [0.033, 0.041, 0.024], "segments": 36, "rings": 18},
                    "material": "iris",
                    "transform": {"translate": [side * 0.187, 0.067, 0.471]},
                },
                {
                    "name": f"eye_highlight_{suffix}",
                    "mesh": {"type": "sphere", "radius": 0.011, "segments": 20, "rings": 10},
                    "material": "highlight",
                    "transform": {"translate": [side * 0.187 - 0.010, 0.080, 0.491]},
                },
                {
                    "name": f"cheek_{suffix}",
                    "mesh": {"type": "ellipsoid", "radii": [0.10, 0.060, 0.032], "segments": 32, "rings": 16},
                    "material": "blush",
                    "transform": {"translate": [side * 0.36, -0.070, 0.345], "rotate": [0, side * 20, 0]},
                },
            ]
        )

    head_children.extend(
        [
            {
                "name": "muzzle",
                "mesh": {"type": "ellipsoid", "radii": [0.245, 0.185, 0.195], "segments": 56, "rings": 28},
                "material": "muzzle",
                "transform": {"translate": [0, -0.105, 0.390]},
            },
            {
                "name": "nose",
                "mesh": {"type": "ellipsoid", "radii": [0.080, 0.054, 0.052], "segments": 48, "rings": 24},
                "material": "nose",
                "transform": {"translate": [0, -0.040, 0.552]},
            },
            {
                "name": "mouth_L",
                "mesh": {
                    "type": "capsule",
                    "from": [0, -0.084, 0.588],
                    "to": [-0.058, -0.112, 0.582],
                    "radius": 0.0095,
                    "segments": 16,
                    "cap_rings": 4,
                },
                "material": "nose",
            },
            {
                "name": "mouth_R",
                "mesh": {
                    "type": "capsule",
                    "from": [0, -0.084, 0.588],
                    "to": [0.058, -0.112, 0.582],
                    "radius": 0.0095,
                    "segments": 16,
                    "cap_rings": 4,
                },
                "material": "nose",
            },
        ]
    )

    wave_paw_center = [0.70, 1.80, 0.245]
    children = [
        {
            "name": "body",
            "mesh": {"type": "ellipsoid", "radii": [0.585, 0.67, 0.495], "segments": 64, "rings": 32},
            "material": "fur_white",
            "transform": {"translate": [0, 0.89, 0]},
        },
        {
            "name": "belly",
            "mesh": {"type": "ellipsoid", "radii": [0.42, 0.56, 0.225], "segments": 56, "rings": 28},
            "material": "belly",
            "transform": {"translate": [0, 0.84, 0.35]},
        },
        {
            "name": "shoulder_mantle",
            "mesh": {"type": "ellipsoid", "radii": [0.605, 0.32, 0.485], "segments": 56, "rings": 28},
            "material": "fur_black",
            "transform": {"translate": [0, 1.26, -0.045]},
        },
        {
            "name": "tail",
            "mesh": {"type": "ellipsoid", "radii": [0.17, 0.15, 0.15], "segments": 36, "rings": 18},
            "material": "fur_white",
            "transform": {"translate": [0.37, 0.43, -0.33], "rotate": [0, 20, 15]},
        },
        {
            "name": "head_group",
            "transform": {"translate": [0, 1.66, 0.02]},
            "children": head_children,
        },
        # Waving arm (viewer's right, +X). Rounded capsules make soft 'fur sausage' limbs.
        {
            "name": "arm_wave_upper",
            "mesh": {
                "type": "capsule",
                "from": [0.45, 1.24, 0.05],
                "to": [0.72, 1.42, 0.12],
                "radius": 0.15,
                "segments": 40,
                "cap_rings": 10,
            },
            "material": "fur_black",
        },
        {
            "name": "arm_wave_fore",
            "mesh": {
                "type": "capsule",
                "from": [0.72, 1.42, 0.12],
                "to": [0.70, 1.74, 0.22],
                "radius": 0.135,
                "segments": 40,
                "cap_rings": 10,
            },
            "material": "fur_black",
        },
        {
            "name": "paw_wave",
            "mesh": {"type": "ellipsoid", "radii": [0.168, 0.172, 0.150], "segments": 48, "rings": 24},
            "material": "fur_black",
            "transform": {"translate": wave_paw_center},
        },
        {
            "name": "palm_pad",
            "mesh": {"type": "ellipsoid", "radii": [0.075, 0.065, 0.026], "segments": 32, "rings": 16},
            "material": "paw_pad",
            "transform": {"translate": [0.70, 1.755, 0.383]},
        },
        {
            "name": "palm_toe_1",
            "mesh": {"type": "ellipsoid", "radii": [0.037, 0.044, 0.022], "segments": 28, "rings": 14},
            "material": "paw_pad",
            "transform": {"translate": [0.642, 1.862, 0.364]},
        },
        {
            "name": "palm_toe_2",
            "mesh": {"type": "ellipsoid", "radii": [0.037, 0.044, 0.022], "segments": 28, "rings": 14},
            "material": "paw_pad",
            "transform": {"translate": [0.70, 1.883, 0.369]},
        },
        {
            "name": "palm_toe_3",
            "mesh": {"type": "ellipsoid", "radii": [0.037, 0.044, 0.022], "segments": 28, "rings": 14},
            "material": "paw_pad",
            "transform": {"translate": [0.758, 1.862, 0.364]},
        },
        # Arm on viewer's left curls around a bamboo stalk.
        {
            "name": "arm_bamboo_upper",
            "mesh": {
                "type": "capsule",
                "from": [-0.45, 1.24, 0.05],
                "to": [-0.70, 1.01, 0.18],
                "radius": 0.15,
                "segments": 40,
                "cap_rings": 10,
            },
            "material": "fur_black",
        },
        {
            "name": "arm_bamboo_fore",
            "mesh": {
                "type": "capsule",
                "from": [-0.70, 1.01, 0.18],
                "to": [-0.55, 0.78, 0.39],
                "radius": 0.135,
                "segments": 40,
                "cap_rings": 10,
            },
            "material": "fur_black",
        },
        {
            "name": "paw_bamboo",
            "mesh": {"type": "ellipsoid", "radii": [0.165, 0.155, 0.145], "segments": 48, "rings": 24},
            "material": "fur_black",
            "transform": {"translate": [-0.50, 0.74, 0.42]},
        },
    ]

    # Seated feet point forward and splay outward a little.
    feet = [(-1, "L", -0.365), (1, "R", 0.365)]
    for side, suffix, cx in feet:
        cy, cz = 0.225, 0.355
        rot_y = side * 18
        children.append(
            {
                "name": f"foot_{suffix}",
                "mesh": {"type": "ellipsoid", "radii": [0.255, 0.205, 0.36], "segments": 56, "rings": 28},
                "material": "fur_black",
                "transform": {"translate": [cx, cy, cz], "rotate": [0, rot_y, 0]},
            }
        )
        r = math.radians(rot_y)
        cr, sr = math.cos(r), math.sin(r)

        def local_to_world(dx, dy, dz):
            return [cx + dx * cr + dz * sr, cy + dy, cz - dx * sr + dz * cr]

        # One large heel pad and three small toe beans on the forward-facing sole.
        children.append(
            {
                "name": f"sole_pad_{suffix}",
                "mesh": {"type": "ellipsoid", "radii": [0.080, 0.065, 0.026], "segments": 32, "rings": 16},
                "material": "paw_pad",
                "transform": {"translate": local_to_world(0, 0.020, 0.300), "rotate": [0, rot_y, 0]},
            }
        )
        for idx, dx in enumerate((-0.075, 0.0, 0.075), start=1):
            dy = 0.080
            dz = 0.36 * math.sqrt(1.0 - (dx / 0.255) ** 2 - (dy / 0.205) ** 2)
            children.append(
                {
                    "name": f"toe_{suffix}_{idx}",
                    "mesh": {"type": "ellipsoid", "radii": [0.030, 0.040, 0.021], "segments": 24, "rings": 12},
                    "material": "paw_pad",
                    "transform": {"translate": local_to_world(dx, dy, dz - 0.004), "rotate": [0, rot_y, 0]},
                }
            )

    # Bamboo: a gently leaning green capsule with darker node rings and three leaves.
    b0 = [-0.667, 0.055, 0.410]
    b1 = [-0.427, 1.600, 0.490]
    children.append(
        {
            "name": "bamboo_stem",
            "mesh": {"type": "capsule", "from": b0, "to": b1, "radius": 0.048, "segments": 28, "cap_rings": 6},
            "material": "bamboo_green",
        }
    )
    for idx, t in enumerate((0.18, 0.43, 0.69, 0.92), start=1):
        pos = [b0[k] + (b1[k] - b0[k]) * t for k in range(3)]
        children.append(
            {
                "name": f"bamboo_node_{idx}",
                "mesh": {"type": "ellipsoid", "radii": [0.057, 0.022, 0.057], "segments": 24, "rings": 12},
                "material": "bamboo_dark",
                "transform": {"translate": pos, "rotate": [0, 0, -9]},
            }
        )
    children.extend(
        [
            {
                "name": "bamboo_leaf_upright",
                "mesh": {"type": "ellipsoid", "radii": [0.046, 0.165, 0.020], "segments": 32, "rings": 16},
                "material": "bamboo_leaf_light",
                "transform": {"translate": [-0.388, 1.735, 0.505], "rotate": [0, 0, -15]},
            },
            {
                "name": "bamboo_leaf_right",
                "mesh": {"type": "ellipsoid", "radii": [0.048, 0.150, 0.019], "segments": 32, "rings": 16},
                "material": "bamboo_leaf",
                "transform": {"translate": [-0.315, 1.655, 0.515], "rotate": [0, 0, -50]},
            },
            {
                "name": "bamboo_leaf_left",
                "mesh": {"type": "ellipsoid", "radii": [0.047, 0.145, 0.019], "segments": 32, "rings": 16},
                "material": "bamboo_leaf",
                "transform": {"translate": [-0.555, 1.660, 0.500], "rotate": [0, 0, 48]},
            },
            {
                "name": "bamboo_leaf_back",
                "mesh": {"type": "ellipsoid", "radii": [0.040, 0.125, 0.016], "segments": 28, "rings": 14},
                "material": "bamboo_leaf_light",
                "transform": {"translate": [-0.365, 1.610, 0.545], "rotate": [0, 0, 34]},
            },
        ]
    )

    return {
        "schema": "a3d.scene.v1",
        "name": "Panda with Bamboo",
        "description": "A seated giant panda cub waving one paw and holding a leafy bamboo stalk in the other. Stylized soft-toy proportions, built entirely from a3d procedural primitives.",
        "materials": materials,
        "metadata": {
            "units": "meters",
            "up_axis": "+Y",
            "front_axis": "+Z",
            "style": "stylized soft-toy panda, seated, waving",
            "authoring": "scripts/make_panda.py",
            "parts": [
                "head: head, two ears with inner ears, eye patches, eyes, highlights, cheeks, muzzle, nose, mouth",
                "body: body, belly, shoulder mantle, tail",
                "waving arm with paw pads",
                "bamboo-holding arm",
                "two seated feet with sole pads and toe beans",
                "bamboo: stem, four nodes and four leaves",
            ],
        },
        "root": {"name": "panda_root", "children": children},
    }


def main() -> None:
    recipe = build_recipe()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(recipe, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(OUT)


if __name__ == "__main__":
    main()
