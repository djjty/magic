import shutil

import pytest

from magic.compile import compile_file
from magic.jit_runner import run_jit
from magic.ownership import MagicOwnershipError


def _compile(tmp_path, source, *, executable=False):
    entry = tmp_path / "arena_probe.magic"
    entry.write_text(source.lstrip(), encoding="utf-8")
    return compile_file(entry, emit_executable=executable)


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc required for the arena runtime")
def test_arena_copies_values_and_uses_multiple_blocks(tmp_path):
    ir = _compile(tmp_path, """
import arena

def main() -> int:
    a: arena.Arena = arena.Arena()
    text: arena.ArenaStr = a.alloc_str("abc")
    xs: list[int] = [14, 25]
    saved: arena.ArenaList = a.alloc_list(xs)
    xs[0] = 0
    i: int = 0
    while i < 10000:
        tiny: arena.ArenaStr = a.alloc_str("small")
        i = i + tiny.len() - 4
    result: int = text.len() + saved.at(0) + saved.at(1)
    a.free()
    return result
""")
    assert run_jit(ir, "main") == 42


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc required for the arena runtime")
def test_view_detects_implicit_drop_even_after_new_arena(tmp_path):
    ir = _compile(tmp_path, """
import arena

def escape() -> arena.ArenaStr:
    a: arena.Arena = arena.Arena()
    return a.alloc_str("old")

def main() -> int:
    view: arena.ArenaStr = escape()
    b: arena.Arena = arena.Arena()
    current: arena.ArenaStr = b.alloc_str("fresh")
    try:
        return view.len()
    except ValueError:
        return current.len()
""")
    assert run_jit(ir, "main") == 5


def test_double_free_is_rejected(tmp_path):
    with pytest.raises(MagicOwnershipError, match="use-after-move"):
        _compile(tmp_path, """
import arena

def main() -> int:
    a: arena.Arena = arena.Arena()
    a.free()
    a.free()
    return 0
""")
