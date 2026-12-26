"""Magic source formatter."""

from __future__ import annotations

from pathlib import Path

from magic.ast_walk import fingerprint_top_level
from magic.formatter.printer import UnsupportedNode, format_program, should_skip_formatting
from magic.lexer import lex
from magic.parser import Parser


def format_source(source: str, *, source_file: str | None = None) -> str:
    """Format Magic source. Returns original source when formatting is unsafe."""
    try:
        program = Parser(lex(source), source_file=source_file).parse()
    except Exception:
        return source

    if should_skip_formatting(source, program):
        return source

    try:
        formatted = format_program(source, program)
    except UnsupportedNode:
        return source
    if not _preserves_structure(program, formatted, source_file=source_file):
        return source
    if not _is_idempotent(formatted, source_file=source_file):
        return source
    return formatted


def format_file(path: str | Path, *, write: bool = False) -> str:
    """Format a Magic file, optionally writing the result back to disk."""
    file_path = Path(path)
    source = file_path.read_text(encoding="utf-8")
    formatted = format_source(source, source_file=str(file_path))
    if write and formatted != source:
        file_path.write_text(formatted, encoding="utf-8")
    return formatted


def _preserves_structure(program, formatted: str, *, source_file: str | None) -> bool:
    """Reject output whose top-level declarations differ from the input's.

    Idempotence alone cannot catch a dropped declaration: once a bucket is
    missing, reformatting the truncated output is perfectly stable.
    """
    try:
        reparsed = Parser(lex(formatted), source_file=source_file).parse()
    except Exception:
        return False
    return fingerprint_top_level(reparsed) == fingerprint_top_level(program)


def _is_idempotent(formatted: str, *, source_file: str | None) -> bool:
    """Ensure a second formatting pass is stable."""
    try:
        program = Parser(lex(formatted), source_file=source_file).parse()
    except Exception:
        return False
    if should_skip_formatting(formatted, program):
        return False
    try:
        second = format_program(formatted, program)
    except UnsupportedNode:
        return False
    return second == formatted
