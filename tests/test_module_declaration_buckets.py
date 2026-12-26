"""Every ``Program`` declaration bucket has to survive file compilation.

The compiler has two entry points: ``compile_source`` parses one string and never
touches the module merger, while ``compile_file`` — the path behind
``python -m magic prog.magic``, ``magic build`` and every ``mago`` command — runs
``ModuleLoader.merge`` first. A bucket the merger forgets to copy does not fail
loudly; the declaration simply vanishes and the user sees ``unknown type: Status``
from the type checker.

That is exactly how ``enums``, ``traits``, ``impls``, ``unsafe_impls``,
``type_aliases`` and ``statics`` stayed dropped while the rest of the suite was
green: the ADT and trait tests all go through ``compile_source``. So every test
here compiles from a real file on disk, and the single-file cases matter as much
as the imported-module ones — merge runs even when there is nothing to merge.
"""

import subprocess
import sys
from pathlib import Path

import pytest

from magic.ast_nodes import MacroDef, Program
from magic.ast_walk import TOP_LEVEL_BUCKETS
from magic.compile import compile_file
from magic.errors import MagicCompileError
from magic.jit_runner import run_jit
from magic.lexer import lex
from magic.modules import ModuleLoader, default_search_paths
from magic.parser import Parser

REPO_ROOT = Path(__file__).resolve().parents[1]


def write(root: Path, **files: str) -> Path:
    """Write ``name=source`` pairs as ``name.magic`` and return the entry path."""
    for name, source in files.items():
        (root / f"{name}.magic").write_text(source, encoding="utf-8")
    return root / "main.magic"


def compile_and_run(entry: Path, expected: int) -> str:
    ir_text = compile_file(entry)
    assert run_jit(ir_text, "main") == expected
    return ir_text


# --------------------------------------------------------------------------
# Single file. `compile_file` still merges, so a dropped bucket breaks here too.
# --------------------------------------------------------------------------

ENUM_MATCH = (
    "enum Status:\n"
    "    Ok\n"
    "    Err\n"
    "\n"
    "def pick(s: Status) -> int:\n"
    "    match s:\n"
    "        case Status.Ok:\n"
    "            return 7\n"
    "        case Status.Err:\n"
    "            return 2\n"
    "\n"
    "def main() -> int:\n"
    "    s: Status = Status.Ok\n"
    "    return pick(s)\n"
)

PAYLOAD_ENUM_MATCH = (
    "enum Shape:\n"
    "    Circle(r: int)\n"
    "    Rect(w: int, h: int)\n"
    "\n"
    "def area(s: Shape) -> int:\n"
    "    match s:\n"
    "        case Shape.Circle(r):\n"
    "            return r * r\n"
    "        case Shape.Rect(w, h):\n"
    "            return w * h\n"
    "\n"
    "def main() -> int:\n"
    "    s: Shape = Shape.Rect(3, 4)\n"
    "    return area(s)\n"
)

TRAIT_IMPL_BOUND = (
    "trait Greet:\n"
    "    def hello(ref self) -> int:\n"
    "        pass\n"
    "\n"
    "class Dog:\n"
    "    def __init__(self) -> None:\n"
    "        pass\n"
    "\n"
    "impl Greet for Dog:\n"
    "    def hello(ref self) -> int:\n"
    "        return 7\n"
    "\n"
    "def greet[T: Greet](x: T) -> int:\n"
    "    return x.hello()\n"
    "\n"
    "def main() -> int:\n"
    "    d: Dog = Dog()\n"
    "    return greet(d)\n"
)

DYN_DISPATCH = (
    "trait Speak:\n"
    "    def talk(ref self) -> int:\n"
    "        pass\n"
    "\n"
    "class Cat:\n"
    "    def __init__(self) -> None:\n"
    "        pass\n"
    "\n"
    "impl Speak for Cat:\n"
    "    def talk(ref self) -> int:\n"
    "        return 7\n"
    "\n"
    "def use_dyn(x: dyn Speak) -> int:\n"
    "    return x.talk()\n"
    "\n"
    "def main() -> int:\n"
    "    c: Cat = Cat()\n"
    "    return use_dyn(c)\n"
)

UNSAFE_IMPL = (
    "trait Send:\n"
    "    pass\n"
    "\n"
    "class Handle:\n"
    "    n: int\n"
    "\n"
    "    def __init__(self) -> None:\n"
    "        self.n = 0\n"
    "\n"
    "unsafe impl Send for Handle:\n"
    "    pass\n"
    "\n"
    "def ship[T: Send](x: T) -> int:\n"
    "    return 7\n"
    "\n"
    "def main() -> int:\n"
    "    h: Handle = Handle()\n"
    "    return ship(h)\n"
)


def test_single_file_enum_and_match(tmp_path: Path):
    compile_and_run(write(tmp_path, main=ENUM_MATCH), 7)


def test_single_file_payload_enum_and_match(tmp_path: Path):
    compile_and_run(write(tmp_path, main=PAYLOAD_ENUM_MATCH), 12)


def test_single_file_trait_impl_through_bound(tmp_path: Path):
    compile_and_run(write(tmp_path, main=TRAIT_IMPL_BOUND), 7)


def test_single_file_dyn_dispatch(tmp_path: Path):
    ir_text = compile_and_run(write(tmp_path, main=DYN_DISPATCH), 7)
    assert "vt_talk" in ir_text


def test_single_file_unsafe_impl_satisfies_send_bound(tmp_path: Path):
    compile_and_run(write(tmp_path, main=UNSAFE_IMPL), 7)


def test_single_file_unsafe_impl_is_actually_consulted(tmp_path: Path):
    """The `Send` bound must still reject a non-Send type.

    Without this, `test_single_file_unsafe_impl_satisfies_send_bound` would also
    pass with `unsafe_impls` dropped, because dropping the trait as well disables
    the bound check instead of failing it.
    """
    entry = write(
        tmp_path,
        main=(
            "trait Send:\n"
            "    pass\n"
            "\n"
            "class Shared:\n"
            "    h: Rc[int]\n"
            "\n"
            "    def __init__(self) -> None:\n"
            "        self.h = Rc[int](0)\n"
            "\n"
            "def ship[T: Send](x: T) -> int:\n"
            "    return 7\n"
            "\n"
            "def main() -> int:\n"
            "    s: Shared = Shared()\n"
            "    return ship(s)\n"
        ),
    )
    with pytest.raises(MagicCompileError):
        compile_file(entry)


def test_single_file_type_alias(tmp_path: Path):
    entry = write(
        tmp_path,
        main=(
            "type Meters = int\n"
            "\n"
            "def travel(d: Meters) -> Meters:\n"
            "    return d\n"
            "\n"
            "def main() -> int:\n"
            "    d: Meters = 7\n"
            "    return travel(d)\n"
        ),
    )
    compile_and_run(entry, 7)


def test_single_file_const(tmp_path: Path):
    entry = write(
        tmp_path,
        main="const LIMIT: int = 7\n\ndef main() -> int:\n    return LIMIT\n",
    )
    compile_and_run(entry, 7)


def test_single_file_static(tmp_path: Path):
    entry = write(
        tmp_path,
        main="static LIMIT: int = 7\n\ndef main() -> int:\n    return LIMIT\n",
    )
    compile_and_run(entry, 7)


def test_single_file_extern_fn(tmp_path: Path):
    """`extern fn` survives and keeps its unmangled C symbol name."""
    entry = write(
        tmp_path,
        main=(
            "extern fn magic_test_probe(a: int, b: int) -> int\n"
            "\n"
            "def main() -> int:\n"
            "    return magic_test_probe(3, 4)\n"
        ),
    )
    ir_text = compile_file(entry)
    assert "magic_test_probe" in ir_text


def test_single_file_blanket_impl(tmp_path: Path):
    """`impl[T] Trait for T` targets the type parameter, not a class named T."""
    entry = write(
        tmp_path,
        main=(
            "trait Greet:\n"
            "    def hello(ref self) -> int:\n"
            "        pass\n"
            "\n"
            "impl[T] Greet for T:\n"
            "    def hello(ref self) -> int:\n"
            "        return 7\n"
            "\n"
            "class A:\n"
            "    def __init__(self) -> None:\n"
            "        pass\n"
            "\n"
            "def main() -> int:\n"
            "    a: A = A()\n"
            "    return a.hello()\n"
        ),
    )
    compile_and_run(entry, 7)


# --------------------------------------------------------------------------
# Imported modules. Here the merger also has to mangle consistently.
# --------------------------------------------------------------------------


def test_imported_enum_and_match(tmp_path: Path):
    entry = write(
        tmp_path,
        util=(
            "enum Status:\n"
            "    Ok\n"
            "    Err\n"
            "\n"
            "def pick() -> int:\n"
            "    s: Status = Status.Ok\n"
            "    match s:\n"
            "        case Status.Ok:\n"
            "            return 7\n"
            "        case Status.Err:\n"
            "            return 2\n"
        ),
        main="import util\n\ndef main() -> int:\n    return util.pick()\n",
    )
    compile_and_run(entry, 7)


def test_imported_enum_is_usable_from_the_entry_module(tmp_path: Path):
    """An `enum` is merged unmangled, so the importer names it directly.

    There is no module-qualified spelling for a type-level name anywhere in the
    compiler, so this — not `util.Status` — is the form that works.
    """
    entry = write(
        tmp_path,
        util="enum Status:\n    Ok\n    Err\n",
        main=(
            "import util\n"
            "\n"
            "def main() -> int:\n"
            "    s: Status = Status.Ok\n"
            "    match s:\n"
            "        case Status.Ok:\n"
            "            return 7\n"
            "        case Status.Err:\n"
            "            return 2\n"
        ),
    )
    compile_and_run(entry, 7)


def test_imported_trait_impl_and_bound(tmp_path: Path):
    entry = write(
        tmp_path,
        util=(
            "trait Greet:\n"
            "    def hello(ref self) -> int:\n"
            "        pass\n"
            "\n"
            "class Dog:\n"
            "    def __init__(self) -> None:\n"
            "        pass\n"
            "\n"
            "impl Greet for Dog:\n"
            "    def hello(ref self) -> int:\n"
            "        return 7\n"
        ),
        main=(
            "import util\n"
            "\n"
            "def greet[T: Greet](x: T) -> int:\n"
            "    return x.hello()\n"
            "\n"
            "def main() -> int:\n"
            "    d: util.Dog = util.Dog()\n"
            "    return greet(d)\n"
        ),
    )
    compile_and_run(entry, 7)


def test_imported_dyn_dispatch(tmp_path: Path):
    entry = write(
        tmp_path,
        util=(
            "trait Speak:\n"
            "    def talk(ref self) -> int:\n"
            "        pass\n"
            "\n"
            "class Cat:\n"
            "    def __init__(self) -> None:\n"
            "        pass\n"
            "\n"
            "impl Speak for Cat:\n"
            "    def talk(ref self) -> int:\n"
            "        return 7\n"
        ),
        main=(
            "import util\n"
            "\n"
            "def use_dyn(x: dyn Speak) -> int:\n"
            "    return x.talk()\n"
            "\n"
            "def main() -> int:\n"
            "    c: util.Cat = util.Cat()\n"
            "    return use_dyn(c)\n"
        ),
    )
    ir_text = compile_and_run(entry, 7)
    assert "vt_talk" in ir_text


def test_trait_in_one_module_impl_in_another(tmp_path: Path):
    """The supported way to share a trait: declare it once, impl it elsewhere."""
    entry = write(
        tmp_path,
        shapes="trait Area:\n    def area(ref self) -> int:\n        pass\n",
        square=(
            "import shapes\n"
            "\n"
            "class Square:\n"
            "    def __init__(self) -> None:\n"
            "        pass\n"
            "\n"
            "impl Area for Square:\n"
            "    def area(ref self) -> int:\n"
            "        return 7\n"
        ),
        main=(
            "import square\n"
            "\n"
            "def main() -> int:\n"
            "    s: square.Square = square.Square()\n"
            "    return s.area()\n"
        ),
    )
    compile_and_run(entry, 7)


def test_imported_type_alias(tmp_path: Path):
    entry = write(
        tmp_path,
        util="type Meters = int\n\ndef get() -> Meters:\n    d: Meters = 7\n    return d\n",
        main=(
            "import util\n\n"
            "def main() -> int:\n"
            "    distance: Meters = util.get()\n"
            "    return distance\n"
        ),
    )
    compile_and_run(entry, 7)


def test_imported_const(tmp_path: Path):
    entry = write(
        tmp_path,
        util="const LIMIT: int = 7\n\ndef get() -> int:\n    return LIMIT\n",
        main="import util\n\ndef main() -> int:\n    return util.get()\n",
    )
    compile_and_run(entry, 7)


def test_imported_static(tmp_path: Path):
    entry = write(
        tmp_path,
        util="static LIMIT: int = 7\n\ndef get() -> int:\n    return LIMIT\n",
        main="import util\n\ndef main() -> int:\n    return util.get()\n",
    )
    compile_and_run(entry, 7)


def test_imported_extern_fn(tmp_path: Path):
    entry = write(
        tmp_path,
        util=(
            "extern fn magic_test_probe(a: int, b: int) -> int\n"
            "\n"
            "def call() -> int:\n"
            "    return magic_test_probe(3, 4)\n"
        ),
        main="import util\n\ndef main() -> int:\n    return util.call()\n",
    )
    ir_text = compile_file(entry)
    # Never `util__magic_test_probe`: the name is the C symbol.
    assert "magic_test_probe" in ir_text
    assert "util__magic_test_probe" not in ir_text


def test_imported_unsafe_impl(tmp_path: Path):
    entry = write(
        tmp_path,
        util=(
            "trait Send:\n"
            "    pass\n"
            "\n"
            "class Handle:\n"
            "    n: int\n"
            "\n"
            "    def __init__(self) -> None:\n"
            "        self.n = 0\n"
            "\n"
            "unsafe impl Send for Handle:\n"
            "    pass\n"
        ),
        main=(
            "import util\n"
            "\n"
            "def ship[T: Send](x: T) -> int:\n"
            "    return 7\n"
            "\n"
            "def main() -> int:\n"
            "    h: util.Handle = util.Handle()\n"
            "    return ship(h)\n"
        ),
    )
    compile_and_run(entry, 7)


def test_imported_blanket_impl(tmp_path: Path):
    entry = write(
        tmp_path,
        util=(
            "trait Greet:\n"
            "    def hello(ref self) -> int:\n"
            "        pass\n"
            "\n"
            "impl[T] Greet for T:\n"
            "    def hello(ref self) -> int:\n"
            "        return 7\n"
            "\n"
            "class A:\n"
            "    def __init__(self) -> None:\n"
            "        pass\n"
        ),
        main=(
            "import util\n"
            "\n"
            "def main() -> int:\n"
            "    a: util.A = util.A()\n"
            "    return a.hello()\n"
        ),
    )
    compile_and_run(entry, 7)


# --------------------------------------------------------------------------
# Mangling: classes are module-scoped, type-level names are not.
# --------------------------------------------------------------------------


def test_module_class_survives_its_own_annotations(tmp_path: Path):
    """A module's class is mangled, so its own annotations must be too.

    `util.Point` parses straight to `TypeParam("util__Point")`, so the merger has
    to rewrite util's own `-> Point` to the same name or the two spellings name
    different types.
    """
    entry = write(
        tmp_path,
        util=(
            "class Point:\n"
            "    x: int\n"
            "\n"
            "    def __init__(self) -> None:\n"
            "        self.x = 7\n"
            "\n"
            "def make() -> Point:\n"
            "    p: Point = Point()\n"
            "    return p\n"
        ),
        main=(
            "import util\n"
            "\n"
            "def main() -> int:\n"
            "    p: util.Point = util.make()\n"
            "    return p.x\n"
        ),
    )
    compile_and_run(entry, 7)


def test_two_modules_may_define_the_same_class(tmp_path: Path):
    """Same-named classes stay distinct types; the values must not be confused."""
    body = (
        "class Point:\n"
        "    x: int\n"
        "\n"
        "    def __init__(self) -> None:\n"
        "        self.x = {value}\n"
        "\n"
        "def make() -> Point:\n"
        "    p: Point = Point()\n"
        "    return p\n"
    )
    entry = write(
        tmp_path,
        alpha=body.format(value=3),
        beta=body.format(value=4),
        main=(
            "import alpha\n"
            "import beta\n"
            "\n"
            "def main() -> int:\n"
            "    a: alpha.Point = alpha.make()\n"
            "    b: beta.Point = beta.make()\n"
            "    return a.x * b.x\n"
        ),
    )
    ir_text = compile_and_run(entry, 12)
    assert "alpha__Point" in ir_text and "beta__Point" in ir_text


def test_module_method_calls_a_public_sibling_function(tmp_path: Path):
    """A class method may call any free function of its own module."""
    entry = write(
        tmp_path,
        util=(
            "def bump(n: int) -> int:\n"
            "    return n + 1\n"
            "\n"
            "class Counter:\n"
            "    n: int\n"
            "\n"
            "    def __init__(self) -> None:\n"
            "        self.n = 0\n"
            "\n"
            "    def step(ref self) -> int:\n"
            "        return bump(6)\n"
        ),
        main=(
            "import util\n"
            "\n"
            "def main() -> int:\n"
            "    c: util.Counter = util.Counter()\n"
            "    return c.step()\n"
        ),
    )
    compile_and_run(entry, 7)


def test_module_function_named_like_a_builtin(tmp_path: Path):
    """A module's `def len` is exported, but bare `len(...)` stays the builtin.

    ``magic/stdlib/str.magic`` relies on this: it defines ``def len(ref s: str)``
    and also calls the builtin ``len`` on a list. The entry module has the same
    rule, since the checker intercepts `len` before any function table.
    """
    entry = write(
        tmp_path,
        util=(
            "def len(ref s: str) -> int:\n"
            "    return __strlen(s)\n"
            "\n"
            "def count(ref xs: list[int]) -> int:\n"
            "    return len(xs)\n"
            "\n"
            "class Wrapper:\n"
            "    def __init__(self) -> None:\n"
            "        pass\n"
            "\n"
            "    def size(ref self, ref xs: list[int]) -> int:\n"
            "        return len(xs)\n"
        ),
        main=(
            "import util\n"
            "\n"
            "def main() -> int:\n"
            "    xs: list[int] = [1, 2, 3]\n"
            "    w: util.Wrapper = util.Wrapper()\n"
            "    return util.count(xs) + w.size(xs) + util.len(\"a\")\n"
        ),
    )
    compile_and_run(entry, 7)


@pytest.mark.parametrize(
    ("kind", "declaration"),
    [
        ("enum", "enum Status:\n    Ok\n    Err\n"),
        ("trait", "trait Greet:\n    def hello(ref self) -> int:\n        pass\n"),
        ("type alias", "type Meters = int\n"),
        ("const", "const LIMIT: int = 1\n"),
        ("static", "static COUNT: int = 1\n"),
    ],
)
def test_same_name_in_two_modules_is_reported(tmp_path: Path, kind: str, declaration: str):
    """No per-module spelling exists for these, so a clash has to be an error.

    Silently keeping one of the two would give both modules the same type or
    global, which type checks and then misbehaves — the failure mode this whole
    module exists to prevent.
    """
    entry = write(
        tmp_path,
        alpha=declaration + "\ndef a() -> int:\n    return 1\n",
        beta=declaration + "\ndef b() -> int:\n    return 2\n",
        main=(
            "import alpha\n"
            "import beta\n"
            "\n"
            "def main() -> int:\n"
            "    return alpha.a() + beta.b()\n"
        ),
    )
    with pytest.raises(MagicCompileError) as excinfo:
        compile_file(entry)
    message = str(excinfo.value)
    assert kind in message
    assert "alpha" in message and "beta" in message


def test_identical_extern_declarations_are_deduplicated(tmp_path: Path):
    """Two modules naming the same C symbol identically mean the same function."""
    declaration = "extern fn magic_test_probe(a: int, b: int) -> int\n"
    entry = write(
        tmp_path,
        alpha=declaration + "\ndef a() -> int:\n    return magic_test_probe(1, 2)\n",
        beta=declaration + "\ndef b() -> int:\n    return magic_test_probe(3, 4)\n",
        main=(
            "import alpha\n"
            "import beta\n"
            "\n"
            "def main() -> int:\n"
            "    return alpha.a() + beta.b()\n"
        ),
    )
    assert "magic_test_probe" in compile_file(entry)


def test_conflicting_extern_declarations_are_reported(tmp_path: Path):
    entry = write(
        tmp_path,
        alpha=(
            "extern fn magic_test_probe(a: int, b: int) -> int\n"
            "\ndef a() -> int:\n    return magic_test_probe(1, 2)\n"
        ),
        beta=(
            "extern fn magic_test_probe(a: int) -> int\n"
            "\ndef b() -> int:\n    return magic_test_probe(3)\n"
        ),
        main=(
            "import alpha\n"
            "import beta\n"
            "\n"
            "def main() -> int:\n"
            "    return alpha.a() + beta.b()\n"
        ),
    )
    with pytest.raises(MagicCompileError, match="magic_test_probe"):
        compile_file(entry)


def test_ambiguous_module_alias_is_still_reported(tmp_path: Path):
    """Guard for the neighbouring limitation: one alias cannot mean two modules.

    Two packages each writing a bare `import util` has to stay an error; silently
    binding to whichever merged first is the misbinding this file is about.
    """
    alpha_dir = tmp_path / "alpha"
    beta_dir = tmp_path / "beta"
    alpha_dir.mkdir()
    beta_dir.mkdir()
    (alpha_dir / "util.magic").write_text("def f() -> int:\n    return 1\n", encoding="utf-8")
    (alpha_dir / "alpha.magic").write_text(
        "import util\n\ndef go() -> int:\n    return util.f()\n", encoding="utf-8"
    )
    (beta_dir / "util.magic").write_text("def f() -> int:\n    return 2\n", encoding="utf-8")
    (beta_dir / "beta.magic").write_text(
        "import util\n\ndef go() -> int:\n    return util.f()\n", encoding="utf-8"
    )
    entry = tmp_path / "main.magic"
    entry.write_text(
        "import alpha\nimport beta\n\ndef main() -> int:\n    return alpha.go() + beta.go()\n",
        encoding="utf-8",
    )
    with pytest.raises(MagicCompileError, match="ambiguous"):
        compile_file(
            entry,
            package_map={"alpha": alpha_dir, "beta": beta_dir},
        )


# --------------------------------------------------------------------------
# Structural guard: a bucket added to `Program` must be handled by `merge`.
# --------------------------------------------------------------------------

ALL_BUCKETS_MODULE = (
    "type Meters = int\n"
    "const LIMIT: int = 1\n"
    "static COUNT: int = 2\n"
    "\n"
    "enum Status:\n"
    "    Ok\n"
    "    Err\n"
    "\n"
    "trait Send:\n"
    "    pass\n"
    "\n"
    "trait Greet:\n"
    "    def hello(ref self) -> int:\n"
    "        pass\n"
    "\n"
    "extern fn magic_test_probe(a: int) -> int\n"
    "\n"
    "class Dog:\n"
    "    def __init__(self) -> None:\n"
    "        pass\n"
    "\n"
    "impl Greet for Dog:\n"
    "    def hello(ref self) -> int:\n"
    "        return 1\n"
    "\n"
    "unsafe impl Send for Dog:\n"
    "    pass\n"
    "\n"
    "def helper() -> int:\n"
    "    return 1\n"
)


def loader_for(entry: Path) -> ModuleLoader:
    return ModuleLoader(search_paths=default_search_paths(entry.parent))


@pytest.mark.parametrize("imported", [False, True], ids=["entry_module", "imported_module"])
def test_merge_carries_every_declaration_bucket(tmp_path: Path, imported: bool):
    """Assert bucket by bucket rather than trusting one end-to-end program.

    ``TOP_LEVEL_BUCKETS`` is the compiler's own list of declaration buckets, so a
    bucket added to ``Program`` without being added to ``merge`` fails here.
    """
    if imported:
        entry = write(
            tmp_path,
            util=ALL_BUCKETS_MODULE,
            main="import util\n\ndef main() -> int:\n    return 0\n",
        )
    else:
        entry = write(tmp_path, main=ALL_BUCKETS_MODULE + "\ndef main() -> int:\n    return 0\n")

    loader = loader_for(entry)
    merged = loader.merge(loader.load(entry))

    # `macros` has no surface syntax yet, so no source can populate it; it is
    # covered by `test_merge_carries_macros` below. `top_level` is deliberately
    # entry-only (Magic has no module initializer) and this fixture has none.
    expected = {bucket for _kind, bucket in TOP_LEVEL_BUCKETS} - {"macros", "top_level"}
    if not imported:
        expected -= {"imports"}
    empty = sorted(bucket for bucket in expected if not getattr(merged, bucket))
    assert empty == [], f"merge dropped: {', '.join(empty)}"


def test_merge_covers_every_program_field():
    """No ``Program`` field may be left to its default by ``merge``.

    Catches a field added to ``Program`` that ``merge`` does not mention at all —
    the shape of the original bug, where five declaration lists were simply
    absent from the constructor call.
    """
    import inspect

    from magic.ast_nodes import NodeSpan

    source = inspect.getsource(ModuleLoader.merge)
    # A merged program spans no single source position, so the inherited span
    # fields are not part of the audit.
    audited = set(Program.__dataclass_fields__) - set(NodeSpan.__dataclass_fields__)
    missing = sorted(name for name in audited if f"{name}=" not in source)
    assert missing == [], f"merge does not set: {', '.join(missing)}"


def test_merge_carries_macros(tmp_path: Path):
    """`macros` is merged too, even though nothing can declare one yet."""
    entry = write(
        tmp_path,
        util="def helper() -> int:\n    return 1\n",
        main="import util\n\ndef main() -> int:\n    return util.helper()\n",
    )
    loader = loader_for(entry)
    loaded = loader.load(entry)
    macro = MacroDef(name="twice", params=["x"], value=None)
    loaded.imports["util"].program.macros.append(macro)

    merged = loader.merge(loaded)
    assert [item.name for item in merged.macros] == ["twice"]


def test_merge_preserves_class_metadata(tmp_path: Path):
    """Rebuilding a `ClassDef` by hand loses fields; `merge` must not.

    ``field_not_send`` drives Send inference and ``field_lines`` drives
    diagnostics, and neither is reachable from a compiled program's behaviour, so
    they need checking directly.
    """
    entry = write(
        tmp_path,
        util=(
            "class Shared:\n"
            "    token: !Send int\n"
            "\n"
            "    def __init__(self) -> None:\n"
            "        self.token = 0\n"
        ),
        main="import util\n\ndef main() -> int:\n    return 0\n",
    )
    loader = loader_for(entry)
    original = loader.load(entry).imports["util"].program.classes[0]
    merged = loader.merge(loader.load(entry))
    merged_class = next(item for item in merged.classes if item.name == "util__Shared")

    assert merged_class.field_not_send == original.field_not_send
    assert merged_class.field_lines == original.field_lines
    assert original.field_not_send, "fixture should have a non-Send field"


# --------------------------------------------------------------------------
# The actual command line, since that is where users hit this.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "source"),
    [
        ("enum", ENUM_MATCH),
        ("trait", TRAIT_IMPL_BOUND),
        ("dyn", DYN_DISPATCH),
        ("unsafe-impl", UNSAFE_IMPL),
        ("type-alias", "type Meters = int\n\ndef main() -> Meters:\n    return 7\n"),
    ],
)
def test_python_m_magic_runs_declarations(tmp_path: Path, name: str, source: str):
    entry = write(tmp_path, main=source)
    completed = subprocess.run(
        [sys.executable, "-m", "magic", str(entry)],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )
    assert completed.returncode == 7, completed.stderr
    assert "7" in completed.stdout


def test_parser_and_merge_agree_on_dotted_type_paths():
    """`util.Point` parses to the same name `merge` mangles a class to.

    Documents why classes are prefixed and type-level names are not: this is the
    only module-qualified type spelling the front end has.
    """
    program = Parser(lex("def f(p: util.Point) -> int:\n    return 0\n")).parse()
    annotation = program.functions[0].params[0].type
    assert annotation.name == "util__Point"
