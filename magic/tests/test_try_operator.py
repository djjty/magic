"""Tests for the postfix `?` operator on Result values."""

from magic.compile import compile_source
from magic.jit_runner import run_jit


def _run(source: str, func: str = "main") -> int:
    return run_jit(compile_source(source), func)


def test_try_operator_unwraps_ok():
    source = (
        "def unwrap(r: Result[int, str]) -> Result[int, str]:\n"
        "    v: int = r?\n"
        "    return Ok(v)\n"
        "\n"
        "def main() -> int:\n"
        "    out: Result[int, str] = unwrap(Ok(9))\n"
        "    if out.tag == 0:\n"
        "        return out.value\n"
        "    return 0\n"
    )
    assert _run(source) == 9


def test_try_operator_propagates_err():
    source = (
        "def worker() -> Result[int, str]:\n"
        "    return Err(\"bad\")\n"
        "\n"
        "def call_chain() -> Result[int, str]:\n"
        "    x: int = worker()?\n"
        "    return Ok(x)\n"
        "\n"
        "def main() -> int:\n"
        "    r: Result[int, str] = call_chain()\n"
        "    if r.tag == 1:\n"
        "        return 99\n"
        "    return r.value\n"
    )
    assert _run(source) == 99


def test_try_operator_nested():
    source = (
        "def step(v: int) -> Result[int, str]:\n"
        "    if v == 0:\n"
        "        return Err(\"zero\")\n"
        "    return Ok(v)\n"
        "\n"
        "def pipeline(v: int) -> Result[int, str]:\n"
        "    a: int = step(v)?\n"
        "    b: int = step(a)?\n"
        "    return Ok(b)\n"
        "\n"
        "def main() -> int:\n"
        "    ok: Result[int, str] = pipeline(2)\n"
        "    if ok.tag == 0:\n"
        "        return ok.value\n"
        "    return 0\n"
    )
    assert _run(source) == 2
