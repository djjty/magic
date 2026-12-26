"""Tests for Magic LLVM code generation."""

from magic.ast_nodes import Assign, BinOp, Constant, FunctionDef, Name, Param, Program, Return
from magic.codegen import LLVMCodeGen


def _func(name, params, body, return_type=None):
    return FunctionDef(
        name=name,
        type_params=[],
        params=[Param(name=param) for param in params],
        return_type=return_type,
        body=body,
    )


def test_magic_calc_ir_contains_function_and_allocas():
    program = Program(
        functions=[
            _func(
                "magic_calc",
                ["x", "y"],
                [
                    Assign(
                        name="z",
                        value=BinOp(op="*", left=Name(id="x"), right=Name(id="y")),
                    ),
                    Return(value=Name(id="z")),
                ],
            )
        ]
    )
    ir_text = LLVMCodeGen().emit(program)
    assert "define i32 @\"magic_calc\"" in ir_text or "define i32 @magic_calc" in ir_text
    assert ir_text.count("alloca i32") >= 3


def test_add_function_ir():
    program = Program(
        functions=[
            _func(
                "add",
                ["a", "b"],
                [
                    Return(
                        value=BinOp(op="+", left=Name(id="a"), right=Name(id="b")),
                    )
                ],
            )
        ]
    )
    ir_text = LLVMCodeGen().emit(program)
    assert "define i32 @\"add\"" in ir_text or "define i32 @add" in ir_text
    assert "ret i32" in ir_text


def test_fallback_return_when_missing():
    program = Program(
        functions=[
            _func(
                "empty_fn",
                [],
                [
                    Assign(name="x", value=Constant(value=1)),
                ],
            )
        ]
    )
    ir_text = LLVMCodeGen().emit(program)
    assert "define i32 @\"empty_fn\"" in ir_text or "define i32 @empty_fn" in ir_text
    assert "ret i32 0" in ir_text


def test_if_emits_conditional_branch():
    source = (
        "def abs_val(x):\n"
        "    if x < 0:\n"
        "        return -x\n"
        "    else:\n"
        "        return x\n"
    )
    from magic.compile import compile_source

    ir_text = compile_source(source, skip_typecheck=True)
    assert "br i1" in ir_text
