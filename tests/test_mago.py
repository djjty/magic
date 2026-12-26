"""Tests for the mago package manager."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from magic.compile import compile_file
from magic.errors import MagicCompileError
from magic.jit_runner import run_jit
from magic.mago.archive import (
    CHECKSUM_MEMBER,
    install_mpg,
    pack_mpg,
    sha256_file,
    unpack_mpg,
)
from magic.mago.cli import main as mago_main
from magic.mago.lockfile import LockedPackage, MagoLock, load_lock, save_lock
from magic.mago.manifest import MANIFEST_FILENAME, default_manifest, load_manifest, save_manifest
from magic.mago.paths import (
    collect_dependency_search_paths,
    collect_package_map,
    installed_package_dir,
)
from magic.mago.registry import REGISTRY_ENV_VAR
from magic.mago.resolver import (
    DependencyConflictError,
    MissingPackageError,
    load_or_resolve_project,
    resolve_project,
)
from magic.mago.version import (
    MagoVersionError,
    compare,
    max_satisfying,
    parse_version,
    satisfies,
)

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "mago"


@pytest.fixture
def mago_home(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGO_HOME", str(tmp_path))
    yield tmp_path


def _write_greet_lib(root: Path) -> Path:
    project = root / "greet-lib"
    src = project / "src"
    src.mkdir(parents=True)
    manifest = default_manifest("greet", version="0.1.0")
    save_manifest(manifest, project / MANIFEST_FILENAME)
    (src / "greet.magic").write_text(
        "def hello() -> int:\n    return 42\n",
        encoding="utf-8",
    )
    return project


def _write_demo_app(
    root: Path,
    *,
    dep_version: str | None = "0.1.0",
    dep_path: Path | None = None,
) -> Path:
    project = root / "demo-app"
    src = project / "src"
    src.mkdir(parents=True)
    manifest = default_manifest("demo-app", version="0.1.0")
    manifest.entry = "src/main.magic"
    if dep_path is not None:
        manifest.add_dependency("greet", path=dep_path)
    else:
        manifest.add_dependency("greet", version=dep_version or "0.1.0")
    save_manifest(manifest, project / MANIFEST_FILENAME)
    (src / "main.magic").write_text(
        "import greet\n\n"
        "def main():\n"
        "    return greet.hello()\n",
        encoding="utf-8",
    )
    return project


def test_manifest_roundtrip(tmp_path):
    manifest = default_manifest("sample")
    manifest.add_dependency("dep", version="1.0.0")
    manifest.add_dependency("local", path=Path("../local"))
    manifest.native["ext"] = "csrc/ext.c"
    path = tmp_path / MANIFEST_FILENAME
    save_manifest(manifest, path)
    loaded = load_manifest(path)
    assert loaded.name == "sample"
    assert loaded.version == "0.1.0"
    assert loaded.dependencies["dep"].version == "1.0.0"
    assert loaded.dependencies["local"].path == Path("../local")
    assert loaded.native["ext"] == "csrc/ext.c"


def test_mpg_pack_unpack_roundtrip(tmp_path):
    project = _write_greet_lib(tmp_path)
    cache = project / ".magic-cache"
    cache.mkdir()
    (cache / "cached.magic").write_text("print(1)\n", encoding="utf-8")
    mpg = pack_mpg(project, tmp_path / "greet-lib-0.1.0.mpg")
    assert mpg.is_file()

    dest = tmp_path / "extracted"
    unpack_mpg(mpg, dest)
    assert (dest / MANIFEST_FILENAME).is_file()
    assert (dest / "src" / "greet.magic").is_file()
    assert not (dest / ".magic-cache").exists()


def test_install_mpg_to_cache(mago_home, tmp_path):
    project = _write_greet_lib(tmp_path)
    mpg = pack_mpg(project, tmp_path / "greet-lib-0.1.0.mpg")
    install_dir = install_mpg(mpg)
    assert install_dir == installed_package_dir("greet", "0.1.0")
    assert (install_dir / "src" / "greet.magic").is_file()


def test_resolve_and_lockfile(mago_home, tmp_path):
    greet = _write_greet_lib(tmp_path)
    mpg = pack_mpg(greet, tmp_path / "greet-lib-0.1.0.mpg")
    install_mpg(mpg)

    demo = _write_demo_app(tmp_path)
    resolved = resolve_project(demo, write_lock=True)
    lock_path = demo / "mago.lock"
    assert lock_path.is_file()
    lock = load_lock(lock_path)
    assert "greet" in lock.packages
    assert lock.packages["greet"].version == "0.1.0"
    assert resolved.search_paths
    assert "greet" in resolved.package_map


def test_compile_with_installed_dependency(mago_home, tmp_path):
    greet = _write_greet_lib(tmp_path)
    install_mpg(pack_mpg(greet, tmp_path / "greet-lib-0.1.0.mpg"))
    demo = _write_demo_app(tmp_path)
    resolved = resolve_project(demo, write_lock=True)
    entry = resolved.manifest.entry_path(demo)
    ir_text = compile_file(
        entry,
        project_root=demo,
        search_paths=resolved.search_paths,
        package_map=resolved.package_map,
    )
    assert "greet__hello" in ir_text
    assert run_jit(ir_text, "main") == 42


def test_path_dependency(mago_home, tmp_path):
    greet = _write_greet_lib(tmp_path)
    demo = _write_demo_app(tmp_path, dep_path=Path("../greet-lib"))
    resolved = resolve_project(demo, write_lock=True)
    entry = resolved.manifest.entry_path(demo)
    ir_text = compile_file(
        entry,
        project_root=demo,
        search_paths=resolved.search_paths,
        package_map=resolved.package_map,
    )
    assert run_jit(ir_text, "main") == 42


def test_package_submodule_namespace(mago_home, tmp_path):
    lib = tmp_path / "lib"
    src = lib / "src"
    src.mkdir(parents=True)
    save_manifest(default_manifest("mylib"), lib / MANIFEST_FILENAME)
    (src / "mylib.magic").write_text("def entry() -> int:\n    return 0\n", encoding="utf-8")
    (src / "util.magic").write_text("def bump(x: int) -> int:\n    return x + 1\n", encoding="utf-8")

    app = tmp_path / "app"
    app_src = app / "src"
    app_src.mkdir(parents=True)
    manifest = default_manifest("app")
    manifest.entry = "src/main.magic"
    manifest.add_dependency("mylib", path=Path("../lib"))
    save_manifest(manifest, app / MANIFEST_FILENAME)
    (app_src / "main.magic").write_text(
        "import mylib__util\n\n"
        "def main():\n"
        "    return mylib__util.bump(5)\n",
        encoding="utf-8",
    )

    resolved = resolve_project(app, write_lock=True)
    entry = resolved.manifest.entry_path(app)
    ir_text = compile_file(
        entry,
        project_root=app,
        search_paths=resolved.search_paths,
        package_map=resolved.package_map,
    )
    assert "mylib__util__bump" in ir_text
    assert run_jit(ir_text, "main") == 6


def test_local_module_wins_over_dependency_name(mago_home, tmp_path):
    greet = _write_greet_lib(tmp_path)
    demo = _write_demo_app(tmp_path, dep_path=Path("../greet-lib"))
    (demo / "src" / "greet.magic").write_text(
        "def hello() -> int:\n    return 7\n",
        encoding="utf-8",
    )
    resolved = resolve_project(demo, write_lock=True)
    entry = resolved.manifest.entry_path(demo)
    ir_text = compile_file(
        entry,
        project_root=demo,
        search_paths=resolved.search_paths,
        package_map=resolved.package_map,
    )
    assert run_jit(ir_text, "main") == 7


def test_circular_import_detection(tmp_path):
    a = tmp_path / "a.magic"
    b = tmp_path / "b.magic"
    a.write_text("import b\n\ndef main():\n    return 0\n", encoding="utf-8")
    b.write_text("import a\n\ndef helper() -> int:\n    return 1\n", encoding="utf-8")
    with pytest.raises(MagicCompileError, match="circular import"):
        compile_file(a)


def test_mago_cli_init(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert mago_main(["init", "hello"]) == 0
    assert (tmp_path / MANIFEST_FILENAME).is_file()
    assert (tmp_path / "src" / "hello.magic").is_file()


def test_mago_cli_e2e(mago_home, tmp_path, monkeypatch):
    greet = _write_greet_lib(tmp_path)
    demo = _write_demo_app(tmp_path)

    monkeypatch.chdir(greet)
    assert mago_main(["publish", "-o", str(tmp_path / "greet.mpg")]) == 0
    assert mago_main(["install", str(tmp_path / "greet.mpg")]) == 0

    monkeypatch.chdir(demo)
    assert mago_main(["install"]) == 0
    assert (demo / "mago.lock").is_file()
    assert mago_main(["run"]) == 42


def test_load_or_resolve_prefers_lock(mago_home, tmp_path):
    greet = _write_greet_lib(tmp_path)
    install_mpg(pack_mpg(greet, tmp_path / "greet.mpg"))
    demo = _write_demo_app(tmp_path)
    resolve_project(demo, write_lock=True)
    lock_mtime = (demo / "mago.lock").stat().st_mtime
    resolved = load_or_resolve_project(demo)
    assert resolved.lock.packages["greet"].path.exists()
    assert (demo / "mago.lock").stat().st_mtime == lock_mtime


def test_examples_tree_e2e(mago_home, tmp_path, monkeypatch):
    examples = tmp_path / "examples"
    shutil.copytree(EXAMPLES, examples, ignore=shutil.ignore_patterns(".magic-cache"))
    greet = examples / "greet-lib"
    demo = examples / "demo-app"

    monkeypatch.chdir(greet)
    out_mpg = tmp_path / "greet-lib-0.1.0.mpg"
    assert mago_main(["publish", "-o", str(out_mpg)]) == 0
    assert mago_main(["install", str(out_mpg)]) == 0

    monkeypatch.chdir(demo)
    assert mago_main(["install"]) == 0
    assert mago_main(["run"]) == 42


# --- semver (P4-2 step 1) ---


def test_parse_version_components():
    v = parse_version("1.2.3-rc.1+build.7")
    assert (v.major, v.minor, v.patch) == (1, 2, 3)
    assert v.prerelease == ("rc", 1)
    assert v.build == "build.7"
    assert v.is_prerelease


def test_parse_version_tolerates_short_forms():
    assert (parse_version("1").major, parse_version("1").minor) == (1, 0)
    assert parse_version("1.2").patch == 0


def test_parse_version_rejects_garbage():
    for bad in ("", "abc", "1.2.3.4", "v1.2.3", "-1.0.0"):
        with pytest.raises(MagoVersionError):
            parse_version(bad)


def test_compare_follows_semver_precedence():
    assert compare("1.0.0", "1.0.1") == -1
    assert compare("1.10.0", "1.9.0") == 1
    assert compare("1.0.0+a", "1.0.0+b") == 0  # build metadata is ignored
    # A prerelease sorts below its release, and numeric ids below alphanumeric.
    assert compare("1.0.0-alpha", "1.0.0") == -1
    assert compare("1.0.0-alpha.1", "1.0.0-alpha.beta") == -1
    assert compare("1.0.0-alpha", "1.0.0-alpha.1") == -1


def test_caret_range():
    assert satisfies("^1.2.3", "1.2.3")
    assert satisfies("^1.2.3", "1.9.9")
    assert not satisfies("^1.2.3", "2.0.0")
    assert not satisfies("^1.2.3", "1.2.2")
    # Below 1.0.0 the first non-zero component is the breaking one.
    assert satisfies("^0.2.3", "0.2.9")
    assert not satisfies("^0.2.3", "0.3.0")
    assert satisfies("^0.0.3", "0.0.3")
    assert not satisfies("^0.0.3", "0.0.4")


def test_tilde_range():
    assert satisfies("~1.2.3", "1.2.9")
    assert not satisfies("~1.2.3", "1.3.0")
    assert satisfies("~1.2", "1.2.9")
    assert not satisfies("~1.2", "1.3.0")
    assert satisfies("~1", "1.9.0")
    assert not satisfies("~1", "2.0.0")


def test_comparator_and_wildcard_ranges():
    assert satisfies(">=1.0.0", "2.5.0")
    assert not satisfies(">=1.0.0", "0.9.0")
    assert satisfies("<2.0.0", "1.9.9")
    assert satisfies("*", "9.9.9")
    assert satisfies(">=1.0.0, <2.0.0", "1.5.0")
    assert not satisfies(">=1.0.0, <2.0.0", "2.0.0")


def test_bare_version_is_exact():
    assert satisfies("1.2.3", "1.2.3")
    assert not satisfies("1.2.3", "1.2.4")


def test_max_satisfying_prefers_stable_and_skips_junk():
    versions = ["1.0.0", "1.2.0", "2.0.0-rc.1", "not-a-version"]
    # A prerelease never wins by default, and an unparseable cache entry is
    # skipped rather than breaking resolution for the whole package.
    assert max_satisfying(versions, ["*"]) == "1.2.0"
    assert max_satisfying(versions, ["^1.0.0"]) == "1.2.0"
    # Semver puts 2.0.0-rc.1 *below* 2.0.0, so >=2.0.0 must exclude it.
    assert max_satisfying(versions, [">=2.0.0"]) is None
    assert max_satisfying(versions, [">=2.0.0-rc.1"]) == "2.0.0-rc.1"
    assert max_satisfying(versions, [">=3.0.0"]) is None


# --- version-range resolution against the package cache (P4-2 step 1) ---


def _write_versioned_lib(root: Path, name: str, version: str, value: int) -> Path:
    project = root / f"{name}-{version}-src"
    src = project / "src"
    src.mkdir(parents=True)
    save_manifest(default_manifest(name, version=version), project / MANIFEST_FILENAME)
    (src / f"{name}.magic").write_text(
        f"def value() -> int:\n    return {value}\n",
        encoding="utf-8",
    )
    return project


def test_range_dependency_picks_highest_installed(mago_home, tmp_path):
    for version, value in (("0.1.0", 1), ("0.1.5", 5), ("0.2.0", 20)):
        lib = _write_versioned_lib(tmp_path, "ranged", version, value)
        install_mpg(pack_mpg(lib, tmp_path / f"ranged-{version}.mpg"))

    app = tmp_path / "app"
    (app / "src").mkdir(parents=True)
    manifest = default_manifest("app")
    manifest.entry = "src/main.magic"
    manifest.add_dependency("ranged", version="^0.1.0")
    save_manifest(manifest, app / MANIFEST_FILENAME)
    (app / "src" / "main.magic").write_text(
        "import ranged\n\ndef main():\n    return ranged.value()\n",
        encoding="utf-8",
    )

    resolved = resolve_project(app, write_lock=True)
    # ^0.1.0 must take 0.1.5 and must not cross the 0.2.0 boundary.
    assert resolved.lock.packages["ranged"].version == "0.1.5"
    ir_text = compile_file(
        resolved.manifest.entry_path(app),
        project_root=app,
        search_paths=resolved.search_paths,
        package_map=resolved.package_map,
    )
    assert run_jit(ir_text, "main") == 5


def test_missing_version_range_reports_what_is_installed(mago_home, tmp_path):
    lib = _write_versioned_lib(tmp_path, "solo", "0.1.0", 1)
    install_mpg(pack_mpg(lib, tmp_path / "solo-0.1.0.mpg"))

    app = tmp_path / "app"
    (app / "src").mkdir(parents=True)
    manifest = default_manifest("app")
    manifest.entry = "src/main.magic"
    manifest.add_dependency("solo", version=">=2.0.0")
    save_manifest(manifest, app / MANIFEST_FILENAME)
    (app / "src" / "main.magic").write_text("def main():\n    return 0\n", encoding="utf-8")

    with pytest.raises(MissingPackageError) as exc_info:
        resolve_project(app)
    message = str(exc_info.value)
    assert "solo" in message and ">=2.0.0" in message
    assert "0.1.0" in message  # tells the user what *is* available


# --- transitive resolution and namespacing (P4-2 steps 2 & 4) ---


def _write_package(
    root: Path,
    name: str,
    version: str,
    *,
    modules: dict[str, str],
    dependencies: dict[str, str] | None = None,
) -> Path:
    project = root / f"{name}-{version}-src"
    src = project / "src"
    src.mkdir(parents=True)
    manifest = default_manifest(name, version=version)
    for dep_name, dep_spec in (dependencies or {}).items():
        manifest.add_dependency(dep_name, version=dep_spec)
    save_manifest(manifest, project / MANIFEST_FILENAME)
    for module_name, body in modules.items():
        (src / f"{module_name}.magic").write_text(body, encoding="utf-8")
    return project


def _install(tmp_path: Path, project: Path, name: str, version: str) -> None:
    install_mpg(pack_mpg(project, tmp_path / f"{name}-{version}.mpg"))


def _build_three_level_chain(tmp_path: Path) -> Path:
    """app -> mid -> leaf, where leaf and other both own a `helper` submodule.

    `leaf` is reachable only through `mid`, so it exercises transitive
    resolution. The duplicated `helper` submodule name is the point: symbol
    mangling in `magic.modules` prefixes a module by its *package* only when the
    module's path falls under a `package_map` entry, so if the transitive `leaf`
    never reaches the map, both `helper.magic` files mangle to `helper__base`
    and silently collide instead of erroring.

    Both packages are internally modular -- their entry module consumes their own
    submodule -- which is the case that only works once `merge()` propagates a
    dependency's own imports. They use the two available spellings on purpose:
    `leaf` takes the bare `import helper`, `other` takes the fully namespaced
    `import other__helper`.
    """
    leaf = _write_package(
        tmp_path,
        "leaf",
        "1.0.0",
        modules={
            "leaf": "import helper\n\ndef value() -> int:\n    return helper.base() + 2\n",
            "helper": "def base() -> int:\n    return 40\n",
        },
    )
    _install(tmp_path, leaf, "leaf", "1.0.0")

    other = _write_package(
        tmp_path,
        "other",
        "1.0.0",
        modules={
            "other": "import other__helper\n\ndef value() -> int:\n    return other__helper.base()\n",
            "helper": "def base() -> int:\n    return 1000\n",
        },
    )
    _install(tmp_path, other, "other", "1.0.0")

    mid = _write_package(
        tmp_path,
        "mid",
        "1.0.0",
        modules={"mid": "def value() -> int:\n    return 0\n"},
        dependencies={"leaf": "^1.0.0"},
    )
    _install(tmp_path, mid, "mid", "1.0.0")

    app = tmp_path / "app"
    (app / "src").mkdir(parents=True)
    manifest = default_manifest("app")
    manifest.entry = "src/main.magic"
    manifest.add_dependency("mid", version="^1.0.0")
    manifest.add_dependency("other", version="^1.0.0")
    save_manifest(manifest, app / MANIFEST_FILENAME)
    # The app names no submodule: each package encapsulates its own internals.
    (app / "src" / "main.magic").write_text(
        "import mid\nimport other\nimport leaf\n\n"
        "def main():\n"
        "    return leaf.value() + other.value()\n",
        encoding="utf-8",
    )
    return app


def test_transitive_dependency_enters_lock_and_package_map(mago_home, tmp_path):
    app = _build_three_level_chain(tmp_path)
    resolved = resolve_project(app, write_lock=True)

    # `leaf` is nobody's direct dependency, yet it must be resolved and mapped.
    assert set(resolved.lock.packages) == {"mid", "other", "leaf"}
    assert resolved.lock.packages["leaf"].version == "1.0.0"
    assert "leaf" in resolved.package_map
    assert resolved.package_map["leaf"].is_dir()

    # Dependencies come before dependents, so the lock doubles as a build order.
    order = resolved.lock.ordered_names()
    assert order.index("leaf") < order.index("mid")
    assert resolved.lock.packages["mid"].depends_on == ["leaf"]
    assert resolved.lock.packages["leaf"].depends_on == []


def test_transitive_leaf_symbols_are_namespaced(mago_home, tmp_path):
    app = _build_three_level_chain(tmp_path)
    resolved = resolve_project(app, write_lock=True)
    ir_text = compile_file(
        resolved.manifest.entry_path(app),
        project_root=app,
        search_paths=resolved.search_paths,
        package_map=resolved.package_map,
    )

    # The transitive leaf's submodule must be prefixed by its *package*, not by
    # its bare module name, or it collides with `other`'s `helper`.
    assert "leaf__helper__base" in ir_text
    assert "other__helper__base" in ir_text
    assert "leaf__value" in ir_text
    # The bare, collision-prone name must not appear as a definition.
    assert 'define i32 @"helper__base"' not in ir_text
    assert "define i32 @helper__base" not in ir_text

    # leaf.value() == 40 + 2, other.value() == 1000, both via their own submodule
    assert run_jit(ir_text, "main") == 1042


def test_package_can_import_its_own_submodule(mago_home, tmp_path):
    """A published package has to be able to be internally modular.

    `merge()` flattens every module into one program, so a dependency's own
    `import` statements have to be carried over and repointed at the mangled
    logical module name. Without that, only the entry module can use `mod.f()`.
    """
    lib = _write_package(
        tmp_path,
        "shapes",
        "1.0.0",
        modules={
            "shapes": "import area\n\ndef square(n: int) -> int:\n    return area.of(n, n)\n",
            "area": "def of(w: int, h: int) -> int:\n    return w * h\n",
        },
    )
    _install(tmp_path, lib, "shapes", "1.0.0")

    app = _write_package(
        tmp_path,
        "app",
        "0.1.0",
        modules={"main": "import shapes\n\ndef main():\n    return shapes.square(6)\n"},
        dependencies={"shapes": "^1.0.0"},
    )
    manifest = load_manifest(app / MANIFEST_FILENAME)
    manifest.entry = "src/main.magic"
    save_manifest(manifest, app / MANIFEST_FILENAME)

    resolved = resolve_project(app, write_lock=True)
    ir_text = compile_file(
        resolved.manifest.entry_path(app),
        project_root=app,
        search_paths=resolved.search_paths,
        package_map=resolved.package_map,
    )
    assert "shapes__area__of" in ir_text
    assert run_jit(ir_text, "main") == 36


def test_nested_plain_modules_can_import_each_other(tmp_path):
    """The same defect outside packages: only the entry module could use mod.f()."""
    (tmp_path / "lib_b.magic").write_text("def helper() -> int:\n    return 7\n", encoding="utf-8")
    (tmp_path / "lib_a.magic").write_text(
        "import lib_b\n\ndef wrapped() -> int:\n    return lib_b.helper() + 1\n",
        encoding="utf-8",
    )
    entry = tmp_path / "main.magic"
    entry.write_text("import lib_a\n\ndef main():\n    return lib_a.wrapped()\n", encoding="utf-8")

    ir_text = compile_file(entry)
    assert run_jit(ir_text, "main") == 8


def test_dependency_from_import_is_propagated(tmp_path):
    """`from x import y` inside a non-entry module must bind too."""
    (tmp_path / "nums.magic").write_text("def double(n: int) -> int:\n    return n * 2\n", encoding="utf-8")
    (tmp_path / "mid.magic").write_text(
        "from nums import double\n\ndef run(n: int) -> int:\n    return double(n) + 1\n",
        encoding="utf-8",
    )
    entry = tmp_path / "main.magic"
    entry.write_text("import mid\n\ndef main():\n    return mid.run(5)\n", encoding="utf-8")

    ir_text = compile_file(entry)
    assert run_jit(ir_text, "main") == 11


def test_shared_alias_across_packages_is_reported_not_mis_bound(mago_home, tmp_path):
    """Known limit of a single flat import namespace, surfaced as a diagnostic.

    Two packages that each do a bare `import util` want the same local alias to
    mean two different logical modules. The merged program has one import
    namespace, so that cannot be represented; the previous behaviour bound both
    to whichever module merged first. Per-module import scopes would be needed to
    accept this, so for now it must at least be an explicit error naming the fix.
    """
    for name, value in (("alpha", 3), ("beta", 5)):
        package = _write_package(
            tmp_path,
            name,
            "1.0.0",
            modules={
                name: "import util\n\ndef value() -> int:\n    return util.base()\n",
                "util": f"def base() -> int:\n    return {value}\n",
            },
        )
        _install(tmp_path, package, name, "1.0.0")

    app = _write_package(
        tmp_path,
        "app",
        "0.1.0",
        modules={"main": "import alpha\nimport beta\n\ndef main():\n    return alpha.value()\n"},
        dependencies={"alpha": "^1.0.0", "beta": "^1.0.0"},
    )
    manifest = load_manifest(app / MANIFEST_FILENAME)
    manifest.entry = "src/main.magic"
    save_manifest(manifest, app / MANIFEST_FILENAME)

    resolved = resolve_project(app, write_lock=True)
    with pytest.raises(MagicCompileError, match=r"module alias `util` is ambiguous"):
        compile_file(
            resolved.manifest.entry_path(app),
            project_root=app,
            search_paths=resolved.search_paths,
            package_map=resolved.package_map,
        )


def test_namespaced_spelling_avoids_the_shared_alias_limit(mago_home, tmp_path):
    """The documented workaround for the case above: name the submodule fully."""
    for name, value in (("alpha", 3), ("beta", 5)):
        package = _write_package(
            tmp_path,
            name,
            "1.0.0",
            modules={
                name: (
                    f"import {name}__util\n\n"
                    f"def value() -> int:\n    return {name}__util.base()\n"
                ),
                "util": f"def base() -> int:\n    return {value}\n",
            },
        )
        _install(tmp_path, package, name, "1.0.0")

    app = _write_package(
        tmp_path,
        "app",
        "0.1.0",
        modules={
            "main": "import alpha\nimport beta\n\ndef main():\n    return alpha.value() + beta.value()\n"
        },
        dependencies={"alpha": "^1.0.0", "beta": "^1.0.0"},
    )
    manifest = load_manifest(app / MANIFEST_FILENAME)
    manifest.entry = "src/main.magic"
    save_manifest(manifest, app / MANIFEST_FILENAME)

    resolved = resolve_project(app, write_lock=True)
    ir_text = compile_file(
        resolved.manifest.entry_path(app),
        project_root=app,
        search_paths=resolved.search_paths,
        package_map=resolved.package_map,
    )
    assert "alpha__util__base" in ir_text
    assert "beta__util__base" in ir_text
    assert run_jit(ir_text, "main") == 8


def test_dropping_transitive_package_from_map_breaks_the_build(mago_home, tmp_path):
    """Negative control: resolution stopping at direct dependencies is not silent.

    With `leaf` absent from both `package_map` and `search_paths` -- exactly what
    a non-transitive resolver produces -- the namespaced import fails outright.
    """
    app = _build_three_level_chain(tmp_path)
    resolved = resolve_project(app, write_lock=True)
    assert "leaf" in resolved.package_map
    direct_only = {
        name: path for name, path in resolved.dependency_roots.items() if name != "leaf"
    }

    with pytest.raises(MagicCompileError, match=r"module not found: leaf\b"):
        compile_file(
            resolved.manifest.entry_path(app),
            project_root=app,
            search_paths=collect_dependency_search_paths(direct_only),
            package_map=collect_package_map(direct_only),
        )


def test_search_paths_without_package_map_collide_on_submodule_names(mago_home, tmp_path):
    """The failure mode that motivates step 4 of the plan.

    Adding a transitive package to `search_paths` alone makes its modules
    resolvable but *unprefixed*: `leaf/src/helper.magic` mangles to
    `helper__base` rather than `leaf__helper__base`, so it occupies the same
    symbol as `other/src/helper.magic`. That is a silent collision, not an error,
    which is why every transitive package has to reach `package_map`.
    """
    _build_three_level_chain(tmp_path)
    leaf_src = installed_package_dir("leaf", "1.0.0") / "src"
    other_src = installed_package_dir("other", "1.0.0") / "src"

    app = tmp_path / "collide"
    (app / "src").mkdir(parents=True)
    entry = app / "src" / "main.magic"
    entry.write_text(
        "import helper\n\ndef main():\n    return helper.base()\n",
        encoding="utf-8",
    )

    # leaf first: its helper wins and is emitted under the bare, shared name.
    ir_text = compile_file(entry, project_root=app, search_paths=[leaf_src, other_src], package_map={})
    assert "helper__base" in ir_text
    assert "leaf__helper__base" not in ir_text
    assert run_jit(ir_text, "main") == 40

    # other first: the *same* symbol now silently means something else. Nothing
    # errors -- the build just quietly changes meaning with search path order.
    ir_text = compile_file(entry, project_root=app, search_paths=[other_src, leaf_src], package_map={})
    assert "helper__base" in ir_text
    assert run_jit(ir_text, "main") == 1000

    # With package_map, the namespaced spelling addresses each package's helper
    # unambiguously and both can coexist in one program.
    namespaced = app / "src" / "namespaced.magic"
    namespaced.write_text(
        "import leaf__helper\nimport other__helper\n\n"
        "def main():\n"
        "    return leaf__helper.base() + other__helper.base()\n",
        encoding="utf-8",
    )
    ir_text = compile_file(
        namespaced,
        project_root=app,
        search_paths=[leaf_src, other_src],
        package_map={"leaf": leaf_src, "other": other_src},
    )
    assert "leaf__helper__base" in ir_text
    assert "other__helper__base" in ir_text
    assert run_jit(ir_text, "main") == 1040


def test_transitive_chain_runs_through_mago_cli(mago_home, tmp_path, monkeypatch):
    app = _build_three_level_chain(tmp_path)
    monkeypatch.chdir(app)
    assert mago_main(["install", "--offline"]) == 0
    lock = load_lock(app / "mago.lock")
    assert set(lock.packages) == {"mid", "other", "leaf"}
    assert mago_main(["run"]) == 1042


def test_conflicting_version_requirements_are_reported(mago_home, tmp_path):
    leaf_v1 = _write_package(tmp_path, "clash", "1.0.0", modules={"clash": "def v() -> int:\n    return 1\n"})
    _install(tmp_path, leaf_v1, "clash", "1.0.0")
    leaf_v2 = _write_package(tmp_path, "clash", "2.0.0", modules={"clash": "def v() -> int:\n    return 2\n"})
    _install(tmp_path, leaf_v2, "clash", "2.0.0")

    mid = _write_package(
        tmp_path,
        "needs-two",
        "1.0.0",
        modules={"needs-two": "def v() -> int:\n    return 0\n"},
        dependencies={"clash": "^2.0.0"},
    )
    _install(tmp_path, mid, "needs-two", "1.0.0")

    app = tmp_path / "app"
    (app / "src").mkdir(parents=True)
    manifest = default_manifest("app")
    manifest.entry = "src/main.magic"
    manifest.add_dependency("clash", version="^1.0.0")
    manifest.add_dependency("needs-two", version="^1.0.0")
    save_manifest(manifest, app / MANIFEST_FILENAME)
    (app / "src" / "main.magic").write_text("def main():\n    return 0\n", encoding="utf-8")

    with pytest.raises(DependencyConflictError) as exc_info:
        resolve_project(app)
    message = str(exc_info.value)
    assert "clash" in message
    assert "^1.0.0" in message and "^2.0.0" in message
    # The error must name who wants what, not just that something failed.
    assert "app" in message and "needs-two" in message


def test_circular_package_dependency_is_detected(mago_home, tmp_path):
    # Install two packages that depend on each other by version.
    for name, other in (("ping", "pong"), ("pong", "ping")):
        project = _write_package(
            tmp_path,
            name,
            "1.0.0",
            modules={name: "def v() -> int:\n    return 0\n"},
            dependencies={other: "^1.0.0"},
        )
        _install(tmp_path, project, name, "1.0.0")

    app = tmp_path / "app"
    (app / "src").mkdir(parents=True)
    manifest = default_manifest("app")
    manifest.entry = "src/main.magic"
    manifest.add_dependency("ping", version="^1.0.0")
    save_manifest(manifest, app / MANIFEST_FILENAME)
    (app / "src" / "main.magic").write_text("def main():\n    return 0\n", encoding="utf-8")

    with pytest.raises(MagicCompileError, match="circular package dependency"):
        resolve_project(app)


# --- lockfile v2 (P4-2 step 3) ---


def test_lock_v2_roundtrip(tmp_path):
    lock = MagoLock()
    assert lock.version == 2
    lock.packages["leaf"] = LockedPackage(
        name="leaf",
        version="1.0.0",
        path=tmp_path / "leaf",
        source="registry",
        depends_on=[],
        checksum="ab" * 32,
        url="https://example.invalid/leaf-1.0.0.mpg",
        requirements=["^1.0.0"],
    )
    lock.packages["mid"] = LockedPackage(
        name="mid",
        version="2.0.0",
        path=tmp_path / "mid",
        source="installed",
        depends_on=["leaf"],
    )
    path = tmp_path / "mago.lock"
    save_lock(lock, path)

    loaded = load_lock(path)
    assert loaded.version == 2
    assert not loaded.is_legacy
    assert loaded.packages["leaf"].checksum == "ab" * 32
    assert loaded.packages["leaf"].url == "https://example.invalid/leaf-1.0.0.mpg"
    assert loaded.packages["leaf"].requirements == ["^1.0.0"]
    assert loaded.packages["mid"].depends_on == ["leaf"]
    # Insertion order is the recorded build order.
    assert loaded.ordered_names() == ["leaf", "mid"]


def test_lock_v1_is_still_readable(tmp_path):
    path = tmp_path / "mago.lock"
    path.write_text(
        "version = 1\n"
        "\n"
        "[packages.greet]\n"
        'version = "0.1.0"\n'
        f'path = "{(tmp_path / "greet").as_posix()}"\n'
        'source = "installed"\n',
        encoding="utf-8",
    )
    lock = load_lock(path)
    assert lock.version == 1
    assert lock.is_legacy
    assert lock.packages["greet"].version == "0.1.0"
    assert lock.packages["greet"].depends_on == []
    assert lock.packages["greet"].checksum is None


def test_lock_v1_is_upgraded_on_load_or_resolve(mago_home, tmp_path):
    """A v1 lock only listed direct deps, so it must not be trusted verbatim."""
    app = _build_three_level_chain(tmp_path)
    lock_path = app / "mago.lock"
    lock_path.write_text(
        "version = 1\n"
        "\n"
        "[packages.mid]\n"
        'version = "1.0.0"\n'
        f'path = "{installed_package_dir("mid", "1.0.0").as_posix()}"\n'
        'source = "installed"\n',
        encoding="utf-8",
    )
    resolved = load_or_resolve_project(app)
    assert resolved.lock.version == 2
    assert "leaf" in resolved.lock.packages
    assert load_lock(lock_path).version == 2


def test_unknown_lock_version_is_rejected(tmp_path):
    path = tmp_path / "mago.lock"
    path.write_text("version = 99\n", encoding="utf-8")
    with pytest.raises(MagicCompileError, match="unsupported mago.lock version 99"):
        load_lock(path)


# --- .mpg checksums (P4-2 step 5) ---


def test_mpg_archive_records_and_verifies_checksums(tmp_path):
    project = _write_greet_lib(tmp_path)
    mpg = pack_mpg(project, tmp_path / "greet.mpg")

    with zipfile.ZipFile(mpg) as archive:
        assert CHECKSUM_MEMBER in archive.namelist()
        listing = archive.read(CHECKSUM_MEMBER).decode("utf-8")
    assert "src/greet.magic" in listing

    # An intact archive still unpacks.
    unpack_mpg(mpg, tmp_path / "ok")

    # Tampering with a member is detected instead of silently installed.
    tampered = tmp_path / "tampered.mpg"
    with zipfile.ZipFile(mpg) as src, zipfile.ZipFile(tampered, "w") as dst:
        for info in src.infolist():
            payload = src.read(info.filename)
            if info.filename == "src/greet.magic":
                payload = b"def hello() -> int:\n    return 666\n"
            dst.writestr(info.filename, payload)

    with pytest.raises(MagicCompileError, match="checksum mismatch"):
        unpack_mpg(tampered, tmp_path / "bad")


def test_mpg_rejects_path_traversal(tmp_path):
    project = _write_greet_lib(tmp_path)
    mpg = pack_mpg(project, tmp_path / "greet.mpg")
    evil = tmp_path / "evil.mpg"
    with zipfile.ZipFile(mpg) as src, zipfile.ZipFile(evil, "w") as dst:
        for info in src.infolist():
            dst.writestr(info.filename, src.read(info.filename))
        dst.writestr("../escaped.magic", "def x() -> int:\n    return 0\n")

    with pytest.raises(MagicCompileError, match="unsafe path"):
        unpack_mpg(evil, tmp_path / "out")


# --- registry wired into `mago install` (P4-2 step 5) ---


def _publish_to_local_registry(tmp_path: Path, registry: Path, project: Path, name: str, version: str) -> None:
    """Pack a package and add it to a file:// registry index."""
    archive = registry / f"{name}-{version}.mpg"
    pack_mpg(project, archive)
    index_path = registry / f"{name}.json"
    index = (
        json.loads(index_path.read_text(encoding="utf-8"))
        if index_path.is_file()
        else {"name": name, "versions": []}
    )
    index["versions"].append(
        {"version": version, "url": archive.name, "sha256": sha256_file(archive)}
    )
    index_path.write_text(json.dumps(index), encoding="utf-8")


def test_mago_install_fetches_from_registry(mago_home, tmp_path, monkeypatch):
    registry = tmp_path / "registry"
    registry.mkdir()
    leaf = _write_package(
        tmp_path, "rleaf", "1.0.0", modules={"rleaf": "def value() -> int:\n    return 11\n"}
    )
    _publish_to_local_registry(tmp_path, registry, leaf, "rleaf", "1.0.0")
    mid = _write_package(
        tmp_path,
        "rmid",
        "1.0.0",
        modules={"rmid": "def value() -> int:\n    return 31\n"},
        dependencies={"rleaf": "^1.0.0"},
    )
    _publish_to_local_registry(tmp_path, registry, mid, "rmid", "1.0.0")

    app = tmp_path / "app"
    (app / "src").mkdir(parents=True)
    manifest = default_manifest("app")
    manifest.entry = "src/main.magic"
    manifest.add_dependency("rmid", version="^1.0.0")
    save_manifest(manifest, app / MANIFEST_FILENAME)
    (app / "src" / "main.magic").write_text(
        "import rmid\nimport rleaf\n\ndef main():\n    return rmid.value() + rleaf.value()\n",
        encoding="utf-8",
    )

    # Nothing is installed yet, so this only works if install actually fetches --
    # including the transitive rleaf, which the app never names.
    monkeypatch.chdir(app)
    monkeypatch.setenv(REGISTRY_ENV_VAR, registry.as_uri() + "/")
    assert mago_main(["install"]) == 0

    lock = load_lock(app / "mago.lock")
    assert set(lock.packages) == {"rmid", "rleaf"}
    assert lock.packages["rleaf"].source == "registry"
    # Provenance is recorded so a later install can detect tampering.
    assert lock.packages["rleaf"].checksum
    assert lock.packages["rleaf"].url.endswith("rleaf-1.0.0.mpg")
    assert mago_main(["run"]) == 42


def test_mago_install_offline_refuses_to_fetch(mago_home, tmp_path, monkeypatch):
    registry = tmp_path / "registry"
    registry.mkdir()
    leaf = _write_package(
        tmp_path, "oleaf", "1.0.0", modules={"oleaf": "def value() -> int:\n    return 1\n"}
    )
    _publish_to_local_registry(tmp_path, registry, leaf, "oleaf", "1.0.0")

    app = tmp_path / "app"
    (app / "src").mkdir(parents=True)
    manifest = default_manifest("app")
    manifest.entry = "src/main.magic"
    manifest.add_dependency("oleaf", version="^1.0.0")
    save_manifest(manifest, app / MANIFEST_FILENAME)
    (app / "src" / "main.magic").write_text("def main():\n    return 0\n", encoding="utf-8")

    monkeypatch.chdir(app)
    monkeypatch.setenv(REGISTRY_ENV_VAR, registry.as_uri() + "/")
    assert mago_main(["install", "--offline"]) == 1
    assert not (app / "mago.lock").is_file()


def test_resolution_never_contacts_the_registry(mago_home, tmp_path, monkeypatch):
    """Resolution must stay offline so the network cannot influence selection."""
    import magic.mago.registry as registry_module

    def _explode(*args, **kwargs):
        raise AssertionError("resolve_project must not contact the registry")

    monkeypatch.setattr(registry_module, "fetch_package_index", _explode)
    monkeypatch.setenv(REGISTRY_ENV_VAR, "https://should-not-be-used.invalid/")

    greet = _write_greet_lib(tmp_path)
    install_mpg(pack_mpg(greet, tmp_path / "greet.mpg"))
    demo = _write_demo_app(tmp_path)
    resolved = resolve_project(demo, write_lock=True)
    assert resolved.lock.packages["greet"].version == "0.1.0"


def test_registry_config_precedence_and_manifest_roundtrip(tmp_path, monkeypatch):
    from magic.mago.registry import DEFAULT_REGISTRY_URL, registry_base_url

    monkeypatch.delenv(REGISTRY_ENV_VAR, raising=False)
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: home)
    project = _write_greet_lib(tmp_path)
    manifest_path = project / MANIFEST_FILENAME
    assert registry_base_url(project_root=project) == DEFAULT_REGISTRY_URL
    config = home / ".mago" / "config.toml"
    config.parent.mkdir(parents=True)
    config.write_text('[registry]\nurl = "https://user.invalid"\n', encoding="utf-8")
    assert registry_base_url(project_root=project) == "https://user.invalid"
    with manifest_path.open("a", encoding="utf-8") as handle:
        handle.write('\n[registry]\nurl = "https://project.invalid"\n')
    monkeypatch.chdir(project)
    assert mago_main(["add", "greet-lib", "1.0.0"]) == 0
    assert registry_base_url(project_root=project) == "https://project.invalid"
    monkeypatch.setenv(REGISTRY_ENV_VAR, " https://env.invalid ")
    assert registry_base_url(project_root=project) == "https://env.invalid"
    assert registry_base_url("https://cli.invalid", project_root=project) == "https://cli.invalid"


def test_registry_search_and_info_from_nested_project(tmp_path, monkeypatch, capsys):
    from io import BytesIO
    from magic.mago import registry

    base = "https://project.invalid/v1"
    documents = {
        f"{base}/packages.json": {"packages": [
            {"name": "unrelated"},
            {"name": "greet", "description": "A useful greeting"},
        ]},
        f"{base}/greet.json": {
            "name": "greet",
            "versions": [{"version": "1.0.0", "url": "greet.mpg", "sha256": "aa" * 32}],
        },
    }

    def open_index(url, **_kwargs):
        return BytesIO(json.dumps(documents[url]).encode())

    monkeypatch.setattr(registry, "urlopen", open_index)
    monkeypatch.delenv(REGISTRY_ENV_VAR, raising=False)
    project = _write_greet_lib(tmp_path)
    with (project / MANIFEST_FILENAME).open("a", encoding="utf-8") as handle:
        handle.write(f'\n[registry]\nurl = "{base}"\n')
    monkeypatch.chdir(project / "src")
    assert mago_main(["search", "GREETING"]) == 0
    assert capsys.readouterr().out == "greet — A useful greeting\n"
    assert mago_main(["info", "greet"]) == 0
    assert "1.0.0" in capsys.readouterr().out


def test_registry_offline_queries_and_dry_run(tmp_path, monkeypatch, capsys):
    from urllib.error import URLError
    from magic.mago import registry

    calls = []

    def unavailable(request, **_kwargs):
        calls.append(request)
        raise URLError("network unavailable")

    monkeypatch.setattr(registry, "urlopen", unavailable)
    project = _write_greet_lib(tmp_path)
    monkeypatch.chdir(project)
    base = "https://registry.invalid"
    for args in (["search"], ["info", "greet"]):
        assert mago_main([*args, "--registry", base]) == 1
        err = capsys.readouterr().err
        assert base in err and "network unavailable" in err and "retry" in err
    assert len(calls) == 2
    assert mago_main(["publish", "--upload", "--registry", base, "--dry-run"]) == 0
    assert len(calls) == 2
    output = capsys.readouterr().out
    artifact = project / "greet-0.1.0.mpg"
    assert artifact.is_file()
    assert sha256_file(artifact) in output
    assert "no upload" in output


def test_publish_upload_uses_configured_registry_and_sends_digest(tmp_path, monkeypatch, capsys):
    from magic.mago import registry

    project = _write_greet_lib(tmp_path)
    with (project / MANIFEST_FILENAME).open("a", encoding="utf-8") as handle:
        handle.write('\n[registry]\nurl = "https://project.invalid/v1"\n')
    monkeypatch.delenv(REGISTRY_ENV_VAR, raising=False)
    monkeypatch.setenv(registry.REGISTRY_TOKEN_ENV_VAR, "local-test-token")
    requests = []

    class Response:
        status = 201

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

    def upload(request, **_kwargs):
        requests.append(request)
        return Response()

    monkeypatch.setattr(registry, "urlopen", upload)
    assert mago_main(["publish", "--upload", "--project", str(project)]) == 0
    (request,) = requests
    archive = project / "greet-0.1.0.mpg"
    assert request.method == "PUT"
    assert request.full_url == "https://project.invalid/v1/greet/0.1.0.mpg"
    assert request.data == archive.read_bytes()
    assert request.get_header("X-mago-checksum") == sha256_file(archive)
    assert request.get_header("Authorization") == "Bearer local-test-token"
    assert "uploaded to" in capsys.readouterr().out


def test_sha256_file_matches_hashlib(tmp_path):
    payload = b"magic package bytes"
    path = tmp_path / "blob.bin"
    path.write_bytes(payload)
    assert sha256_file(path) == hashlib.sha256(payload).hexdigest()


def test_mago_native_build_links_extra_c_sources(tmp_path):
    import shutil

    from magic.build import build_executable, default_output_path
    from magic.mago.cli import _compile_project_entry

    if shutil.which("gcc") is None:
        pytest.skip("gcc required for native build test")
    c_src = tmp_path / "native.c"
    c_src.write_text("int mago_native_add(int a, int b) { return a + b; }\n", encoding="utf-8")
    project = tmp_path / "proj"
    src = project / "src"
    src.mkdir(parents=True)
    manifest = default_manifest("native-demo")
    manifest.entry = "src/main.magic"
    manifest.native["helper"] = "native.c"
    save_manifest(manifest, project / MANIFEST_FILENAME)
    (src / "main.magic").write_text(
        "extern fn mago_native_add(a: int, b: int) -> int\n\n"
        "def main() -> int:\n"
        "    return mago_native_add(12, 30)\n",
        encoding="utf-8",
    )
    ir_text, entry = _compile_project_entry(project)
    out = default_output_path(entry)
    build_executable(
        ir_text,
        out,
        extra_c_sources=[c_src.resolve()],
        static=False,
    )
    assert out.is_file()
    completed = subprocess.run([str(out)], capture_output=True, check=False)
    assert completed.returncode == 42
