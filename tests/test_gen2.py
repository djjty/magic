"""Gen2 MVP tests: user enum/match, trait/impl, Send unsafe impl."""

from magic.compile import compile_source
from magic.enum_check import check_enum_exhaustiveness
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.parser import Parser


def test_user_enum_and_match():
    source = (
        "enum Color:\n"
        "    Red\n"
        "    Green\n"
        "\n"
        "def main() -> int:\n"
        "    c: Color = Color.Red\n"
        "    match c:\n"
        "        case Color.Red:\n"
        "            return 1\n"
        "        case Color.Green:\n"
        "            return 2\n"
    )
    assert run_jit(compile_source(source), "main") == 1


def test_enum_exhaustiveness_check():
    source = (
        "enum Color:\n"
        "    Red\n"
        "    Green\n"
        "\n"
        "def main() -> int:\n"
        "    c: Color = Color.Red\n"
        "    match c:\n"
        "        case Color.Red:\n"
        "            return 1\n"
    )
    program = Parser(lex(source)).parse()
    messages = check_enum_exhaustiveness(program)
    assert any("Green" in msg for msg in messages)


def test_trait_static_dispatch():
    source = (
        "trait Greeter:\n"
        "    def value(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "class Talker:\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "impl Greeter for Talker:\n"
        "    def value(ref self) -> int:\n"
        "        return 7\n"
        "\n"
        "def main() -> int:\n"
        "    t: Talker = Talker()\n"
        "    return t.value()\n"
    )
    assert run_jit(compile_source(source), "main") == 7


def test_unsafe_send_impl_compiles():
    source = (
        "class Box:\n"
        "    n: int\n"
        "\n"
        "    def __init__(self) -> None:\n"
        "        self.n = 0\n"
        "\n"
        "unsafe impl Send for Box:\n"
        "    pass\n"
        "\n"
        "def main() -> int:\n"
        "    b: Box = Box()\n"
        "    return b.n\n"
    )
    ir = compile_source(source)
    assert '@"main"' in ir


def test_lambda_closure_with_int_capture():
    source = (
        "def main() -> int:\n"
        "    base: int = 10\n"
        "    inc: fn(int) -> int = fn(x: int) => x + base\n"
        "    return inc(5)\n"
    )
    assert run_jit(compile_source(source), "main") == 15


def test_dyn_trait_dispatch():
    source = (
        "trait Greeter:\n"
        "    def value(ref self) -> int:\n"
        "        pass\n"
        "\n"
        "class Talker:\n"
        "    def __init__(self) -> None:\n"
        "        pass\n"
        "\n"
        "impl Greeter for Talker:\n"
        "    def value(ref self) -> int:\n"
        "        return 7\n"
        "\n"
        "def use_dyn(g: dyn Greeter) -> int:\n"
        "    return g.value()\n"
        "\n"
        "def main() -> int:\n"
        "    t: Talker = Talker()\n"
        "    return use_dyn(t)\n"
    )
    assert run_jit(compile_source(source), "main") == 7


def test_spawn_with_closure_capture():
    source = (
        "def main() -> int:\n"
        "    base: int = 100\n"
        "    worker: fn(int) -> int = fn(x: int) => x + base\n"
        "    h: JoinHandle = spawn worker(5)\n"
        "    return h.join()\n"
    )
    ir = compile_source(source)
    assert "__thread_spawn" in ir
    assert "__lambda_" in ir
    assert run_jit(ir, "main") == 105
