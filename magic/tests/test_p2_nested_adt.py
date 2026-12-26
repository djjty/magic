"""P2-4: nested ADT payloads are boxed, with recursive drop glue."""

import pytest

from magic.compile import compile_source
from magic.errors import MagicCompileError
from magic.jit_runner import run_jit


def _run(source: str, func: str = "main") -> int:
    return run_jit(compile_source(source), func)


def test_option_of_result_round_trips():
    source = (
        "def f() -> Option[Result[int, str]]:\n"
        "    return Some(Ok(7))\n"
        "\n"
        "def main() -> int:\n"
        "    v: Option[Result[int, str]] = f()\n"
        "    match v:\n"
        "        case Some(inner):\n"
        "            match inner:\n"
        "                case Ok(n):\n"
        "                    return n\n"
        "                case Err(e):\n"
        "                    return -1\n"
        "        case None():\n"
        "            return -2\n"
        "    return -3\n"
    )
    assert _run(source) == 7


def test_result_of_option_round_trips():
    source = (
        "def f() -> Result[Option[int], str]:\n"
        "    return Ok(Some(11))\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[Option[int], str] = f()\n"
        "    match r:\n"
        "        case Ok(inner):\n"
        "            match inner:\n"
        "                case Some(n):\n"
        "                    return n\n"
        "                case None():\n"
        "                    return -1\n"
        "        case Err(e):\n"
        "            return -2\n"
        "    return -3\n"
    )
    assert _run(source) == 11


def test_option_of_option_round_trips():
    source = (
        "def main() -> int:\n"
        "    v: Option[Option[int]] = Some(Some(5))\n"
        "    match v:\n"
        "        case Some(inner):\n"
        "            match inner:\n"
        "                case Some(n):\n"
        "                    return n\n"
        "                case None():\n"
        "                    return -1\n"
        "        case None():\n"
        "            return -2\n"
        "    return -3\n"
    )
    assert _run(source) == 5


def test_nested_adt_payload_is_a_pointer_not_an_inlined_struct():
    source = (
        "def main() -> int:\n"
        "    v: Option[Result[int, str]] = Some(Ok(1))\n"
        "    return 0\n"
    )
    module_ir = compile_source(source)
    # The Option payload slot holds a pointer to the boxed Result rather than a
    # second copy of the Result struct.
    assert "alloca {i32, {i32, i32, i8*}*}" in module_ir


def test_err_arm_of_nested_result_still_propagates():
    source = (
        "def f(flag: int) -> Result[Option[int], str]:\n"
        "    if flag == 0:\n"
        '        return Err("bad")\n'
        "    return Ok(Some(3))\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[Option[int], str] = f(0)\n"
        "    match r:\n"
        "        case Ok(inner):\n"
        "            return 99\n"
        "        case Err(e):\n"
        "            return 7\n"
        "    return -1\n"
    )
    assert _run(source) == 7


def test_enum_payload_may_be_an_option():
    source = (
        "enum Slot:\n"
        "    Empty\n"
        "    Filled(v: Option[int])\n"
        "\n"
        "def main() -> int:\n"
        "    s: Slot = Slot.Filled(Some(4))\n"
        "    match s:\n"
        "        case Slot.Filled(v):\n"
        "            match v:\n"
        "                case Some(n):\n"
        "                    return n\n"
        "                case None():\n"
        "                    return -1\n"
        "        case Slot.Empty:\n"
        "            return -2\n"
        "    return -3\n"
    )
    assert _run(source) == 4


def test_option_payload_may_be_an_enum():
    source = (
        "enum Shape:\n"
        "    Circle(r: int)\n"
        "    Square(s: int)\n"
        "\n"
        "def main() -> int:\n"
        "    s: Option[Shape] = Some(Shape.Circle(6))\n"
        "    match s:\n"
        "        case Some(shape):\n"
        "            match shape:\n"
        "                case Shape.Circle(r):\n"
        "                    return r\n"
        "                case Shape.Square(x):\n"
        "                    return -1\n"
        "        case None():\n"
        "            return -2\n"
        "    return -3\n"
    )
    assert _run(source) == 6


_JSON_ENUM = (
    "enum JsonValue:\n"
    "    Null\n"
    "    Bool(v: bool)\n"
    "    Number(v: float64)\n"
    "    Str(v: str)\n"
    "    Array(head: JsonValue, tail: Option[JsonValue])\n"
    "\n"
)


def test_recursive_json_enum_compiles_and_runs():
    source = (
        _JSON_ENUM + "def main() -> int:\n"
        "    one: JsonValue = JsonValue.Number(1.0)\n"
        "    arr: JsonValue = JsonValue.Array(one, None())\n"
        "    match arr:\n"
        "        case JsonValue.Array(h, t):\n"
        "            match h:\n"
        "                case JsonValue.Number(v):\n"
        "                    return 42\n"
        "                case _:\n"
        "                    return -1\n"
        "        case _:\n"
        "            return -2\n"
        "    return -3\n"
    )
    assert _run(source) == 42


def test_recursive_enum_uses_a_named_struct_and_a_self_pointer():
    source = (
        _JSON_ENUM + "def main() -> int:\n"
        "    one: JsonValue = JsonValue.Null\n"
        "    return 0\n"
    )
    module_ir = compile_source(source)
    assert '%"magic.enum.JsonValue" = type' in module_ir
    assert '%"magic.enum.JsonValue"*' in module_ir


def test_recursive_enum_drop_glue_frees_boxes_recursively():
    source = (
        _JSON_ENUM + "def main() -> int:\n"
        "    one: JsonValue = JsonValue.Number(1.0)\n"
        "    arr: JsonValue = JsonValue.Array(one, None())\n"
        "    return 0\n"
    )
    module_ir = compile_source(source)
    assert "__adt_drop_enum_JsonValue" in module_ir
    # The glue reaches through the boxed `tail: Option[JsonValue]` back into the
    # enum's own glue, which is what makes the drop recursive.
    assert "__adt_drop_opt_enum_JsonValue" in module_ir
    assert _run(source) == 0


def test_non_nested_adt_locals_gain_no_drop_glue():
    source = (
        "def main() -> int:\n"
        "    r: Result[int, str] = Ok(1)\n"
        "    return 0\n"
    )
    assert "__adt_drop_" not in compile_source(source)


def test_enum_variant_field_names_need_not_match_the_pattern_bindings():
    source = (
        "enum Pair:\n"
        "    Both(left: int, right: int)\n"
        "\n"
        "def main() -> int:\n"
        "    p: Pair = Pair.Both(3, 4)\n"
        "    match p:\n"
        "        case Pair.Both(a, b):\n"
        "            return a * 10 + b\n"
        "    return -1\n"
    )
    assert _run(source) == 34


def test_enum_variants_may_disagree_on_a_payload_slot_type():
    source = (
        "enum Mixed:\n"
        "    Count(n: int)\n"
        "    Ratio(r: float64)\n"
        "\n"
        "def main() -> int:\n"
        "    a: Mixed = Mixed.Count(5)\n"
        "    match a:\n"
        "        case Mixed.Count(n):\n"
        "            return n\n"
        "        case Mixed.Ratio(r):\n"
        "            return -1\n"
        "    return -2\n"
    )
    assert _run(source) == 5


def test_mixed_payload_slot_rejects_an_aggregate_field():
    source = (
        "enum Bad:\n"
        "    Pair(p: (int, int))\n"
        "    Count(n: int)\n"
        "\n"
        "def main() -> int:\n"
        "    return 0\n"
    )
    with pytest.raises(MagicCompileError, match="mixes an aggregate field"):
        compile_source(source)


def test_match_on_option_does_not_report_unrelated_enums_as_non_exhaustive():
    source = (
        "enum Shape:\n"
        "    Circle(r: int)\n"
        "    Square(s: int)\n"
        "\n"
        "def main() -> int:\n"
        "    v: Option[int] = Some(1)\n"
        "    match v:\n"
        "        case Some(n):\n"
        "            return n\n"
        "        case None():\n"
        "            return 0\n"
        "    return -1\n"
    )
    assert _run(source) == 1


def test_nested_match_inside_a_case_body_is_still_checked_for_exhaustiveness():
    source = (
        "enum Shape:\n"
        "    Circle(r: int)\n"
        "    Square(s: int)\n"
        "\n"
        "def main() -> int:\n"
        "    v: Option[Shape] = Some(Shape.Circle(1))\n"
        "    match v:\n"
        "        case Some(shape):\n"
        "            match shape:\n"
        "                case Shape.Circle(r):\n"
        "                    return r\n"
        "        case None():\n"
        "            return 0\n"
        "    return -1\n"
    )
    with pytest.raises(MagicCompileError, match="non-exhaustive match on Shape"):
        compile_source(source)
