"""Enum exhaustiveness checking (RFC 001)."""

from __future__ import annotations

from magic.ast_nodes import Attribute, Call, EnumDef, Match, MethodCall, Name, Program, Stmt


def _variant_names(enum_def: EnumDef) -> set[str]:
    return {variant.name for variant in enum_def.variants}


def _pattern_variants(pattern, enum_name: str, variants: set[str]) -> set[str] | str:
    if isinstance(pattern, Name) and pattern.id == "_":
        return "_"
    if isinstance(pattern, MethodCall) and isinstance(pattern.obj, Name):
        if pattern.obj.id == enum_name and pattern.method in variants:
            return {pattern.method}
    if isinstance(pattern, Call) and isinstance(pattern.func, Attribute):
        obj = pattern.func.obj
        if isinstance(obj, Name) and obj.id == enum_name and pattern.func.attr in variants:
            return {pattern.func.attr}
    if isinstance(pattern, Attribute) and isinstance(pattern.obj, Name):
        if pattern.obj.id == enum_name and pattern.attr in variants:
            return {pattern.attr}
    if isinstance(pattern, Name) and pattern.id in variants:
        return {pattern.id}
    return set()


def _pattern_enum_name(pattern) -> str | None:
    """Return the enum name a case pattern spells out, if it spells one out."""
    if isinstance(pattern, MethodCall) and isinstance(pattern.obj, Name):
        return pattern.obj.id
    if isinstance(pattern, Call) and isinstance(pattern.func, Attribute):
        if isinstance(pattern.func.obj, Name):
            return pattern.func.obj.id
    if isinstance(pattern, Attribute) and isinstance(pattern.obj, Name):
        return pattern.obj.id
    return None


def _match_subject_enums(match: Match, enum_map: dict[str, EnumDef]) -> list[EnumDef]:
    """Return the enums a match dispatches on.

    Only the enum a match's own patterns name is checked. Without this, a match
    on Option or Result is reported as a non-exhaustive match on every
    user-defined enum in the program.
    """
    qualified = sorted(
        {
            name
            for name in (_pattern_enum_name(case.pattern) for case in match.cases)
            if name is not None and name in enum_map
        }
    )
    if qualified:
        return [enum_map[name] for name in qualified]
    bare = [
        case.pattern.id
        for case in match.cases
        if isinstance(case.pattern, Name) and case.pattern.id != "_"
    ]
    if not bare:
        return []
    return [
        enum_def
        for enum_def in enum_map.values()
        if all(name in _variant_names(enum_def) for name in bare)
    ]


def _check_match(match: Match, enum_def: EnumDef) -> list[str]:
    variants = _variant_names(enum_def)
    covered: set[str] = set()
    has_wildcard = False
    for case in match.cases:
        found = _pattern_variants(case.pattern, enum_def.name, variants)
        if found == "_":
            has_wildcard = True
            continue
        if isinstance(found, set):
            covered |= found
    if has_wildcard or covered >= variants:
        return []
    missing = variants - covered
    missing_list = ", ".join(sorted(missing))
    line = match.line or enum_def.line
    return [f"non-exhaustive match on {enum_def.name}: missing case(s) {missing_list} (line {line})"]


def _walk_stmts(stmts: list[Stmt], enum_map: dict[str, EnumDef], messages: list[str]) -> None:
    for stmt in stmts:
        if isinstance(stmt, Match):
            for enum_def in _match_subject_enums(stmt, enum_map):
                messages.extend(_check_match(stmt, enum_def))
            for case in stmt.cases:
                _walk_stmts(case.body, enum_map, messages)
        if hasattr(stmt, "body") and isinstance(getattr(stmt, "body"), list):
            _walk_stmts(stmt.body, enum_map, messages)
        if hasattr(stmt, "orelse") and isinstance(getattr(stmt, "orelse"), list):
            _walk_stmts(stmt.orelse, enum_map, messages)
        for handler in getattr(stmt, "handlers", []) or []:
            _walk_stmts(getattr(handler, "body", []), enum_map, messages)
        if hasattr(stmt, "finalbody") and isinstance(getattr(stmt, "finalbody"), list):
            _walk_stmts(stmt.finalbody, enum_map, messages)


def check_enum_exhaustiveness(program: Program) -> list[str]:
    """Return diagnostic messages for non-exhaustive match arms."""
    if not program.enums:
        return []
    enum_map = {enum_def.name: enum_def for enum_def in program.enums}
    messages: list[str] = []
    for function in program.functions:
        _walk_stmts(function.body, enum_map, messages)
    for class_def in program.classes:
        for method in class_def.methods:
            _walk_stmts(method.body, enum_map, messages)
    _walk_stmts(program.top_level, enum_map, messages)
    return messages
