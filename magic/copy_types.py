"""Eligibility for the built-in Copy marker."""

from magic.ast_nodes import Program
from magic.errors import MagicTypeError
from magic.numeric import is_numeric_type
from magic.type_registry import resolve_type_annotation
from magic.types import MagicType, TypeAnnotation


def is_scalar_copy(annotation: TypeAnnotation) -> bool:
    return isinstance(annotation, MagicType) and (
        annotation in {MagicType.BOOL, MagicType.TYPE} or is_numeric_type(annotation)
    )


def check_copy_derives(program: Program) -> set[str]:
    """The first Copy ABI supports plain scalar records with no drop glue."""
    aliases = {alias.name: alias.target for alias in program.type_aliases}
    classes = set()
    for cls in program.classes:
        if not cls.derive_copy:
            continue
        if cls.base_classes or cls.type_params:
            raise MagicTypeError(f"cannot derive Copy for `{cls.name}` with bases or type parameters")
        if any(method.name in {"drop", "__drop__", "__del__"} for method in cls.methods):
            raise MagicTypeError(f"cannot derive Copy for `{cls.name}` with a destructor")
        for field, ann, borrow in cls.fields:
            resolved = resolve_type_annotation(ann, type_aliases=aliases)
            if (
                borrow or not is_scalar_copy(resolved) or field in cls.field_not_send
                or (field == "handle" and resolved == MagicType.INT64)
            ):
                raise MagicTypeError(f"cannot derive Copy for `{cls.name}`: field `{field}` is not Copy")
        classes.add(cls.name)
    return classes
