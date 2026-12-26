"""glTF 2.0 / GLB, binary PLY and Wavefront OBJ exporters (stdlib only)."""

from __future__ import annotations

import base64
import json
import re
import struct
import sys
from array import array
from pathlib import Path
from typing import Any, Iterable, Sequence

from .errors import ExportError
from .scene import BuiltScene, Material, WorldMesh
from .version import __version__

SUPPORTED_FORMATS = ("glb", "gltf", "ply", "obj")


def _pack_float32(values: Iterable[float]) -> bytes:
    buf = array("f", values)
    if sys.byteorder != "little":
        buf.byteswap()
    return buf.tobytes()


def _pack_indices(indices: Sequence[int], *, unsigned_short: bool) -> bytes:
    buf = array("H" if unsigned_short else "I", indices)
    if sys.byteorder != "little":
        buf.byteswap()
    return buf.tobytes()


def _gltf_core(scene: BuiltScene) -> tuple[dict[str, Any], bytes]:
    """Return a glTF 2.0 JSON document plus its binary buffer."""
    material_names = scene.used_material_names()
    material_index = {name: index for index, name in enumerate(material_names)}
    materials_json = []
    for name in material_names:
        mat = scene.materials[name]
        r, g, b, a = mat.linear_base_color()
        pbr = {
            "baseColorFactor": [r, g, b, a],
            "metallicFactor": mat.metallic,
            "roughnessFactor": mat.roughness,
        }
        item: dict[str, Any] = {"name": mat.name, "pbrMetallicRoughness": pbr}
        emissive = mat.linear_emissive()
        if any(value > 0.0 for value in emissive):
            item["emissiveFactor"] = list(emissive)
        if a < 1.0:
            item["alphaMode"] = "BLEND"
        materials_json.append(item)

    buffer = bytearray()
    buffer_views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    meshes_json: list[dict[str, Any]] = []
    nodes_json: list[dict[str, Any]] = [{"name": scene.name, "children": []}]

    def add_view(data: bytes, target: int) -> int:
        while len(buffer) % 4:
            buffer.append(0)
        offset = len(buffer)
        buffer.extend(data)
        buffer_views.append(
            {"buffer": 0, "byteOffset": offset, "byteLength": len(data), "target": target}
        )
        return len(buffer_views) - 1

    for mesh in scene.meshes:
        vertex_count = len(mesh.positions)
        if vertex_count == 0 or not mesh.indices:
            raise ExportError(f"mesh {mesh.name!r} is empty")
        if len(mesh.normals) != vertex_count:
            raise ExportError(f"mesh {mesh.name!r} has mismatched normal/vertex counts")
        if max(mesh.indices) >= vertex_count or min(mesh.indices) < 0:
            raise ExportError(f"mesh {mesh.name!r} has an out-of-range index")

        positions = _pack_float32(component for point in mesh.positions for component in point)
        normals = _pack_float32(component for normal in mesh.normals for component in normal)
        pos_view = add_view(positions, 34962)  # ARRAY_BUFFER
        norm_view = add_view(normals, 34962)
        xs = [p[0] for p in mesh.positions]
        ys = [p[1] for p in mesh.positions]
        zs = [p[2] for p in mesh.positions]
        pos_accessor = len(accessors)
        accessors.append(
            {
                "bufferView": pos_view,
                "componentType": 5126,
                "count": vertex_count,
                "type": "VEC3",
                "min": [min(xs), min(ys), min(zs)],
                "max": [max(xs), max(ys), max(zs)],
            }
        )
        norm_accessor = len(accessors)
        accessors.append(
            {"bufferView": norm_view, "componentType": 5126, "count": vertex_count, "type": "VEC3"}
        )

        use_short = vertex_count <= 65535
        index_data = _pack_indices(mesh.indices, unsigned_short=use_short)
        index_view = add_view(index_data, 34963)  # ELEMENT_ARRAY_BUFFER
        index_accessor = len(accessors)
        accessors.append(
            {
                "bufferView": index_view,
                "componentType": 5123 if use_short else 5125,
                "count": len(mesh.indices),
                "type": "SCALAR",
            }
        )

        mesh_index = len(meshes_json)
        meshes_json.append(
            {
                "name": mesh.name,
                "primitives": [
                    {
                        "attributes": {"POSITION": pos_accessor, "NORMAL": norm_accessor},
                        "indices": index_accessor,
                        "material": material_index[mesh.material],
                        "mode": 4,
                    }
                ],
            }
        )
        node_index = len(nodes_json)
        nodes_json.append({"name": mesh.name, "mesh": mesh_index})
        nodes_json[0]["children"].append(node_index)

    doc: dict[str, Any] = {
        "asset": {"version": "2.0", "generator": f"a3d {__version__}"},
        "scene": 0,
        "scenes": [{"name": scene.name, "nodes": [0]}],
        "nodes": nodes_json,
        "meshes": meshes_json,
        "materials": materials_json,
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(buffer)}],
    }
    return doc, bytes(buffer)


def glb_bytes(scene: BuiltScene) -> bytes:
    doc, blob = _gltf_core(scene)
    json_bytes = json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    json_bytes += b" " * ((-len(json_bytes)) % 4)
    blob += b"\x00" * ((-len(blob)) % 4)
    total_length = 12 + 8 + len(json_bytes) + 8 + len(blob)
    return (
        struct.pack("<4sII", b"glTF", 2, total_length)
        + struct.pack("<I4s", len(json_bytes), b"JSON")
        + json_bytes
        + struct.pack("<I4s", len(blob), b"BIN\x00")
        + blob
    )


def gltf_text(scene: BuiltScene) -> str:
    doc, blob = _gltf_core(scene)
    doc["buffers"][0]["uri"] = "data:application/octet-stream;base64," + base64.b64encode(blob).decode("ascii")
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def _rgb_bytes(material: Material) -> tuple[int, int, int, int]:
    r, g, b, a = material.base_color
    return tuple(max(0, min(255, round(value * 255))) for value in (r, g, b, a))  # type: ignore[return-value]


def ply_bytes(scene: BuiltScene) -> bytes:
    all_positions: list[tuple[float, float, float]] = []
    all_normals: list[tuple[float, float, float]] = []
    all_colors: list[tuple[int, int, int, int]] = []
    face_indices: list[tuple[int, int, int]] = []
    for mesh in scene.meshes:
        offset = len(all_positions)
        color = _rgb_bytes(scene.materials[mesh.material])
        all_positions.extend(mesh.positions)
        all_normals.extend(mesh.normals)
        all_colors.extend([color] * len(mesh.positions))
        for k in range(0, len(mesh.indices), 3):
            face_indices.append(
                (offset + mesh.indices[k], offset + mesh.indices[k + 1], offset + mesh.indices[k + 2])
            )
    if not all_positions or not face_indices:
        raise ExportError("cannot write an empty PLY mesh")

    header = "\n".join(
        [
            "ply",
            "format binary_little_endian 1.0",
            f"comment Generated by a3d {__version__}",
            "comment Right-handed, +Y up; units are scene units (meters by convention)",
            f"element vertex {len(all_positions)}",
            "property float x",
            "property float y",
            "property float z",
            "property float nx",
            "property float ny",
            "property float nz",
            "property uchar red",
            "property uchar green",
            "property uchar blue",
            "property uchar alpha",
            f"element face {len(face_indices)}",
            "property list uchar int vertex_indices",
            "end_header",
            "",
        ]
    ).encode("ascii")
    chunks = [header]
    for point, normal, color in zip(all_positions, all_normals, all_colors):
        chunks.append(struct.pack("<6f4B", *point, *normal, *color))
    for a, b, c in face_indices:
        chunks.append(struct.pack("<B3i", 3, a, b, c))
    return b"".join(chunks)


def _safe_name(name: str, fallback: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("_") or fallback
    return safe[:64]


def _unique_names(names: Sequence[str], prefix: str) -> dict[str, str]:
    result: dict[str, str] = {}
    used: set[str] = set()
    counters: dict[str, int] = {}
    for name in names:
        base = _safe_name(name, prefix)
        candidate = base
        counter = counters.get(base, 0)
        while candidate in used:
            counter += 1
            candidate = f"{base}_{counter}"
        counters[base] = counter
        used.add(candidate)
        result[name] = candidate
    return result


def _fmt(value: float) -> str:
    if abs(value) < 5e-10:
        value = 0.0
    return f"{value:.9g}"


def obj_mtl_texts(scene: BuiltScene, obj_path: Path) -> tuple[str, str]:
    mtl_path = obj_path.with_suffix(".mtl")
    material_keys = scene.used_material_names()
    safe_materials = _unique_names(material_keys, "material")
    mesh_names = [mesh.name for mesh in scene.meshes]
    # A mesh name is only cosmetic in OBJ, so duplicate names are allowed; keep
    # the original name when possible rather than forcing uniqueness here.
    del mesh_names
    lines: list[str] = [
        f"# Generated by a3d {__version__}",
        "# Right-handed, +Y up; units are scene units (meters by convention)",
        f"mtllib {mtl_path.name}",
        "",
    ]
    vertex_offset = 0
    for mesh in scene.meshes:
        object_name = _safe_name(mesh.name, "mesh")
        lines.append(f"o {object_name}")
        lines.append(f"usemtl {safe_materials[mesh.material]}")
        for x, y, z in mesh.positions:
            lines.append(f"v {_fmt(x)} {_fmt(y)} {_fmt(z)}")
        for nx, ny, nz in mesh.normals:
            lines.append(f"vn {_fmt(nx)} {_fmt(ny)} {_fmt(nz)}")
        for k in range(0, len(mesh.indices), 3):
            a, b, c = (vertex_offset + mesh.indices[k + j] + 1 for j in range(3))
            lines.append(f"f {a}//{a} {b}//{b} {c}//{c}")
        lines.append("")
        vertex_offset += len(mesh.positions)

    mtl: list[str] = [f"# Material library generated by a3d {__version__}", ""]
    for name in material_keys:
        mat = scene.materials[name]
        r, g, b, a = mat.base_color
        spec = 0.04 + (1.0 - mat.roughness) * 0.30
        ns = max(1.0, 1.0 + (1.0 - mat.roughness) ** 2 * 900.0)
        mtl.extend(
            [
                f"newmtl {safe_materials[name]}",
                "Ka 0.18 0.18 0.18",
                f"Kd {_fmt(r)} {_fmt(g)} {_fmt(b)}",
                f"Ks {_fmt(spec)} {_fmt(spec)} {_fmt(spec)}",
                f"Ns {ns:.1f}",
                f"d {_fmt(a)}",
                "illum 2",
            ]
        )
        if any(value > 0.0 for value in mat.emissive):
            er, eg, eb = mat.emissive
            mtl.append(f"Ke {_fmt(er)} {_fmt(eg)} {_fmt(eb)}")
        mtl.append("")
    return "\n".join(lines) + "\n", "\n".join(mtl) + "\n"


def write_glb(scene: BuiltScene, path: Path) -> None:
    path.write_bytes(glb_bytes(scene))


def write_gltf(scene: BuiltScene, path: Path) -> None:
    path.write_text(gltf_text(scene), encoding="utf-8", newline="\n")


def write_ply(scene: BuiltScene, path: Path) -> None:
    path.write_bytes(ply_bytes(scene))


def export_scene(scene: BuiltScene, path: str | Path, fmt: str | None = None) -> list[Path]:
    """Write *scene* and return all files produced (OBJ also produces an MTL)."""
    out_path = Path(path)
    chosen = (fmt or out_path.suffix.lstrip(".")).lower()
    if chosen not in SUPPORTED_FORMATS:
        raise ExportError(
            f"unsupported output format {chosen!r}; choose one of {', '.join(SUPPORTED_FORMATS)}"
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if chosen == "glb":
            write_glb(scene, out_path)
            return [out_path]
        if chosen == "gltf":
            write_gltf(scene, out_path)
            return [out_path]
        if chosen == "ply":
            write_ply(scene, out_path)
            return [out_path]
        obj_text, mtl_text = obj_mtl_texts(scene, out_path)
        mtl_path = out_path.with_suffix(".mtl")
        out_path.write_text(obj_text, encoding="utf-8", newline="\n")
        mtl_path.write_text(mtl_text, encoding="utf-8", newline="\n")
        return [out_path, mtl_path]
    except OSError as exc:
        raise ExportError(f"failed to write {out_path}: {exc}") from exc
