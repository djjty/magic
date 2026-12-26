"""Tests for OS thread / mutex / channel intrinsics (C-C0)."""

import shutil
import subprocess
import sys

import pytest

from magic.compile import compile_source
from magic.jit_runner import run_jit

HAS_GCC = shutil.which("gcc") is not None


def test_thread_spawn_join_jit():
    source = (
        "def worker(n: int) -> int:\n"
        "    return n * n\n"
        "\n"
        "def main() -> int:\n"
        "    fp: fn(int) -> int = worker\n"
        "    h: int64 = __thread_spawn(fp, int64(7))\n"
        "    r: int64 = __thread_join(h)\n"
        "    if r == int64(49):\n"
        "        return 1\n"
        "    return 0\n"
    )
    ir_text = compile_source(source)
    assert "__thread_spawn" in ir_text
    assert run_jit(ir_text, "main") == 1


def test_mutex_lock_unlock_jit():
    source = (
        "def main() -> int:\n"
        "    m: int64 = __mutex_new()\n"
        "    __mutex_lock(m)\n"
        "    __mutex_unlock(m)\n"
        "    __mutex_free(m)\n"
        "    return 1\n"
    )
    ir_text = compile_source(source)
    assert "__mutex_new" in ir_text
    assert run_jit(ir_text, "main") == 1


def test_channel_send_recv_jit():
    source = (
        "def main() -> int:\n"
        "    ch: int64 = __chan_new(int64(8))\n"
        "    _: int = __chan_send(ch, int64(21))\n"
        "    v: int64 = __chan_recv(ch)\n"
        "    __chan_close(ch)\n"
        "    if v == int64(21):\n"
        "        return 1\n"
        "    return 0\n"
    )
    ir_text = compile_source(source)
    assert "__chan_send" in ir_text
    assert run_jit(ir_text, "main") == 1


def test_two_spawns_run_concurrently_jit():
    """Two __thread_spawn workers should overlap sleeps (in-process timer)."""
    source = (
        "def worker(_: int) -> int:\n"
        "    _: int = __sleep_ms(150)\n"
        "    return 1\n"
        "\n"
        "def main() -> int:\n"
        "    fp: fn(int) -> int = worker\n"
        "    before: int64 = __monotonic_ms()\n"
        "    h1: int64 = __thread_spawn(fp, int64(0))\n"
        "    h2: int64 = __thread_spawn(fp, int64(0))\n"
        "    j1: int64 = __thread_join(h1)\n"
        "    j2: int64 = __thread_join(h2)\n"
        "    after: int64 = __monotonic_ms()\n"
        "    elapsed: int64 = after - before\n"
        "    if elapsed < int64(300):\n"
        "        return 1\n"
        "    return 0\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "main") == 1

