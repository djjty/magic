"""The JSON Schema published by ``a3d schema``.

This is the single source of truth for the checked-in
``schema/a3d-scene.schema.json`` file and for the executable's schema command.
"""

from __future__ import annotations

import json
from typing import Any

from .scene import SCHEMA_ID

_POSITIVE = {"type": "number", "exclusiveMinimum": 0}
_COLOR = {
    "anyOf": [
        {"type": "string", "pattern": "^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$"},
        {
            "type": "array",
            "minItems": 3,
            "maxItems": 4,
            "items": {"type": "number", "minimum": 0, "maximum": 1},
        },
    ],
    "description": "sRGB color: '#RRGGBB' / '#RRGGBBAA' or 3-4 numbers in 0..1.",
}
_EMISSIVE = {
    "anyOf": [
        {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"},
        {
            "type": "array",
            "minItems": 3,
            "maxItems": 3,
            "items": {"type": "number", "minimum": 0, "maximum": 1},
        },
    ],
    "description": "sRGB emissive color, '#RRGGBB' or three numbers in 0..1.",
}


def _mesh_schema(kind: str, title: str, required: list[str], properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": title,
        "type": "object",
        "additionalProperties": False,
        "required": ["type", *required],
        "properties": {"type": {"const": kind}, **properties},
    }


_SA = {
    "type": "integer",
    "minimum": 6,
    "maximum": 256,
    "default": 48,
    "description": "Longitude segments. Higher = smoother, more triangles.",
}
_RINGS = {
    "type": "integer",
    "minimum": 3,
    "maximum": 160,
    "default": 24,
    "description": "Latitude rings. Higher = smoother, more triangles.",
}

_SHAPES: list[dict[str, Any]] = [
    _mesh_schema(
        "sphere",
        "UV sphere",
        ["radius"],
        {"radius": _POSITIVE, "segments": _SA, "rings": _RINGS},
    ),
    _mesh_schema(
        "ellipsoid",
        "Axis-aligned ellipsoid",
        ["radii"],
        {
            "radii": {
                "type": "array",
                "prefixItems": [_POSITIVE, _POSITIVE, _POSITIVE],
                "items": False,
                "description": "[rx, ry, rz] radii along world/local X, Y, Z.",
            },
            "segments": _SA,
            "rings": _RINGS,
        },
    ),
    _mesh_schema(
        "box",
        "Axis-aligned box",
        ["size"],
        {
            "size": {
                "type": "array",
                "prefixItems": [_POSITIVE, _POSITIVE, _POSITIVE],
                "items": False,
                "description": "[sx, sy, sz] full side lengths.",
            }
        },
    ),
    {
        "title": "Capsule (centered or between two points)",
        "anyOf": [
            _mesh_schema(
                "capsule",
                "Capsule from -> to",
                ["radius", "from", "to"],
                {
                    "radius": _POSITIVE,
                    "from": {"$ref": "#/$defs/vec3", "description": "Start point of the axis."},
                    "to": {"$ref": "#/$defs/vec3", "description": "End point of the axis."},
                    "segments": {**_SA, "default": 32},
                    "cap_rings": {
                        "type": "integer",
                        "minimum": 2,
                        "maximum": 64,
                        "default": 8,
                    },
                },
            ),
            _mesh_schema(
                "capsule",
                "Centered capsule along an axis",
                ["radius", "height"],
                {
                    "radius": _POSITIVE,
                    "height": {
                        **_POSITIVE,
                        "description": "Total height from cap tip to cap tip; must be >= 2 * radius.",
                    },
                    "axis": {"enum": ["x", "y", "z"], "default": "y"},
                    "segments": {**_SA, "default": 32},
                    "cap_rings": {
                        "type": "integer",
                        "minimum": 2,
                        "maximum": 64,
                        "default": 8,
                    },
                },
            ),
        ],
    },
    _mesh_schema(
        "cylinder",
        "Cylinder or frustum (Y axis, centered at origin)",
        ["radius", "height"],
        {
            "radius": {**_POSITIVE, "description": "Bottom radius."},
            "radius_top": {**_POSITIVE, "description": "Top radius. Omit for a straight cylinder."},
            "height": _POSITIVE,
            "segments": {**_SA, "default": 32},
            "axis": {"enum": ["x", "y", "z"], "default": "y"},
            "capped": {"type": "boolean", "default": True},
        },
    ),
    _mesh_schema(
        "cone",
        "Cone (Y axis, centered at origin, apex at +Y)",
        ["radius", "height"],
        {
            "radius": _POSITIVE,
            "height": _POSITIVE,
            "segments": {**_SA, "default": 32},
            "axis": {"enum": ["x", "y", "z"], "default": "y"},
            "capped": {"type": "boolean", "default": True},
        },
    ),
    _mesh_schema(
        "torus",
        "Torus in the XZ plane",
        ["major_radius", "minor_radius"],
        {
            "major_radius": _POSITIVE,
            "minor_radius": {**_POSITIVE, "description": "Must be smaller than major_radius."},
            "major_segments": {
                "type": "integer",
                "minimum": 6,
                "maximum": 256,
                "default": 64,
            },
            "minor_segments": {
                "type": "integer",
                "minimum": 3,
                "maximum": 128,
                "default": 24,
            },
            "axis": {"enum": ["x", "y", "z"], "default": "y"},
        },
    ),
    _mesh_schema(
        "mesh",
        "Raw indexed triangle mesh",
        ["vertices", "triangles"],
        {
            "vertices": {
                "type": "array",
                "minItems": 3,
                "maxItems": 500000,
                "items": {"$ref": "#/$defs/vec3"},
            },
            "triangles": {
                "type": "array",
                "minItems": 1,
                "maxItems": 1000000,
                "items": {
                    "type": "array",
                    "prefixItems": [
                        {"type": "integer", "minimum": 0},
                        {"type": "integer", "minimum": 0},
                        {"type": "integer", "minimum": 0},
                    ],
                    "items": False,
                },
                "description": "Triangles as zero-based [i, j, k] vertex indices; CCW is outward.",
            },
            "normals": {
                "type": "array",
                "items": {"$ref": "#/$defs/vec3"},
                "description": "Optional one normal per vertex. If omitted, smooth area-weighted normals are generated.",
            },
        },
    ),
]

SCENE_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "urn:a3d:scene:v1",
    "title": "A3D Scene Recipe v1",
    "description": (
        "A compact procedural 3D scene for agents. Coordinates are right-handed, +Y up, "
        "+Z is the front; units are meters by convention. Primitives are independent closed "
        "meshes, so overlapping primitives is the intended way to compose forms. "
        "Use 'a3d validate recipe.json' for the authoritative validation messages."
    ),
    "type": "object",
    "additionalProperties": False,
    "required": ["schema", "root"],
    "properties": {
        "schema": {"const": SCHEMA_ID, "description": "Always 'a3d.scene.v1'."},
        "name": {"type": "string", "minLength": 1, "maxLength": 128, "default": "Untitled scene"},
        "description": {"type": "string", "description": "Optional human/agent notes about the scene."},
        "metadata": {
            "type": "object",
            "description": "Free-form notes for humans/agents; never interpreted by a3d.",
        },
        "materials": {
            "type": "object",
            "propertyNames": {"minLength": 1, "maxLength": 64},
            "additionalProperties": {"$ref": "#/$defs/material"},
            "default": {},
        },
        "root": {"$ref": "#/$defs/node"},
    },
    "$defs": {
        "vec3": {
            "type": "array",
            "minItems": 3,
            "maxItems": 3,
            "items": {"type": "number"},
        },
        "scale": {
            "oneOf": [
                {"type": "number", "exclusiveMinimum": 0},
                {
                    "type": "array",
                    "minItems": 3,
                    "maxItems": 3,
                    "items": {"type": "number", "exclusiveMinimum": 0},
                },
            ],
        },
        "transform": {
            "type": "object",
            "additionalProperties": False,
            "description": (
                "Local affine transform T * Rz * Ry * Rx * S. 'rotate' is in degrees "
                "about X, Y, Z in that order (X first). Positive scale only. "
                "Transforms compose down a node's children."
            ),
            "properties": {
                "translate": {"$ref": "#/$defs/vec3", "default": [0, 0, 0]},
                "rotate": {
                    "$ref": "#/$defs/vec3",
                    "default": [0, 0, 0],
                    "description": "Euler degrees [rx, ry, rz], applied X, then Y, then Z.",
                },
                "scale": {"$ref": "#/$defs/scale", "default": 1},
            },
        },
        "material": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "color": {**_COLOR, "default": "#d1c5b4"},
                "roughness": {
                    "type": "number",
                    "minimum": 0,
                    "maximum": 1,
                    "default": 0.75,
                },
                "metallic": {"type": "number", "minimum": 0, "maximum": 1, "default": 0},
                "emissive": {**_EMISSIVE, "default": "#000000"},
            },
        },
        "node": {
            "type": "object",
            "additionalProperties": False,
            "required": ["name"],
            "anyOf": [
                {"required": ["mesh"]},
                {"required": ["children"]},
            ],
            "properties": {
                "name": {"type": "string", "minLength": 1, "maxLength": 128},
                "transform": {"$ref": "#/$defs/transform"},
                "mesh": {"$ref": "#/$defs/shape"},
                "material": {
                    "type": "string",
                    "default": "default",
                    "description": "Name of a key in top-level 'materials'. Only valid with 'mesh'.",
                },
                "children": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/node"},
                    "description": "Child nodes; their transforms are relative to this node.",
                },
            },
        },
        "shape": {"oneOf": _SHAPES},
    },
    "examples": [
        {
            "schema": SCHEMA_ID,
            "name": "Orange ball on a tile",
            "materials": {"orange": {"color": "#f28b30", "roughness": 0.55}},
            "root": {
                "name": "scene",
                "children": [
                    {"name": "floor", "mesh": {"type": "box", "size": [2, 0.1, 2]}, "material": "default", "transform": {"translate": [0, -0.05, 0]}},
                    {"name": "ball", "mesh": {"type": "sphere", "radius": 0.5}, "material": "orange", "transform": {"translate": [0, 0.5, 0]}},
                ],
            },
        }
    ],
}


def schema_text(*, compact: bool = False) -> str:
    if compact:
        return json.dumps(SCENE_SCHEMA, ensure_ascii=False, separators=(",", ":"))
    return json.dumps(SCENE_SCHEMA, ensure_ascii=False, indent=2) + "\n"
