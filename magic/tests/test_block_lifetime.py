"""Tests for block-level owned-local drop and borrow binding lifetimes."""

import pytest

from magic.compile import compile_source
from magic.jit_runner import run_jit
from magic.ownership import MagicOwnershipError, check_ownership
from magic.lexer import lex
from magic.parser import Parser
from magic.typechecker import typecheck


def _parse(source: str):
    return Parser(lex(source)).parse()


def _main_ir(source: str) -> str:
    ir_text = compile_source(source)
    return ir_text.split('define i32 @"main"')[1].split("\ndefine ")[0]


def test_if_block_local_dropped_at_branch_exit():
    source = (
        "def main() -> int:\n"
        "    outer: str = \"keep\"\n"
        "    if 1:\n"
        "        inner: str = \"ab\" + \"c\"\n"
        "    return __strlen(outer)\n"
    )
    main = _main_ir(source)
    assert main.count('call void @"magic_drop_str"') == 1
    assert run_jit(compile_source(source), "main") == 4


def test_while_block_local_dropped_each_iteration():
    source = (
        "def main() -> int:\n"
        "    n = 0\n"
        "    while n < 3:\n"
        "        tmp: str = \"x\" + \"y\"\n"
        "        n = n + 1\n"
        "    return n\n"
    )
    main = _main_ir(source)
    drop_pos = main.find('call void @"magic_drop_str"')
    assert drop_pos != -1
    assert 'br label %"while.cond"' in main[drop_pos:]
    assert main.count('call void @"magic_drop_str"') == 1
    assert run_jit(compile_source(source), "main") == 3


def test_for_range_block_local_dropped_each_iteration():
    source = (
        "def main() -> int:\n"
        "    total = 0\n"
        "    for i in range(2):\n"
        "        tmp: str = \"a\" + \"b\"\n"
        "        total = total + 1\n"
        "    return total\n"
    )
    main = _main_ir(source)
    drop_pos = main.find('call void @"magic_drop_str"')
    assert drop_pos != -1
    # A `for` loop lowers to a while with a latch block holding the index
    # increment, so the drop falls through to the latch and only the latch
    # jumps back to the condition. Without the latch a `continue` would skip
    # the increment and spin forever.
    assert 'br label %"while.latch"' in main[drop_pos:]
    latch_pos = main.find('while.latch:')
    assert latch_pos != -1
    assert 'br label %"while.cond"' in main[latch_pos:]
    assert main.count('call void @"magic_drop_str"') == 1
    assert run_jit(compile_source(source), "main") == 2


def test_outer_owned_local_not_dropped_inside_block():
    source = (
        "def main() -> int:\n"
        "    s: str = \"hi\" + \"!\"\n"
        "    if 1:\n"
        "        x = __strlen(s)\n"
        "    return __strlen(s)\n"
    )
    main = _main_ir(source)
    assert main.count('call void @"magic_drop_str"') == 1
    assert run_jit(compile_source(source), "main") == 3


def test_borrow_binding_released_after_block_allows_move():
    source = (
        "def main() -> int:\n"
        "    s: str = \"hi\"\n"
        "    if 1:\n"
        "        ref y: str = s\n"
        "        x = __strlen(y)\n"
        "    t: str = s\n"
        "    return __strlen(t)\n"
    )
    program = _parse(source)
    typecheck(program)
    check_ownership(program)
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 2


def test_move_lender_inside_borrow_block_still_rejected():
    source = (
        "def main() -> int:\n"
        "    s: str = \"hi\"\n"
        "    if 1:\n"
        "        ref y: str = s\n"
        "        t: str = s\n"
        "    return 0\n"
    )
    program = _parse(source)
    typecheck(program)
    with pytest.raises(MagicOwnershipError, match="borrow bindings are active"):
        check_ownership(program)
