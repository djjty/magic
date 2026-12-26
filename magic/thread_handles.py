"""Compiler-provided JoinHandle for `spawn`, separate from `thread.JoinHandle`."""

from magic.ast_nodes import Attribute, ClassDef, Constant, FunctionDef, Name, Param, Program, Return
from magic.types import MagicType

JOIN_STATUS = "$join_status"
JOIN_PENDING = 2
JOIN_START_FAILED = 3


def inject_join_handle(program: Program) -> None:
    if any(cls.name == "JoinHandle" for cls in program.classes):
        return
    program.classes.append(ClassDef(
        name="JoinHandle",
        type_params=[],
        base_classes=[],
        fields=[("handle", MagicType.INT64, None), (JOIN_STATUS, MagicType.INT, None)],
        methods=[
            FunctionDef(
                name="join",
                type_params=[],
                params=[Param(name="self")],
                return_type=MagicType.INT,
                body=[Return(value=Constant(value=0))],  # Intrinsic at call sites.
            ),
            FunctionDef(
                name="join_status",
                type_params=[],
                params=[Param(name="self", borrow="ref")],
                return_type=MagicType.INT,
                body=[Return(value=Attribute(obj=Name(id="self"), attr=JOIN_STATUS))],
            ),
        ],
    ))
