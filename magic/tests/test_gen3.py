"""Gen3 MVP tests: macros, extern fn, package registry client."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from magic.compile import compile_source
from magic.jit_runner import run_jit
from magic.mago.registry import (
    REGISTRY_ENV_VAR,
    PackageIndex,
    PackageRelease,
    RegistryError,
    download_release,
    fetch_package_index,
    index_url_for,
    parse_package_index,
    registry_base_url,
    select_release,
)


def test_expression_macro_double():
    source = (
        "macro double(a): a + a\n"
        "\n"
        "def main() -> int:\n"
        "    x: int = double!(21)\n"
        "    return x\n"
    )
    assert run_jit(compile_source(source), "main") == 42


def test_expression_macro_inc():
    source = (
        "macro inc(a): a + 1\n"
        "\n"
        "def main() -> int:\n"
        "    return inc!(4)\n"
    )
    assert run_jit(compile_source(source), "main") == 5


def test_extern_fn_declaration_emits_symbol():
    source = (
        "extern fn my_add(a: int, b: int) -> int\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    ir = compile_source(source)
    assert "declare" in ir and "my_add" in ir
    assert "define i32 @my_add" not in ir and 'define i32 @"my_add"' not in ir


# --- package registry client (P4-2 step 5) ---
#
# These tests serve the index from local files over file:// URLs, so they
# exercise the real fetch path without depending on a network host. Magic does
# not operate a registry, so there is no live endpoint to point at.


def _write_index(tmp_path: Path, name: str, releases: list[dict]) -> str:
    index_path = tmp_path / f"{name}.json"
    index_path.write_text(json.dumps({"name": name, "versions": releases}), encoding="utf-8")
    return tmp_path.as_uri() + "/"


@pytest.fixture(autouse=True)
def _no_ambient_registry(monkeypatch):
    """Keep a developer's own MAGO_REGISTRY out of these assertions."""
    monkeypatch.delenv(REGISTRY_ENV_VAR, raising=False)


def test_no_default_registry_is_configured():
    assert registry_base_url() is None


def test_unconfigured_registry_raises_instead_of_returning_a_stub():
    with pytest.raises(RegistryError) as exc_info:
        fetch_package_index("greet")
    message = str(exc_info.value)
    assert REGISTRY_ENV_VAR in message
    assert "--registry" in message


def test_registry_base_url_from_environment(monkeypatch):
    monkeypatch.setenv(REGISTRY_ENV_VAR, " https://example.invalid/idx ")
    assert registry_base_url() == "https://example.invalid/idx"
    # An explicit argument still wins over the environment.
    assert registry_base_url("https://other.invalid") == "https://other.invalid"


def test_index_url_layout():
    assert index_url_for("https://r.invalid/v1", "greet") == "https://r.invalid/v1/greet.json"
    assert index_url_for("https://r.invalid/v1/", "greet") == "https://r.invalid/v1/greet.json"
    # A direct index document is used verbatim.
    assert index_url_for("https://r.invalid/greet.json", "greet") == "https://r.invalid/greet.json"


def test_fetch_and_select_release(tmp_path):
    base = _write_index(
        tmp_path,
        "greet",
        [
            {"version": "0.1.0", "url": "greet-0.1.0.mpg", "sha256": "aa" * 32},
            {"version": "0.2.0", "url": "greet-0.2.0.mpg", "sha256": "bb" * 32},
        ],
    )
    index = fetch_package_index("greet", base_url=base)
    assert index.name == "greet"
    assert index.versions == ["0.1.0", "0.2.0"]

    # Relative release URLs resolve against the index URL.
    assert index.release_for("0.2.0").url.endswith("greet-0.2.0.mpg")
    assert select_release(index, ["^0.1.0"]).version == "0.1.0"
    assert select_release(index, ["*"]).version == "0.2.0"

    with pytest.raises(RegistryError, match="no published version"):
        select_release(index, [">=1.0.0"])


def test_unreachable_registry_gives_a_clear_error(tmp_path):
    missing = (tmp_path / "absent").as_uri() + "/"
    with pytest.raises(RegistryError) as exc_info:
        fetch_package_index("greet", base_url=missing)
    message = str(exc_info.value)
    assert "registry request failed" in message
    assert "greet.json" in message


def test_malformed_index_is_rejected(tmp_path):
    (tmp_path / "greet.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(RegistryError, match="not valid JSON"):
        fetch_package_index("greet", base_url=tmp_path.as_uri() + "/")

    (tmp_path / "wrong.json").write_text(json.dumps({"name": "wrong"}), encoding="utf-8")
    with pytest.raises(RegistryError, match="'versions' must be a list"):
        fetch_package_index("wrong", base_url=tmp_path.as_uri() + "/")


def test_index_naming_a_different_package_is_rejected(tmp_path):
    (tmp_path / "greet.json").write_text(
        json.dumps({"name": "impostor", "versions": []}), encoding="utf-8"
    )
    with pytest.raises(RegistryError, match="describes package 'impostor'"):
        fetch_package_index("greet", base_url=tmp_path.as_uri() + "/")


def test_release_without_checksum_is_rejected(tmp_path):
    base = _write_index(tmp_path, "greet", [{"version": "0.1.0", "url": "greet-0.1.0.mpg"}])
    with pytest.raises(RegistryError, match="missing sha256"):
        fetch_package_index("greet", base_url=base)


def test_download_release_verifies_checksum(tmp_path):
    import hashlib

    payload = b"pretend this is a .mpg"
    archive = tmp_path / "greet-0.1.0.mpg"
    archive.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()

    good = PackageRelease(name="greet", version="0.1.0", url=archive.as_uri(), sha256=digest)
    downloaded = download_release(good, tmp_path / "cache")
    assert downloaded.read_bytes() == payload

    bad = PackageRelease(name="greet", version="0.1.0", url=archive.as_uri(), sha256="cc" * 32)
    with pytest.raises(RegistryError, match="checksum mismatch"):
        download_release(bad, tmp_path / "cache2")
    # A failed verification must not leave the archive behind to be installed.
    assert not (tmp_path / "cache2" / "greet-0.1.0.mpg").exists()


def test_parse_package_index_is_pure():
    payload = json.dumps(
        {"name": "greet", "versions": [{"version": "1.0.0", "url": "g.mpg", "sha256": "ab" * 32}]}
    ).encode("utf-8")
    index = parse_package_index("greet", "https://r.invalid/greet.json", payload)
    assert isinstance(index, PackageIndex)
    assert index.releases[0].url == "https://r.invalid/g.mpg"
