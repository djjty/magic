"""Interactive REPL for the Magic language."""

from __future__ import annotations

import re
import sys

from magic.compile import compile_source
from magic.errors import MagicCompileError, MagicSyntaxError, MagicTypeError
from magic.macro_expand import STATEMENT_MACROS
from magic.ownership import MagicOwnershipError
from magic.jit_runner import run_jit
from magic.parser import parse_source


def _is_complete_block(source: str) -> bool:
    lines = source.splitlines()
    if not lines:
        return False
    indent_stack = [0]
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent > indent_stack[-1]:
            indent_stack.append(indent)
        elif indent < indent_stack[-1]:
            while len(indent_stack) > 1 and indent < indent_stack[-1]:
                indent_stack.pop()
    if source.rstrip().endswith(":"):
        return False
    return source.endswith("\n") and (len(indent_stack) == 1 or not lines[-1].strip())


def run_repl() -> None:
    print("Magic REPL (v0.2). Type :quit to exit.")
    buffer = ""
    history: list[str] = []

    while True:
        try:
            prompt = ">>> " if not buffer else "... "
            line = input(prompt)
        except EOFError:
            print()
            break

        if not buffer and line.strip() in {":quit", ":exit", "exit()", "quit()"}:
            break

        buffer += line + "\n"
        if not _is_complete_block(buffer):
            continue

        chunk = buffer
        buffer = ""
        stripped = chunk.strip()
        macro = re.match(r"(\w+)\s*!", stripped)
        if macro:
            previous = "".join(history)
            name = macro[1]
            definitions = parse_source(previous).program.macros
            standalone = name in STATEMENT_MACROS or any(
                item.name == name and item.value is None for item in definitions
            )
            execution = stripped if standalone else f"print({stripped})"
            wrapped = f"{previous}\ndef repl_main():\n    {execution}\n    return 0\n"
            try:
                ir_text = compile_source(wrapped, check_own=False)
                run_jit(ir_text, "repl_main")
            except (MagicSyntaxError, MagicCompileError) as exc:
                print(exc, file=sys.stderr)
            continue
        history.append(chunk)
        full_source = "".join(history)

        try:
            ir_text = compile_source(full_source, check_own=False)
        except (MagicSyntaxError, MagicTypeError, MagicOwnershipError, MagicCompileError) as exc:
            print(exc, file=sys.stderr)
            history.pop()
            continue

        if chunk.strip().startswith("print("):
            try:
                wrapped = f"{full_source}\ndef repl_main():\n    return 0\n"
                ir_text = compile_source(wrapped, check_own=False)
                run_jit(ir_text, "repl_main")
            except MagicCompileError as exc:
                print(exc, file=sys.stderr)
            continue

        if stripped.startswith(("def ", "class ", "macro ")):
            print("defined.")
            continue

        if stripped and not stripped.startswith(("return ", "if ", "while ", "for ")):
            wrapped = f"{full_source}\ndef repl_main():\n    print({stripped})\n    return 0\n"
            try:
                ir_text = compile_source(wrapped)
                run_jit(ir_text, "repl_main")
            except (MagicSyntaxError, MagicTypeError, MagicCompileError) as exc:
                print(exc, file=sys.stderr)
            continue

        print("ok")
