"""JIT execution for Magic LLVM IR."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from llvmlite import binding

from magic.build import (
    _detect_cc,
    _ir_calls_symbol,
    compile_magic_runtime_shared_library,
    ir_required_runtime_modules,
    runtime_jit_cache_dir,
    ir_uses_http_get,
    ir_uses_network_runtime,
    tls_runtime_dirs,
)
from magic.errors import MagicCompileError

_initialized = False
_loaded_runtime_keys: set[str] = set()
_runtime_errors: dict[str, str] = {}
_last_runtime_lib: Path | None = None
_registered_dll_dirs: set[str] = set()
# Handles from os.add_dll_directory must outlive every dependent load.
_dll_directory_handles: list = []
# One long-lived MCJIT engine for IR that uses permanently loaded native runtime
# modules. Disposing an engine after load_library_permanently() can corrupt the
# Windows heap (0xc0000374); creating one engine per run_jit call also exhausts
# memory over hundreds of tests. Reuse one engine with uniquified entry symbols.
# Network/socket IR additionally runs in a fresh subprocess on Windows because
# repeated async poll modules in one MCJIT engine can hang or corrupt the heap.
_shared_runtime_engine = None


def _ensure_llvm_initialized() -> None:
    global _initialized
    if _initialized:
        return
    binding.initialize_native_target()
    binding.initialize_native_asmprinter()
    _initialized = True


def _module_build_flags(modules: list, triple: str) -> tuple[list[str], list[str]]:
    """Collect deduplicated extra cflags and link flags for the given modules."""
    cflags: list[str] = []
    link_flags: list[str] = []
    for module in modules:
        if module.extra_cflags is not None:
            for flag in module.extra_cflags(triple):
                if flag not in cflags:
                    cflags.append(flag)
        if module.extra_link_flags is not None:
            for flag in module.extra_link_flags(triple):
                if flag not in link_flags:
                    link_flags.append(flag)
    return cflags, link_flags


def _runtime_cache_key(cc: str, modules: list, build_flags: list[str] | None = None) -> str:
    digest = hashlib.sha256()
    digest.update(sys.platform.encode("utf-8"))
    digest.update(b"\0")
    cc_part = Path(cc).stem if Path(cc).exists() else cc.replace("\\", "_").replace("/", "_")
    digest.update(cc_part.encode("utf-8"))
    digest.update(b"\0")
    for module in modules:
        digest.update(module.source.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(module.source.read_bytes())
        digest.update(b"\0")
    # Feature macros such as -DMAGIC_TLS_OPENSSL change the ABI-visible behaviour
    # of identical sources, so a TLS-on build must not reuse a TLS-off library.
    for flag in build_flags or ():
        digest.update(flag.encode("utf-8"))
        digest.update(b"\0")
    return "magic_rt_" + digest.hexdigest()[:24]


def _register_runtime_dll_dirs(triple: str) -> None:
    """Make optional-dependency shared libraries loadable by the JIT runtime.

    A TLS-enabled runtime library resolves against an import library at link
    time but still needs libssl/libcrypto at load time. Missing directories are
    simply skipped: the load failure below reports a clearer message.
    """
    for directory in tls_runtime_dirs(triple):
        if directory in _registered_dll_dirs or not Path(directory).is_dir():
            continue
        _registered_dll_dirs.add(directory)
        if sys.platform == "win32":
            try:
                _dll_directory_handles.append(os.add_dll_directory(directory))
            except OSError:
                pass
        path_key = "PATH" if sys.platform == "win32" else (
            "DYLD_LIBRARY_PATH" if sys.platform == "darwin" else "LD_LIBRARY_PATH"
        )
        existing = os.environ.get(path_key, "")
        if directory not in existing.split(os.pathsep):
            os.environ[path_key] = (
                f"{directory}{os.pathsep}{existing}" if existing else directory
            )


def _shared_library_suffix() -> str:
    if sys.platform == "win32":
        return ".dll"
    if sys.platform == "darwin":
        return ".dylib"
    return ".so"


def load_jit_runtime_modules(ir_text: str, *, cc: str | None = None) -> None:
    """Build (if needed) and load all C runtime modules referenced by IR."""
    global _last_runtime_lib
    modules = ir_required_runtime_modules(ir_text)
    if not modules:
        return

    linker = _detect_cc(cc)
    if linker is None:
        message = (
            "This program requires a C compiler (gcc) on PATH to build Magic runtime "
            "support libraries for JIT execution"
        )
        raise MagicCompileError(message)

    _ensure_llvm_initialized()
    triple = binding.get_default_triple()
    extra_cflags, extra_link_flags = _module_build_flags(modules, triple)

    cache_key = _runtime_cache_key(linker, modules, [*extra_cflags, *extra_link_flags])
    if cache_key in _loaded_runtime_keys:
        return
    if cache_key in _runtime_errors:
        raise MagicCompileError(_runtime_errors[cache_key])

    cache_dir = runtime_jit_cache_dir()
    cache_dir.mkdir(parents=True, exist_ok=True)
    lib_path = cache_dir / f"{cache_key}{_shared_library_suffix()}"

    _register_runtime_dll_dirs(triple)

    try:
        if not lib_path.is_file():
            sources = [module.source for module in modules]
            compile_magic_runtime_shared_library(
                linker,
                sources,
                lib_path,
                extra_link_flags=extra_link_flags,
                extra_cflags=extra_cflags,
            )
        binding.load_library_permanently(str(lib_path))
        _last_runtime_lib = lib_path
        if sys.platform == "win32" and ir_uses_network_runtime(ir_text):
            try:
                binding.load_library_permanently("ws2_32.dll")
            except OSError:
                pass
        _loaded_runtime_keys.add(cache_key)
    except MagicCompileError as exc:
        _runtime_errors[cache_key] = str(exc)
        raise
    except OSError as exc:
        _runtime_errors[cache_key] = f"failed to load runtime support library: {exc}"
        raise MagicCompileError(_runtime_errors[cache_key]) from exc


def load_http_jit_runtime(*, cc: str | None = None) -> None:
    """Backward-compatible HTTP runtime loader."""
    load_jit_runtime_modules("__http_get", cc=cc)


def _unique_jit_symbol(ir_text: str, func_name: str) -> tuple[str, str]:
    suffix = hashlib.sha256(ir_text.encode()).hexdigest()[:12]
    unique = f"__magic_jit_{suffix}_{func_name}"
    quoted_old = f'@"{func_name}"'
    quoted_new = f'@"{unique}"'
    if quoted_old in ir_text:
        return ir_text.replace(quoted_old, quoted_new), unique
    pattern = rf"@{re.escape(func_name)}\b"
    if re.search(pattern, ir_text):
        return re.sub(pattern, f"@{unique}", ir_text), unique
    return ir_text, func_name


def _get_shared_runtime_engine():
    global _shared_runtime_engine
    if _shared_runtime_engine is not None:
        return _shared_runtime_engine
    target_machine = binding.Target.from_default_triple().create_target_machine()
    anchor = binding.parse_assembly(
        "define internal i32 @__magic_jit_anchor() { ret i32 0 }"
    )
    _shared_runtime_engine = binding.create_mcjit_compiler(anchor, target_machine)
    _shared_runtime_engine.finalize_object()
    return _shared_runtime_engine


def _jit_set_argv(argv: list[str]) -> None:
    if _last_runtime_lib is None or not _last_runtime_lib.is_file():
        return
    lib = ctypes.CDLL(str(_last_runtime_lib))
    encoded = [arg.encode("utf-8") for arg in argv]
    c_argv = (ctypes.c_char_p * (len(encoded) + 1))()
    for index, item in enumerate(encoded):
        c_argv[index] = ctypes.c_char_p(item)
    c_argv[len(encoded)] = None
    lib.magic_set_argv(ctypes.c_int32(len(encoded)), c_argv)


def _invoke_jit_function(engine, func_name: str, args: tuple[int, ...]) -> int:
    func_ptr = engine.get_function_address(func_name)
    if func_ptr == 0:
        raise MagicCompileError(f"function not found in JIT module: {func_name}")

    arg_types = [ctypes.c_int32] * len(args)
    c_func_type = ctypes.CFUNCTYPE(ctypes.c_int32, *arg_types)
    c_func = c_func_type(func_ptr)
    try:
        return int(c_func(*args))
    except TypeError as exc:
        raise MagicCompileError(
            f"argument count mismatch for {func_name}: expected compatible signature, got {len(args)} args"
        ) from exc


def _run_jit_impl(
    ir_text: str,
    func_name: str,
    *args: int,
    argv: list[str] | None = None,
) -> int:
    _ensure_llvm_initialized()

    if ir_uses_http_get(ir_text) or ir_required_runtime_modules(ir_text):
        load_jit_runtime_modules(ir_text)

    uses_permanent_runtime = bool(ir_required_runtime_modules(ir_text))
    jit_ir = ir_text
    jit_func = func_name
    if uses_permanent_runtime:
        jit_ir, jit_func = _unique_jit_symbol(ir_text, func_name)

    module = binding.parse_assembly(jit_ir)
    try:
        module.verify()
    except Exception as exc:
        raise MagicCompileError(f"LLVM module verification failed: {exc}") from exc

    if uses_permanent_runtime:
        engine = _get_shared_runtime_engine()
        engine.add_module(module)
        engine.finalize_object()
        if "magic_set_argv" in ir_text or _ir_calls_symbol(ir_text, "__argv"):
            _jit_set_argv(argv if argv is not None else sys.argv)
        return _invoke_jit_function(engine, jit_func, args)

    target_machine = binding.Target.from_default_triple().create_target_machine()
    engine = binding.create_mcjit_compiler(module, target_machine)
    try:
        engine.finalize_object()
        if "magic_set_argv" in ir_text or _ir_calls_symbol(ir_text, "__argv"):
            _jit_set_argv(argv if argv is not None else sys.argv)
        return _invoke_jit_function(engine, func_name, args)
    finally:
        engine.close()


def _run_jit_subprocess_isolated(
    ir_text: str,
    func_name: str,
    *args: int,
    argv: list[str] | None = None,
) -> int:
    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".json",
        delete=False,
        encoding="utf-8",
    ) as payload_handle:
        result_path = Path(payload_handle.name).with_suffix(".result")
        payload = {
            "ir": ir_text,
            "func": func_name,
            "args": list(args),
            "argv": argv,
            "result_path": str(result_path),
        }
        json.dump(payload, payload_handle)
        payload_path = Path(payload_handle.name)

    try:
        completed = subprocess.run(
            [sys.executable, "-m", "magic.jit_worker", str(payload_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=False,
        )
    finally:
        payload_path.unlink(missing_ok=True)

    # Program output is written by the JIT-compiled code in the worker process.
    # It is captured to keep JIT diagnostics separate, so forward it explicitly.
    if completed.stdout:
        sys.stdout.write(completed.stdout)
        sys.stdout.flush()

    stderr = completed.stderr.strip()
    if result_path.is_file():
        if completed.stderr:
            sys.stderr.write(completed.stderr)
            sys.stderr.flush()
        try:
            result_text = result_path.read_text(encoding="utf-8").strip()
            return int(result_text)
        finally:
            result_path.unlink(missing_ok=True)

    if completed.returncode in (-1073740940, 3221226356, -1073741819, 3221225477):
        raise MagicCompileError(
            "JIT subprocess crashed (Windows native/JIT heap or access violation)"
        )
    if stderr:
        raise MagicCompileError(stderr)
    if completed.returncode != 0:
        raise SystemExit(completed.returncode)
    raise MagicCompileError("JIT subprocess produced no result")


def run_jit(
    ir_text: str,
    func_name: str,
    *args: int,
    argv: list[str] | None = None,
) -> int:
    """Parse LLVM IR, verify it, JIT-compile, and invoke the named function."""
    if sys.platform == "win32" and ir_required_runtime_modules(ir_text):
        return _run_jit_subprocess_isolated(ir_text, func_name, *args, argv=argv)
    return _run_jit_impl(ir_text, func_name, *args, argv=argv)
