"""Tests for static Rc strong-reference cycle detection."""

import warnings

import pytest

from magic.compile import compile_source
from magic.cycle import MagicRcCycleWarning
from magic.lexer import lex
from magic.ownership import MagicOwnershipError, check_ownership
from magic.parser import Parser
from magic.typechecker import typecheck


def _parse(source: str):
    return Parser(lex(source)).parse()


def _check(source: str, *, allow_rc_cycles: bool = False) -> None:
    program = _parse(source)
    typecheck(program)
    check_ownership(program, allow_rc_cycles=allow_rc_cycles)


def test_rc_self_reference_cycle_rejected():
    source = (
        "class Node:\n"
        "    next: Rc[Node]\n"
        "    value: int\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.value = v\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicOwnershipError, match=r"line 2: strong reference cycle detected"):
        _check(source)


def test_rc_mutual_reference_cycle_rejected():
    source = (
        "class A:\n"
        "    b: Rc[B]\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "class B:\n"
        "    a: Rc[A]\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicOwnershipError, match=r"strong reference cycle detected \(A -> B -> A\)"):
        _check(source)


def test_weak_field_breaks_cycle():
    source = (
        "class A:\n"
        "    b: Rc[B]\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "class B:\n"
        "    a: weak[A]\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    _check(source)
    compile_source(source)


def test_three_class_cycle_rejected():
    source = (
        "class A:\n"
        "    b: Rc[B]\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "class B:\n"
        "    c: Rc[C]\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "class C:\n"
        "    a: Rc[A]\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicOwnershipError, match=r"A -> B -> C -> A"):
        _check(source)


def test_allow_rc_cycles_downgrades_to_warning():
    source = (
        "class Node:\n"
        "    next: Rc[Node]\n"
        "    value: int\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.value = v\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", MagicRcCycleWarning)
        _check(source, allow_rc_cycles=True)
    assert len(caught) == 1
    assert issubclass(caught[0].category, MagicRcCycleWarning)
    assert "strong reference cycle detected" in str(caught[0].message)


def test_compile_source_allow_rc_cycles_parameter():
    source = (
        "class Node:\n"
        "    next: Rc[Node]\n"
        "    value: int\n"
        "    def __init__(self, v: int) -> None:\n"
        "        self.value = v\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", MagicRcCycleWarning)
        compile_source(source, allow_rc_cycles=True)
    assert len(caught) == 1
    assert issubclass(caught[0].category, MagicRcCycleWarning)


def test_program_without_rc_fields_unaffected():
    source = (
        "class Counter:\n"
        "    value: int\n"
        "    def __init__(self, start: int) -> None:\n"
        "        self.value = start\n"
        "\n"
        "def main() -> int:\n"
        "    c = Counter(0)\n"
        "    return c.value\n"
    )
    _check(source)
    compile_source(source)
