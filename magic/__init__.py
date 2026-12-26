"""Magic language compiler: lex, parse, typecheck, codegen, and JIT."""

from magic._version import __version__
from magic.codegen import LLVMCodeGen
from magic.compile import compile_and_run, compile_file, compile_source
from magic.errors import MagicCompileError, MagicError, MagicSyntaxError, MagicTypeError
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.parser import Parser
from magic.typechecker import typecheck

__all__ = [
    "LLVMCodeGen",
    "MagicCompileError",
    "MagicError",
    "MagicSyntaxError",
    "MagicTypeError",
    "Parser",
    "__version__",
    "compile_and_run",
    "compile_file",
    "compile_source",
    "lex",
    "run_jit",
    "typecheck",
]
