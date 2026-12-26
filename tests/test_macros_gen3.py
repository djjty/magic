"""Gen 3 macro expansion, hygiene, and compiler/tooling integration."""

import shutil
import subprocess

import pytest

from magic.cli import main
from magic.compile import compile_and_run, compile_file, compile_source
from magic.errors import MagicCompileError, MagicSyntaxError, MagicTypeError
from magic.formatter import format_source
from magic.jit_runner import run_jit
from magic.linter import lint_source
from magic.repl import run_repl


def _run(source: str) -> int:
    return compile_and_run(source, "main")


def test_nested_templates_do_not_capture_caller_or_guessable_generated_names():
    assert _run(
        "macro store(dst, v):\n"
        "    tmp: int = v\n"
        "    dst = tmp + 1\n"
        "macro outer(dst, v):\n"
        "    store!(dst, v)\n"
        "def main() -> int:\n"
        "    tmp: int = 2\n"
        "    tmp__m1: int = 30\n"
        "    out: int = 0\n"
        "    outer!(out, tmp)\n"
        "    return out * 100 + tmp__m1 + tmp\n"
    ) == 332


def test_legacy_expression_macros_do_not_capture_their_argument_temporary():
    assert _run(
        "def main() -> int:\n"
        "    __macro_arg1: int = 20\n"
        "    return double!(inc!(2)) + __macro_arg1\n"
    ) == 26


def test_lambda_parameter_does_not_capture_a_substituted_argument():
    assert _run(
        "macro offset(v): fn(tmp: int) => tmp + v\n"
        "def main() -> int:\n"
        "    tmp: int = 2\n"
        "    add: fn(int) -> int = offset!(tmp)\n"
        "    return add(40)\n"
    ) == 42


def test_parameter_may_be_a_callable_fragment():
    assert _run(
        "macro invoke(f, v): f(v)\n"
        "def add_one(value: int) -> int:\n"
        "    return value + 1\n"
        "def main() -> int:\n"
        "    return invoke!(add_one, 41)\n"
    ) == 42


def test_imported_template_parameter_shadows_its_module_function(tmp_path):
    helper = tmp_path / "macros.magic"
    helper.write_text(
        "def step(value: int) -> int:\n"
        "    return value + 100\n"
        "macro invoke(step, value): step(value)\n",
        encoding="utf-8",
    )
    entry = tmp_path / "main.magic"
    entry.write_text(
        "import macros\n"
        "def add_one(value: int) -> int:\n"
        "    return value + 1\n"
        "def main() -> int:\n"
        "    return invoke!(add_one, 41)\n",
        encoding="utf-8",
    )
    assert run_jit(compile_file(entry), "main") == 42


def test_temporary_is_not_hoisted_out_of_a_delayed_template_body():
    with pytest.raises(MagicCompileError, match="conditional or delayed") as raised:
        compile_source(
            "macro later(v): fn(x: int) => v + v + x\n"
            "def get() -> int:\n"
            "    return 1\n"
            "def main() -> int:\n"
            "    f: fn(int) -> int = later!(get())\n"
            "    return f(0)\n"
        )
    assert raised.value.line == 5


def test_nested_template_type_error_points_to_the_invocation():
    with pytest.raises(MagicTypeError, match=r"operator \+") as raised:
        compile_source(
            "macro bad(arg): arg + \"wrong\"\n"
            "macro outer(arg): bad!(arg)\n"
            "def main() -> int:\n"
            "    return outer!(1)\n"
        )
    assert (raised.value.line, raised.value.col) == (4, 12)


def test_desugared_macro_type_error_keeps_the_invocation_span():
    with pytest.raises(MagicTypeError, match=r"operator \+") as raised:
        compile_source(
            "macro bad(dst):\n"
            "    dst += \"wrong\"\n"
            "def main() -> int:\n"
            "    value: int = 0\n"
            "    bad!(value)\n"
            "    return value\n"
        )
    assert (raised.value.line, raised.value.col) == (5, 5)


def test_nested_assignment_cannot_write_back_to_an_argument_temporary():
    with pytest.raises(MagicCompileError, match="plain variable name") as raised:
        compile_source(
            "macro set_one(dst):\n"
            "    dst = 1\n"
            "macro check_and_set(dst):\n"
            "    assert_eq!(dst, 0)\n"
            "    set_one!(dst)\n"
            "def get() -> int:\n"
            "    return 0\n"
            "def main() -> int:\n"
            "    check_and_set!(get())\n"
            "    return 0\n"
        )
    assert raised.value.line == 9


def test_const_initializers_and_parameter_defaults_are_expanded():
    assert _run(
        "macro twice(v): v + v\n"
        "const N: int = twice!(2 + 3)\n"
        "def defaulted(x: int = inc!(N)) -> int:\n"
        "    return x\n"
        "def main() -> int:\n"
        "    return defaulted()\n"
    ) == 11


def test_comptime_operators_and_scalar_type_names():
    assert _run(
        "const BASE: int = 2\n"
        "macro square(v): comptime!(v * v)\n"
        "def main() -> int:\n"
        "    assert_eq!(__strcmp(type_of!(BASE + 3), \"int\"), 0)\n"
        "    assert_eq!(__strcmp(type_of!(1.5 + 2.5), \"float64\"), 0)\n"
        "    assert_eq!(__strcmp(type_of!(true or false), \"bool\"), 0)\n"
        "    assert_eq!(__strcmp(type_of!(\"a\" + \"b\"), \"str\"), 0)\n"
        "    return square!(BASE + 3)\n"
    ) == 25


def test_times_swap_and_assertions_work_together():
    assert _run(
        "static mut TOTAL: int = 0\n"
        "def bump() -> void:\n"
        "    unsafe:\n"
        "        TOTAL = TOTAL + 1\n"
        "def main() -> int:\n"
        "    first: int = 2\n"
        "    second: int = 4\n"
        "    swap!(first, second)\n"
        "    times!(2 + 3, bump())\n"
        "    times!(0, bump())\n"
        "    unsafe:\n"
        "        assert_eq!(TOTAL, 5)\n"
        "    return first * 10 + second\n"
    ) == 42


def test_assert_eq_error_contains_formatted_operands_and_is_catchable():
    assert _run(
        "def main() -> int:\n"
        "    try:\n"
        "        assert_eq!(1+2, 4)\n"
        "    except ValueError as err:\n"
        "        if __strcmp(err.message, \"assert_eq! failed: 1 + 2 == 4\") == 0:\n"
        "            return 42\n"
        "    return 0\n"
    ) == 42


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("return no_such_macro!(1)", "unknown macro"),
        ("swap!(x)", "expects 2 argument"),
        ("swap!(1, 2)", "plain variable name"),
        ("times!(-1, sink())", "nonnegative int"),
        ("return comptime!(x)", "not a module const"),
        ("return comptime!(1 // 0)", "division by zero"),
        ("return comptime!(sink())", "pure constant expression"),
        ("return assert_eq!(1, 1)", "statement"),
        ("return 0 if true else double!(sink())", "conditional or delayed"),
    ],
)
def test_bad_calls_raise_located_errors(source, message):
    with pytest.raises(MagicCompileError, match=message) as raised:
        compile_source(f"def main(x: int) -> int:\n    {source}\n")
    assert raised.value.line == 2


def test_template_cycles_are_rejected_but_nested_source_calls_are_valid():
    with pytest.raises(MagicCompileError, match=r"is it recursive.*first!.*second!.*first!"):
        compile_source(
            "macro first(x): second!(x)\n"
            "macro second(x): first!(x)\n"
            "def main() -> int:\n"
            "    return first!(1)\n"
        )
    assert _run("def main() -> int:\n    return inc!(inc!(40))\n") == 42


def test_macro_definition_rejects_duplicate_parameters():
    with pytest.raises(MagicSyntaxError, match="duplicate macro parameter"):
        compile_source("macro bad(x, x): x\n")


def test_formatter_preserves_templates_and_lint_checks_expanded_types():
    source = (
        "macro twice(v):v+v\n\n"
        "def main() -> int:\n"
        "    assert_eq!(twice!(2),4)\n"
        "    return comptime!(40+2)\n"
    )
    formatted = format_source(source)
    assert "macro twice(v): v + v" in formatted
    assert "assert_eq!(twice!(2), 4)" in formatted
    assert format_source(formatted) == formatted
    assert lint_source(formatted) == []
    assert any(d.code == "macro-expansion" for d in lint_source(source.replace("twice!", "unknown!")))


def test_repl_accepts_both_kinds_of_macro(monkeypatch, capsys):
    lines = iter([
        "macro twice(x): x + x",
        "twice!(21)",
        "macro emit(x):",
        "    print(x)",
        "",
        "emit!(42)",
        ":quit",
    ])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(lines))
    run_repl()
    result = capsys.readouterr()
    assert result.err == ""
    assert result.out.count("defined.") == 2


def test_lsp_completes_standard_and_local_macro_names():
    from magic.lsp.server import LanguageServer

    server = LanguageServer()
    uri = "file:///macros.magic"
    server._documents[uri] = (
        "macro twice(v): v + v\n"
        "def main() -> int:\n"
        "    a: int = 21\n"
        "    b: int = 0\n"
        "    swap!(a, b)\n"
        "    return twice!(b)\n"
    )
    result = server._completion({
        "textDocument": {"uri": uri}, "position": {"line": 5, "character": 4},
    })
    labels = {item["label"] for item in result["items"]}
    assert {"twice!", "swap!", "assert_eq!", "times!", "comptime!", "type_of!"} <= labels
    assert not any("$" in label for label in labels)
    assert server._analysis[uri].diagnostics == []


def test_macros_run_via_jit_aot_and_mago(tmp_path, capsys):
    if not shutil.which("gcc") and not shutil.which("cc"):
        pytest.skip("a C compiler is required for the native smoke test")
    from magic.mago.manifest import MANIFEST_FILENAME, default_manifest, save_manifest

    entry = tmp_path / "main.magic"
    helper = tmp_path / "macros.magic"
    helper.write_text("macro twice(v): v + v\n", encoding="utf-8")
    entry.write_text(
        "import macros\n"
        "def main() -> int:\n"
        "    assert_eq!(__strcmp(type_of!(21), \"int\"), 0)\n"
        "    return twice!(comptime!(20 + 1))\n",
        encoding="utf-8",
    )
    assert main([str(entry)]) == 42
    assert "42" in capsys.readouterr().out

    for command, path in (("build", entry), ("mago", tmp_path)):
        exe = tmp_path / f"{command}.exe"
        args = [command]
        if command == "mago":
            manifest = default_manifest("macro-smoke")
            manifest.entry = "main.magic"
            save_manifest(manifest, tmp_path / MANIFEST_FILENAME)
            args.extend(["build", "--project"])
        status = main([*args, str(path), "--dynamic", "-o", str(exe)])
        assert status == 0, capsys.readouterr().err
        assert subprocess.run([str(exe)], capture_output=True, check=False).returncode == 42
