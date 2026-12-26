"""The P2 tour example compiles and runs end to end."""

from pathlib import Path

from magic.compile import compile_file
from magic.formatter import format_source
from magic.jit_runner import run_jit

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "p2_expressiveness_tour.magic"


def test_p2_tour_example_runs():
    assert run_jit(compile_file(EXAMPLE), "main") == 1089


def test_p2_tour_example_is_already_formatted():
    source = EXAMPLE.read_text(encoding="utf-8")
    assert format_source(source, source_file=str(EXAMPLE)) == source
