"""Core tests for a3d geometry, scene validation, exporters and CLI."""

from __future__ import annotations

import base64
import copy
import json
import math
import re
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from a3d.errors import SceneError
from a3d.exporters import export_scene, glb_bytes, gltf_text
from a3d.math3d import v_len
from a3d.render import render_png
from a3d.scene import compile_scene
from a3d.schema import SCENE_SCHEMA, schema_text

ROOT = Path(__file__).resolve().parents[1]


def _minimal_recipe():
    return {
        "schema": "a3d.scene.v1",
        "name": "minimal",
        "materials": {"red": {"color": "#cc3322"}},
        "root": {
            "name": "root",
            "children": [
                {
                    "name": "ball",
                    "mesh": {"type": "sphere", "radius": 1.0, "segments": 12, "rings": 6},
                    "material": "red",
                }
            ],
        },
    }


PRIMITIVE_CASES = [
    {"type": "sphere", "radius": 1.0, "segments": 16, "rings": 8},
    {"type": "ellipsoid", "radii": [1.0, 2.0, 3.0], "segments": 16, "rings": 8},
    {"type": "box", "size": [2.0, 3.0, 4.0]},
    {"type": "capsule", "radius": 0.5, "height": 3.0, "segments": 16, "cap_rings": 4},
    {
        "type": "capsule",
        "radius": 0.15,
        "from": [-1.0, 0.0, 0.0],
        "to": [1.0, 1.0, 0.5],
        "segments": 12,
        "cap_rings": 4,
    },
    {"type": "cylinder", "radius": 1.0, "radius_top": 0.4, "height": 2.0, "segments": 16},
    {"type": "cone", "radius": 1.0, "height": 2.0, "segments": 16},
    {"type": "torus", "major_radius": 2.0, "minor_radius": 0.5, "major_segments": 16, "minor_segments": 8},
]


@pytest.mark.parametrize("shape", PRIMITIVE_CASES)
def test_primitive_meshes_have_valid_indices_normals_and_positive_volume(shape):
    from a3d.geometry import build_mesh

    mesh = build_mesh(shape)
    assert len(mesh.positions) >= 3
    assert len(mesh.normals) == len(mesh.positions)
    assert mesh.indices and len(mesh.indices) % 3 == 0
    assert min(mesh.indices) >= 0
    assert max(mesh.indices) < len(mesh.positions)
    assert mesh.signed_volume() > 0.0
    for normal in mesh.normals:
        assert abs(v_len(normal) - 1.0) < 1e-6


def test_raw_mesh_computes_normals_and_keeps_winding():
    from a3d.geometry import build_mesh

    shape = {
        "type": "mesh",
        "vertices": [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]],
        "triangles": [[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]],
    }
    mesh = build_mesh(shape)
    assert len(mesh.positions) == 4
    assert mesh.indices == [0, 2, 1, 0, 1, 3, 0, 3, 2, 1, 2, 3]
    assert mesh.signed_volume() > 0.0
    assert all(abs(v_len(n) - 1.0) < 1e-6 for n in mesh.normals)


def test_scene_hierarchy_transform_composes_and_stats_are_reported():
    recipe = {
        "schema": "a3d.scene.v1",
        "materials": {},
        "root": {
            "name": "root",
            "transform": {"translate": [5, 0, 0]},
            "children": [
                {
                    "name": "parent",
                    "transform": {"translate": [1, 0, 0], "scale": 2},
                    "children": [
                        {
                            "name": "ball",
                            "transform": {"translate": [0, 1, 0]},
                            "mesh": {"type": "sphere", "radius": 0.5, "segments": 12, "rings": 6},
                        }
                    ],
                }
            ],
        },
    }
    scene = compile_scene(recipe)
    assert scene.node_count == 3
    assert scene.used_material_names() == ["default"]
    # Root +5 and parent +1 are translations; parent scale 2 doubles the child's
    # local +Y offset and radius, giving center (6, 2, 0) and radius 1.
    assert scene.bounds_min == pytest.approx((5.0, 1.0, -1.0), abs=1e-5)
    assert scene.bounds_max == pytest.approx((7.0, 3.0, 1.0), abs=1e-5)
    assert scene.stats()["triangle_count"] == len(scene.meshes[0].indices) // 3


def _mutations():
    return [
        (lambda r: r.update(schema="wrong"), "schema"),
        (lambda r: r.update(extra=1), "unknown top-level"),
        (lambda r: r.pop("root"), "root"),
        (lambda r: r["root"]["children"][0].update(material="missing"), "unknown material"),
        (lambda r: r["materials"]["red"].update(color="not-a-color"), "color"),
        (lambda r: r["root"]["children"][0]["mesh"].update(type="banana"), "unknown mesh type"),
        (lambda r: r["root"]["children"][0]["mesh"].update(radius=-1), "radius"),
        (lambda r: r["root"]["children"][0]["mesh"].update(radius="big"), "finite number"),
        (lambda r: r["root"]["children"][0].update(material="red", transform={"scale": -1}), "scale"),
        (
            lambda r: r["root"]["children"][0].update(
                mesh={"type": "capsule", "radius": 1, "height": 1}
            ),
            "height",
        ),
    ]


@pytest.mark.parametrize("mutate,needle", _mutations())
def test_invalid_recipes_raise_clear_scene_errors(mutate, needle):
    recipe = _minimal_recipe()
    mutate(recipe)
    with pytest.raises(SceneError) as exc_info:
        compile_scene(recipe)
    assert needle in str(exc_info.value).lower()


def test_glb_structure_and_buffer_bounds():
    scene = compile_scene(_minimal_recipe())
    blob = glb_bytes(scene)
    assert blob[:4] == b"glTF"
    version, total = struct.unpack_from("<II", blob, 4)
    assert version == 2
    assert total == len(blob)
    json_length, json_type = struct.unpack_from("<I4s", blob, 12)
    assert json_type == b"JSON"
    doc = json.loads(blob[20 : 20 + json_length].decode("utf-8"))
    assert (json_length % 4) == 0
    bin_len, bin_type = struct.unpack_from("<I4s", blob, 20 + json_length)
    assert bin_type == b"BIN\x00"
    assert (bin_len % 4) == 0
    assert 20 + json_length + 8 + bin_len == len(blob)
    assert doc["asset"]["version"] == "2.0"
    assert doc["buffers"][0]["byteLength"] <= bin_len
    assert "uri" not in doc["buffers"][0]
    assert doc["nodes"][0]["name"] == "minimal"
    assert len(doc["meshes"]) == 1
    primitive = doc["meshes"][0]["primitives"][0]
    assert primitive["mode"] == 4
    assert primitive["attributes"].keys() == {"POSITION", "NORMAL"}
    for view in doc["bufferViews"]:
        assert view["byteOffset"] % 4 == 0
        assert view["byteOffset"] + view["byteLength"] <= doc["buffers"][0]["byteLength"]
    for accessor in doc["accessors"]:
        view = doc["bufferViews"][accessor["bufferView"]]
        component_size = {5126: 4, 5123: 2, 5125: 4}[accessor["componentType"]]
        components = {"VEC3": 3, "SCALAR": 1}[accessor["type"]]
        assert view["byteLength"] >= accessor["count"] * component_size * components
    # Normals are unit length; positions carry required min/max.
    from array import array

    pos_accessor = doc["accessors"][primitive["attributes"]["POSITION"]]
    assert len(pos_accessor["min"]) == 3 and len(pos_accessor["max"]) == 3
    assert pos_accessor["min"][0] == pytest.approx(-1.0, abs=0.01)
    assert pos_accessor["max"][0] == pytest.approx(1.0, abs=0.01)
    norm_accessor = doc["accessors"][primitive["attributes"]["NORMAL"]]
    nview = doc["bufferViews"][norm_accessor["bufferView"]]
    start = nview["byteOffset"]
    normals = array("f")
    normals.frombytes(blob[20 + json_length + 8 + start : 20 + json_length + 8 + start + nview["byteLength"]])
    assert all(abs(math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2) - 1.0) < 1e-5 for n in zip(normals[0::3], normals[1::3], normals[2::3]))


def test_embedded_gltf_has_decodable_data_uri():
    scene = compile_scene(_minimal_recipe())
    doc = json.loads(gltf_text(scene))
    uri = doc["buffers"][0]["uri"]
    assert uri.startswith("data:application/octet-stream;base64,")
    raw = base64.b64decode(uri.split(",", 1)[1])
    assert len(raw) == doc["buffers"][0]["byteLength"]
    assert len(doc["meshes"]) == 1 and len(doc["accessors"]) == 3


def test_all_four_exporters_produce_self_consistent_files(tmp_path):
    recipe = json.loads((ROOT / "examples" / "orange_ball.json").read_text(encoding="utf-8"))
    scene = compile_scene(recipe)
    stats = scene.stats()
    for fmt in ("glb", "gltf", "ply", "obj"):
        files = export_scene(scene, tmp_path / f"model.{fmt}")
        assert files[0].is_file() and files[0].stat().st_size > 100
        if fmt == "obj":
            assert len(files) == 2 and files[1].suffix == ".mtl"
            assert files[1].read_text(encoding="utf-8").startswith("# Material library")
            obj_text = files[0].read_text(encoding="utf-8")
            assert f"mtllib {files[1].name}" in obj_text
            assert len(re.findall(r"^v ", obj_text, flags=re.MULTILINE)) == stats["vertex_count"]
            assert len(re.findall(r"^vn ", obj_text, flags=re.MULTILINE)) == stats["vertex_count"]
            assert len(re.findall(r"^f ", obj_text, flags=re.MULTILINE)) == stats["triangle_count"]
        elif fmt == "ply":
            raw = files[0].read_bytes()
            header = raw[: raw.index(b"end_header\n") + len(b"end_header\n")].decode("ascii")
            assert header.startswith("ply\nformat binary_little_endian 1.0")
            assert f"element vertex {stats['vertex_count']}" in header
            assert f"element face {stats['triangle_count']}" in header
            for prop in ("property float x", "property float nx", "property uchar red"):
                assert prop in header
        elif fmt == "glb":
            assert files[0].read_bytes()[:4] == b"glTF"
        else:
            data = json.loads(files[0].read_text(encoding="utf-8"))
            assert data["asset"]["version"] == "2.0"
            # Self-contained glTF: no sidecar .bin file is produced.
            assert len(list(tmp_path.glob("model.bin"))) == 0


def test_render_png_is_valid_and_sized(tmp_path):
    scene = compile_scene(_minimal_recipe())
    data = render_png(scene, width=120, height=80, ssaa=1, azimuth=10, elevation=12)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    # IHDR starts at byte 16: width, height, bit depth, color type.
    width, height, depth, color = struct.unpack_from(">IIBB", data, 16)
    assert (width, height, depth, color) == (120, 80, 8, 2)


def test_cli_build_validate_schema_and_render(tmp_path):
    out = tmp_path / "out.glb"
    report = tmp_path / "report.json"
    preview = tmp_path / "preview.png"
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "a3d",
            "build",
            str(ROOT / "examples" / "orange_ball.json"),
            "-o",
            str(out),
            "--report",
            str(report),
            "--preview",
            str(preview),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["ok"] is True
    assert payload["format"] == "glb"
    assert Path(payload["output"]["path"]) == out.resolve()
    assert payload["output"]["bytes"] == out.stat().st_size
    assert len(payload["output"]["sha256"]) == 64
    assert payload["preview"]["width"] == 900 and preview.read_bytes()[:4] == b"\x89PNG"
    assert json.loads(report.read_text(encoding="utf-8")) == payload

    validate = subprocess.run(
        [sys.executable, "-m", "a3d", "validate", str(ROOT / "examples" / "orange_ball.json")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert validate.returncode == 0
    assert json.loads(validate.stdout)["stats"]["triangle_count"] == payload["stats"]["triangle_count"]

    schema = subprocess.run(
        [sys.executable, "-m", "a3d", "schema", "--compact"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert schema.returncode == 0
    assert json.loads(schema.stdout)["$id"] == SCENE_SCHEMA["$id"]


def test_cli_returns_2_on_bad_recipe(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text('{"schema":"a3d.scene.v1","root":{"name":"x","mesh":{"type":"sphere"}}}', encoding="utf-8")
    completed = subprocess.run(
        [sys.executable, "-m", "a3d", "validate", str(bad)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 2
    assert "error" in completed.stderr.lower()
    assert completed.stdout == ""


def test_schema_is_valid_and_examples_validate_against_it():
    jsonschema = pytest.importorskip("jsonschema")
    Draft = jsonschema.Draft202012Validator
    Draft.check_schema(SCENE_SCHEMA)
    validator = Draft(SCENE_SCHEMA)
    for path in (
        ROOT / "examples" / "orange_ball.json",
        ROOT / "models" / "panda.recipe.json",
    ):
        recipe = json.loads(path.read_text(encoding="utf-8"))
        errors = sorted(validator.iter_errors(recipe), key=lambda err: list(err.absolute_path))
        assert not errors, f"{path.name}: {[error.message for error in errors]}"


def test_schema_file_matches_embedded_schema():
    file_path = ROOT / "schema" / "a3d-scene.schema.json"
    assert file_path.is_file()
    assert file_path.read_text(encoding="utf-8") == schema_text()


def test_panda_recipe_compiles_and_builds_a_worthwhile_glb(tmp_path):
    path = ROOT / "models" / "panda.recipe.json"
    recipe = json.loads(path.read_text(encoding="utf-8"))
    scene = compile_scene(recipe)
    stats = scene.stats()
    assert stats["node_count"] >= 50
    assert stats["mesh_count"] >= 50
    assert stats["triangle_count"] > 60000
    assert stats["material_count"] >= 12
    assert -0.02 <= stats["bounds_min"][1] <= 0.08
    out = tmp_path / "panda.glb"
    files = export_scene(scene, out)
    assert files == [out] and out.stat().st_size > 1_000_000
    doc, blob = None, None
    raw = out.read_bytes()
    assert raw[:4] == b"glTF"
    json_length = struct.unpack_from("<I", raw, 12)[0]
    doc = json.loads(raw[20 : 20 + json_length])
    assert len(doc["meshes"]) == stats["mesh_count"]
    assert len(doc["materials"]) == stats["material_count"]
    names = {node["name"] for node in doc["nodes"]}
    assert {"head", "eye_patch_L", "eye_patch_R", "paw_wave", "bamboo_stem", "shoulder_mantle"} <= names
