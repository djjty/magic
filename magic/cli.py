"""Unified CLI for the Magic language."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from magic._version import __version__
from magic.build import VALID_OPT_LEVELS, build_executable, default_output_path, prepare_build_ir
from magic.compile import compile_file, compile_source
from magic.errors import MagicCompileError, MagicError, MagicSyntaxError, MagicTypeError
from magic.ownership import MagicOwnershipError
from magic.jit_runner import run_jit
from magic.repl import run_repl


def _resolve_function_name(ir_text: str, explicit: str | None) -> str:
    if explicit:
        return explicit
    if 'define i32 @"main"' in ir_text or "define i32 @main" in ir_text:
        return "main"
    if "__magic_script" in ir_text:
        return "__magic_script"
    return "main"


#: Shown whenever the borrow checker is bypassed, and repeated in the build
#: summary so that an unchecked binary is not mistaken for a checked one.
UNCHECKED_BUILD_WARNING = (
    "warning: the borrow checker was skipped; this build is not memory safe"
)
UNCHECKED_BUILD_SUMMARY = "this build skipped the borrow checker"


def warn_ownership_check_skipped(*, reason: str) -> None:
    """Print a prominent stderr banner when ownership checking is bypassed."""
    banner = "=" * len(UNCHECKED_BUILD_WARNING)
    print(banner, file=sys.stderr)
    print(UNCHECKED_BUILD_WARNING, file=sys.stderr)
    print(f"  cause: {reason}", file=sys.stderr)
    print(
        "  use-after-move, double frees and dangling borrows will not be caught",
        file=sys.stderr,
    )
    print(banner, file=sys.stderr)


def _ownership_skip_reason(args: argparse.Namespace) -> str | None:
    if getattr(args, "no_typecheck", False):
        return "--no-typecheck also disables ownership checking"
    if getattr(args, "no_ownership_check", False):
        return "--no-ownership-check"
    return None


def add_codegen_flags(parser: argparse.ArgumentParser) -> None:
    """Add the shared --debug / -O flags used by `magic build` and `mago build`."""
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Emit DWARF debug info and default to -O0 (for gdb / the DAP)",
    )
    parser.add_argument(
        "-O",
        dest="opt_level",
        type=int,
        choices=VALID_OPT_LEVELS,
        default=None,
        metavar="LEVEL",
        help="Optimization level 0-3, applied to both LLVM codegen and the C runtime "
        "(default: LLVM's default, or 0 with --debug)",
    )
    parser.add_argument(
        "--cache", default=True, action=argparse.BooleanOptionalAction,
        help="Reuse checked build IR and parsed modules in .magic-cache (default: enabled)",
    )


def _run_build(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Build a Magic source file to a native executable")
    parser.add_argument("source", type=Path, help="Path to a .magic source file")
    parser.add_argument("-o", "--output", type=Path, help="Output executable path")
    parser.add_argument("--target", help="LLVM target triple for cross compilation")
    parser.add_argument("--cc", help="C compiler used for linking (default: gcc or cc on PATH)")
    parser.add_argument("--static", dest="static", action="store_true", default=True, help="Static link (default)")
    parser.add_argument("--dynamic", dest="static", action="store_false", help="Dynamic link instead of static")
    parser.add_argument("--keep-object", action="store_true", help="Keep the intermediate object file")
    parser.add_argument("--no-typecheck", action="store_true", help="Skip static type checking")
    parser.add_argument(
        "--no-ownership-check",
        action="store_true",
        help="Skip Rust-style ownership checking (typecheck still runs unless --no-typecheck)",
    )
    parser.add_argument(
        "--allow-rc-cycles",
        action="store_true",
        help="Downgrade Rc strong-reference cycle detection to a warning",
    )
    add_codegen_flags(parser)
    args = parser.parse_args(argv)

    source = args.source
    if not source.is_file():
        print(f"source file not found: {source}", file=sys.stderr)
        return 1

    skip_reason = _ownership_skip_reason(args)
    if skip_reason is not None:
        warn_ownership_check_skipped(reason=skip_reason)

    try:
        skip_typecheck = args.no_typecheck
        check_own = not args.no_ownership_check and not skip_typecheck
        compiled = prepare_build_ir(
            source,
            cache=args.cache,
            target=args.target,
            skip_typecheck=skip_typecheck,
            check_own=check_own,
            allow_rc_cycles=args.allow_rc_cycles,
            emit_debug_info=args.debug,
        )
        out_path = args.output or default_output_path(source, target=args.target)
        result = build_executable(
            compiled.ir_text,
            out_path,
            target=args.target,
            static=args.static,
            cc=args.cc,
            keep_object=args.keep_object,
            debug=args.debug,
            opt_level=args.opt_level,
        )
    except (MagicSyntaxError, MagicTypeError, MagicOwnershipError, MagicCompileError) as exc:
        print(exc, file=sys.stderr)
        return 1

    if skip_reason is not None:
        print(f"{result} ({UNCHECKED_BUILD_SUMMARY})")
    else:
        print(result)
    if compiled.cache_status is not None:
        print(compiled.cache_status)
    print(f"monomorphizations: {compiled.monomorphizations}")
    return 0


def _run_mago(argv: list[str]) -> int:
    from magic.mago.cli import main as mago_main

    return mago_main(argv)


def _run_lint(argv: list[str]) -> int:
    from magic.linter.__main__ import main as lint_main

    return lint_main(argv)


def _run_fmt(argv: list[str]) -> int:
    from magic.formatter.__main__ import main as fmt_main

    return fmt_main(argv)


def _run_lsp(argv: list[str]) -> int:
    from magic.lsp.__main__ import main as lsp_main

    return lsp_main()


def _run_dap(argv: list[str]) -> int:
    from magic.dap.__main__ import main as dap_main

    return dap_main()


_SUBCOMMANDS = {
    "build": _run_build,
    "mago": _run_mago,
    "lint": _run_lint,
    "fmt": _run_fmt,
    "lsp": _run_lsp,
    "dap": _run_dap,
}


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] in _SUBCOMMANDS:
        return _SUBCOMMANDS[argv[0]](argv[1:])

    parser = argparse.ArgumentParser(description="Magic language compiler and runtime")
    parser.add_argument("--version", action="version", version=f"magic {__version__}")
    parser.add_argument("source", nargs="?", type=Path, help="Path to a .magic source file")
    parser.add_argument("--fn", help="Function name to execute (default: main or top-level script)")
    parser.add_argument("--args", nargs="*", type=int, default=[], help="Integer arguments")
    parser.add_argument("--ir", action="store_true", help="Print generated LLVM IR")
    parser.add_argument("--no-typecheck", action="store_true", help="Skip static type checking")
    parser.add_argument(
        "--no-ownership-check",
        action="store_true",
        help="Skip Rust-style ownership checking (typecheck still runs unless --no-typecheck)",
    )
    parser.add_argument(
        "--allow-rc-cycles",
        action="store_true",
        help="Downgrade Rc strong-reference cycle detection to a warning",
    )
    args = parser.parse_args(argv)

    if args.source is None:
        run_repl()
        return 0

    skip_reason = _ownership_skip_reason(args)
    if skip_reason is not None:
        warn_ownership_check_skipped(reason=skip_reason)

    try:
        skip_typecheck = args.no_typecheck
        check_own = not args.no_ownership_check and not skip_typecheck
        if args.source.suffix == ".magic" or args.source.is_file():
            ir_text = compile_file(
                args.source,
                skip_typecheck=skip_typecheck,
                check_own=check_own,
                allow_rc_cycles=args.allow_rc_cycles,
            )
        else:
            source = args.source.read_text(encoding="utf-8")
            ir_text = compile_source(
                source,
                skip_typecheck=skip_typecheck,
                check_own=check_own,
                allow_rc_cycles=args.allow_rc_cycles,
            )
    except (MagicSyntaxError, MagicTypeError, MagicOwnershipError, MagicCompileError) as exc:
        print(exc, file=sys.stderr)
        return 1

    if args.ir:
        print(ir_text)

    func_name = _resolve_function_name(ir_text, args.fn)
    try:
        result = run_jit(ir_text, func_name, *args.args)
    except MagicCompileError as exc:
        print(exc, file=sys.stderr)
        if func_name == "main" and args.fn is None:
            print(
                "hint: define a main() function, add top-level statements, or pass --fn <name>",
                file=sys.stderr,
            )
        return 1

    sys.stdout.flush()
    sys.stderr.flush()
    if func_name != "__magic_script" or args.fn is not None:
        print(result)
    return int(result)


if __name__ == "__main__":
    raise SystemExit(main())
