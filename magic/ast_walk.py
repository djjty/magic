"""Source-order traversal over the top-level buckets of a ``Program``.

``Program`` stores its declarations in eleven separate lists. Each list keeps
its own relative order, but the order *between* lists is lost, and any walker
that enumerates the buckets by hand silently ignores whichever buckets it
forgot. Every consumer that means "all top-level items" should go through
:func:`iter_top_level_items` so that adding a twelfth bucket is a one-line
change here instead of a silent omission everywhere else.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import fields

from magic.ast_nodes import (
    ClassDef,
    Call,
    ConstDecl,
    EnumDef,
    ExternFnDef,
    For,
    FunctionDef,
    If,
    ImplDef,
    Import,
    Match,
    NodeSpan,
    ParFor,
    ParallelBlock,
    MacroDef,
    Program,
    StaticDecl,
    SpawnExpr,
    Stmt,
    TraitDef,
    Try,
    TypeAlias,
    UnsafeBlock,
    UnsafeImpl,
    While,
)

# (sort_line, bucket_index, kind, node)
TopLevelItem = tuple[int, int, str, object]

TOP_LEVEL_BUCKETS: tuple[tuple[str, str], ...] = (
    ("import", "imports"),
    ("type_alias", "type_aliases"),
    ("const", "constants"),
    ("static", "statics"),
    ("macro", "macros"),
    ("enum", "enums"),
    ("trait", "traits"),
    ("impl", "impls"),
    ("unsafe_impl", "unsafe_impls"),
    ("extern_fn", "extern_functions"),
    ("class", "classes"),
    ("function", "functions"),
    ("stmt", "top_level"),
)

# Nodes without a line (synthesized by desugaring passes) sort after real source.
NO_LINE = 1 << 30


def iter_top_level_items(program: Program) -> list[TopLevelItem]:
    """Merge every top-level bucket back into source order.

    Items are ordered by line number; ties break on bucket order and then on
    position within the bucket. Nodes whose ``line`` is ``None`` sort last.
    """
    items: list[TopLevelItem] = []
    for bucket_index, (kind, attribute) in enumerate(TOP_LEVEL_BUCKETS):
        for node in getattr(program, attribute):
            line = getattr(node, "line", None)
            items.append((NO_LINE if line is None else line, bucket_index, kind, node))
    items.sort(key=lambda item: (item[0], item[1]))
    return items


def top_level_item_name(node: object) -> str:
    """Return a stable identifying name for a top-level node."""
    if isinstance(node, Import):
        return node.module
    if isinstance(node, ImplDef):
        return f"{node.trait_name} for {node.class_name}"
    if isinstance(node, UnsafeImpl):
        return f"{node.trait_name} for {node.type_name}"
    if isinstance(
        node,
        (
            TypeAlias,
            ConstDecl,
            StaticDecl,
            MacroDef,
            EnumDef,
            TraitDef,
            ExternFnDef,
            ClassDef,
            FunctionDef,
        ),
    ):
        return node.name
    return type(node).__name__


def fingerprint_top_level(program: Program) -> list[tuple[str, str]]:
    """Build a comparable summary of a program's top-level declarations."""
    return [(kind, top_level_item_name(node)) for _, _, kind, node in iter_top_level_items(program)]


def iter_stmt_body_owners(program: Program) -> Iterator[tuple[object, str]]:
    """Yield every ``(owner, attribute)`` pair holding a top-level statement list.

    A desugaring pass that forgets one of these silently leaves the old syntax in
    place, so every pass should drive its traversal from here.
    """
    yield program, "top_level"
    for func in program.functions:
        yield func, "body"
    for cls in program.classes:
        for method in cls.methods:
            yield method, "body"
    for trait in program.traits:
        for method in trait.methods:
            yield method, "body"
    for impl in program.impls:
        for method in impl.methods:
            yield method, "body"
    for unsafe_impl in program.unsafe_impls:
        yield unsafe_impl, "body"


StmtTransform = Callable[[Stmt], list[Stmt]]


def map_stmts(stmts: list[Stmt], transform: StmtTransform) -> list[Stmt]:
    """Rewrite ``stmts`` bottom-up, recursing through every nested body.

    ``transform`` receives each statement after its children have been rewritten
    and returns the replacement sequence.
    """
    result: list[Stmt] = []
    for stmt in stmts:
        if isinstance(stmt, If):
            stmt.body = map_stmts(stmt.body, transform)
            stmt.orelse = map_stmts(stmt.orelse, transform)
        elif isinstance(stmt, While):
            stmt.body = map_stmts(stmt.body, transform)
            stmt.orelse = map_stmts(stmt.orelse, transform)
        elif isinstance(stmt, (For, ParFor, ParallelBlock, UnsafeBlock)):
            stmt.body = map_stmts(stmt.body, transform)
        elif isinstance(stmt, Try):
            stmt.body = map_stmts(stmt.body, transform)
            for handler in stmt.handlers:
                handler.body = map_stmts(handler.body, transform)
            stmt.finalbody = map_stmts(stmt.finalbody, transform)
        elif isinstance(stmt, Match):
            for case in stmt.cases:
                case.body = map_stmts(case.body, transform)
        result.extend(transform(stmt))
    return result


def map_program_stmts(program: Program, transform: StmtTransform) -> Program:
    """Apply :func:`map_stmts` to every statement body in ``program``."""
    for owner, attribute in iter_stmt_body_owners(program):
        setattr(owner, attribute, map_stmts(getattr(owner, attribute), transform))
    return program


def uses_native_threads(program: Program) -> bool:
    """Whether exception states must be isolated between native threads."""
    def visit(node: object) -> bool:
        if isinstance(node, (SpawnExpr, ParFor)):
            return True
        if isinstance(node, Call) and node.func in {"__thread_spawn", "__executor_submit"}:
            return True
        if isinstance(node, (list, tuple)):
            return any(visit(item) for item in node)
        if isinstance(node, NodeSpan):
            return any(visit(getattr(node, field.name)) for field in fields(node))
        return False

    return any(visit(getattr(owner, attr)) for owner, attr in iter_stmt_body_owners(program))
