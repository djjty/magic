"""The two deferred P1 items: list comprehensions and string slicing."""

import pytest

from magic.compile import compile_source
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit


def _run(source: str, func: str = "main") -> int:
    return run_jit(compile_source(source), func)


def test_comprehension_over_a_list():
    source = (
        "def main() -> int:\n"
        "    xs: list[int] = [1, 2, 3]\n"
        "    ys: list[int] = [x * 2 for x in xs]\n"
        "    return ys[2]\n"
    )
    assert _run(source) == 6


def test_comprehension_over_range_with_a_filter():
    source = (
        "def main() -> int:\n"
        "    ys: list[int] = [i for i in range(10) if i > 6]\n"
        "    return len(ys) * 100 + ys[0]\n"
    )
    assert _run(source) == 307


def test_comprehension_of_strings():
    source = (
        "def main() -> int:\n"
        '    names: list[str] = ["ab", "c"]\n'
        '    tagged: list[str] = [n + "!" for n in names]\n'
        "    return __strlen(tagged[0]) * 10 + __strlen(tagged[1])\n"
    )
    assert _run(source) == 32


def test_comprehension_used_directly_as_a_call_argument():
    source = (
        "def total(xs: list[int]) -> int:\n"
        "    s: int = 0\n"
        "    for v in xs:\n"
        "        s = s + v\n"
        "    return s\n"
        "\n"
        "def main() -> int:\n"
        "    return total([i * i for i in range(4)])\n"
    )
    assert _run(source) == 14


def test_comprehension_element_type_must_match_the_annotation():
    source = (
        "def main() -> int:\n"
        "    ys: list[str] = [i for i in range(3)]\n"
        "    return 0\n"
    )
    with pytest.raises(MagicTypeError, match="cannot assign list"):
        compile_source(source)


def test_comprehension_target_does_not_leak_a_stale_type():
    source = (
        "def main() -> int:\n"
        '    words: list[str] = ["a"]\n'
        "    lengths: list[int] = [__strlen(w) for w in words]\n"
        "    n: int = 5\n"
        "    return lengths[0] + n\n"
    )
    assert _run(source) == 6


def test_comprehension_rejects_a_non_iterable_source():
    source = (
        "def main() -> int:\n"
        "    n: int = 3\n"
        "    ys: list[int] = [x for x in n]\n"
        "    return 0\n"
    )
    with pytest.raises(MagicTypeError, match="iterate over"):
        compile_source(source)


def test_string_slice_content():
    source = (
        "def main() -> int:\n"
        '    s: str = "hello"\n'
        "    t: str = s[1:4]\n"
        '    return __streq(t, "ell")\n'
    )
    assert _run(source) == 1


def test_string_slice_defaults_to_the_whole_string():
    source = (
        "def main() -> int:\n"
        '    s: str = "abcd"\n'
        "    t: str = s[:]\n"
        "    return __strlen(t)\n"
    )
    assert _run(source) == 4


def test_string_slice_with_a_negative_bound_counts_from_the_end():
    source = (
        "def main() -> int:\n"
        '    s: str = "abcdef"\n'
        "    t: str = s[-2:]\n"
        '    return __streq(t, "ef")\n'
    )
    assert _run(source) == 1


def test_string_slice_with_a_step():
    source = (
        "def main() -> int:\n"
        '    s: str = "abcdef"\n'
        "    t: str = s[0:6:2]\n"
        '    return __streq(t, "ace")\n'
    )
    assert _run(source) == 1


def test_string_slice_out_of_range_clamps_to_empty():
    source = (
        "def main() -> int:\n"
        '    s: str = "abc"\n'
        "    t: str = s[10:20]\n"
        "    return __strlen(t)\n"
    )
    assert _run(source) == 0


def test_string_slice_is_owned_and_dropped():
    source = (
        "def main() -> int:\n"
        '    s: str = "abcdef"\n'
        "    t: str = s[1:3]\n"
        "    return __strlen(t)\n"
    )
    module_ir = compile_source(source)
    assert 'call void @"magic_drop_str"' in module_ir
    assert _run(source) == 2


def test_slicing_a_non_container_is_rejected():
    source = (
        "def main() -> int:\n"
        "    n: int = 5\n"
        "    t: int = n[0:1]\n"
        "    return 0\n"
    )
    with pytest.raises(MagicTypeError, match="requires a list or a str"):
        compile_source(source)
