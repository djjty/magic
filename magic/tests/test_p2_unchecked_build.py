"""P2-9: bypassing the borrow checker is loudly visible."""

from magic.cli import UNCHECKED_BUILD_SUMMARY, main
from magic.codegen import UNCHECKED_BUILD_MARKER
from magic.compile import compile_source

_SOURCE = "def main() -> int:\n    return 0\n"


def test_checked_build_has_no_marker():
    assert UNCHECKED_BUILD_MARKER not in compile_source(_SOURCE)


def test_skipping_ownership_stamps_a_marker_into_the_module():
    module_ir = compile_source(_SOURCE, check_own=False)
    assert UNCHECKED_BUILD_MARKER in module_ir
    assert "skipped the borrow checker" in module_ir


def test_skipping_typecheck_also_stamps_the_marker():
    assert UNCHECKED_BUILD_MARKER in compile_source(_SOURCE, skip_typecheck=True)


def test_run_warns_on_stderr_when_ownership_is_skipped(tmp_path, capsys):
    source = tmp_path / "prog.magic"
    source.write_text(_SOURCE, encoding="utf-8")
    main([str(source), "--no-ownership-check"])
    captured = capsys.readouterr()
    assert "borrow checker was skipped" in captured.err
    assert "--no-ownership-check" in captured.err


def test_run_stays_quiet_when_ownership_is_checked(tmp_path, capsys):
    source = tmp_path / "prog.magic"
    source.write_text(_SOURCE, encoding="utf-8")
    main([str(source)])
    assert "borrow checker" not in capsys.readouterr().err


def test_build_summary_reports_the_skipped_check(tmp_path, capsys, monkeypatch):
    source = tmp_path / "prog.magic"
    source.write_text(_SOURCE, encoding="utf-8")
    monkeypatch.setattr(
        "magic.cli.build_executable",
        lambda *args, **kwargs: f"wrote {args[1]}",
    )
    assert main(["build", str(source), "--no-ownership-check"]) == 0
    captured = capsys.readouterr()
    assert UNCHECKED_BUILD_SUMMARY in captured.out
    assert "borrow checker was skipped" in captured.err
