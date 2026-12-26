"""CLI for the mago package manager."""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import zipfile
from pathlib import Path

from magic.build import build_executable, default_output_path, prepare_build_ir
from magic.cli import add_codegen_flags
from magic.compile import compile_file
from magic.errors import MagicCompileError, MagicSyntaxError, MagicTypeError
from magic.ownership import MagicOwnershipError
from magic.jit_runner import run_jit
from magic.mago.archive import install_mpg, pack_mpg, sha256_file, unpack_mpg
from magic.mago.lockfile import LOCK_FILENAME, save_lock
from magic.mago.manifest import MANIFEST_FILENAME, default_manifest, load_manifest, save_manifest
from magic.mago.registry import (
    REGISTRY_ENV_VAR,
    REGISTRY_TOKEN_ENV_VAR,
    download_release,
    fetch_package_index,
    registry_base_url,
    search_packages,
    select_release,
    upload_release,
)
from magic.mago.resolver import MissingPackageError, load_or_resolve_project, resolve_project


def _maybe_project_root(start: Path | None = None) -> Path | None:
    current = (start or Path.cwd()).resolve()
    for directory in [current, *current.parents]:
        if (directory / MANIFEST_FILENAME).is_file():
            return directory
    return None


def _find_project_root(start: Path | None = None) -> Path:
    root = _maybe_project_root(start)
    if root is None:
        raise MagicCompileError(f"no {MANIFEST_FILENAME} found from {(start or Path.cwd()).resolve()}")
    return root


def _add_registry_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--registry",
        help=f"Override the registry URL (${REGISTRY_ENV_VAR}, project, user, then built-in)",
    )


def _compile_project_entry(
    project_root: Path,
    *,
    skip_typecheck: bool = False,
    check_own: bool = True,
    allow_rc_cycles: bool = False,
    emit_executable: bool = False,
    emit_debug_info: bool = False,
) -> tuple[str, Path]:
    resolved = load_or_resolve_project(project_root)
    entry = resolved.manifest.entry_path(project_root)
    ir_text = compile_file(
        entry,
        skip_typecheck=skip_typecheck,
        check_own=check_own,
        allow_rc_cycles=allow_rc_cycles,
        emit_executable=emit_executable,
        emit_debug_info=emit_debug_info,
        project_root=project_root,
        search_paths=resolved.search_paths,
        package_map=resolved.package_map,
    )
    return ir_text, entry


def cmd_init(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Initialize a new mago project")
    parser.add_argument("name", nargs="?", help="Package name (default: directory name)")
    parser.add_argument("--path", type=Path, default=Path.cwd(), help="Project directory")
    args = parser.parse_args(argv)

    project_root = args.path.resolve()
    name = args.name or project_root.name
    manifest = default_manifest(name)
    manifest_path = project_root / MANIFEST_FILENAME
    if manifest_path.exists():
        print(f"{MANIFEST_FILENAME} already exists: {manifest_path}", file=sys.stderr)
        return 1

    src_dir = project_root / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    entry_path = src_dir / f"{name}.magic"
    entry_path.write_text(
        f'def main():\n    return 0\n',
        encoding="utf-8",
    )
    save_manifest(manifest, manifest_path)
    print(f"created {manifest_path}")
    print(f"created {entry_path}")
    return 0


def cmd_add(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Add a dependency to mago.toml")
    parser.add_argument("name", help="Dependency name")
    parser.add_argument("spec", nargs="?", help='Version (e.g. "0.1.0") or local path')
    parser.add_argument("--path", type=Path, help="Local path dependency")
    args = parser.parse_args(argv)

    try:
        project_root = _find_project_root()
        manifest = load_manifest(project_root / MANIFEST_FILENAME)
        if args.path is not None:
            rel = args.path
            if not rel.is_absolute():
                rel = Path(os.path.relpath(rel.resolve(), project_root))
            manifest.add_dependency(args.name, path=rel)
        elif args.spec is None:
            print("spec or --path is required", file=sys.stderr)
            return 1
        elif Path(args.spec).exists():
            rel = Path(args.spec)
            if not rel.is_absolute():
                rel = Path(os.path.relpath(rel.resolve(), project_root))
            manifest.add_dependency(args.name, path=rel)
        else:
            manifest.add_dependency(args.name, version=args.spec)
        save_manifest(manifest, project_root / MANIFEST_FILENAME)
    except (MagicCompileError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"added dependency {args.name!r} to {project_root / MANIFEST_FILENAME}")
    return 0


#: Bound on the fetch/re-resolve loop; each pass must install at least one new
#: package, so this only trips on a pathologically deep dependency chain.
_MAX_FETCH_ROUNDS = 64


def _fetch_missing_package(
    missing: MissingPackageError,
    *,
    base_url: str | None,
    checksums: dict[str, tuple[str, str]],
) -> None:
    """Download and install one missing package from the registry."""
    index = fetch_package_index(missing.package_name, base_url=base_url)
    requirements = [req for req in missing.requirements if not req.startswith("path:")]
    release = select_release(index, requirements)
    with tempfile.TemporaryDirectory(prefix="mago-fetch-") as tmp:
        archive = download_release(release, Path(tmp))
        install_dir = install_mpg(archive)
    checksums[missing.package_name] = (release.sha256, release.url)
    print(f"fetched {release.name} {release.version} -> {install_dir}")


def cmd_install(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Install project dependencies")
    parser.add_argument("--project", type=Path, default=Path.cwd(), help="Project root")
    parser.add_argument("mpg", nargs="?", type=Path, help="Optional .mpg archive to install globally")
    _add_registry_option(parser)
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Never contact the registry; fail if a dependency is not already installed",
    )
    args = parser.parse_args(argv)

    try:
        if args.mpg is not None:
            install_dir = install_mpg(args.mpg)
            print(f"installed {install_dir}")
            return 0
        project_root = _find_project_root(args.project)

        # Resolution itself is always offline. When it reports a package that is
        # not in the cache, fetch exactly that package and resolve again, so the
        # network never influences which version gets selected.
        fetched: dict[str, tuple[str, str]] = {}
        base_url = None
        for _ in range(_MAX_FETCH_ROUNDS):
            try:
                resolved = resolve_project(project_root, write_lock=False)
                break
            except MissingPackageError as missing:
                if args.offline:
                    raise
                if missing.package_name in fetched:
                    raise MagicCompileError(
                        f"{missing.package_name} was fetched but still does not satisfy "
                        f"{', '.join(missing.requirements) or '*'}"
                    ) from missing
                if base_url is None:
                    base_url = registry_base_url(args.registry, project_root=project_root)
                _fetch_missing_package(missing, base_url=base_url, checksums=fetched)
        else:
            raise MagicCompileError(
                "dependency installation did not converge after "
                f"{_MAX_FETCH_ROUNDS} registry rounds"
            )

        for name, (checksum, url) in fetched.items():
            if name in resolved.lock.packages:
                resolved.lock.packages[name].checksum = checksum
                resolved.lock.packages[name].url = url
                resolved.lock.packages[name].source = "registry"
        save_lock(resolved.lock, project_root / LOCK_FILENAME)

        print(f"wrote {project_root / LOCK_FILENAME}")
        for name, pkg in resolved.lock.packages.items():
            print(f"  {name} {pkg.version} -> {pkg.path}")
    except (MagicCompileError, OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def cmd_build(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Build a mago project to a native executable")
    parser.add_argument("--project", type=Path, default=Path.cwd(), help="Project root")
    parser.add_argument("-o", "--output", type=Path, help="Output executable path")
    parser.add_argument("--target", help="LLVM target triple for cross compilation")
    parser.add_argument("--cc", help="C compiler used for linking")
    parser.add_argument("--static", dest="static", action="store_true", default=True)
    parser.add_argument("--dynamic", dest="static", action="store_false")
    parser.add_argument("--keep-object", action="store_true")
    parser.add_argument("--no-typecheck", action="store_true")
    parser.add_argument("--no-ownership-check", action="store_true")
    parser.add_argument("--allow-rc-cycles", action="store_true")
    add_codegen_flags(parser)
    args = parser.parse_args(argv)

    try:
        project_root = _find_project_root(args.project)
        resolved = load_or_resolve_project(project_root)
        manifest = resolved.manifest
        entry = manifest.entry_path(project_root)
        native_sources = [
            (project_root / rel).resolve()
            for rel in manifest.native.values()
        ]
        compiled = prepare_build_ir(
            entry,
            project_root=project_root,
            search_paths=resolved.search_paths,
            package_map=resolved.package_map,
            cache=args.cache,
            target=args.target,
            skip_typecheck=args.no_typecheck,
            check_own=not args.no_ownership_check and not args.no_typecheck,
            allow_rc_cycles=args.allow_rc_cycles,
            emit_debug_info=args.debug,
        )
        out_path = args.output or default_output_path(entry, target=args.target)
        result = build_executable(
            compiled.ir_text,
            out_path,
            target=args.target,
            static=args.static,
            cc=args.cc,
            keep_object=args.keep_object,
            debug=args.debug,
            opt_level=args.opt_level,
            extra_c_sources=native_sources or None,
        )
    except (MagicSyntaxError, MagicTypeError, MagicOwnershipError, MagicCompileError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(result)
    if compiled.cache_status is not None:
        print(compiled.cache_status)
    print(f"monomorphizations: {compiled.monomorphizations}")
    return 0


def cmd_run(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Run a mago project via JIT")
    parser.add_argument("--project", type=Path, default=Path.cwd(), help="Project root")
    parser.add_argument("--fn", help="Function name to execute (default: main)")
    parser.add_argument("--args", nargs="*", type=int, default=[], help="Integer arguments")
    parser.add_argument("--no-typecheck", action="store_true")
    parser.add_argument("--no-ownership-check", action="store_true")
    parser.add_argument("--allow-rc-cycles", action="store_true")
    args = parser.parse_args(argv)

    try:
        project_root = _find_project_root(args.project)
        ir_text, _entry = _compile_project_entry(
            project_root,
            skip_typecheck=args.no_typecheck,
            check_own=not args.no_ownership_check and not args.no_typecheck,
            allow_rc_cycles=args.allow_rc_cycles,
        )
        func_name = args.fn or "main"
        result = run_jit(ir_text, func_name, *args.args)
    except (MagicSyntaxError, MagicTypeError, MagicOwnershipError, MagicCompileError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(result)
    return int(result)


def cmd_publish(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Publish a mago project as a .mpg archive")
    parser.add_argument("--project", type=Path, default=Path.cwd(), help="Project root")
    parser.add_argument("-o", "--output", type=Path, help="Output .mpg path")
    _add_registry_option(parser)
    parser.add_argument(
        "--upload",
        action="store_true",
        help="Upload to the configured registry after packing",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Write and validate the archive without uploading, even with --upload",
    )
    parser.add_argument(
        "--token",
        help=f"Bearer token for the registry upload (default: ${REGISTRY_TOKEN_ENV_VAR})",
    )
    args = parser.parse_args(argv)

    try:
        project_root = _find_project_root(args.project)
        manifest = load_manifest(project_root / MANIFEST_FILENAME)
        output = args.output or (project_root / f"{manifest.name}-{manifest.version}.mpg")
        mpg_path = pack_mpg(project_root, output)
        print(mpg_path)
        print(f"sha256 {sha256_file(mpg_path)}")
        if args.dry_run:
            with tempfile.TemporaryDirectory(prefix="mago-verify-") as tmp:
                unpack_mpg(mpg_path, Path(tmp))
            print("dry run: archive verified; no upload")
        elif args.upload or args.registry:
            upload_url = upload_release(
                mpg_path,
                manifest.name,
                manifest.version,
                base_url=registry_base_url(args.registry, project_root=project_root),
                token=args.token,
            )
            print(f"uploaded to {upload_url}")
    except (MagicCompileError, OSError, ValueError, zipfile.BadZipFile) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def cmd_search(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Search the registry package catalog")
    parser.add_argument("query", nargs="?", default="", help="Substring of a package name or description")
    _add_registry_option(parser)
    args = parser.parse_args(argv)
    try:
        base_url = registry_base_url(args.registry, project_root=_maybe_project_root())
        matches = search_packages(args.query, base_url=base_url)
    except MagicCompileError as exc:
        print(exc, file=sys.stderr)
        return 1
    for name, description in matches:
        print(f"{name} — {description}" if description else name)
    if not matches:
        print("No matching packages.")
    return 0


def cmd_info(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Show published versions of a registry package")
    parser.add_argument("package", help="Package name")
    _add_registry_option(parser)
    args = parser.parse_args(argv)
    try:
        base_url = registry_base_url(args.registry, project_root=_maybe_project_root())
        index = fetch_package_index(args.package, base_url=base_url)
    except MagicCompileError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(index.name)
    for release in index.releases:
        print(f"  {release.version}  {release.url}  sha256 {release.sha256}")
    return 0


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        print("usage: mago <init|add|install|build|run|publish|search|info> ...", file=sys.stderr)
        return 1

    commands = {
        "init": cmd_init,
        "add": cmd_add,
        "install": cmd_install,
        "build": cmd_build,
        "run": cmd_run,
        "publish": cmd_publish,
        "search": cmd_search,
        "info": cmd_info,
    }
    command = argv[0]
    handler = commands.get(command)
    if handler is None:
        print(f"unknown mago command: {command}", file=sys.stderr)
        return 1
    return handler(argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
