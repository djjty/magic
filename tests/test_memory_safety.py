"""Memory safety tests for Magic runtime/codegen."""

from magic.compile import compile_source
from magic.jit_runner import run_jit


def test_list_index_in_bounds():
    source = (
        "def main():\n"
        "    xs: list = [10, 20, 30]\n"
        "    return xs[0] + xs[1] + xs[2]\n"
    )
    ir_text = compile_source(source)
    assert "__list_get" in ir_text
    assert run_jit(ir_text, "main") == 60


def test_list_index_out_of_bounds_caught():
    source = (
        "def main():\n"
        "    xs: list = [1, 2, 3]\n"
        "    try:\n"
        "        x = xs[100]\n"
        "        return 0\n"
        "    except:\n"
        "        return 99\n"
    )
    ir_text = compile_source(source)
    assert "magic_raise" in ir_text
    assert run_jit(ir_text, "main") == 99


def test_list_negative_index_caught():
    source = (
        "def main():\n"
        "    xs: list = [5, 6]\n"
        "    try:\n"
        "        x = xs[-1]\n"
        "        return 0\n"
        "    except:\n"
        "        return 7\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 7


def test_uninitialized_str_print_and_len():
    source = (
        "def main():\n"
        "    msg: str\n"
        "    print(msg)\n"
        "    return len(msg)\n"
    )
    ir_text = compile_source(source)
    assert "magic_empty_str" in ir_text
    assert run_jit(ir_text, "main") == 0


def test_uninitialized_str_concat():
    source = (
        "def main():\n"
        "    left: str\n"
        "    right: str = \"!\"\n"
        "    combined: str = left + right\n"
        "    return len(combined)\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 1


def test_list_header_not_hardcoded_twelve_bytes():
    source = (
        "def main():\n"
        "    xs: list = [1]\n"
        "    return xs[0]\n"
    )
    ir_text = compile_source(source)
    list_new_ir = ir_text.split('define {i32, i32, i64*}* @"__list_new"')[1].split("\ndefine ")[0]
    assert "i32 12" not in list_new_ir
    assert run_jit(ir_text, "main") == 1
