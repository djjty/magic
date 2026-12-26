"""Tests for magic build (AOT executable compilation)."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

from magic.build import (
    CSRC_DIR,
    VALID_OPT_LEVELS,
    _c_codegen_flags,
    build_executable,
    emit_object_file,
    install_cc_hint,
    normalize_opt_level,
)
from magic.compile import compile_source
from magic.errors import MagicCompileError

HAS_GCC = shutil.which("gcc") is not None
REPO_ROOT = Path(__file__).resolve().parents[1]


def _has_main_ir(ir_text: str) -> bool:
    return 'define i32 @"main"' in ir_text or "define i32 @main" in ir_text


@pytest.mark.skipif(not HAS_GCC, reason="gcc not available on PATH")
def test_host_smoke_build_and_run(tmp_path: Path):
    source = tmp_path / "hello.magic"
    source.write_text('print("build smoke")\n', encoding="utf-8")
    out_exe = tmp_path / "hello.exe" if sys.platform == "win32" else tmp_path / "hello"

    ir_text = compile_source(source.read_text(encoding="utf-8"), emit_executable=True)
    build_executable(ir_text, out_exe, static=False)

    completed = subprocess.run([str(out_exe)], capture_output=True, text=True, check=False)
    assert completed.returncode == 0
    assert "build smoke" in completed.stdout


@pytest.mark.skipif(not HAS_GCC, reason="gcc not available on PATH")
def test_user_main_executable(tmp_path: Path):
    source_text = (
        "def main():\n"
        "    return 42\n"
    )
    ir_text = compile_source(source_text, emit_executable=True)
    assert _has_main_ir(ir_text)
    assert "__magic_script" not in ir_text

    out_exe = tmp_path / "prog.exe" if sys.platform == "win32" else tmp_path / "prog"
    build_executable(ir_text, out_exe, static=False)
    completed = subprocess.run([str(out_exe)], capture_output=True, text=True, check=False)
    assert completed.returncode == 42


def test_entry_wrapper_generates_main():
    source_text = 'print("wrapped")\n'
    ir_text = compile_source(source_text, emit_executable=True)
    assert "__magic_script" in ir_text
    assert _has_main_ir(ir_text)


def test_no_entry_point_error():
    source_text = "def helper():\n    return 1\n"
    with pytest.raises(MagicCompileError, match="no executable entry point"):
        compile_source(source_text, emit_executable=True)


def test_user_main_with_params_error():
    source_text = "def main(x):\n    return x\n"
    with pytest.raises(MagicCompileError, match="main\\(\\) with no parameters"):
        compile_source(source_text, emit_executable=True)


def test_no_linker_fallback_keeps_object(tmp_path: Path):
    source_text = "def main():\n    return 0\n"
    ir_text = compile_source(source_text, emit_executable=True)
    out_exe = tmp_path / "out.exe" if sys.platform == "win32" else tmp_path / "out"

    with pytest.raises(MagicCompileError, match="manual link") as exc_info:
        build_executable(ir_text, out_exe, cc="__magic_no_such_compiler__")

    message = str(exc_info.value)
    assert ".o" in message
    object_paths = [part.strip() for part in message.split() if part.endswith(".o")]
    assert object_paths
    assert Path(object_paths[0]).is_file()


def test_cross_emit_object(tmp_path: Path):
    source_text = "def main():\n    return 0\n"
    ir_text = compile_source(source_text, emit_executable=True)
    obj_path = tmp_path / "cross.o"

    emit_object_file(ir_text, obj_path, target="x86_64-unknown-linux-gnu")
    assert obj_path.is_file()
    assert obj_path.stat().st_size > 0


def test_no_linker_hint_is_actionable(tmp_path: Path):
    source_text = "def main():\n    return 0\n"
    ir_text = compile_source(source_text, emit_executable=True)
    out_exe = tmp_path / "out"

    with pytest.raises(MagicCompileError) as exc_info:
        build_executable(ir_text, out_exe, cc="__magic_no_such_compiler__")

    message = str(exc_info.value)
    assert "__magic_no_such_compiler__" in message
    assert "--cc" in message


def test_install_cc_hint_names_a_platform_toolchain():
    hint = install_cc_hint()
    assert "C compiler" in hint
    assert "--cc" in hint
    assert any(token in hint for token in ("MinGW", "Command Line Tools", "gcc"))


# --- optimization level / debug plumbing (P4-3) ---


def test_normalize_opt_level_defaults():
    assert normalize_opt_level(None) is None
    assert normalize_opt_level(None, debug=True) == 0
    # An explicit level wins over the --debug default.
    assert normalize_opt_level(2, debug=True) == 2
    for level in VALID_OPT_LEVELS:
        assert normalize_opt_level(level) == level


def test_normalize_opt_level_rejects_out_of_range():
    with pytest.raises(MagicCompileError, match="invalid optimization level"):
        normalize_opt_level(4)


def test_c_codegen_flags_reach_the_c_compiler():
    assert _c_codegen_flags(None, False) == []
    assert _c_codegen_flags(None, True) == ["-O0", "-g"]
    assert _c_codegen_flags(2, False) == ["-O2"]
    assert _c_codegen_flags(3, True) == ["-O3", "-g"]


def test_emit_object_file_honours_opt_level(tmp_path: Path):
    # A loop the optimizer can collapse, so -O0 and -O3 must not agree.
    source_text = (
        "def main() -> int:\n"
        "    total: int = 0\n"
        "    i: int = 0\n"
        "    while i < 1000:\n"
        "        total = total + i\n"
        "        i = i + 1\n"
        "    return total\n"
    )
    ir_text = compile_source(source_text, emit_executable=True)

    unoptimized = tmp_path / "o0.o"
    optimized = tmp_path / "o3.o"
    emit_object_file(ir_text, unoptimized, opt_level=0)
    emit_object_file(ir_text, optimized, opt_level=3)

    assert unoptimized.read_bytes() != optimized.read_bytes()


def test_emit_object_file_rejects_bad_opt_level(tmp_path: Path):
    ir_text = compile_source("def main():\n    return 0\n", emit_executable=True)
    with pytest.raises(MagicCompileError, match="invalid optimization level"):
        emit_object_file(ir_text, tmp_path / "bad.o", opt_level=9)


@pytest.mark.skipif(not HAS_GCC, reason="gcc not available on PATH")
def test_debug_build_embeds_dwarf_for_user_code(tmp_path: Path):
    source = tmp_path / "dbg.magic"
    source.write_text("def main() -> int:\n    return 7\n", encoding="utf-8")

    from magic.compile import compile_file

    ir_text = compile_file(source, emit_executable=True, emit_debug_info=True)
    assert "!DILocation" in ir_text or "DW_TAG" in ir_text or "!llvm.dbg" in ir_text

    out_exe = tmp_path / ("dbg.exe" if sys.platform == "win32" else "dbg")
    build_executable(ir_text, out_exe, debug=True, static=False)
    completed = subprocess.run([str(out_exe)], capture_output=True, check=False)
    assert completed.returncode == 7


@pytest.mark.skipif(not HAS_GCC, reason="gcc not available on PATH")
def test_opt_level_build_runs(tmp_path: Path):
    ir_text = compile_source("def main() -> int:\n    return 7\n", emit_executable=True)
    out_exe = tmp_path / ("o2.exe" if sys.platform == "win32" else "o2")
    build_executable(ir_text, out_exe, opt_level=2, static=False)
    completed = subprocess.run([str(out_exe)], capture_output=True, check=False)
    assert completed.returncode == 7


# --- distribution packaging (P4-1) ---


def test_version_is_single_sourced():
    import magic
    from magic._version import __version__ as literal
    from magic.cli import __version__ as cli_version

    assert magic.__version__ == cli_version == literal

    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    # pyproject must derive the version rather than restate it.
    assert "version" in pyproject["project"]["dynamic"]
    assert "version" not in pyproject["project"]
    assert pyproject["tool"]["hatch"]["version"]["path"] == "magic/_version.py"


def test_pyproject_declares_distribution_metadata():
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = pyproject["project"]
    assert project["readme"] == "README.md"
    assert project["license"] == "MIT"
    assert project["classifiers"]
    assert project["keywords"]


def test_pyproject_pins_stdlib_and_csrc_as_wheel_artifacts():
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    artifacts = pyproject["tool"]["hatch"]["build"]["targets"]["wheel"]["artifacts"]
    assert "magic/stdlib/*.magic" in artifacts
    assert "magic/csrc/*.c" in artifacts


def test_wheel_bundles_stdlib_and_csrc(tmp_path: Path):
    """The wheel must carry the runtime assets the compiler loads from disk.

    `magic/stdlib/*.magic` and `magic/csrc/*.c` are resolved relative to the
    installed package, so a distribution without them installs cleanly and then
    fails on the first import or native build.
    """
    pytest.importorskip("hatchling", reason="hatchling required to build the wheel")
    from hatchling.builders.wheel import WheelBuilder

    builder = WheelBuilder(str(REPO_ROOT))
    wheels = list(builder.build(directory=str(tmp_path), versions=["standard"]))
    assert len(wheels) == 1

    with zipfile.ZipFile(wheels[0]) as archive:
        names = archive.namelist()

    packaged_stdlib = {name for name in names if name.startswith("magic/stdlib/") and name.endswith(".magic")}
    packaged_csrc = {name for name in names if name.startswith("magic/csrc/") and name.endswith(".c")}

    expected_stdlib = {f"magic/stdlib/{path.name}" for path in (REPO_ROOT / "magic" / "stdlib").glob("*.magic")}
    expected_csrc = {f"magic/csrc/{path.name}" for path in CSRC_DIR.glob("*.c")}

    assert expected_stdlib, "no stdlib modules found in the checkout"
    assert expected_csrc, "no C runtime sources found in the checkout"
    assert expected_stdlib <= packaged_stdlib
    assert expected_csrc <= packaged_csrc
    # Headers are #included by the .c sources, so they have to ship too.
    expected_headers = {f"magic/csrc/{path.name}" for path in CSRC_DIR.glob("*.h")}
    assert expected_headers <= set(names)


# --- optional TLS build seam ---------------------------------------------------


def _http_module():
    from magic.build import MAGIC_HTTP_C_SOURCE, MAGIC_RUNTIME_MODULES

    module = next(m for m in MAGIC_RUNTIME_MODULES if m.source == MAGIC_HTTP_C_SOURCE)
    return module


def test_runtime_module_carries_extra_cflags_hook():
    module = _http_module()
    assert module.extra_cflags is not None, "magic_http.c needs a cflags hook for TLS"


def test_http_module_claims_tls_probe_symbols():
    """A program calling only tls_available() must still link magic_http.c."""
    symbols = set(_http_module().symbols)
    assert {"__https_available", "__http_last_error", "__http_last_status"} <= symbols


def test_compile_c_object_forwards_extra_cflags(monkeypatch, tmp_path: Path):
    from magic import build as build_module

    captured: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        captured.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(build_module.subprocess, "run", fake_run)
    build_module._compile_c_object(
        "gcc",
        _http_module().source,
        tmp_path / "out.o",
        extra_cflags=["-DMAGIC_TLS_OPENSSL", "-I/opt/ssl/include"],
    )

    assert captured, "compiler was never invoked"
    assert "-DMAGIC_TLS_OPENSSL" in captured[0]
    assert "-I/opt/ssl/include" in captured[0]


def test_shared_library_forwards_extra_cflags(monkeypatch, tmp_path: Path):
    """This is the path JIT uses, so it must accept cflags too."""
    from magic import build as build_module

    captured: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        captured.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(build_module.subprocess, "run", fake_run)
    build_module.compile_magic_runtime_shared_library(
        "gcc",
        [_http_module().source],
        tmp_path / "rt.so",
        extra_cflags=["-DMAGIC_TLS_OPENSSL"],
        extra_link_flags=["-lssl"],
    )

    assert captured
    assert "-DMAGIC_TLS_OPENSSL" in captured[0]
    assert "-lssl" in captured[0]


def test_link_magic_runtime_objects_applies_module_cflags(monkeypatch, tmp_path: Path):
    from magic import build as build_module

    monkeypatch.setattr(
        build_module,
        "detect_openssl",
        lambda triple=None, cc=None: build_module.OpenSslConfig(
            cflags=("-DMAGIC_TLS_OPENSSL", "-I/fake/include"),
            link_flags=("-L/fake/lib", "-lssl", "-lcrypto"),
            runtime_dirs=(),
            origin="fake",
        ),
    )

    captured: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        captured.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(build_module.subprocess, "run", fake_run)
    _, link_flags = build_module.link_magic_runtime_objects(
        "gcc",
        "  %r = call ptr @__http_get(ptr %u)\n",
        tmp_path / "prog",
    )

    http_command = next(cmd for cmd in captured if "magic_http.c" in " ".join(cmd))
    assert "-DMAGIC_TLS_OPENSSL" in http_command
    assert "-I/fake/include" in http_command
    assert "-lssl" in link_flags and "-lcrypto" in link_flags


def test_tls_disable_env_var_forces_stub_build(monkeypatch):
    from magic import build as build_module

    monkeypatch.setenv(build_module.TLS_DISABLE_ENV_VAR, "1")
    build_module.reset_openssl_cache()
    try:
        assert build_module.detect_openssl("x86_64-pc-windows-msvc") is None
        assert build_module._http_cflags("x86_64-pc-windows-msvc") == []
        assert build_module.tls_runtime_dirs("x86_64-pc-windows-msvc") == ()
        # ws2_32 must survive; only the OpenSSL flags drop out.
        assert "-lws2_32" in build_module._http_link_flags("x86_64-pc-windows-msvc")
    finally:
        build_module.reset_openssl_cache()


def test_missing_openssl_is_not_a_build_failure(monkeypatch):
    """No OpenSSL must degrade to the stub, never raise."""
    from magic import build as build_module

    monkeypatch.delenv(build_module.TLS_DISABLE_ENV_VAR, raising=False)
    monkeypatch.setattr(build_module, "_detect_cc", lambda cc=None: None)
    build_module.reset_openssl_cache()
    try:
        assert build_module.detect_openssl("x86_64-unknown-linux-gnu") is None
        assert build_module._http_cflags("x86_64-unknown-linux-gnu") == []
        assert build_module._http_link_flags("x86_64-unknown-linux-gnu") == []
    finally:
        build_module.reset_openssl_cache()


def test_openssl_flags_pick_import_libs_on_windows(tmp_path: Path):
    from magic import build as build_module

    include_dir = tmp_path / "include"
    lib_dir = tmp_path / "lib"
    include_dir.mkdir()
    lib_dir.mkdir()
    for name in ("libssl.lib", "libcrypto.lib"):
        (lib_dir / name).write_bytes(b"")

    cflags, link_flags, _ = build_module._openssl_flags_for(
        include_dir, lib_dir, "x86_64-pc-windows-msvc"
    )
    assert cflags == ["-DMAGIC_TLS_OPENSSL", f"-I{include_dir}"]
    assert link_flags == [f"-L{lib_dir}", "-l:libssl.lib", "-l:libcrypto.lib"]


def test_openssl_flags_use_plain_l_flags_for_posix(tmp_path: Path):
    from magic import build as build_module

    lib_dir = tmp_path / "lib"
    lib_dir.mkdir()
    (lib_dir / "libssl.so").write_bytes(b"")

    _, link_flags, _ = build_module._openssl_flags_for(
        None, lib_dir, "x86_64-unknown-linux-gnu"
    )
    assert link_flags == [f"-L{lib_dir}", "-lssl", "-lcrypto"]


def test_env_override_is_the_first_candidate(monkeypatch, tmp_path: Path):
    from magic import build as build_module

    monkeypatch.setenv(build_module.OPENSSL_INCLUDE_ENV_VAR, str(tmp_path / "inc"))
    monkeypatch.setenv(build_module.OPENSSL_LIB_ENV_VAR, str(tmp_path / "lib"))
    include_dir, lib_dir, _ = build_module._openssl_candidate_dirs()[0]
    assert include_dir == tmp_path / "inc"
    assert lib_dir == tmp_path / "lib"


def test_jit_runtime_cache_key_separates_tls_builds():
    """Otherwise a TLS-on and TLS-off runtime silently share one cached library."""
    from magic import build as build_module
    from magic.jit_runner import _runtime_cache_key

    modules = [_http_module()]
    key_off = _runtime_cache_key("gcc", modules, ["-lws2_32"])
    key_on = _runtime_cache_key(
        "gcc", modules, ["-DMAGIC_TLS_OPENSSL", "-lws2_32", "-lssl"]
    )
    assert key_off != key_on
    # Identical flags must still hit the same cache entry.
    assert key_off == _runtime_cache_key("gcc", modules, ["-lws2_32"])


def test_jit_module_build_flags_collect_both_kinds(monkeypatch):
    from magic import build as build_module
    from magic.jit_runner import _module_build_flags

    monkeypatch.setattr(
        build_module,
        "detect_openssl",
        lambda triple=None, cc=None: build_module.OpenSslConfig(
            cflags=("-DMAGIC_TLS_OPENSSL",),
            link_flags=("-lssl", "-lcrypto"),
            runtime_dirs=(),
            origin="fake",
        ),
    )
    cflags, link_flags = _module_build_flags([_http_module()], "x86_64-pc-windows-msvc")
    assert cflags == ["-DMAGIC_TLS_OPENSSL"]
    assert link_flags == ["-lws2_32", "-lssl", "-lcrypto"]


@pytest.mark.skipif(not HAS_GCC, reason="gcc not available on PATH")
def test_detected_openssl_actually_enables_the_seam(tmp_path: Path):
    """When OpenSSL is detected, __https_available() must report 1."""
    import os

    from magic.build import (
        MAGIC_HTTP_C_SOURCE,
        _http_cflags,
        _http_link_flags,
        _resolve_triple,
        detect_openssl,
        tls_runtime_dirs,
    )

    triple = _resolve_triple(None)
    if detect_openssl(triple) is None:
        pytest.skip("no usable OpenSSL on this machine")

    driver = tmp_path / "driver.c"
    driver.write_text(
        "int __https_available(void);\n"
        "int main(void) { return __https_available() == 1 ? 0 : 9; }\n",
        encoding="utf-8",
    )
    binary = tmp_path / ("probe.exe" if sys.platform == "win32" else "probe")
    completed = subprocess.run(
        [
            "gcc",
            str(driver),
            str(MAGIC_HTTP_C_SOURCE),
            *_http_cflags(triple),
            "-o",
            str(binary),
            *_http_link_flags(triple),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr

    env = dict(os.environ)
    runtime_dirs = tls_runtime_dirs(triple)
    if runtime_dirs:
        path_key = "PATH" if sys.platform == "win32" else "LD_LIBRARY_PATH"
        env[path_key] = os.pathsep.join([*runtime_dirs, env.get(path_key, "")])
    run = subprocess.run([str(binary)], capture_output=True, text=True, check=False, env=env)
    assert run.returncode == 0, f"__https_available() did not report 1: {run.stderr}"


@pytest.mark.skipif(not HAS_GCC, reason="gcc not available on PATH")
def test_build_cache_hits_reports_instantiations_and_invalidates_imports(tmp_path: Path):
    helper = tmp_path / "cache_dep.magic"
    helper.write_text("def number() -> int:\n    return 40\n", encoding="utf-8")
    entry = tmp_path / "entry.magic"
    entry.write_text(
        "import cache_dep\n\n"
        "def identity[T](x: T) -> T:\n    return x\n\n"
        "def main() -> int:\n    return identity(cache_dep.number()) + identity(2)\n",
        encoding="utf-8",
    )
    exe = tmp_path / ("probe.exe" if sys.platform == "win32" else "probe")

    def build(*flags: str) -> str:
        completed = subprocess.run(
            [sys.executable, "-m", "magic", "build", str(entry), "-o", str(exe), *flags],
            cwd=REPO_ROOT, capture_output=True, text=True, check=True,
        )
        return completed.stdout

    initial = build("--cache")
    assert "cache miss" in initial
    assert "monomorphizations: 1" in initial
    repeated = build()
    assert "build cache hit" in repeated
    assert "monomorphizations: 1" in repeated
    assert subprocess.run([str(exe)], check=False).returncode == 42

    helper.write_text("def number() -> int:\n    return 41\n", encoding="utf-8")
    changed = build()
    assert "cache miss" in changed
    assert "parsed module hits: 1" in changed
    assert subprocess.run([str(exe)], check=False).returncode == 43

    disabled = build("--no-cache")
    assert "build cache" not in disabled
    assert "monomorphizations: 1" in disabled


def test_incremental_typecheck_reuses_only_valid_modules(tmp_path: Path):
    from magic.build_cache import prepare_build_ir
    from magic.errors import MagicTypeError
    from magic.jit_runner import run_jit

    leaf = tmp_path / "leaf.magic"
    leaf.write_text("def number() -> int:\n    return 40\n", encoding="utf-8")
    (tmp_path / "other.magic").write_text("def number() -> int:\n    return 2\n", encoding="utf-8")
    entry = tmp_path / "entry.magic"
    entry.write_text(
        "import leaf\nimport other\n\ndef answer() -> int:\n    return leaf.number() + other.number()\n"
        "\ndef main() -> int:\n    return answer()\n",
        encoding="utf-8",
    )
    initial = prepare_build_ir(entry)
    assert "checked module hits: 0, rechecked modules: 3" in initial.cache_status

    leaf.write_text("\n\ndef number() -> int:\n    return 41\n", encoding="utf-8")
    edited = prepare_build_ir(entry)
    assert "checked module hits: 2, rechecked modules: 1" in edited.cache_status
    assert edited.ir_text == prepare_build_ir(entry, cache=False).ir_text
    assert run_jit(edited.ir_text, "answer") == 43
    if HAS_GCC:
        executable = tmp_path / ("incremental.exe" if sys.platform == "win32" else "incremental")
        build_executable(edited.ir_text, executable, static=False)
        assert subprocess.run([str(executable)], check=False).returncode == 43

    leaf.write_text('def number() -> int:\n    return "invalid"\n', encoding="utf-8")
    with pytest.raises(MagicTypeError) as incremental_error:
        prepare_build_ir(entry)
    with pytest.raises(MagicTypeError) as full_error:
        prepare_build_ir(entry, cache=False)
    assert str(incremental_error.value) == str(full_error.value)

    leaf.write_text("def number() -> bool:\n    return true\n", encoding="utf-8")
    with pytest.raises(MagicTypeError):
        prepare_build_ir(entry)
    entry.write_text(
        "import leaf\nimport other\n\ndef main() -> int:\n    if leaf.number():\n"
        "        return other.number()\n    return 0\n",
        encoding="utf-8",
    )
    signature_changed = prepare_build_ir(entry)
    assert "checked module hits: 1, rechecked modules: 2" in signature_changed.cache_status
    assert signature_changed.ir_text == prepare_build_ir(entry, cache=False).ir_text


def test_incremental_typecheck_reuses_callers_after_a_method_body_edit(tmp_path: Path):
    from magic.build_cache import prepare_build_ir

    leaf = tmp_path / "cells.magic"
    original = (
        "class Cell:\n    def __init__(self) -> None:\n        pass\n\n"
        "    def value(ref self) -> int:\n        return 40\n"
    )
    leaf.write_text(original, encoding="utf-8")
    entry = tmp_path / "entry.magic"
    entry.write_text(
        "import cells\n\ndef main() -> int:\n    cell: cells.Cell = cells.Cell()\n    return cell.value()\n",
        encoding="utf-8",
    )
    prepare_build_ir(entry)
    leaf.write_text(original.replace("return 40", "return 42"), encoding="utf-8")
    edited = prepare_build_ir(entry)
    assert "checked module hits: 1, rechecked modules: 1" in edited.cache_status
    assert edited.ir_text == prepare_build_ir(entry, cache=False).ir_text
