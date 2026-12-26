"""P2-7: `static` and `static mut` module-level globals."""

import pytest

from magic.compile import compile_source
from magic.errors import MagicTypeError
from magic.formatter import format_source
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.parser import Parser


def _run(source: str, func: str = "main") -> int:
    return run_jit(compile_source(source), func)


def _parse(source: str):
    return Parser(lex(source)).parse()


def test_static_is_parsed_into_its_own_bucket():
    program = _parse("static LIMIT: int = 42\n")
    assert [decl.name for decl in program.statics] == ["LIMIT"]
    assert program.statics[0].is_mut is False


def test_static_mut_records_mutability():
    program = _parse("static mut COUNTER: int = 0\n")
    assert program.statics[0].is_mut is True


def test_immutable_static_reads_without_unsafe():
    source = "static LIMIT: int = 42\n\ndef main() -> int:\n    return LIMIT\n"
    assert _run(source) == 42


def test_static_str_reads_as_a_string():
    source = (
        'static NAME: str = "magic"\n'
        "\n"
        "def main() -> int:\n"
        "    return __strlen(NAME)\n"
    )
    assert _run(source) == 5


def test_static_mut_reads_and_writes_inside_unsafe():
    source = (
        "static mut COUNTER: int = 0\n"
        "\n"
        "def main() -> int:\n"
        "    unsafe:\n"
        "        COUNTER = COUNTER + 5\n"
        "        return COUNTER\n"
        "    return -1\n"
    )
    assert _run(source) == 5


def test_static_mut_keeps_its_value_across_calls():
    source = (
        "static mut TICKS: int = 0\n"
        "\n"
        "def bump() -> int:\n"
        "    unsafe:\n"
        "        TICKS = TICKS + 1\n"
        "        return TICKS\n"
        "    return -1\n"
        "\n"
        "def main() -> int:\n"
        "    a: int = bump()\n"
        "    b: int = bump()\n"
        "    return a * 10 + b\n"
    )
    assert _run(source) == 12


def test_reading_static_mut_outside_unsafe_is_rejected():
    source = "static mut COUNTER: int = 0\n\ndef main() -> int:\n    return COUNTER\n"
    with pytest.raises(MagicTypeError, match="reading `static mut COUNTER`"):
        compile_source(source)


def test_writing_static_mut_outside_unsafe_is_rejected():
    source = (
        "static mut COUNTER: int = 0\n"
        "\n"
        "def main() -> int:\n"
        "    COUNTER = 3\n"
        "    return 0\n"
    )
    with pytest.raises(MagicTypeError, match="writing `static mut COUNTER`"):
        compile_source(source)


def test_immutable_static_cannot_be_assigned_even_in_unsafe():
    source = (
        "static LIMIT: int = 1\n"
        "\n"
        "def main() -> int:\n"
        "    unsafe:\n"
        "        LIMIT = 2\n"
        "    return 0\n"
    )
    with pytest.raises(MagicTypeError, match="immutable `static LIMIT`"):
        compile_source(source)


def test_static_type_mismatch_is_rejected():
    source = 'static LIMIT: int = "no"\n\ndef main() -> int:\n    return 0\n'
    with pytest.raises(MagicTypeError, match="static LIMIT type mismatch"):
        compile_source(source)


def test_duplicate_global_is_rejected():
    source = (
        "static LIMIT: int = 1\n"
        "static LIMIT: int = 2\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicTypeError, match="global already defined"):
        compile_source(source)


def test_static_mut_is_emitted_as_a_writable_global():
    source = (
        "static mut COUNTER: int = 7\n"
        "\n"
        "def main() -> int:\n"
        "    unsafe:\n"
        "        return COUNTER\n"
        "    return 0\n"
    )
    module_ir = compile_source(source)
    assert "@\"__static_COUNTER\" = internal global i32 7" in module_ir


def test_immutable_static_is_emitted_as_a_constant_global():
    source = "static LIMIT: int = 7\n\ndef main() -> int:\n    return LIMIT\n"
    assert 'internal constant i32 7' in compile_source(source)


@pytest.mark.parametrize(
    "declaration",
    ["static LIMIT: int = 42", "static mut COUNTER: int = 0"],
)
def test_formatter_round_trips_statics(declaration):
    source = f"{declaration}\n\ndef main() -> int:\n    return 0\n"
    assert format_source(source) == source


def test_local_variable_may_shadow_a_static_name():
    source = (
        "static LIMIT: int = 42\n"
        "\n"
        "def main() -> int:\n"
        "    LIMIT: int = 7\n"
        "    return LIMIT\n"
    )
    assert _run(source) == 7
