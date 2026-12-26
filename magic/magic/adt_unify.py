"""RFC 001 M3: unify bootstrap Option/Result with tagged-union enum model."""

from __future__ import annotations

from dataclasses import replace

from magic.adt import (
    OPTION_TAG_NONE,
    OPTION_TAG_SOME,
    RESULT_TAG_ERR,
    RESULT_TAG_OK,
)
from magic.ast_nodes import Call, Expr, Match, Name, Program, Stmt
from magic.types import EnumType, EnumVariantSpec, MagicType, OptionType, ResultType, TypeParam


BOOTSTRAP_OPTION_ENUM = EnumType(
    name="Option",
    variants=(
        EnumVariantSpec(name="None", fields=()),
        EnumVariantSpec(name="Some", fields=(("value", MagicType.CLASS),)),
    ),
)

BOOTSTRAP_RESULT_ENUM = EnumType(
    name="Result",
    variants=(
        EnumVariantSpec(name="Ok", fields=(("value", MagicType.CLASS),)),
        EnumVariantSpec(name="Err", fields=(("error", MagicType.CLASS),)),
    ),
)


def unify_bootstrap_adts(program: Program) -> Program:
    """Register Option/Result as synthetic enum types sharing adt.py tag layout."""
    enum_types = dict(program.enum_types)
    enum_types.setdefault("Option", BOOTSTRAP_OPTION_ENUM)
    enum_types.setdefault("Result", BOOTSTRAP_RESULT_ENUM)
    return replace(program, enum_types=enum_types)


def parse_bootstrap_adt_pattern(pattern: Expr) -> tuple[str, str, list[str]] | str | None:
    """Return (adt, variant, bind_names), '_' for wildcard, or None."""
    if isinstance(pattern, Name) and pattern.id == "_":
        return "_"
    if isinstance(pattern, Call) and isinstance(pattern.func, str):
        if pattern.func == "None" and not pattern.args:
            return "Option", "None", []
        if pattern.func == "Some":
            binds = [arg.id for arg in pattern.args if isinstance(arg, Name)]
            return "Option", "Some", binds
        if pattern.func == "Ok":
            binds = [arg.id for arg in pattern.args if isinstance(arg, Name)]
            return "Result", "Ok", binds
        if pattern.func == "Err":
            binds = [arg.id for arg in pattern.args if isinstance(arg, Name)]
            return "Result", "Err", binds
    return None


def bootstrap_variant_tag(adt_name: str, variant_name: str) -> int:
    if adt_name == "Option":
        if variant_name == "None":
            return OPTION_TAG_NONE
        if variant_name == "Some":
            return OPTION_TAG_SOME
    if adt_name == "Result":
        if variant_name == "Ok":
            return RESULT_TAG_OK
        if variant_name == "Err":
            return RESULT_TAG_ERR
    raise KeyError(f"unknown bootstrap variant: {adt_name}.{variant_name}")


def bootstrap_variants(adt_name: str) -> set[str]:
    enum_type = BOOTSTRAP_OPTION_ENUM if adt_name == "Option" else BOOTSTRAP_RESULT_ENUM
    return {variant.name for variant in enum_type.variants}


def check_bootstrap_match_exhaustiveness(
    match: Match,
    adt_name: str,
) -> list[str]:
    variants = bootstrap_variants(adt_name)
    covered: set[str] = set()
    has_wildcard = False
    for case in match.cases:
        parsed = parse_bootstrap_adt_pattern(case.pattern)
        if parsed == "_":
            has_wildcard = True
            continue
        if isinstance(parsed, tuple):
            name, variant_name, _binds = parsed
            if name == adt_name:
                covered.add(variant_name)
    if has_wildcard or covered >= variants:
        return []
    missing = ", ".join(sorted(variants - covered))
    line = match.line or 0
    return [f"non-exhaustive match on {adt_name}: missing case(s) {missing} (line {line})"]


def walk_bootstrap_match_checks(
    stmts: list[Stmt],
    subject_types: dict[str, type],
    messages: list[str],
) -> None:
    for stmt in stmts:
        if isinstance(stmt, Match):
            if isinstance(stmt.subject, Name):
                ann = subject_types.get(stmt.subject.id)
                if isinstance(ann, OptionType):
                    messages.extend(check_bootstrap_match_exhaustiveness(stmt, "Option"))
                elif isinstance(ann, ResultType):
                    messages.extend(check_bootstrap_match_exhaustiveness(stmt, "Result"))
        if hasattr(stmt, "body") and isinstance(getattr(stmt, "body"), list):
            walk_bootstrap_match_checks(stmt.body, subject_types, messages)
        if hasattr(stmt, "orelse") and isinstance(getattr(stmt, "orelse"), list):
            walk_bootstrap_match_checks(stmt.orelse, subject_types, messages)
