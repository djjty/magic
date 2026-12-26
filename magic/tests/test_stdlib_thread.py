"""Tests for stdlib thread.magic JoinHandle wrappers."""

from magic.compile import compile_file
from magic.jit_runner import run_jit


def _jit(tmp_path, source: str) -> str:
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    return compile_file(main_mod)


def test_thread_join_handle_wrapper(tmp_path):
    """thread.start returns a JoinHandle instead of a bare int64."""
    ir_text = _jit(
        tmp_path,
        "import thread\n\n"
        "def worker(n: int) -> int:\n"
        "    return n + 5\n"
        "\n"
        "def main() -> int:\n"
        "    fp: fn(int) -> int = worker\n"
        "    h: thread.JoinHandle = thread.start(fp, 4)\n"
        "    if h.is_valid() == false:\n"
        "        return 0\n"
        "    if h.raw() == int64(0):\n"
        "        return 0\n"
        "    r: int64 = h.join()\n"
        "    if r != int64(9):\n"
        "        return 0\n"
        # join() clears the handle, so a second join is a no-op rather than a
        # double-join of an already-reaped thread.
        "    if h.is_valid():\n"
        "        return 0\n"
        "    if h.join() != int64(0):\n"
        "        return 0\n"
        "    return 1\n",
    )
    assert "thread__JoinHandle" in ir_text
    assert run_jit(ir_text, "main") == 1


def test_thread_join_handle_from_raw(tmp_path):
    ir_text = _jit(
        tmp_path,
        "import thread\n\n"
        "def worker(n: int) -> int:\n"
        "    return n * 3\n"
        "\n"
        "def main() -> int:\n"
        "    fp: fn(int) -> int = worker\n"
        "    raw: int64 = thread.spawn_raw(fp, 7)\n"
        "    h: thread.JoinHandle = thread.handle_from_raw(raw)\n"
        "    if thread.join(h) != int64(21):\n"
        "        return 0\n"
        "    return 1\n",
    )
    assert run_jit(ir_text, "main") == 1
