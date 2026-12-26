"""A small dependency-free software rasterizer for preview images.

This is intentionally a *preview* renderer, not a production path tracer: it
draws a gradient studio backdrop, a soft contact shadow, z-buffered triangles,
smooth per-pixel normals, one key/fill light and a glossy highlight for smooth
materials.  It accepts the same compiled scene as the exporters.
"""

from __future__ import annotations

import math
import struct
import zlib
from array import array
from pathlib import Path
from typing import Any, Sequence

from .errors import RenderError
from .math3d import Vec3, v_cross, v_dot, v_normalize, v_sub
from .scene import BuiltScene, srgb_to_linear


def _parse_hex_rgb(value: str) -> tuple[float, float, float]:
    if not isinstance(value, str) or len(value) != 7 or not value.startswith("#"):
        raise RenderError(f"background color must be #RRGGBB, got {value!r}")
    try:
        return tuple(int(value[i : i + 2], 16) / 255.0 for i in (1, 3, 5))  # type: ignore[return-value]
    except ValueError as exc:
        raise RenderError(f"background color must be #RRGGBB, got {value!r}") from exc


def _linear_rgb(value: str) -> tuple[float, float, float]:
    r, g, b = _parse_hex_rgb(value)
    return srgb_to_linear(r), srgb_to_linear(g), srgb_to_linear(b)


def _encode_srgb(value: float) -> int:
    if value <= 0.0:
        return 0
    if value >= 1.0:
        return 255
    if value <= 0.0031308:
        encoded = value * 12.92
    else:
        encoded = 1.055 * (value ** (1.0 / 2.4)) - 0.055
    return max(0, min(255, int(round(encoded * 255.0))))


def _png_bytes(width: int, height: int, rgb: bytes | bytearray) -> bytes:
    stride = width * 3
    if len(rgb) != stride * height:
        raise RenderError("internal PNG buffer size mismatch")

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    raw = bytearray()
    for y in range(height):
        raw.append(0)  # PNG filter type 0 (None)
        raw.extend(rgb[y * stride : (y + 1) * stride])
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + chunk(b"IEND", b"")
    )


def _projector(
    scene: BuiltScene,
    width: int,
    height: int,
    azimuth: float,
    elevation: float,
    fov: float,
    zoom: float,
    look_at: Sequence[float] | None,
):
    if width < 16 or height < 16:
        raise RenderError("preview width/height must be at least 16")
    if not (1.0 <= fov < 170.0):
        raise RenderError("fov must be in [1, 170)")
    if zoom <= 0.0:
        raise RenderError("zoom must be > 0")
    if look_at is not None:
        target = (float(look_at[0]), float(look_at[1]), float(look_at[2]))
    else:
        target = tuple((scene.bounds_min[i] + scene.bounds_max[i]) * 0.5 for i in range(3))

    az = math.radians(azimuth)
    el = math.radians(max(-85.0, min(85.0, elevation)))
    direction = (math.sin(az) * math.cos(el), math.sin(el), math.cos(az) * math.cos(el))
    forward = (-direction[0], -direction[1], -direction[2])
    right = v_normalize(v_cross(forward, (0.0, 1.0, 0.0)), what="camera right")
    up = v_normalize(v_cross(right, forward), what="camera up")
    focal = 1.0 / math.tan(math.radians(fov) * 0.5)
    aspect = width / height
    margin = 0.90

    corners = [
        (x, y, z)
        for x in (scene.bounds_min[0], scene.bounds_max[0])
        for y in (scene.bounds_min[1], scene.bounds_max[1])
        for z in (scene.bounds_min[2], scene.bounds_max[2])
    ]
    distance = 1.0
    for corner in corners:
        rel = v_sub(corner, target)
        along = v_dot(rel, direction)
        rx = v_dot(rel, right)
        uy = v_dot(rel, up)
        need = max(abs(rx) * focal / (aspect * margin), abs(uy) * focal / margin)
        distance = max(distance, along + need)
    distance = max(distance / zoom, 0.05)
    return target, direction, right, up, focal, aspect, distance


def _apply_shadow(
    red: array,
    green: array,
    blue: array,
    scene: BuiltScene,
    width: int,
    height: int,
    target: Vec3,
    direction: Vec3,
    right: Vec3,
    up: Vec3,
    focal: float,
    aspect: float,
    distance: float,
    strength: float = 0.22,
):
    """Blend a soft ellipse projected onto the ground plane into the backdrop."""
    bx, bz = scene.bounds_min[0], scene.bounds_min[2]
    ex, ez = scene.bounds_max[0], scene.bounds_max[2]
    sx, sz = ex - bx, ez - bz
    ground = ((bx + ex) * 0.5, scene.bounds_min[1], (bz + ez) * 0.5)
    rxw = max(sx, sz) * 0.55 + 0.05
    rzw = max(sx, sz) * 0.34 + 0.04

    def project(point: Sequence[float]):
        rel = v_sub(point, target)
        depth = distance - v_dot(rel, direction)
        if depth <= 1e-6:
            return None
        px = v_dot(rel, right) * focal / (depth * aspect)
        py = v_dot(rel, up) * focal / depth
        return ((px + 1.0) * 0.5 * width, (1.0 - py) * 0.5 * height)

    center2 = project(ground)
    x2 = project((ground[0] + rxw, ground[1], ground[2]))
    z2 = project((ground[0], ground[1], ground[2] + rzw))
    if center2 is None or x2 is None or z2 is None:
        return
    vx = (x2[0] - center2[0], x2[1] - center2[1])
    vz = (z2[0] - center2[0], z2[1] - center2[1])
    det = vx[0] * vz[1] - vz[0] * vx[1]
    if abs(det) < 1e-9:
        return
    radius_x = abs(vx[0]) + abs(vz[0]) + 2.0
    radius_y = abs(vx[1]) + abs(vz[1]) + 2.0
    xmin = max(0, int(center2[0] - radius_x))
    xmax = min(width - 1, int(center2[0] + radius_x))
    ymin = max(0, int(center2[1] - radius_y))
    ymax = min(height - 1, int(center2[1] + radius_y))
    shadow = _linear_rgb("#5f646b")
    inv_det = 1.0 / det
    for py in range(ymin, ymax + 1):
        sy = py + 0.5 - center2[1]
        row = py * width
        for px in range(xmin, xmax + 1):
            sx_p = px + 0.5 - center2[0]
            q0 = (sx_p * vz[1] - vz[0] * sy) * inv_det
            q1 = (vx[0] * sy - sx_p * vx[1]) * inv_det
            rr = q0 * q0 + q1 * q1
            if rr > 2.3:
                continue
            alpha = strength * math.exp(-2.4 * rr)
            if alpha < 0.002:
                continue
            i = row + px
            keep = 1.0 - alpha
            red[i] = red[i] * keep + shadow[0] * alpha
            green[i] = green[i] * keep + shadow[1] * alpha
            blue[i] = blue[i] * keep + shadow[2] * alpha


def render_rgb(
    scene: BuiltScene,
    *,
    width: int = 900,
    height: int = 900,
    azimuth: float = 18.0,
    elevation: float = 8.0,
    fov: float = 28.0,
    zoom: float = 1.0,
    ssaa: int = 1,
    background_top: str = "#f8f3e9",
    background_bottom: str = "#cfdeea",
    shadow: bool = True,
    look_at: Sequence[float] | None = None,
    exposure: float = 1.0,
) -> bytes:
    """Render *scene* and return RGB8 pixel bytes (row major)."""
    if isinstance(ssaa, bool) or not isinstance(ssaa, int) or not (1 <= ssaa <= 4):
        raise RenderError("ssaa must be an integer from 1 to 4")
    target, direction, right, up, focal, aspect, distance = _projector(
        scene, width, height, azimuth, elevation, fov, zoom, look_at
    )
    W, H = width * ssaa, height * ssaa
    pixel_count = W * H
    red = array("f", [0.0]) * pixel_count
    green = array("f", [0.0]) * pixel_count
    blue = array("f", [0.0]) * pixel_count
    depth_buf = array("f", [0.0]) * pixel_count

    top = _linear_rgb(background_top)
    bottom = _linear_rgb(background_bottom)
    inv_h = 1.0 / max(1, H - 1)
    for y in range(H):
        t = y * inv_h
        t = t * t * (3.0 - 2.0 * t)
        r = top[0] + (bottom[0] - top[0]) * t
        g = top[1] + (bottom[1] - top[1]) * t
        b = top[2] + (bottom[2] - top[2]) * t
        start = y * W
        red[start : start + W] = array("f", [r]) * W
        green[start : start + W] = array("f", [g]) * W
        blue[start : start + W] = array("f", [b]) * W
    if shadow:
        _apply_shadow(red, green, blue, scene, W, H, target, direction, right, up, focal, aspect, distance)

    # Lights are camera-relative so every orbit has a readable key light.
    key = v_normalize(
        (
            -0.55 * right[0] + 0.75 * up[0] + 0.72 * direction[0],
            -0.55 * right[1] + 0.75 * up[1] + 0.72 * direction[1],
            -0.55 * right[2] + 0.75 * up[2] + 0.72 * direction[2],
        ),
        what="key light",
    )
    fill = v_normalize(
        (
            0.80 * right[0] + 0.10 * up[0] + 0.55 * direction[0],
            0.80 * right[1] + 0.10 * up[1] + 0.55 * direction[1],
            0.80 * right[2] + 0.10 * up[2] + 0.55 * direction[2],
        ),
        what="fill light",
    )
    back = v_normalize(
        (
            0.25 * right[0] + 0.45 * up[0] - 0.85 * direction[0],
            0.25 * right[1] + 0.45 * up[1] - 0.85 * direction[1],
            0.25 * right[2] + 0.45 * up[2] - 0.85 * direction[2],
        ),
        what="rim light",
    )
    view = direction
    key_half = v_normalize((key[0] + view[0], key[1] + view[1], key[2] + view[2]), what="half vector")

    for mesh in scene.meshes:
        mat = scene.materials[mesh.material]
        base_r, base_g, base_b, _alpha = mat.linear_base_color()
        emissive = mat.linear_emissive()
        roughness = mat.roughness
        specular_power = 8.0 + (1.0 - roughness) * 160.0
        specular_strength = (1.0 - roughness) ** 2 * 0.75
        alpha = mat.base_color[3]
        use_specular = specular_strength > 0.035
        positions = [
            (
                (p[0] - target[0]) * right[0] + (p[1] - target[1]) * right[1] + (p[2] - target[2]) * right[2],
                (p[0] - target[0]) * up[0] + (p[1] - target[1]) * up[1] + (p[2] - target[2]) * up[2],
                distance
                - (
                    (p[0] - target[0]) * direction[0]
                    + (p[1] - target[1]) * direction[1]
                    + (p[2] - target[2]) * direction[2]
                ),
            )
            for p in mesh.positions
        ]
        screen = [
            (
                (camera_x * focal / (camera_z * aspect) + 1.0) * 0.5 * W,
                (1.0 - camera_y * focal / camera_z) * 0.5 * H,
                1.0 / camera_z,
            )
            if camera_z > 1e-6
            else None
            for camera_x, camera_y, camera_z in positions
        ]

        r_red = red
        r_green = green
        r_blue = blue
        zb = depth_buf
        indices = mesh.indices
        normals = mesh.normals
        for tri in range(0, len(indices), 3):
            a, b, c = indices[tri], indices[tri + 1], indices[tri + 2]
            p0, p1, p2 = screen[a], screen[b], screen[c]
            if p0 is None or p1 is None or p2 is None:
                continue
            x0, y0, inv0 = p0
            x1, y1, inv1 = p1
            x2, y2, inv2 = p2
            area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
            if area >= -1e-9:  # screen Y is down: front faces have negative signed area
                continue
            area_inv = 1.0 / area
            min_x = max(0, int(math.floor(min(x0, x1, x2))))
            max_x = min(W - 1, int(math.ceil(max(x0, x1, x2))))
            min_y = max(0, int(math.floor(min(y0, y1, y2))))
            max_y = min(H - 1, int(math.ceil(max(y0, y1, y2))))
            if min_x > max_x or min_y > max_y:
                continue
            inc0 = (y1 - y2) * area_inv
            inc1 = (y2 - y0) * area_inv
            nax, nay, naz = normals[a]
            nbx, nby, nbz = normals[b]
            ncx, ncy, ncz = normals[c]
            for py in range(min_y, max_y + 1):
                pyc = py + 0.5
                row_start = py * W
                px0 = min_x + 0.5
                w0 = ((x1 - px0) * (y2 - pyc) - (x2 - px0) * (y1 - pyc)) * area_inv
                w1 = ((x2 - px0) * (y0 - pyc) - (x0 - px0) * (y2 - pyc)) * area_inv
                for px in range(min_x, max_x + 1):
                    w2 = 1.0 - w0 - w1
                    if w0 >= 0.0 and w1 >= 0.0 and w2 >= 0.0:
                        idx = row_start + px
                        inv_depth = w0 * inv0 + w1 * inv1 + w2 * inv2
                        if inv_depth > zb[idx]:
                            zb[idx] = inv_depth
                            inv_sum = 1.0 / inv_depth
                            p0w = w0 * inv0 * inv_sum
                            p1w = w1 * inv1 * inv_sum
                            p2w = w2 * inv2 * inv_sum
                            nx = nax * p0w + nbx * p1w + ncx * p2w
                            ny = nay * p0w + nby * p1w + ncy * p2w
                            nz = naz * p0w + nbz * p1w + ncz * p2w
                            nlen = math.sqrt(nx * nx + ny * ny + nz * nz)
                            if nlen > 1e-15:
                                inv_nlen = 1.0 / nlen
                                nx *= inv_nlen
                                ny *= inv_nlen
                                nz *= inv_nlen
                                nk = nx * key[0] + ny * key[1] + nz * key[2]
                                if nk < 0.0:
                                    nk = 0.0
                                nf = nx * fill[0] + ny * fill[1] + nz * fill[2]
                                if nf < 0.0:
                                    nf = 0.0
                                nr = nx * back[0] + ny * back[1] + nz * back[2]
                                if nr < 0.0:
                                    nr = 0.0
                                nv = nx * view[0] + ny * view[1] + nz * view[2]
                                if nv < 0.0:
                                    nv = 0.0
                                # Soft studio rig: warm key, cool fill, a restrained rim.
                                intensity = 0.31 + 0.61 * nk + 0.14 * nf + 0.07 * (0.5 + 0.5 * ny)
                                rim = (1.0 - nv) ** 2 * nr * 0.20
                                if use_specular:
                                    nh = nx * key_half[0] + ny * key_half[1] + nz * key_half[2]
                                    spec = (nh ** specular_power) * specular_strength if nh > 0.0 else 0.0
                                else:
                                    spec = 0.0
                                value_r = base_r * (intensity + rim) + emissive[0] + spec * 0.95
                                value_g = base_g * (intensity + rim) + emissive[1] + spec * 0.97
                                value_b = base_b * (intensity + rim) + emissive[2] + spec
                                if exposure != 1.0:
                                    value_r *= exposure
                                    value_g *= exposure
                                    value_b *= exposure
                                if alpha < 0.999:
                                    keep = alpha
                                    r_red[idx] = r_red[idx] * (1.0 - keep) + value_r * keep
                                    r_green[idx] = r_green[idx] * (1.0 - keep) + value_g * keep
                                    r_blue[idx] = r_blue[idx] * (1.0 - keep) + value_b * keep
                                else:
                                    r_red[idx] = value_r
                                    r_green[idx] = value_g
                                    r_blue[idx] = value_b
                    w0 += inc0
                    w1 += inc1

    out = bytearray(width * height * 3)
    if ssaa == 1:
        for i in range(width * height):
            j = i * 3
            out[j] = _encode_srgb(red[i])
            out[j + 1] = _encode_srgb(green[i])
            out[j + 2] = _encode_srgb(blue[i])
    else:
        inv_samples = 1.0 / (ssaa * ssaa)
        for y in range(height):
            for x in range(width):
                r = g = b = 0.0
                for dy in range(ssaa):
                    base = (y * ssaa + dy) * W + x * ssaa
                    for dx in range(ssaa):
                        idx = base + dx
                        r += red[idx]
                        g += green[idx]
                        b += blue[idx]
                j = (y * width + x) * 3
                out[j] = _encode_srgb(r * inv_samples)
                out[j + 1] = _encode_srgb(g * inv_samples)
                out[j + 2] = _encode_srgb(b * inv_samples)
    return bytes(out)


def render_png(scene: BuiltScene, **kwargs: Any) -> bytes:
    width = int(kwargs.pop("width", 900))
    height = int(kwargs.pop("height", 900))
    rgb = render_rgb(scene, width=width, height=height, **kwargs)
    return _png_bytes(width, height, rgb)


def write_preview(scene: BuiltScene, path: str | Path, **kwargs: Any) -> Path:
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        out_path.write_bytes(render_png(scene, **kwargs))
    except OSError as exc:
        raise RenderError(f"failed to write preview {out_path}: {exc}") from exc
    return out_path
