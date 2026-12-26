"""Validate ``extern fn`` declarations (RFC 004)."""

from __future__ import annotations

from magic.ast_nodes import Program
from magic.errors import MagicCompileError
from magic.types import (
    FnType,
    ListType,
    MagicType,
    OptionType,
    RcType,
    ResultType,
    TypeAnnotation,
    TypeParam,
)
from magic.type_registry import resolve_type_annotation


_FFI_ALLOWED = frozenset(
    {
        MagicType.INT,
        MagicType.INT8,
        MagicType.INT16,
        MagicType.INT32,
        MagicType.INT64,
        MagicType.UINT8,
        MagicType.UINT16,
        MagicType.UINT32,
        MagicType.UINT64,
        MagicType.FLOAT32,
        MagicType.FLOAT64,
        MagicType.BOOL,
        MagicType.CHAR,
        MagicType.BYTE,
        MagicType.VOID,
        MagicType.FN,
    }
)


def _is_ffi_allowed(annotation: TypeAnnotation, *, type_aliases: dict[str, TypeAnnotation]) -> bool:
    resolved = resolve_type_annotation(annotation, type_aliases=type_aliases)
    if isinstance(resolved, MagicType):
        if resolved == MagicType.STR:
            return False
        return resolved in _FFI_ALLOWED or resolved.value.startswith("*")
    if isinstance(resolved, TypeParam):
        return resolved.name.startswith("*")
    if isinstance(resolved, (OptionType, ResultType, ListType, RcType)):
        return False
    if isinstance(resolved, FnType):
        for param in resolved.params:
            if not _is_ffi_allowed(param.type, type_aliases=type_aliases):
                return False
        return _is_ffi_allowed(resolved.return_type, type_aliases=type_aliases)
    return False


def lower_extern_functions(program: Program) -> Program:
    """Validate extern declarations and keep them for external linkage in codegen."""
    type_aliases = {alias.name: alias.target for alias in program.type_aliases}
    for extern in program.extern_functions:
        if extern.return_type is not None:
            resolved_ret = resolve_type_annotation(extern.return_type, type_aliases=type_aliases)
            if isinstance(resolved_ret, (OptionType, ResultType)):
                raise MagicCompileError(
                    f"extern fn `{extern.name}` cannot return Option/Result across ABI (RFC 004)"
                )
            if not _is_ffi_allowed(extern.return_type, type_aliases=type_aliases):
                raise MagicCompileError(
                    f"extern fn `{extern.name}` return type is not C-representable"
                )
        for param in extern.params:
            if param.type is None:
                continue
            if not _is_ffi_allowed(param.type, type_aliases=type_aliases):
                raise MagicCompileError(
                    f"extern fn `{extern.name}` parameter `{param.name}` is not C-representable"
                )
    return program
