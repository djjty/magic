"""Lower user ``enum`` / ``match`` — ADT tagged unions (RFC 001) or legacy int tags."""

from __future__ import annotations

import os
from dataclasses import replace

from magic.ast_nodes import (
    AnnAssign,
    Assign,
    Attribute,
    BinOp,
    Call,
    Compare,
    Constant,
    ConstDecl,
    EnumDef,
    EnumVariant,
    Expr,
    FunctionDef,
    If,
    Match,
    MatchCase,
    Name,
    Program,
    Return,
    Stmt,
    TypeAlias,
)
from magic.types import EnumType, EnumVariantSpec, MagicType, TypeAnnotation, TypeParam


def _enum_mode() -> str:
    return os.environ.get("MAGIC_ENUM_MODE", "adt").lower()


def _variant_const(enum_name: str, variant: str) -> str:
    return f"{enum_name}__{variant}"


def _enum_type_param(enum_name: str) -> str:
    return f"__enum_{enum_name}"


def _variant_names(enum_def: EnumDef) -> list[str]:
    return [variant.name for variant in enum_def.variants]


def _to_enum_type(enum_def: EnumDef) -> EnumType:
    variants = tuple(
        EnumVariantSpec(
            name=variant.name,
            fields=tuple(variant.fields),
        )
        for variant in enum_def.variants
    )
    return EnumType(name=enum_def.name, variants=variants)


def _lower_enum_def_legacy(enum_def: EnumDef) -> tuple[TypeAlias, list[ConstDecl]]:
    alias = TypeAlias(
        line=enum_def.line,
        col=enum_def.col,
        name=enum_def.name,
        target=MagicType.INT,
    )
    consts: list[ConstDecl] = []
    for index, variant in enumerate(enum_def.variants):
        consts.append(
            ConstDecl(
                line=enum_def.line,
                col=enum_def.col,
                name=_variant_const(enum_def.name, variant.name),
                type=MagicType.INT,
                value=Constant(value=index),
            )
        )
    return alias, consts


def _pattern_tag(pattern: Expr, enum_names: set[str]) -> tuple[str, str] | None:
    if isinstance(pattern, Call) and isinstance(pattern.func, Attribute):
        if isinstance(pattern.func.obj, Name) and pattern.func.obj.id in enum_names:
            return pattern.func.obj.id, pattern.func.attr
    if isinstance(pattern, Attribute) and isinstance(pattern.obj, Name):
        if pattern.obj.id in enum_names:
            return pattern.obj.id, pattern.attr
    if isinstance(pattern, Name):
        if pattern.id == "_":
            return None, "_"
        return None, pattern.id
    return None


def _lower_match_legacy(stmt: Match, enum_names: set[str]) -> list[Stmt]:
    if not stmt.cases:
        return []
    subject = stmt.subject
    chain: Stmt | None = None
    default: list[Stmt] = [Return(value=Constant(value=0))]
    for case in reversed(stmt.cases):
        enum_name, variant = _pattern_tag(case.pattern, enum_names)
        if variant == "_":
            body = list(case.body)
            orelse: list[Stmt] = [chain] if chain is not None else default
            chain = If(test=Constant(value=True), body=body, orelse=orelse)
            continue
        if enum_name is not None:
            tag_expr: Expr = Name(id=_variant_const(enum_name, variant))
        else:
            tag_expr = Name(id=_variant_const(next(iter(enum_names), ""), variant))
        test = Compare(op="==", left=subject, right=tag_expr)
        body = list(case.body)
        if case.guard is not None:
            body = [If(test=case.guard, body=body, orelse=[Pass()])]
        orelse = [chain] if chain is not None else default
        chain = If(test=test, body=body, orelse=orelse)
    return [chain] if chain is not None else []


def _rewrite_expr_legacy(expr: Expr, enum_names: set[str]) -> Expr:
    if isinstance(expr, Attribute) and isinstance(expr.obj, Name):
        if expr.obj.id in enum_names:
            return Name(id=_variant_const(expr.obj.id, expr.attr))
    if isinstance(expr, Call):
        return Call(
            func=expr.func,
            args=[_rewrite_expr_legacy(arg, enum_names) for arg in expr.args],
            line=expr.line,
            col=expr.col,
        )
    if isinstance(expr, BinOp):
        return BinOp(
            op=expr.op,
            left=_rewrite_expr_legacy(expr.left, enum_names),
            right=_rewrite_expr_legacy(expr.right, enum_names),
            line=expr.line,
            col=expr.col,
        )
    if isinstance(expr, Compare):
        return Compare(
            op=expr.op,
            left=_rewrite_expr_legacy(expr.left, enum_names),
            right=_rewrite_expr_legacy(expr.right, enum_names),
            line=expr.line,
            col=expr.col,
        )
    return expr


def _rewrite_type_annotation_legacy(ann, enum_names: set[str]):
    if isinstance(ann, TypeParam) and ann.name in enum_names:
        return MagicType.INT
    return ann


def _rewrite_stmts_legacy(stmts: list[Stmt], enum_names: set[str]) -> list[Stmt]:
    out: list[Stmt] = []
    for stmt in stmts:
        if isinstance(stmt, Match):
            out.extend(_lower_match_legacy(stmt, enum_names))
            continue
        if isinstance(stmt, If):
            out.append(
                If(
                    test=_rewrite_expr_legacy(stmt.test, enum_names),
                    body=_rewrite_stmts_legacy(stmt.body, enum_names),
                    orelse=_rewrite_stmts_legacy(stmt.orelse, enum_names),
                    line=stmt.line,
                    col=stmt.col,
                )
            )
            continue
        if isinstance(stmt, AnnAssign):
            out.append(
                replace(
                    stmt,
                    type=_rewrite_type_annotation_legacy(stmt.type, enum_names),
                    value=_rewrite_expr_legacy(stmt.value, enum_names) if stmt.value else None,
                )
            )
            continue
        if isinstance(stmt, Assign):
            out.append(replace(stmt, value=_rewrite_expr_legacy(stmt.value, enum_names)))
            continue
        if isinstance(stmt, Return) and stmt.value is not None:
            out.append(replace(stmt, value=_rewrite_expr_legacy(stmt.value, enum_names)))
            continue
        out.append(stmt)
    return out


def _rewrite_function_legacy(function: FunctionDef, enum_names: set[str]) -> FunctionDef:
    return replace(function, body=_rewrite_stmts_legacy(function.body, enum_names))


def lower_enums_legacy(program: Program) -> Program:
    """Expand enum definitions to int tags and match to if/elif (Gen2 MVP)."""
    if not program.enums:
        enum_names: set[str] = set()
    else:
        enum_names = {enum_def.name for enum_def in program.enums}
    new_aliases = list(program.type_aliases)
    new_consts = list(program.constants)
    enum_types: dict[str, EnumType] = {}
    for enum_def in program.enums:
        alias, consts = _lower_enum_def_legacy(enum_def)
        new_aliases.append(alias)
        new_consts.extend(consts)
        enum_types[enum_def.name] = _to_enum_type(enum_def)

    new_functions = [_rewrite_function_legacy(fn, enum_names) for fn in program.functions]
    new_classes = []
    for class_def in program.classes:
        new_methods = [_rewrite_function_legacy(method, enum_names) for method in class_def.methods]
        new_classes.append(replace(class_def, methods=new_methods))

    return replace(
        program,
        enums=[],
        enum_types=enum_types,
        type_aliases=new_aliases,
        constants=new_consts,
        classes=new_classes,
        functions=new_functions,
        top_level=_rewrite_stmts_legacy(program.top_level, enum_names),
    )


def lower_enums_adt(program: Program) -> Program:
    """Register tagged-union enum types; preserve ``match`` for codegen."""
    enum_types = dict(program.enum_types)
    new_aliases = list(program.type_aliases)
    for enum_def in program.enums:
        enum_types[enum_def.name] = _to_enum_type(enum_def)
        new_aliases.append(
            TypeAlias(
                line=enum_def.line,
                col=enum_def.col,
                name=enum_def.name,
                target=TypeParam(_enum_type_param(enum_def.name)),
            )
        )
    return replace(
        program,
        enums=[],
        enum_types=enum_types,
        type_aliases=new_aliases,
    )


def lower_enums(program: Program, *, mode: str | None = None) -> Program:
    """Lower enums according to ``mode`` (``adt`` default, or ``legacy``)."""
    selected = (mode or _enum_mode()).lower()
    if selected == "legacy":
        return lower_enums_legacy(program)
    return lower_enums_adt(program)
