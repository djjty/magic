"""LLVM debug info emission helpers for Magic codegen."""

from __future__ import annotations

from pathlib import Path

from llvmlite import ir


class DebugInfoEmitter:
    """Emit DISubprogram/DILocation metadata for AOT debugging."""

    def __init__(self, module: ir.Module, source_file: str | None) -> None:
        self.module = module
        path = Path(source_file or "<stdin>")
        if path.exists():
            path = path.resolve()
        directory = str(path.parent) if str(path.parent) not in {"", "."} else "."
        self.di_file = module.add_debug_info(
            "DIFile",
            {
                "filename": path.name,
                "directory": directory,
            },
        )
        self.di_cu = module.add_debug_info(
            "DICompileUnit",
            {
                "language": ir.DIToken("DW_LANG_C99"),
                "file": self.di_file,
                "producer": "Magic Compiler",
                "isOptimized": False,
                "runtimeVersion": 0,
            },
            is_distinct=True,
        )
        self.di_i32 = module.add_debug_info(
            "DIBasicType",
            {
                "name": "int",
                "size": 32,
                "encoding": ir.DIToken("DW_ATE_signed"),
            },
        )
        self.di_func_type = module.add_debug_info(
            "DISubroutineType",
            {
                "types": module.add_metadata([self.di_i32]),
            },
        )
        self.current_subprogram = None
        self._local_counter = 0

    def attach_subprogram(
        self,
        func: ir.Function,
        name: str,
        line: int | None,
        *,
        body_line: int | None = None,
    ) -> None:
        line_no = line or 1
        scope_line = body_line or line_no
        subprogram = self.module.add_debug_info(
            "DISubprogram",
            {
                "name": name,
                "file": self.di_file,
                "line": scope_line,
                "type": self.di_func_type,
                "scopeLine": scope_line,
                "unit": self.di_cu,
                "isLocal": False,
            },
            is_distinct=True,
        )
        func.set_metadata("dbg", subprogram)
        self.current_subprogram = subprogram

    def set_location(self, builder: ir.IRBuilder, node: object | None) -> None:
        if self.current_subprogram is None:
            return
        line = getattr(node, "line", None) or 1
        col = getattr(node, "col", None) or 1
        location = self.module.add_debug_info(
            "DILocation",
            {
                "line": line,
                "column": col,
                "scope": self.current_subprogram,
            },
        )
        builder.debug_metadata = location

    def declare_local(
        self,
        builder: ir.IRBuilder,
        *,
        name: str,
        alloca: ir.Value,
        line: int | None,
    ) -> None:
        if self.current_subprogram is None:
            return
        line_no = line or 1
        variable = self.module.add_debug_info(
            "DILocalVariable",
            {
                "name": name,
                "file": self.di_file,
                "line": line_no,
                "type": self.di_i32,
                "scope": self.current_subprogram,
            },
        )
        expression = self.module.add_debug_info("DIExpression", {})
        dbg_declare = self.module.declare_intrinsic("llvm.dbg.declare")
        self.set_location(builder, type("Node", (), {"line": line_no, "col": 1})())
        builder.call(
            dbg_declare,
            [
                alloca,
                variable,
                expression,
            ],
        )

    def finalize(self) -> None:
        dver = self.module.add_metadata(
            [ir.IntType(32)(2), "Dwarf Version", ir.IntType(32)(4)]
        )
        diver = self.module.add_metadata(
            [ir.IntType(32)(2), "Debug Info Version", ir.IntType(32)(3)]
        )
        flags = self.module.add_named_metadata("llvm.module.flags")
        flags.add(dver)
        flags.add(diver)
        self.module.add_named_metadata("llvm.dbg.cu", self.di_cu)
