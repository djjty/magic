"""P2-8: user-defined hygienic macros."""

import pytest

from magic.compile import compile_source
from magic.errors import MagicCompileError
from magic.formatter import format_source
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.parser import Parser


def _run(source: str, func: str = "main") -> int:
    return run_jit(compile_source(source), func)


def _parse(source: str):
    return Parser(lex(source)).parse()


def test_expression_macro_is_parsed_into_its_own_bucket():
    program = _parse("macro double(a): a + a\n")
    assert [macro.name for macro in program.macros] == ["double"]
    assert program.macros[0].params == ["a"]
    assert program.macros[0].value is not None


def test_statement_macro_records_a_body():
    program = _parse("macro emit(a):\n    print(a)\n")
    assert program.macros[0].value is None
    assert len(program.macros[0].body) == 1


def test_expression_macro_expands():
    source = (
        "macro double(a): a + a\n"
        "\n"
        "def main() -> int:\n"
        "    return double!(21)\n"
    )
    assert _run(source) == 42


def test_macro_expands_inside_a_larger_expression():
    source = (
        "macro double(a): a + a\n"
        "\n"
        "def main() -> int:\n"
        "    return double!(2) * 10 + double!(3)\n"
    )
    assert _run(source) == 46


def test_macro_body_may_invoke_another_macro():
    source = (
        "macro double(a): a + a\n"
        "macro quad(a): double!(double!(a))\n"
        "\n"
        "def main() -> int:\n"
        "    return quad!(5)\n"
    )
    assert _run(source) == 20


def test_argument_used_twice_is_evaluated_once():
    source = (
        "static mut CALLS: int = 0\n"
        "\n"
        "macro double(a): a + a\n"
        "\n"
        "def bump() -> int:\n"
        "    unsafe:\n"
        "        CALLS = CALLS + 1\n"
        "        return 3\n"
        "    return 0\n"
        "\n"
        "def main() -> int:\n"
        "    total: int = double!(bump())\n"
        "    unsafe:\n"
        "        return total * 10 + CALLS\n"
        "    return -1\n"
    )
    # 3 + 3 == 6, and `bump` ran exactly once.
    assert _run(source) == 61


def test_argument_is_pinned_to_a_temporary_only_when_reused():
    source = (
        "macro double(a): a + a\n"
        "macro identity(a): a\n"
        "\n"
        "def f() -> int:\n"
        "    return 1\n"
        "\n"
        "def main() -> int:\n"
        "    x: int = identity!(f())\n"
        "    return x\n"
    )
    assert "__macro_arg" not in compile_source(source)


def test_statement_macro_body_local_does_not_clobber_a_caller_local():
    source = (
        "macro store_sum(dst, a, b):\n"
        "    tmp: int = a\n"
        "    dst = tmp + b\n"
        "\n"
        "def main() -> int:\n"
        "    tmp: int = 100\n"
        "    out: int = 0\n"
        "    store_sum!(out, 1, 2)\n"
        "    return out * 1000 + tmp\n"
    )
    assert _run(source) == 3100


def test_macro_introduced_binding_is_renamed_in_the_ir():
    source = (
        "macro store_sum(dst, a, b):\n"
        "    tmp: int = a\n"
        "    dst = tmp + b\n"
        "\n"
        "def main() -> int:\n"
        "    out: int = 0\n"
        "    store_sum!(out, 1, 2)\n"
        "    return out\n"
    )
    assert "tmp__m" in compile_source(source)


def test_macro_body_may_use_augmented_assignment():
    source = (
        "macro bump_by(dst, n):\n"
        "    dst += n\n"
        "\n"
        "def main() -> int:\n"
        "    x: int = 5\n"
        "    bump_by!(x, 7)\n"
        "    return x\n"
    )
    assert _run(source) == 12


def test_unknown_macro_is_an_immediate_error():
    with pytest.raises(MagicCompileError, match=r"unknown macro `nope!`"):
        compile_source("def main() -> int:\n    return nope!(1)\n")


def test_macro_arity_mismatch_is_reported():
    source = "macro double(a): a + a\n\ndef main() -> int:\n    return double!(1, 2)\n"
    with pytest.raises(MagicCompileError, match="expects 1 argument"):
        compile_source(source)


def test_duplicate_macro_definition_is_reported():
    source = (
        "macro double(a): a + a\n"
        "macro double(a): a * 2\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicCompileError, match="already defined"):
        compile_source(source)


def test_statement_macro_cannot_be_used_as_an_expression():
    source = (
        "macro emit(a):\n"
        "    print(a)\n"
        "\n"
        "def main() -> int:\n"
        "    return emit!(1)\n"
    )
    with pytest.raises(MagicCompileError, match="statement body"):
        compile_source(source)


def test_recursive_macro_is_reported_instead_of_hanging():
    source = "macro loopy(a): loopy!(a)\n\ndef main() -> int:\n    return loopy!(1)\n"
    with pytest.raises(MagicCompileError, match="is it recursive"):
        compile_source(source)


def test_assigned_parameter_requires_a_plain_variable_argument():
    source = (
        "macro store(dst, v):\n"
        "    dst = v\n"
        "\n"
        "def main() -> int:\n"
        "    store!(1 + 1, 2)\n"
        "    return 0\n"
    )
    with pytest.raises(MagicCompileError, match="plain variable name"):
        compile_source(source)


@pytest.mark.parametrize(
    "definition",
    [
        "macro double(a): a + a\n",
        "macro emit(a):\n    print(a)\n",
        "macro nothing():\n    pass\n",
    ],
)
def test_formatter_round_trips_macro_definitions(definition):
    source = f"{definition}\ndef main() -> int:\n    return 0\n"
    assert format_source(source) == source
