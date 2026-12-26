"""Pack and unpack .mpg (zip) Magic package archives."""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import zipfile
from pathlib import Path

from magic.errors import MagicCompileError
from magic.mago.manifest import MANIFEST_FILENAME, load_manifest, save_manifest
from magic.mago.manifest import MagoManifest

MPG_EXTENSION = ".mpg"
REQUIRED_ARCHIVE_PATHS = (MANIFEST_FILENAME,)
#: Per-member sha256 manifest written by :func:`pack_mpg` and verified by
#: :func:`unpack_mpg`. Archives produced before this existed simply lack it.
CHECKSUM_MEMBER = "checksums.sha256"
_CHECKSUM_CHUNK = 1 << 20


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_file(path: Path) -> str:
    """Streaming sha256 of a file, used to verify downloaded .mpg archives."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHECKSUM_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _render_checksums(entries: list[tuple[str, str]]) -> str:
    return "".join(f"{digest}  {name}\n" for name, digest in entries)


def _parse_checksums(text: str) -> dict[str, str]:
    checksums: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        digest, _, name = line.partition("  ")
        if digest and name:
            checksums[name] = digest
    return checksums


def _validate_package_root(root: Path) -> MagoManifest:
    manifest_path = root / MANIFEST_FILENAME
    if not manifest_path.is_file():
        raise MagicCompileError(f"missing {MANIFEST_FILENAME} in package root: {root}")
    manifest = load_manifest(manifest_path)
    src_dir = root / "src"
    if not src_dir.is_dir() or not any(src_dir.glob("*.magic")):
        raise MagicCompileError(f"package must contain src/*.magic: {root}")
    return manifest


def pack_mpg(project_root: Path, output_path: Path) -> Path:
    """Create a .mpg zip archive from a project directory."""
    root = project_root.resolve()
    manifest = _validate_package_root(root)
    output_path = output_path.resolve()
    if output_path.suffix != MPG_EXTENSION:
        output_path = output_path.with_suffix(MPG_EXTENSION)

    # Allowlist distributable inputs; .magic-cache and generated outputs are
    # deliberately excluded even when present in the project directory.
    members: list[tuple[Path, str]] = [(root / MANIFEST_FILENAME, MANIFEST_FILENAME)]
    src_dir = root / "src"
    members.extend((path, f"src/{path.name}") for path in sorted(src_dir.glob("*.magic")))
    csrc_dir = root / "csrc"
    if csrc_dir.is_dir():
        members.extend((path, f"csrc/{path.name}") for path in sorted(csrc_dir.glob("*.c")))

    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for source, arcname in members:
            archive.write(source, arcname)
        checksums = [(arcname, sha256_file(source)) for source, arcname in members]
        archive.writestr(CHECKSUM_MEMBER, _render_checksums(checksums))
    return output_path


def unpack_mpg(mpg_path: Path, dest_dir: Path) -> Path:
    """Extract a .mpg archive into dest_dir and return the package root."""
    mpg_path = mpg_path.resolve()
    dest_dir = dest_dir.resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(mpg_path, "r") as archive:
        names = archive.namelist()
        if MANIFEST_FILENAME not in names:
            raise MagicCompileError(f"invalid .mpg archive (missing {MANIFEST_FILENAME}): {mpg_path}")
        _reject_unsafe_members(names, mpg_path)
        expected = (
            _parse_checksums(archive.read(CHECKSUM_MEMBER).decode("utf-8"))
            if CHECKSUM_MEMBER in names
            else {}
        )
        for arcname, digest in expected.items():
            if arcname not in names:
                raise MagicCompileError(
                    f"corrupt .mpg archive {mpg_path}: {arcname} listed in "
                    f"{CHECKSUM_MEMBER} but missing from the archive"
                )
            actual = sha256_bytes(archive.read(arcname))
            if actual != digest:
                raise MagicCompileError(
                    f"corrupt .mpg archive {mpg_path}: checksum mismatch for {arcname} "
                    f"(expected {digest}, got {actual})"
                )
        archive.extractall(dest_dir)

    root = dest_dir
    _validate_package_root(root)
    return root


def _reject_unsafe_members(names: list[str], mpg_path: Path) -> None:
    """Refuse archives that would write outside the extraction directory."""
    for name in names:
        pure = Path(name)
        if pure.is_absolute() or name.startswith(("/", "\\")) or ".." in pure.parts:
            raise MagicCompileError(
                f"refusing to extract unsafe path {name!r} from .mpg archive: {mpg_path}"
            )


def install_mpg(mpg_path: Path, *, name: str | None = None, version: str | None = None) -> Path:
    """Install a .mpg archive into ~/.magic/packages/{name}-{version}/."""
    from magic.mago.paths import installed_package_dir

    with tempfile.TemporaryDirectory(prefix="mago-install-") as tmp:
        tmp_root = Path(tmp)
        unpack_mpg(mpg_path, tmp_root)
        manifest = load_manifest(tmp_root / MANIFEST_FILENAME)
        pkg_name = name or manifest.name
        pkg_version = version or manifest.version
        install_dir = installed_package_dir(pkg_name, pkg_version)
        if install_dir.exists():
            shutil.rmtree(install_dir)
        shutil.copytree(tmp_root, install_dir)
    return install_dir
