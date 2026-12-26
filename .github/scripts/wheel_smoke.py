"""Smoke-test an installed magic-lang wheel.

Run this with an interpreter that has the wheel installed, from a working
directory outside the source checkout, so that ``import magic`` resolves to the
installed distribution instead of the repository. It fails loudly if the
distribution is missing the Magic standard library or the C runtime sources,
which the compiler loads at runtime relative to the installed package.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

EXPECTED_STDLIB_MODULES = ("collections", "json", "str", "math")
EXPECTED_CSRC_SOURCES = ("magic_hash.c", "magic_convert.c", "magic_socket.c")


def _fail(message: str) -> None:
    print(f"FAIL: {message}", file=sys.stderr)
    raise SystemExit(1)


def check_not_running_from_checkout() -> Path:
    import magic

    package_dir = Path(magic.__file__).resolve().parent
    if (package_dir.parent / "pyproject.toml").is_file():
        _fail(
            f"imported magic from the source checkout at {package_dir}; "
            "run this script from a directory outside the repository"
        )
    print(f"ok: imported installed magic from {package_dir}")
    return package_dir


def check_version(package_dir: Path) -> None:
    from importlib.metadata import version

    import magic
    from magic.cli import __version__ as cli_version

    dist_version = version("magic-lang")
    if not (dist_version == magic.__version__ == cli_version):
        _fail(
            "version is not single-sourced: "
            f"dist={dist_version} magic.__version__={magic.__version__} cli={cli_version}"
        )
    print(f"ok: version single-sourced as {dist_version}")


def check_stdlib(package_dir: Path) -> None:
    from magic.modules import STDLIB_DIR

    if not STDLIB_DIR.is_dir():
        _fail(f"stdlib directory missing from the distribution: {STDLIB_DIR}")
    modules = sorted(path.stem for path in STDLIB_DIR.glob("*.magic"))
    if not modules:
        _fail(f"no .magic stdlib modules found in {STDLIB_DIR}")
    missing = [name for name in EXPECTED_STDLIB_MODULES if name not in modules]
    if missing:
        _fail(f"stdlib modules missing from the distribution: {missing}")
    print(f"ok: {len(modules)} stdlib .magic modules present in {STDLIB_DIR}")


def check_csrc(package_dir: Path) -> None:
    from magic.build import CSRC_DIR

    if not CSRC_DIR.is_dir():
        _fail(f"csrc directory missing from the distribution: {CSRC_DIR}")
    sources = sorted(path.name for path in CSRC_DIR.glob("*.c"))
    if not sources:
        _fail(f"no .c runtime sources found in {CSRC_DIR}")
    missing = [name for name in EXPECTED_CSRC_SOURCES if name not in sources]
    if missing:
        _fail(f"C runtime sources missing from the distribution: {missing}")
    print(f"ok: {len(sources)} C runtime sources present in {CSRC_DIR}")


def check_compile_and_run_with_stdlib_import() -> None:
    from magic.compile import compile_file
    from magic.jit_runner import run_jit

    source = "import math\n\ndef main() -> int:\n    return math.abs(-42)\n"
    with tempfile.TemporaryDirectory(prefix="magic-wheel-smoke-") as tmp:
        entry = Path(tmp) / "smoke.magic"
        entry.write_text(source, encoding="utf-8")
        ir_text = compile_file(entry)
        if "math__abs" not in ir_text:
            _fail("stdlib import did not produce a namespaced symbol; got IR without math__abs")
        result = run_jit(ir_text, "main")
    if result != 42:
        _fail(f"JIT run of a stdlib-importing program returned {result}, expected 42")
    print("ok: compiled and JIT-ran a program importing the packaged stdlib")


def main() -> int:
    package_dir = check_not_running_from_checkout()
    check_version(package_dir)
    check_stdlib(package_dir)
    check_csrc(package_dir)
    check_compile_and_run_with_stdlib_import()
    print("wheel smoke test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
