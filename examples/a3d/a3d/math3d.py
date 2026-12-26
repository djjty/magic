"""Small dependency-free vector and affine-matrix helpers.

Matrices are row-major 4x4 nested lists and act on column vectors.
The scene coordinate system is right-handed, +Y up and +Z toward the viewer.
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence

Vec3 = tuple[float, float, float]


def v_add(a: Sequence[float], b: Sequence[float]) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def v_sub(a: Sequence[float], b: Sequence[float]) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def v_scale(a: Sequence[float], s: float) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def v_dot(a: Sequence[float], b: Sequence[float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def v_cross(a: Sequence[float], b: Sequence[float]) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def v_len(a: Sequence[float]) -> float:
    return math.sqrt(v_dot(a, a))


def v_normalize(a: Sequence[float], *, what: str = "vector") -> Vec3:
    length = v_len(a)
    if not math.isfinite(length) or length < 1e-15:
        raise ValueError(f"cannot normalize zero-length {what}")
    return (a[0] / length, a[1] / length, a[2] / length)


def mat_identity() -> list[list[float]]:
    return [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]


def mat_mul(a: Sequence[Sequence[float]], b: Sequence[Sequence[float]]) -> list[list[float]]:
    out = [[0.0, 0.0, 0.0, 0.0] for _ in range(4)]
    for i in range(4):
        ai = a[i]
        for k in range(4):
            aik = ai[k]
            if aik == 0.0:
                continue
            bk = b[k]
            out[i][0] += aik * bk[0]
            out[i][1] += aik * bk[1]
            out[i][2] += aik * bk[2]
            out[i][3] += aik * bk[3]
    return out


def mat_translate(t: Sequence[float]) -> list[list[float]]:
    m = mat_identity()
    m[0][3], m[1][3], m[2][3] = float(t[0]), float(t[1]), float(t[2])
    return m


def mat_scale(s: Sequence[float]) -> list[list[float]]:
    return [
        [float(s[0]), 0.0, 0.0, 0.0],
        [0.0, float(s[1]), 0.0, 0.0],
        [0.0, 0.0, float(s[2]), 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ]


def mat_rotate_x(degrees: float) -> list[list[float]]:
    r = math.radians(degrees)
    c, s = math.cos(r), math.sin(r)
    return [[1.0, 0.0, 0.0, 0.0], [0.0, c, -s, 0.0], [0.0, s, c, 0.0], [0.0, 0.0, 0.0, 1.0]]


def mat_rotate_y(degrees: float) -> list[list[float]]:
    r = math.radians(degrees)
    c, s = math.cos(r), math.sin(r)
    return [[c, 0.0, s, 0.0], [0.0, 1.0, 0.0, 0.0], [-s, 0.0, c, 0.0], [0.0, 0.0, 0.0, 1.0]]


def mat_rotate_z(degrees: float) -> list[list[float]]:
    r = math.radians(degrees)
    c, s = math.cos(r), math.sin(r)
    return [[c, -s, 0.0, 0.0], [s, c, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]


def make_transform(
    translate: Sequence[float] = (0.0, 0.0, 0.0),
    rotate_xyz_degrees: Sequence[float] = (0.0, 0.0, 0.0),
    scale: Sequence[float] = (1.0, 1.0, 1.0),
) -> list[list[float]]:
    """Return T * Rz * Ry * Rx * S (X rotation is applied first)."""
    rx, ry, rz = rotate_xyz_degrees
    rotation = mat_mul(mat_rotate_z(rz), mat_mul(mat_rotate_y(ry), mat_rotate_x(rx)))
    return mat_mul(mat_translate(translate), mat_mul(rotation, mat_scale(scale)))


def transform_point(m: Sequence[Sequence[float]], p: Sequence[float]) -> Vec3:
    x, y, z = p
    return (
        m[0][0] * x + m[0][1] * y + m[0][2] * z + m[0][3],
        m[1][0] * x + m[1][1] * y + m[1][2] * z + m[1][3],
        m[2][0] * x + m[2][1] * y + m[2][2] * z + m[2][3],
    )


def cofactor_3x3(m: Sequence[Sequence[float]]) -> tuple[tuple[float, float, float], ...]:
    """Return the cofactor matrix of the upper-left 3x3 block.

    Cofactor / det(A) equals inverse(A)^T, so C transforms normals for an
    affine position transform p' = A p.  A positive determinant is required by
    the scene validator, so the omitted 1/det scale is positive and irrelevant
    after normalisation.
    """
    a00, a01, a02 = m[0][0], m[0][1], m[0][2]
    a10, a11, a12 = m[1][0], m[1][1], m[1][2]
    a20, a21, a22 = m[2][0], m[2][1], m[2][2]
    return (
        (a11 * a22 - a12 * a21, a12 * a20 - a10 * a22, a10 * a21 - a11 * a20),
        (a02 * a21 - a01 * a22, a00 * a22 - a02 * a20, a01 * a20 - a00 * a21),
        (a01 * a12 - a02 * a11, a02 * a10 - a00 * a12, a00 * a11 - a01 * a10),
    )


def transform_normal(
    cofactor: Sequence[Sequence[float]], n: Sequence[float], *, fallback: Vec3 | None = None
) -> Vec3:
    x = cofactor[0][0] * n[0] + cofactor[0][1] * n[1] + cofactor[0][2] * n[2]
    y = cofactor[1][0] * n[0] + cofactor[1][1] * n[1] + cofactor[1][2] * n[2]
    z = cofactor[2][0] * n[0] + cofactor[2][1] * n[1] + cofactor[2][2] * n[2]
    length = math.sqrt(x * x + y * y + z * z)
    if length < 1e-15:
        if fallback is not None:
            return fallback
        raise ValueError("normal became zero after transform")
    return (x / length, y / length, z / length)


def determinant_3x3(m: Sequence[Sequence[float]]) -> float:
    return (
        m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
        - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
        + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
    )


def project_vector_basis(y_direction: Sequence[float]) -> tuple[Vec3, Vec3, Vec3]:
    """Return a right-handed basis (x, y, z) whose second axis is y_direction."""
    y = v_normalize(y_direction, what="axis direction")
    helper: Sequence[float] = (0.0, 1.0, 0.0) if abs(y[1]) < 0.9 else (0.0, 0.0, 1.0)
    x = v_normalize(v_cross(y, helper), what="capsule basis")
    z = v_cross(x, y)
    return (x, y, z)
