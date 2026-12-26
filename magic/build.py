"""AOT build backend: LLVM IR to native executable via emit_object + system linker."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from llvmlite import binding

from magic.build_cache import prepare_build_ir
from magic.errors import MagicCompileError

_native_initialized = False
_all_targets_initialized = False

_MAGIC_PKG_DIR = Path(__file__).resolve().parent
CSRC_DIR = _MAGIC_PKG_DIR / "csrc"
MAGIC_HTTP_C_SOURCE = CSRC_DIR / "magic_http.c"
MAGIC_TIME_C_SOURCE = CSRC_DIR / "magic_time.c"
MAGIC_FS_C_SOURCE = CSRC_DIR / "magic_fs.c"
MAGIC_ARGV_C_SOURCE = CSRC_DIR / "magic_argv.c"
MAGIC_MATH_C_SOURCE = CSRC_DIR / "magic_math.c"
MAGIC_CONVERT_C_SOURCE = CSRC_DIR / "magic_convert.c"
MAGIC_CALLBACK_C_SOURCE = CSRC_DIR / "magic_callback.c"
MAGIC_THREAD_C_SOURCE = CSRC_DIR / "magic_thread.c"
MAGIC_SYNC_C_SOURCE = CSRC_DIR / "magic_sync.c"
MAGIC_OS_C_SOURCE = CSRC_DIR / "magic_os.c"
MAGIC_HASH_C_SOURCE = CSRC_DIR / "magic_hash.c"
MAGIC_SOCKET_C_SOURCE = CSRC_DIR / "magic_socket.c"
MAGIC_POLL_C_SOURCE = CSRC_DIR / "magic_poll.c"
MAGIC_PROCESS_C_SOURCE = CSRC_DIR / "magic_process.c"
MAGIC_MAP_C_SOURCE = CSRC_DIR / "magic_map.c"
MAGIC_GMAP_C_SOURCE = CSRC_DIR / "magic_gmap.c"
MAGIC_ARENA_C_SOURCE = CSRC_DIR / "magic_arena.c"
MAGIC_UTF8_C_SOURCE = CSRC_DIR / "magic_utf8.c"


@dataclass(frozen=True)
class MagicRuntimeModule:
    """A C runtime source file linked when IR references any of its symbols."""

    source: Path
    symbols: tuple[str, ...] = ()
    extra_link_flags: Callable[[str], list[str]] | None = None
    always_link: bool = False
    #: Extra compiler flags for this translation unit, e.g. feature macros and
    #: include paths for an optional dependency. Called with the target triple.
    extra_cflags: Callable[[str], list[str]] | None = None


def _ir_calls_symbol(ir_text: str, symbol: str) -> bool:
    needles = (f"@{symbol}", f'@"{symbol}"')
    for line in ir_text.splitlines():
        if " call " not in line:
            continue
        if any(needle in line for needle in needles):
            return True
    return False


def _module_required(module: MagicRuntimeModule, ir_text: str) -> bool:
    if module.always_link:
        return True
    return any(_ir_calls_symbol(ir_text, symbol) for symbol in module.symbols)


MAGIC_RUNTIME_MODULES: tuple[MagicRuntimeModule, ...] = (
    MagicRuntimeModule(
        MAGIC_HTTP_C_SOURCE,
        (
            "__http_get",
            "__http_post",
            "__http_get_ex",
            "__http_last_error",
            "__http_last_status",
            "__https_available",
        ),
        lambda triple: _http_link_flags(triple),
        extra_cflags=lambda triple: _http_cflags(triple),
    ),
    MagicRuntimeModule(
        MAGIC_HASH_C_SOURCE,
        ("__hash_md5", "__hash_sha256"),
    ),
    MagicRuntimeModule(
        MAGIC_SOCKET_C_SOURCE,
        ("__sock_connect", "__sock_connect_begin", "__sock_connect_poll", "__sock_ready_read", "__sock_ready_write", "__sock_send", "__sock_recv", "__sock_close", "__sock_set_nonblocking", "__sock_raw_fd", "magic_handle_close_ext"),
        lambda triple: _windows_socket_libs(triple),
    ),
    MagicRuntimeModule(
        MAGIC_POLL_C_SOURCE,
        ("__poll_wait_ms", "__poll_register_sock"),
    ),
    MagicRuntimeModule(
        MAGIC_PROCESS_C_SOURCE,
        ("__process_run", "__process_run_capture"),
    ),
    MagicRuntimeModule(
        MAGIC_TIME_C_SOURCE,
        ("__time64", "__now_ms", "__monotonic_ms", "__sleep_ms", "__perf_counter", "__tz_local_offset_minutes"),
    ),
    MagicRuntimeModule(
        MAGIC_FS_C_SOURCE,
        (
            "__fs_open",
            "__fs_read_all",
            "__fs_write",
            "__fs_close",
            "__fs_exists",
            "__fs_remove",
            "__fs_mkdir",
            "__fs_list_dir",
            "__fs_stat_size",
            "magic_handle_close",
        ),
    ),
    MagicRuntimeModule(
        MAGIC_ARGV_C_SOURCE,
        ("magic_set_argv", "magic_argc", "magic_argv_strdup", "magic_read_stdin_line", "magic_get_argv_list", "__argv"),
    ),
    MagicRuntimeModule(
        MAGIC_CONVERT_C_SOURCE,
        ("__int64_to_str", "__str_to_int64", "__float64_to_str", "__str_to_float64"),
    ),
    MagicRuntimeModule(
        MAGIC_OS_C_SOURCE,
        ("__getcwd", "__getpid", "__setenv", "__write_stderr", "__write_stdout", "__platform"),
    ),
    MagicRuntimeModule(
        MAGIC_CALLBACK_C_SOURCE,
        ("__apply_fn_i32_i32",),
    ),
    MagicRuntimeModule(
        MAGIC_THREAD_C_SOURCE,
        (
            "__thread_spawn",
            "__thread_spawn_env",
            "__thread_join",
            "__thread_join_checked",
            "__thread_magic_raise",
            "__thread_magic_clear_error",
            "__thread_magic_get_error",
            "__thread_magic_get_error_type",
            "__thread_magic_get_error_message",
            "__mutex_new",
            "__mutex_lock",
            "__mutex_unlock",
            "__mutex_free",
            "__chan_new",
            "__chan_send",
            "__chan_recv",
            "__chan_close",
            "__par_for_sum_i32",
            "__executor_submit",
            "__executor_poll",
            "__executor_result",
        ),
        lambda triple: [] if _is_windows_target(triple) else ["-lpthread"],
    ),
    MagicRuntimeModule(
        MAGIC_MAP_C_SOURCE,
        (
            "__hash_int",
            "__hash_str",
            "__map_new",
            "__map_free",
            "__map_len",
            "__map_has",
            "__map_has_str",
            "__map_get",
            "__map_get_int",
            "__map_get_str",
            "__map_get_str_int",
            "__map_get_str_str",
            "__map_set",
            "__map_set_str_int",
            "__map_set_str_str",
            "__map_remove",
            "__map_remove_str",
            "__set_new",
            "__set_free",
            "__set_len",
            "__set_contains",
            "__set_add",
            "__set_remove",
            "__set_contains_int",
            "__set_add_int",
            "__set_remove_int",
            "__set_contains_str",
            "__set_add_str",
            "__set_remove_str",
        ),
    ),
    MagicRuntimeModule(
        MAGIC_GMAP_C_SOURCE,
        (
            "__gmap_new",
            "__gmap_set",
            "__gmap_has",
            "__gmap_get",
            "__gmap_remove",
            "__gmap_len",
            "__gmap_free",
            "__gmap_iter_next",
        ),
    ),
    MagicRuntimeModule(
        MAGIC_UTF8_C_SOURCE,
        ("__grapheme_len", "__grapheme_at"),
    ),
    MagicRuntimeModule(
        MAGIC_ARENA_C_SOURCE,
        (
            "__arena_new", "__arena_free", "__arena_alloc_str", "__arena_alloc_list",
            "__arena_live", "__arena_str_copy", "__arena_list_get",
        ),
    ),
    MagicRuntimeModule(
        MAGIC_SYNC_C_SOURCE,
        (
            "magic_sync_bump_arc_i32",
            "magic_obj_ptr_i64",
        ),
    ),
)

_LIBM_SYMBOLS: tuple[str, ...] = (
    "__sin",
    "__cos",
    "__tan",
    "__log",
    "__log10",
    "__exp",
    "__sqrt",
    "__floor",
    "__ceil",
    "__pow",
)


def _ensure_llvm_initialized(*, cross: bool) -> None:
    global _native_initialized, _all_targets_initialized
    if cross:
        if not _all_targets_initialized:
            binding.initialize_all_targets()
            binding.initialize_all_asmprinters()
            _all_targets_initialized = True
    elif not _native_initialized:
        binding.initialize_native_target()
        binding.initialize_native_asmprinter()
        _native_initialized = True


def _resolve_triple(target: str | None) -> str:
    if target:
        return target
    _ensure_llvm_initialized(cross=False)
    return binding.get_default_triple()


def _is_windows_target(triple: str) -> bool:
    lowered = triple.lower()
    return "windows" in lowered or "mingw" in lowered


def _windows_socket_libs(triple: str) -> list[str]:
    if _is_windows_target(triple):
        return ["-lws2_32"]
    return []


# --- optional TLS support (magic_csrc/magic_tls.h) -----------------------------
#
# TLS is a build-time opt-in: magic_tls.h compiles to a stub that reports
# unavailability unless the translation unit is built with -DMAGIC_TLS_OPENSSL
# and real OpenSSL include/link flags. Detection must therefore never raise --
# a machine without OpenSSL keeps the stub and https:// keeps failing with an
# explicit diagnostic instead of failing the build.

TLS_DISABLE_ENV_VAR = "MAGIC_TLS_DISABLE"
OPENSSL_INCLUDE_ENV_VAR = "MAGIC_OPENSSL_INCLUDE"
OPENSSL_LIB_ENV_VAR = "MAGIC_OPENSSL_LIB"

_MSVC_IMPORT_LIBS = ("libssl.lib", "libcrypto.lib")
_OPENSSL_LIB_FILENAMES = (
    "libssl.lib",
    "libssl.a",
    "libssl.dll.a",
    "libssl.so",
    "libssl.dylib",
)

# Linking (not just compiling) is the only reliable availability test: a machine
# can have headers with no import library, or an ABI the compiler cannot use.
_OPENSSL_PROBE_SOURCE = """#include <openssl/ssl.h>
int main(void) {
    if (OPENSSL_init_ssl(0, NULL) != 1) {
        return 1;
    }
    return SSL_CTX_new(TLS_client_method()) == NULL;
}
"""


@dataclass(frozen=True)
class OpenSslConfig:
    """A configuration that was verified to compile, link, and run."""

    cflags: tuple[str, ...]
    link_flags: tuple[str, ...]
    #: Directories holding the shared libraries, for runtime loader search paths.
    runtime_dirs: tuple[str, ...]
    origin: str


_openssl_cache: dict[tuple[str, str], OpenSslConfig | None] = {}
_openssl_failures: dict[tuple[str, str], str] = {}


def _openssl_candidate_dirs() -> list[tuple[Path | None, Path | None, str]]:
    """Candidate (include, lib) directory pairs, most authoritative first."""
    candidates: list[tuple[Path | None, Path | None, str]] = []
    env_include = os.environ.get(OPENSSL_INCLUDE_ENV_VAR, "").strip()
    env_lib = os.environ.get(OPENSSL_LIB_ENV_VAR, "").strip()
    if env_include or env_lib:
        candidates.append(
            (
                Path(env_include) if env_include else None,
                Path(env_lib) if env_lib else None,
                f"{OPENSSL_INCLUDE_ENV_VAR}/{OPENSSL_LIB_ENV_VAR}",
            )
        )
    # The compiler's own default search paths: correct for most POSIX installs.
    candidates.append((None, None, "compiler default search path"))

    prefixes: list[Path] = []
    for prefix in (sys.prefix, sys.base_prefix):
        resolved = Path(prefix)
        if resolved not in prefixes:
            prefixes.append(resolved)
    for extra in ("/usr/local", "/opt/homebrew", "/opt/local", "/usr"):
        resolved = Path(extra)
        if resolved not in prefixes:
            prefixes.append(resolved)

    for prefix in prefixes:
        # conda-forge on Windows nests the toolchain under <prefix>/Library.
        for root in (prefix / "Library", prefix):
            include_dir = root / "include"
            lib_dir = root / "lib"
            if not (include_dir / "openssl" / "ssl.h").is_file():
                continue
            if not any((lib_dir / name).is_file() for name in _OPENSSL_LIB_FILENAMES):
                continue
            entry = (include_dir, lib_dir, str(root))
            if entry not in candidates:
                candidates.append(entry)
    return candidates


def _openssl_flags_for(
    include_dir: Path | None,
    lib_dir: Path | None,
    triple: str,
) -> tuple[list[str], list[str], list[str]]:
    cflags = ["-DMAGIC_TLS_OPENSSL"]
    if include_dir is not None:
        cflags.append(f"-I{include_dir}")

    link_flags: list[str] = []
    runtime_dirs: list[str] = []
    if lib_dir is not None:
        link_flags.append(f"-L{lib_dir}")
        # conda-forge ships the DLLs next to the import libs' parent, in bin/.
        for sibling in (lib_dir.parent / "bin", lib_dir):
            if sibling.is_dir():
                runtime_dirs.append(str(sibling))
    msvc_import_libs = lib_dir is not None and all(
        (lib_dir / name).is_file() for name in _MSVC_IMPORT_LIBS
    )
    if msvc_import_libs and _is_windows_target(triple):
        # MinGW gcc can consume MSVC import libraries via the -l:<file> form.
        link_flags.extend(f"-l:{name}" for name in _MSVC_IMPORT_LIBS)
    else:
        link_flags.extend(["-lssl", "-lcrypto"])
    return cflags, link_flags, runtime_dirs


def _probe_openssl(
    compiler: str,
    cflags: list[str],
    link_flags: list[str],
    runtime_dirs: list[str],
) -> str | None:
    """Compile, link, and run a probe. Return None on success, else a reason."""
    with tempfile.TemporaryDirectory(prefix="magic_tls_probe_") as tmp:
        tmp_dir = Path(tmp)
        source = tmp_dir / "probe.c"
        source.write_text(_OPENSSL_PROBE_SOURCE, encoding="utf-8")
        binary = tmp_dir / ("probe.exe" if sys.platform == "win32" else "probe")
        command = [compiler, str(source), *cflags, "-o", str(binary), *link_flags]
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=120,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return f"probe compiler invocation failed: {exc}"
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            return f"probe link failed: {detail.splitlines()[-1] if detail else 'unknown error'}"

        env = dict(os.environ)
        if runtime_dirs:
            # Without this the probe (and any JIT runtime DLL) cannot find
            # libssl-3-x64.dll even though the import library resolved.
            path_key = "PATH" if sys.platform == "win32" else (
                "DYLD_LIBRARY_PATH" if sys.platform == "darwin" else "LD_LIBRARY_PATH"
            )
            existing = env.get(path_key, "")
            env[path_key] = os.pathsep.join([*runtime_dirs, existing]) if existing else os.pathsep.join(runtime_dirs)
        try:
            run = subprocess.run(
                [str(binary)],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=60,
                check=False,
                env=env,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return f"probe binary did not run: {exc}"
        if run.returncode != 0:
            return f"probe binary exited with {run.returncode}"
    return None


def detect_openssl(triple: str | None = None, *, cc: str | None = None) -> OpenSslConfig | None:
    """Locate a usable OpenSSL for the TLS seam, or None when unavailable.

    The result is cached per (compiler, triple). Never raises: TLS is optional.
    """
    if os.environ.get(TLS_DISABLE_ENV_VAR, "").strip() == "1":
        return None
    resolved_triple = triple or _resolve_triple(None)
    compiler = _detect_cc(cc)
    if compiler is None:
        return None

    key = (compiler, resolved_triple)
    if key in _openssl_cache:
        return _openssl_cache[key]

    reasons: list[str] = []
    result: OpenSslConfig | None = None
    for include_dir, lib_dir, origin in _openssl_candidate_dirs():
        cflags, link_flags, runtime_dirs = _openssl_flags_for(include_dir, lib_dir, resolved_triple)
        reason = _probe_openssl(compiler, cflags, link_flags, runtime_dirs)
        if reason is None:
            result = OpenSslConfig(
                cflags=tuple(cflags),
                link_flags=tuple(link_flags),
                runtime_dirs=tuple(runtime_dirs),
                origin=origin,
            )
            break
        reasons.append(f"{origin}: {reason}")

    _openssl_cache[key] = result
    if result is None:
        _openssl_failures[key] = "; ".join(reasons) if reasons else "no OpenSSL candidates found"
    return result


def openssl_unavailable_reason(triple: str | None = None, *, cc: str | None = None) -> str:
    """Human-readable explanation of why TLS was not enabled (diagnostics only)."""
    if os.environ.get(TLS_DISABLE_ENV_VAR, "").strip() == "1":
        return f"disabled by {TLS_DISABLE_ENV_VAR}=1"
    if detect_openssl(triple, cc=cc) is not None:
        return ""
    resolved_triple = triple or _resolve_triple(None)
    compiler = _detect_cc(cc)
    if compiler is None:
        return "no C compiler available to probe OpenSSL"
    return _openssl_failures.get((compiler, resolved_triple), "OpenSSL not found")


def reset_openssl_cache() -> None:
    """Clear the probe cache; used by tests that flip the environment."""
    _openssl_cache.clear()
    _openssl_failures.clear()


def tls_runtime_dirs(triple: str | None = None, *, cc: str | None = None) -> tuple[str, ...]:
    """Directories that must be on the loader path for a TLS-enabled build."""
    config = detect_openssl(triple, cc=cc)
    return config.runtime_dirs if config is not None else ()


def _http_cflags(triple: str) -> list[str]:
    config = detect_openssl(triple)
    return list(config.cflags) if config is not None else []


def _http_link_flags(triple: str) -> list[str]:
    flags = _windows_socket_libs(triple)
    config = detect_openssl(triple)
    if config is not None:
        flags = [*flags, *config.link_flags]
    return flags


def ir_uses_network_runtime(ir_text: str) -> bool:
    """Return True when IR references HTTP or socket runtime symbols."""
    symbols = (
        "__http_get",
        "__http_post",
        "__http_get_ex",
        "__sock_connect",
        "__sock_send",
        "__sock_recv",
    )
    return any(_ir_calls_symbol(ir_text, symbol) for symbol in symbols)


def ir_uses_http_get(ir_text: str) -> bool:
    """Return True when generated IR contains a call to __http_get."""
    return _ir_calls_symbol(ir_text, "__http_get")


def ir_links_http_support(ir_text: str) -> bool:
    """Return True when AOT linking should include magic_http.c."""
    return _ir_calls_symbol(ir_text, "__http_get")


def ir_required_runtime_modules(ir_text: str) -> list[MagicRuntimeModule]:
    """Return C runtime modules required by symbols referenced in IR."""
    modules = [module for module in MAGIC_RUNTIME_MODULES if _module_required(module, ir_text)]
    poll_module = next((m for m in MAGIC_RUNTIME_MODULES if m.source == MAGIC_POLL_C_SOURCE), None)
    socket_module = next((m for m in MAGIC_RUNTIME_MODULES if m.source == MAGIC_SOCKET_C_SOURCE), None)
    time_module = next((m for m in MAGIC_RUNTIME_MODULES if m.source == MAGIC_TIME_C_SOURCE), None)
    if (
        poll_module is not None
        and socket_module is not None
        and poll_module in modules
        and socket_module not in modules
    ):
        modules.append(socket_module)
    if poll_module is not None and poll_module in modules and time_module is not None:
        if time_module not in modules:
            modules.append(time_module)
    return modules


def ir_needs_libm(ir_text: str) -> bool:
    """Return True when linking should include -lm."""
    return any(_ir_calls_symbol(ir_text, symbol) for symbol in _LIBM_SYMBOLS)


VALID_OPT_LEVELS = (0, 1, 2, 3)


def normalize_opt_level(opt_level: int | None, *, debug: bool = False) -> int | None:
    """Resolve the effective optimization level.

    An explicit ``opt_level`` always wins. ``--debug`` on its own implies ``-O0``
    so that stepping through the generated code is useful. Returning ``None``
    means "leave the backend default alone".
    """
    if opt_level is None:
        return 0 if debug else None
    if opt_level not in VALID_OPT_LEVELS:
        levels = ", ".join(f"-O{level}" for level in VALID_OPT_LEVELS)
        raise MagicCompileError(f"invalid optimization level {opt_level}; expected one of {levels}")
    return opt_level


def _c_codegen_flags(opt_level: int | None, debug: bool) -> list[str]:
    """C compiler flags matching the requested optimization/debug settings."""
    flags: list[str] = []
    effective = normalize_opt_level(opt_level, debug=debug)
    if effective is not None:
        flags.append(f"-O{effective}")
    if debug:
        flags.append("-g")
    return flags


def _compile_c_object(
    cc: str,
    source: Path,
    obj_path: Path,
    *,
    opt_level: int | None = None,
    debug: bool = False,
    extra_cflags: list[str] | None = None,
) -> None:
    if not source.is_file():
        raise MagicCompileError(f"C runtime source not found: {source}")
    cmd = [
        cc,
        "-c",
        str(source),
        *_c_codegen_flags(opt_level, debug),
        *(extra_cflags or []),
        "-o",
        str(obj_path),
    ]
    completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        stderr = completed.stderr.strip()
        message = f"failed to compile C runtime source: {source.name}"
        if stderr:
            message = f"{message}: {stderr}"
        raise MagicCompileError(message)


def _runtime_extra_link_flags(
    modules: list[MagicRuntimeModule],
    triple: str,
    ir_text: str,
) -> list[str]:
    flags: list[str] = []
    for module in modules:
        if module.extra_link_flags is not None:
            flags.extend(module.extra_link_flags(triple))
    if ir_needs_libm(ir_text) and not _is_windows_target(triple):
        flags.append("-lm")
    deduped: list[str] = []
    for flag in flags:
        if flag not in deduped:
            deduped.append(flag)
    return deduped


def link_magic_runtime_objects(
    cc: str,
    ir_text: str,
    out_path: Path,
    *,
    opt_level: int | None = None,
    debug: bool = False,
) -> tuple[list[Path], list[str]]:
    """Compile required C runtime objects and return extra linker flags."""
    modules = ir_required_runtime_modules(ir_text)
    triple = _resolve_triple(None)
    obj_paths: list[Path] = []
    for index, module in enumerate(modules):
        obj_path = out_path.with_suffix(f".rt{index}.o")
        if obj_path.exists():
            fd, tmp_name = tempfile.mkstemp(suffix=f".rt{index}.o", dir=out_path.parent)
            os.close(fd)
            obj_path = Path(tmp_name)
        _compile_c_object(
            cc,
            module.source,
            obj_path,
            opt_level=opt_level,
            debug=debug,
            extra_cflags=module.extra_cflags(triple) if module.extra_cflags is not None else None,
        )
        obj_paths.append(obj_path)
    return obj_paths, _runtime_extra_link_flags(modules, triple, ir_text)


def _compile_magic_http_object(cc: str, obj_path: Path) -> None:
    """Compile magic_http.c to a native object file."""
    _compile_c_object(
        cc,
        MAGIC_HTTP_C_SOURCE,
        obj_path,
        extra_cflags=_http_cflags(_resolve_triple(None)),
    )


def compile_magic_runtime_shared_library(
    cc: str,
    sources: list[Path],
    out_path: Path,
    *,
    target: str | None = None,
    extra_link_flags: list[str] | None = None,
    extra_cflags: list[str] | None = None,
) -> Path:
    """Compile one or more C runtime sources into a shared library for JIT loading."""
    out_path = out_path.resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    for source in sources:
        if not source.is_file():
            raise MagicCompileError(f"C runtime source not found: {source}")

    cmd = [cc, "-shared", *[str(source) for source in sources], "-o", str(out_path)]
    if target:
        cmd[1:1] = ["-target", target]
    triple = _resolve_triple(target)
    # All sources share one invocation, so feature macros apply library-wide;
    # translation units that do not include the guarded header ignore them.
    if extra_cflags:
        cmd.extend(extra_cflags)
    if extra_link_flags:
        cmd.extend(extra_link_flags)
    else:
        cmd.extend(_windows_socket_libs(triple))

    completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        stderr = completed.stderr.strip()
        message = "failed to build runtime shared library"
        if stderr:
            message = f"{message}: {stderr}"
        raise MagicCompileError(message)
    return out_path


def compile_magic_http_shared_library(
    cc: str,
    out_path: Path,
    *,
    target: str | None = None,
) -> Path:
    """Compile magic_http.c into a shared library for JIT loading."""
    triple = _resolve_triple(target)
    return compile_magic_runtime_shared_library(
        cc,
        [MAGIC_HTTP_C_SOURCE],
        out_path,
        target=target,
        extra_link_flags=_http_link_flags(triple),
        extra_cflags=_http_cflags(triple),
    )


def http_jit_cache_dir() -> Path:
    """Directory for cached JIT HTTP support libraries."""
    return runtime_jit_cache_dir()


def runtime_jit_cache_dir() -> Path:
    """Directory for cached JIT runtime shared libraries."""
    return Path.home() / ".magic" / "runtime"


def default_output_path(source: Path, *, target: str | None = None) -> Path:
    """Default executable path from a source file and optional target triple."""
    out = source.with_suffix("")
    triple = _resolve_triple(target)
    if _is_windows_target(triple):
        out = out.with_suffix(".exe")
    return out


def _detect_cc(explicit: str | None = None) -> str | None:
    if explicit:
        explicit_path = Path(explicit)
        if explicit_path.exists():
            return str(explicit_path)
        found = shutil.which(explicit)
        if found:
            return found
        return None
    for name in ("gcc", "cc"):
        found = shutil.which(name)
        if found:
            return found
    return None


def install_cc_hint(explicit: str | None = None) -> str:
    """Platform-specific advice for installing the C toolchain.

    gcc is a hard requirement of AOT builds and of the native runtime JIT
    features, but it cannot be expressed as a pip dependency, so the first
    failure has to explain how to fix itself.
    """
    if explicit:
        return (
            f"{explicit!r} was requested with --cc but is not executable; "
            "pass a path to a working C compiler."
        )
    if sys.platform == "win32":
        advice = "install MinGW-w64 (e.g. `winget install BrechtSanders.WinLibs` or MSYS2 `pacman -S mingw-w64-x86_64-gcc`)"
    elif sys.platform == "darwin":
        advice = "install the Command Line Tools (`xcode-select --install`)"
    else:
        advice = "install gcc (e.g. `apt install gcc` or `dnf install gcc`)"
    return f"Magic needs a C compiler on PATH for native builds: {advice}, or pass --cc <path>."


def emit_object_file(
    ir_text: str,
    obj_path: Path,
    *,
    target: str | None = None,
    debug: bool = False,
    opt_level: int | None = None,
) -> str:
    """Compile LLVM IR text to a native object file. Returns the target triple used."""
    triple = _resolve_triple(target)
    effective_opt = normalize_opt_level(opt_level, debug=debug)
    _ensure_llvm_initialized(cross=target is not None)

    module = binding.parse_assembly(ir_text)
    module.triple = triple
    try:
        module.verify()
    except Exception as exc:
        raise MagicCompileError(f"LLVM module verification failed: {exc}") from exc

    llvm_target = binding.Target.from_triple(triple)
    target_options = {}
    if effective_opt is not None:
        target_options["opt"] = effective_opt
    target_machine = llvm_target.create_target_machine(
        jit=False,
        codemodel="default",
        **target_options,
    )
    obj_bytes = target_machine.emit_object(module)
    obj_path.write_bytes(obj_bytes)
    return triple


def _manual_link_hint(cc: str, obj_path: Path, out_path: Path, *, static: bool) -> str:
    flags = " -static" if static else ""
    return f"manual link: {cc} {obj_path}{flags} -o {out_path}"


def link_extra_c_objects(
    cc: str,
    sources: list[Path],
    out_path: Path,
    *,
    opt_level: int | None = None,
    debug: bool = False,
) -> list[Path]:
    """Compile additional project-native C sources into object files."""
    obj_paths: list[Path] = []
    for index, source in enumerate(sources):
        obj_path = out_path.with_suffix(f".native{index}.o")
        if obj_path.exists():
            fd, tmp_name = tempfile.mkstemp(suffix=f".native{index}.o", dir=out_path.parent)
            os.close(fd)
            obj_path = Path(tmp_name)
        _compile_c_object(cc, source, obj_path, opt_level=opt_level, debug=debug)
        obj_paths.append(obj_path)
    return obj_paths


def build_executable(
    ir_text: str,
    out_path: Path,
    *,
    target: str | None = None,
    static: bool = True,
    cc: str | None = None,
    keep_object: bool = False,
    debug: bool = False,
    opt_level: int | None = None,
    extra_c_sources: list[Path] | None = None,
) -> Path:
    """Build a native executable from LLVM IR text.

    On success returns ``out_path``. When no linker is available, the object file
    is retained and ``MagicCompileError`` is raised with a manual link hint.
    """
    out_path = out_path.resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    obj_path = out_path.with_suffix(".o")
    if obj_path.exists():
        fd, tmp_name = tempfile.mkstemp(suffix=".o", dir=out_path.parent)
        os.close(fd)
        obj_path = Path(tmp_name)

    normalize_opt_level(opt_level, debug=debug)
    triple = emit_object_file(ir_text, obj_path, target=target, debug=debug, opt_level=opt_level)
    linker = _detect_cc(cc)

    if linker is None:
        hint = _manual_link_hint(
            cc or "gcc",
            obj_path,
            out_path,
            static=static,
        )
        raise MagicCompileError(
            f"no C linker found; object file kept at {obj_path}. "
            f"{install_cc_hint(cc)} {hint}"
        )

    runtime_obj_paths, runtime_link_flags = link_magic_runtime_objects(
        linker,
        ir_text,
        out_path,
        opt_level=opt_level,
        debug=debug,
    )
    if extra_c_sources:
        runtime_obj_paths.extend(
            link_extra_c_objects(
                linker,
                extra_c_sources,
                out_path,
                opt_level=opt_level,
                debug=debug,
            )
        )

    link_cmd = [linker, str(obj_path), *[str(path) for path in runtime_obj_paths]]
    link_cmd.extend(["-o", str(out_path)])
    if debug:
        link_cmd.append("-g")
    if static:
        link_cmd.append("-static")
    link_cmd.extend(_windows_socket_libs(triple))
    link_cmd.extend(runtime_link_flags)

    try:
        completed = subprocess.run(
            link_cmd,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        hint = _manual_link_hint(linker, obj_path, out_path, static=static)
        raise MagicCompileError(
            f"linker invocation failed: {exc}; object file kept at {obj_path}. {hint}"
        ) from exc

    if completed.returncode != 0:
        stderr = completed.stderr.strip()
        hint = _manual_link_hint(linker, obj_path, out_path, static=static)
        message = f"link failed (exit {completed.returncode})"
        if stderr:
            message = f"{message}: {stderr}"
        message = f"{message}; object file kept at {obj_path}. {hint}"
        raise MagicCompileError(message)

    if not keep_object:
        obj_path.unlink(missing_ok=True)
    for runtime_obj in runtime_obj_paths:
        runtime_obj.unlink(missing_ok=True)

    return out_path
