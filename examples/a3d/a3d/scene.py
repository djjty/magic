"""Scene recipe validation, material handling and mesh compilation."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Sequence

from .errors import SceneError
from .geometry import MeshData, build_mesh
from .math3d import (
    Vec3,
    cofactor_3x3,
    determinant_3x3,
    make_transform,
    mat_identity,
    mat_mul,
    transform_normal,
    transform_point,
)

SCHEMA_ID = "a3d.scene.v1"
DEFAULT_MATERIAL = "default"
_HEX_COLOR = re.compile(r"^#([0-9a-fA-F]{6})([0-9a-fA-F]{2})?$")


@dataclass(slots=True, frozen=True)
class Material:
    """PBR-ish material. ``base_color`` is stored as sRGB values in 0..1."""

    name: str
    base_color: tuple[float, float, float, float] = (0.82, 0.76, 0.69, 1.0)
    roughness: float = 0.75
    metallic: float = 0.0
    emissive: tuple[float, float, float] = (0.0, 0.0, 0.0)

    def linear_base_color(self) -> tuple[float, float, float, float]:
        r, g, b, a = self.base_color
        return (srgb_to_linear(r), srgb_to_linear(g), srgb_to_linear(b), a)

    def linear_emissive(self) -> tuple[float, float, float]:
        r, g, b = self.emissive
        return (srgb_to_linear(r), srgb_to_linear(g), srgb_to_linear(b))


@dataclass(slots=True)
class WorldMesh:
    """A compiled mesh whose positions and normals are in world space."""

    name: str
    material: str
    positions: list[Vec3]
    normals: list[Vec3]
    indices: list[int]

    def triangle_count(self) -> int:
        return len(self.indices) // 3


@dataclass(slots=True)
class BuiltScene:
    name: str
    materials: dict[str, Material]
    meshes: list[WorldMesh]
    node_count: int
    bounds_min: Vec3
    bounds_max: Vec3
    metadata: dict[str, Any] = field(default_factory=dict)

    def used_material_names(self) -> list[str]:
        used = {mesh.material for mesh in self.meshes}
        return [name for name in self.materials if name in used]

    def stats(self) -> dict[str, Any]:
        vertices = sum(len(mesh.positions) for mesh in self.meshes)
        triangles = sum(mesh.triangle_count() for mesh in self.meshes)
        size = tuple(round(self.bounds_max[i] - self.bounds_min[i], 6) for i in range(3))
        center = tuple(
            round((self.bounds_max[i] + self.bounds_min[i]) * 0.5, 6) for i in range(3)
        )
        return {
            "node_count": self.node_count,
            "mesh_count": len(self.meshes),
            "vertex_count": vertices,
            "triangle_count": triangles,
            "material_count": len(self.used_material_names()),
            "bounds_min": [round(v, 6) for v in self.bounds_min],
            "bounds_max": [round(v, 6) for v in self.bounds_max],
            "size": list(size),
            "center": list(center),
        }


def srgb_to_linear(c: float) -> float:
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def _finite(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _vec3(value: Any, path: str) -> Vec3:
    if not isinstance(value, (list, tuple)) or len(value) != 3 or not all(_finite(v) for v in value):
        raise SceneError(f"{path}: expected an array of three finite numbers")
    return (float(value[0]), float(value[1]), float(value[2]))


def _number(value: Any, path: str, *, lo: float | None = None, hi: float | None = None) -> float:
    if not _finite(value):
        raise SceneError(f"{path}: expected a finite number")
    f = float(value)
    if lo is not None and f < lo:
        raise SceneError(f"{path}: must be >= {lo:g}")
    if hi is not None and f > hi:
        raise SceneError(f"{path}: must be <= {hi:g}")
    return f


def _parse_color(value: Any, path: str, *, with_alpha: bool = True) -> tuple[float, ...]:
    if isinstance(value, str):
        match = _HEX_COLOR.match(value.strip())
        if not match:
            raise SceneError(f"{path}: color must be #RRGGBB or #RRGGBBAA")
        rgb = bytes.fromhex(match.group(1))
        alpha = bytes.fromhex(match.group(2)) if match.group(2) else b"\xff"
        if not with_alpha:
            return (rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)
        return (rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0, alpha[0] / 255.0)
    if isinstance(value, (list, tuple)):
        expected = (3, 4) if with_alpha else (3,)
        if len(value) not in expected or not all(_finite(v) and 0.0 <= float(v) <= 1.0 for v in value):
            raise SceneError(f"{path}: color array must contain {expected} numbers in 0..1")
        out = [float(v) for v in value]
        if with_alpha and len(out) == 3:
            out.append(1.0)
        return tuple(out)  # type: ignore[return-value]
    raise SceneError(f"{path}: color must be a hex string or a numeric array")


def _material(name: str, raw: Any) -> Material:
    path = f"materials.{name}"
    if not isinstance(raw, dict):
        raise SceneError(f"{path}: material must be an object")
    extra = sorted(set(raw) - {"color", "roughness", "metallic", "emissive"})
    if extra:
        raise SceneError(f"{path}: unknown field(s): {', '.join(extra)}")
    color = _parse_color(raw.get("color", "#d1c5b4"), f"{path}.color")
    roughness = _number(raw.get("roughness", 0.75), f"{path}.roughness", lo=0.0, hi=1.0)
    metallic = _number(raw.get("metallic", 0.0), f"{path}.metallic", lo=0.0, hi=1.0)
    emissive = _parse_color(raw.get("emissive", "#000000"), f"{path}.emissive", with_alpha=False)
    return Material(
        name=name,
        base_color=color,  # type: ignore[arg-type]
        roughness=roughness,
        metallic=metallic,
        emissive=emissive,  # type: ignore[arg-type]
    )


def _parse_transform(raw: Any, path: str) -> list[list[float]]:
    if raw is None:
        return mat_identity()
    if not isinstance(raw, dict):
        raise SceneError(f"{path}: transform must be an object")
    extra = sorted(set(raw) - {"translate", "rotate", "scale"})
    if extra:
        raise SceneError(f"{path}: unknown field(s): {', '.join(extra)}")
    translate = _vec3(raw.get("translate", [0.0, 0.0, 0.0]), f"{path}.translate")
    rotate = _vec3(raw.get("rotate", [0.0, 0.0, 0.0]), f"{path}.rotate")
    raw_scale = raw.get("scale", 1.0)
    if _finite(raw_scale):
        s = float(raw_scale)
        scale = (s, s, s)
    else:
        scale = _vec3(raw_scale, f"{path}.scale")
    if any(v <= 0.0 for v in scale):
        raise SceneError(f"{path}.scale: all scale values must be > 0 (mirroring/zero scale is not supported)")
    return make_transform(translate, rotate, scale)


class _SceneBuilder:
    def __init__(self, name: str, materials: dict[str, Material], metadata: dict[str, Any]):
        self.scene_name = name
        self.materials = materials
        self.metadata = metadata
        self.meshes: list[WorldMesh] = []
        self.node_count = 0

    def visit(self, node: Any, parent_world: list[list[float]], path: str, depth: int) -> None:
        if depth > 32:
            raise SceneError(f"{path}: hierarchy exceeds maximum depth 32")
        if not isinstance(node, dict):
            raise SceneError(f"{path}: node must be an object")
        extra = sorted(set(node) - {"name", "transform", "mesh", "material", "children"})
        if extra:
            raise SceneError(f"{path}: unknown field(s): {', '.join(extra)}")
        name = node.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 128:
            raise SceneError(f"{path}.name: expected a non-empty string (max 128 characters)")
        local = _parse_transform(node.get("transform"), f"{path}.transform")
        world = mat_mul(parent_world, local)
        self.node_count += 1

        has_mesh = "mesh" in node
        children = node.get("children", [])
        if children is None:
            children = []
        if not isinstance(children, list):
            raise SceneError(f"{path}.children: expected an array")
        if not has_mesh and not children:
            raise SceneError(f"{path} ({name}): node must contain a mesh, children, or both")

        if has_mesh:
            material_name = node.get("material", DEFAULT_MATERIAL)
            if not isinstance(material_name, str) or material_name not in self.materials:
                raise SceneError(
                    f"{path}.material: unknown material {material_name!r}; define it in materials first"
                )
            try:
                local_mesh = build_mesh(node["mesh"])
            except (ValueError, TypeError, KeyError) as exc:
                raise SceneError(f"{path}.mesh ({name}): {exc}") from exc
            if determinant_3x3(world) <= 0.0:
                raise SceneError(f"{path}.transform: transform must keep a positive determinant")
            cofactor = cofactor_3x3(world)
            positions = [transform_point(world, p) for p in local_mesh.positions]
            normals = [transform_normal(cofactor, n) for n in local_mesh.normals]
            self.meshes.append(
                WorldMesh(
                    name=name,
                    material=material_name,
                    positions=positions,
                    normals=normals,
                    indices=list(local_mesh.indices),
                )
            )
        elif "material" in node:
            raise SceneError(f"{path}.material: only valid when the node has a mesh")

        for index, child in enumerate(children):
            self.visit(child, world, f"{path}.children[{index}]", depth + 1)


def compile_scene(recipe: dict[str, Any]) -> BuiltScene:
    """Validate a decoded JSON recipe and compile it into world-space meshes."""
    if not isinstance(recipe, dict):
        raise SceneError("scene recipe must be a JSON object")
    extra = sorted(set(recipe) - {"schema", "name", "description", "materials", "root", "metadata"})
    if extra:
        raise SceneError(f"recipe: unknown top-level field(s): {', '.join(extra)}")
    if recipe.get("schema") != SCHEMA_ID:
        raise SceneError(f"schema: expected {SCHEMA_ID!r}")

    name = recipe.get("name", "Untitled scene")
    if not isinstance(name, str) or not name.strip():
        raise SceneError("name: expected a non-empty string")
    description = recipe.get("description")
    if description is not None and not isinstance(description, str):
        raise SceneError("description: expected a string")

    metadata = recipe.get("metadata", {})
    if not isinstance(metadata, dict):
        raise SceneError("metadata: expected an object")

    materials: dict[str, Material] = {DEFAULT_MATERIAL: Material(DEFAULT_MATERIAL)}
    raw_materials = recipe.get("materials", {})
    if not isinstance(raw_materials, dict):
        raise SceneError("materials: expected an object mapping names to material definitions")
    for material_name, raw in raw_materials.items():
        if not isinstance(material_name, str) or not material_name or len(material_name) > 64:
            raise SceneError("materials: material names must be non-empty strings (max 64 characters)")
        materials[material_name] = _material(material_name, raw)

    if "root" not in recipe:
        raise SceneError("root: missing required root node")
    builder = _SceneBuilder(name, materials, metadata)
    builder.visit(recipe["root"], mat_identity(), "root", 0)
    if not builder.meshes:
        raise SceneError("root: the scene contains no mesh nodes")

    xs = [p[0] for mesh in builder.meshes for p in mesh.positions]
    ys = [p[1] for mesh in builder.meshes for p in mesh.positions]
    zs = [p[2] for mesh in builder.meshes for p in mesh.positions]
    if not xs:
        raise SceneError("root: the scene contains no vertices")
    return BuiltScene(
        name=name,
        materials=materials,
        meshes=builder.meshes,
        node_count=builder.node_count,
        bounds_min=(min(xs), min(ys), min(zs)),
        bounds_max=(max(xs), max(ys), max(zs)),
        metadata=metadata,
    )
