"""Dependency-free procedural mesh primitives for a3d.

Every curved primitive emits smooth per-vertex normals and triangles wound
counter-clockwise when viewed from outside (the glTF/OBJ convention).
Coordinates are right-handed, +Y up and +Z toward the viewer.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Sequence

from .math3d import (
    Vec3,
    project_vector_basis,
    v_add,
    v_cross,
    v_dot,
    v_len,
    v_normalize,
    v_scale,
    v_sub,
)

_MISSING = object()
_TAU = 2.0 * math.pi


@dataclass(slots=True)
class MeshData:
    """An indexed triangle mesh in local coordinates."""

    positions: list[Vec3]
    normals: list[Vec3]
    indices: list[int]

    def triangle_count(self) -> int:
        return len(self.indices) // 3

    def signed_volume(self) -> float:
        return _signed_volume(self.positions, self.indices)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _number(
    params: dict[str, Any],
    key: str,
    default: Any = _MISSING,
    *,
    positive: bool = False,
    nonnegative: bool = False,
    lo: float | None = None,
    hi: float | None = None,
):
    if key not in params:
        if default is _MISSING:
            raise ValueError(f"missing required field '{key}'")
        value = default
    else:
        value = params[key]
    if not _is_number(value):
        raise ValueError(f"'{key}' must be a finite number")
    f = float(value)
    if positive and f <= 0.0:
        raise ValueError(f"'{key}' must be > 0")
    if nonnegative and f < 0.0:
        raise ValueError(f"'{key}' must be >= 0")
    if lo is not None and f < lo:
        raise ValueError(f"'{key}' must be >= {lo:g}")
    if hi is not None and f > hi:
        raise ValueError(f"'{key}' must be <= {hi:g}")
    return f


def _integer(
    params: dict[str, Any],
    key: str,
    default: Any = _MISSING,
    *,
    lo: int | None = None,
    hi: int | None = None,
) -> int:
    if key not in params:
        if default is _MISSING:
            raise ValueError(f"missing required field '{key}'")
        value = default
    else:
        value = params[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{key}' must be an integer")
    if lo is not None and value < lo:
        raise ValueError(f"'{key}' must be >= {lo}")
    if hi is not None and value > hi:
        raise ValueError(f"'{key}' must be <= {hi}")
    return value


def _vec3(value: Any, key: str, *, positive: bool = False) -> Vec3:
    if not isinstance(value, (list, tuple)) or len(value) != 3 or not all(_is_number(v) for v in value):
        raise ValueError(f"'{key}' must be an array of three finite numbers")
    out = (float(value[0]), float(value[1]), float(value[2]))
    if positive and any(v <= 0.0 for v in out):
        raise ValueError(f"'{key}' values must be > 0")
    return out


def _check_keys(params: dict[str, Any], allowed: set[str], label: str) -> None:
    extra = sorted(set(params) - allowed)
    if extra:
        raise ValueError(f"unknown field(s) in {label}: {', '.join(extra)}")


def _signed_volume(positions: Sequence[Vec3], indices: Sequence[int]) -> float:
    total = 0.0
    for k in range(0, len(indices), 3):
        a = positions[indices[k]]
        b = positions[indices[k + 1]]
        c = positions[indices[k + 2]]
        total += v_dot(a, v_cross(b, c))
    return total / 6.0


def _add_triangle(indices: list[int], positions: Sequence[Vec3], a: int, b: int, c: int) -> None:
    """Append a triangle, dropping the zero-area faces at sphere/capsule poles."""
    pa, pb, pc = positions[a], positions[b], positions[c]
    n = v_cross(v_sub(pb, pa), v_sub(pc, pa))
    if n[0] * n[0] + n[1] * n[1] + n[2] * n[2] > 1e-30:
        indices.extend((a, b, c))


def _ensure_outward(mesh: MeshData) -> MeshData:
    if mesh.signed_volume() < 0.0:
        indices = mesh.indices
        for k in range(0, len(indices), 3):
            indices[k + 1], indices[k + 2] = indices[k + 2], indices[k + 1]
    return mesh


def _apply_basis(mesh: MeshData, basis: tuple[Vec3, Vec3, Vec3], offset: Vec3 = (0.0, 0.0, 0.0)) -> None:
    """Transform a mesh whose local +Y is the middle basis axis, in place."""
    bx, by, bz = basis
    ox, oy, oz = offset
    positions: list[Vec3] = []
    for x, y, z in mesh.positions:
        positions.append(
            (
                ox + bx[0] * x + by[0] * y + bz[0] * z,
                oy + bx[1] * x + by[1] * y + bz[1] * z,
                oz + bx[2] * x + by[2] * y + bz[2] * z,
            )
        )
    mesh.positions = positions
    normals: list[Vec3] = []
    for x, y, z in mesh.normals:
        normals.append(
            (
                bx[0] * x + by[0] * y + bz[0] * z,
                bx[1] * x + by[1] * y + bz[1] * z,
                bx[2] * x + by[2] * y + bz[2] * z,
            )
        )
    mesh.normals = normals


def _axis_direction(axis: str) -> Vec3:
    if axis == "x":
        return (1.0, 0.0, 0.0)
    if axis == "y":
        return (0.0, 1.0, 0.0)
    if axis == "z":
        return (0.0, 0.0, 1.0)
    raise ValueError("'axis' must be one of 'x', 'y' or 'z'")


# ---------------------------------------------------------------------------
# Individual primitives


def _ellipsoid(params: dict[str, Any], *, uniform: bool = False) -> MeshData:
    if uniform:
        _check_keys(params, {"type", "radius", "segments", "rings"}, "sphere mesh")
        radius = _number(params, "radius", positive=True)
        rx = ry = rz = radius
    else:
        _check_keys(params, {"type", "radii", "segments", "rings"}, "ellipsoid mesh")
        if "radii" not in params:
            raise ValueError("missing required field 'radii'")
        rx, ry, rz = _vec3(params["radii"], "radii", positive=True)
    segments = _integer(params, "segments", 48, lo=6, hi=256)
    rings = _integer(params, "rings", 24, lo=3, hi=160)

    positions: list[Vec3] = []
    normals: list[Vec3] = []
    cols = segments + 1
    for i in range(rings + 1):
        theta = math.pi * i / rings
        sin_theta = math.sin(theta)
        cos_theta = math.cos(theta)
        for j in range(cols):
            phi = _TAU * j / segments
            sin_phi = math.sin(phi)
            cos_phi = math.cos(phi)
            ux = sin_theta * cos_phi
            uz = sin_theta * sin_phi
            positions.append((rx * ux, ry * cos_theta, rz * uz))
            normals.append(v_normalize((ux / rx, cos_theta / ry, uz / rz), what="ellipsoid normal"))

    indices: list[int] = []
    for i in range(rings):
        row = i * cols
        below = row + cols
        for j in range(segments):
            a = row + j
            b = a + 1
            c = below + j
            d = c + 1
            _add_triangle(indices, positions, a, b, c)
            _add_triangle(indices, positions, b, d, c)
    return _ensure_outward(MeshData(positions, normals, indices))


def _missing(key: str):
    raise ValueError(f"missing required field '{key}'")


def _box(params: dict[str, Any]) -> MeshData:
    _check_keys(params, {"type", "size"}, "box mesh")
    sx, sy, sz = _vec3(params.get("size", _MISSING), "size", positive=True)
    x, y, z = sx / 2.0, sy / 2.0, sz / 2.0
    positions: list[Vec3] = []
    normals: list[Vec3] = []
    indices: list[int] = []

    faces = [
        (((-x, -y, z), (x, -y, z), (x, y, z), (-x, y, z)), (0.0, 0.0, 1.0)),
        (((x, -y, -z), (-x, -y, -z), (-x, y, -z), (x, y, -z)), (0.0, 0.0, -1.0)),
        (((x, -y, z), (x, -y, -z), (x, y, -z), (x, y, z)), (1.0, 0.0, 0.0)),
        (((-x, -y, -z), (-x, -y, z), (-x, y, z), (-x, y, -z)), (-1.0, 0.0, 0.0)),
        (((-x, y, z), (x, y, z), (x, y, -z), (-x, y, -z)), (0.0, 1.0, 0.0)),
        (((-x, -y, -z), (x, -y, -z), (x, -y, z), (-x, -y, z)), (0.0, -1.0, 0.0)),
    ]
    for corners, normal in faces:
        base = len(positions)
        positions.extend(corners)
        normals.extend([normal] * 4)
        _add_triangle(indices, positions, base, base + 1, base + 2)
        _add_triangle(indices, positions, base, base + 2, base + 3)
    return _ensure_outward(MeshData(positions, normals, indices))


def _capsule_y(radius: float, height: float, segments: int, cap_rings: int) -> MeshData:
    half = (height - 2.0 * radius) / 2.0
    if half < 0.0 and half > -1e-12:
        half = 0.0
    rings: list[tuple[float, float, float, float]] = []  # radial, y, normal_radial, normal_y
    for k in range(cap_rings + 1):
        angle = (math.pi / 2.0) * k / cap_rings
        rings.append((radius * math.sin(angle), half + radius * math.cos(angle), math.sin(angle), math.cos(angle)))
    start = 1 if half <= 1e-12 else 0
    for k in range(start, cap_rings + 1):
        angle = (math.pi / 2.0) * k / cap_rings
        rings.append((radius * math.cos(angle), -half - radius * math.sin(angle), math.cos(angle), -math.sin(angle)))

    positions: list[Vec3] = []
    normals: list[Vec3] = []
    cols = segments + 1
    for radial, y, nr, ny in rings:
        for j in range(cols):
            phi = _TAU * j / segments
            c, s = math.cos(phi), math.sin(phi)
            positions.append((radial * c, y, radial * s))
            normals.append(v_normalize((nr * c, ny, nr * s), what="capsule normal"))

    indices: list[int] = []
    for i in range(len(rings) - 1):
        row = i * cols
        below = row + cols
        for j in range(segments):
            a = row + j
            b = a + 1
            c = below + j
            d = c + 1
            _add_triangle(indices, positions, a, b, c)
            _add_triangle(indices, positions, b, d, c)
    return MeshData(positions, normals, indices)


def _capsule(params: dict[str, Any]) -> MeshData:
    _check_keys(params, {"type", "radius", "height", "segments", "cap_rings", "axis", "from", "to"}, "capsule mesh")
    radius = _number(params, "radius", positive=True)
    segments = _integer(params, "segments", 32, lo=6, hi=256)
    cap_rings = _integer(params, "cap_rings", 8, lo=2, hi=64)
    has_from = "from" in params
    has_to = "to" in params
    if has_from != has_to:
        raise ValueError("capsule mesh requires both 'from' and 'to', or neither")
    if has_from:
        if "height" in params or "axis" in params:
            raise ValueError("capsule mesh cannot combine 'from'/'to' with 'height'/'axis'")
        start = _vec3(params["from"], "from")
        end = _vec3(params["to"], "to")
        direction = v_sub(end, start)
        length = v_len(direction)
        if length < 1e-9:
            raise ValueError("capsule 'from' and 'to' must be different points")
        mesh = _capsule_y(radius, length + 2.0 * radius, segments, cap_rings)
        _apply_basis(mesh, project_vector_basis(direction), v_scale(v_add(start, end), 0.5))
    else:
        if "height" not in params:
            raise ValueError("capsule mesh requires 'height' (total length including caps) or 'from'/'to'")
        height = _number(params, "height", positive=True)
        if height + 1e-9 < 2.0 * radius:
            raise ValueError("capsule 'height' is total height and must be >= 2 * radius")
        axis = str(params.get("axis", "y"))
        mesh = _capsule_y(radius, height, segments, cap_rings)
        if axis != "y":
            _apply_basis(mesh, project_vector_basis(_axis_direction(axis)))
    return _ensure_outward(mesh)


def _cylinder(params: dict[str, Any], *, cone: bool = False) -> MeshData:
    if cone:
        _check_keys(params, {"type", "radius", "height", "segments", "axis", "capped"}, "cone mesh")
    else:
        _check_keys(params, {"type", "radius", "radius_top", "height", "segments", "axis", "capped"}, "cylinder mesh")
    radius_bottom = _number(params, "radius", positive=True)
    if cone:
        rt = 0.0
    elif "radius_top" in params:
        rt = _number(params, "radius_top", nonnegative=True)
    else:
        rt = radius_bottom
    height = _number(params, "height", positive=True)
    segments = _integer(params, "segments", 32, lo=3, hi=256)
    capped = params.get("capped", True)
    if not isinstance(capped, bool):
        raise ValueError("'capped' must be true or false")
    axis = str(params.get("axis", "y"))
    if axis not in ("x", "y", "z"):
        raise ValueError("'axis' must be one of 'x', 'y' or 'z'")

    y_bottom, y_top = -height / 2.0, height / 2.0
    cols = segments + 1
    positions: list[Vec3] = []
    normals: list[Vec3] = []
    for radius, y in ((radius_bottom, y_bottom), (rt, y_top)):
        for j in range(cols):
            phi = _TAU * j / segments
            c, s = math.cos(phi), math.sin(phi)
            positions.append((radius * c, y, radius * s))
            normals.append(v_normalize((height * c, radius_bottom - rt, height * s), what="cylinder side normal"))
    indices: list[int] = []
    for j in range(segments):
        a = j
        b = j + 1
        c = cols + j
        d = c + 1
        _add_triangle(indices, positions, a, c, b)
        _add_triangle(indices, positions, b, c, d)

    if capped and rt > 1e-12:
        center = len(positions)
        positions.append((0.0, y_top, 0.0))
        normals.append((0.0, 1.0, 0.0))
        ring_start = len(positions)
        for j in range(cols):
            phi = _TAU * j / segments
            positions.append((rt * math.cos(phi), y_top, rt * math.sin(phi)))
            normals.append((0.0, 1.0, 0.0))
        for j in range(segments):
            _add_triangle(indices, positions, center, ring_start + j + 1, ring_start + j)
    if capped and radius_bottom > 1e-12:
        center = len(positions)
        positions.append((0.0, y_bottom, 0.0))
        normals.append((0.0, -1.0, 0.0))
        ring_start = len(positions)
        for j in range(cols):
            phi = _TAU * j / segments
            positions.append((radius_bottom * math.cos(phi), y_bottom, radius_bottom * math.sin(phi)))
            normals.append((0.0, -1.0, 0.0))
        for j in range(segments):
            _add_triangle(indices, positions, center, ring_start + j, ring_start + j + 1)

    mesh = MeshData(positions, normals, indices)
    if axis != "y":
        _apply_basis(mesh, project_vector_basis(_axis_direction(axis)))
    if capped:
        _ensure_outward(mesh)
    return mesh


def _torus(params: dict[str, Any]) -> MeshData:
    _check_keys(params, {"type", "major_radius", "minor_radius", "major_segments", "minor_segments", "axis"}, "torus mesh")
    major = _number(params, "major_radius", positive=True)
    minor = _number(params, "minor_radius", positive=True)
    if minor >= major:
        raise ValueError("torus 'minor_radius' must be less than 'major_radius'")
    major_segments = _integer(params, "major_segments", 64, lo=6, hi=256)
    minor_segments = _integer(params, "minor_segments", 24, lo=3, hi=128)
    axis = str(params.get("axis", "y"))
    if axis not in ("x", "y", "z"):
        raise ValueError("'axis' must be one of 'x', 'y' or 'z'")

    positions: list[Vec3] = []
    normals: list[Vec3] = []
    for i in range(major_segments):
        phi = _TAU * i / major_segments
        cp, sp = math.cos(phi), math.sin(phi)
        for j in range(minor_segments):
            theta = _TAU * j / minor_segments
            ct, st = math.cos(theta), math.sin(theta)
            ring = major + minor * ct
            positions.append((ring * cp, minor * st, ring * sp))
            normals.append((ct * cp, st, ct * sp))
    indices: list[int] = []
    for i in range(major_segments):
        inx = (i + 1) % major_segments
        for j in range(minor_segments):
            jnx = (j + 1) % minor_segments
            a = i * minor_segments + j
            b = i * minor_segments + jnx
            c = inx * minor_segments + j
            d = inx * minor_segments + jnx
            _add_triangle(indices, positions, a, b, c)
            _add_triangle(indices, positions, b, d, c)
    mesh = MeshData(positions, normals, indices)
    if axis != "y":
        _apply_basis(mesh, project_vector_basis(_axis_direction(axis)))
    return _ensure_outward(mesh)


def _raw_mesh(params: dict[str, Any]) -> MeshData:
    _check_keys(params, {"type", "vertices", "triangles", "normals"}, "mesh")
    raw_vertices = params.get("vertices")
    raw_triangles = params.get("triangles")
    if not isinstance(raw_vertices, (list, tuple)) or len(raw_vertices) < 3:
        raise ValueError("mesh 'vertices' must be an array of at least 3 points")
    if not isinstance(raw_triangles, (list, tuple)) or not raw_triangles:
        raise ValueError("mesh 'triangles' must be a non-empty array")
    if len(raw_vertices) > 500000 or len(raw_triangles) > 1000000:
        raise ValueError("raw mesh exceeds the allowed size (500000 vertices / 1000000 triangles)")
    positions = [_vec3(v, "vertices[]") for v in raw_vertices]
    triangles: list[int] = []
    for tri in raw_triangles:
        if not isinstance(tri, (list, tuple)) or len(tri) != 3 or any(
            isinstance(v, bool) or not isinstance(v, int) for v in tri
        ):
            raise ValueError("mesh 'triangles' must contain [i, j, k] integer triples")
        for v in tri:
            if v < 0 or v >= len(positions):
                raise ValueError(f"mesh triangle index {v} is outside 0..{len(positions) - 1}")
        triangles.extend(tri)

    if "normals" in params:
        raw_normals = params["normals"]
        if not isinstance(raw_normals, (list, tuple)) or len(raw_normals) != len(positions):
            raise ValueError("mesh 'normals' must have one normal per vertex")
        normals = [v_normalize(_vec3(n, "normals[]"), what="mesh normal") for n in raw_normals]
    else:
        acc = [[0.0, 0.0, 0.0] for _ in positions]
        for k in range(0, len(triangles), 3):
            a, b, c = triangles[k], triangles[k + 1], triangles[k + 2]
            n = v_cross(v_sub(positions[b], positions[a]), v_sub(positions[c], positions[a]))
            for index in (a, b, c):
                acc[index][0] += n[0]
                acc[index][1] += n[1]
                acc[index][2] += n[2]
        normals = []
        for n in acc:
            if n[0] * n[0] + n[1] * n[1] + n[2] * n[2] < 1e-30:
                normals.append((0.0, 1.0, 0.0))
            else:
                normals.append(v_normalize(n, what="computed mesh normal"))
    return MeshData(positions, normals, triangles)


SUPPORTED_SHAPES = ("sphere", "ellipsoid", "box", "capsule", "cylinder", "cone", "torus", "mesh")


def build_mesh(shape: dict[str, Any]) -> MeshData:
    """Build a local-space mesh from a validated recipe shape object."""
    if not isinstance(shape, dict):
        raise ValueError("mesh must be an object")
    kind = shape.get("type")
    if kind == "sphere":
        return _ellipsoid(shape, uniform=True)
    if kind == "ellipsoid":
        return _ellipsoid(shape)
    if kind == "box":
        return _box(shape)
    if kind == "capsule":
        return _capsule(shape)
    if kind == "cylinder":
        return _cylinder(shape)
    if kind == "cone":
        return _cylinder(shape, cone=True)
    if kind == "torus":
        return _torus(shape)
    if kind == "mesh":
        return _raw_mesh(shape)
    raise ValueError(f"unknown mesh type {kind!r}; supported types: {', '.join(SUPPORTED_SHAPES)}")
