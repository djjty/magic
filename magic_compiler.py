"""Backward-compatible entry point for the Magic compiler."""

from magic.cli import main as cli_main
from magic.compile import compile_and_run, compile_source
from magic.lexer import lex
from magic.parser import Parser


def tokenize(code: str):
    """Return legacy (kind_name, value) tuples for compatibility."""
    return [
        (token.kind.name, token.value)
        for token in lex(code)
        if token.kind.name not in {"EOF", "INDENT", "DEDENT", "NEWLINE"}
    ]


class MagicCompiler:
    """Legacy wrapper that compiles Magic source through the new pipeline."""

    def compile(self, tokens_or_source):
        if isinstance(tokens_or_source, str):
            source = tokens_or_source
        else:
            raise TypeError(
                "MagicCompiler.compile now expects source text; use magic.lex/Parser/LLVMCodeGen directly."
            )
        return compile_source(source)


def execute_llvm_ir(llvm_ir_string: str, func_name: str, *args: int) -> int:
    from magic.jit_runner import run_jit

    return run_jit(llvm_ir_string, func_name, *args)


if __name__ == "__main__":
    raise SystemExit(cli_main())
