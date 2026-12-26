"""Tests for async/await state-machine runtime (C-B1/B2)."""

from magic.compile import compile_source, compile_file
from magic.jit_runner import run_jit
from pathlib import Path


def test_async_simple_await():
    source = (
        "async def half(n: int) -> int:\n"
        "    return n / 2\n"
        "\n"
        "async def main() -> int:\n"
        "    x: int = await half(10)\n"
        "    return x\n"
        "\n"
        "def entry() -> int:\n"
        "    t = main()\n"
        "    while t.poll() == 0:\n"
        "        pass\n"
        "    return t.get()\n"
    )
    ir_text = compile_source(source)
    assert "__async_poll_half" in ir_text
    assert run_jit(ir_text, "entry") == 5


def test_async_chain():
    source = (
        "async def add(a: int, b: int) -> int:\n"
        "    return a + b\n"
        "\n"
        "async def main() -> int:\n"
        "    t = add(3, 4)\n"
        "    x: int = await t\n"
        "    y: int = await add(x, 10)\n"
        "    return y\n"
        "\n"
        "def entry() -> int:\n"
        "    task = main()\n"
        "    while task.poll() == 0:\n"
        "        pass\n"
        "    return task.get()\n"
    )
    ir_text = compile_source(source)
    assert run_jit(ir_text, "entry") == 17


def test_asyncio_run_and_sleep():
    source = (
        "import asyncio\n"
        "\n"
        "async def work() -> int:\n"
        "    _: int = await asyncio.sleep_ms_async(30)\n"
        "    return 42\n"
        "\n"
        "def main() -> int:\n"
        "    t = work()\n"
        "    return asyncio.run(t)\n"
    )
    entry = Path(__file__).resolve().parent / "_async_sleep_probe.magic"
    entry.write_text(source, encoding="utf-8")
    try:
        ir_text = compile_file(entry)
        assert run_jit(ir_text, "main") == 42
    finally:
        entry.unlink(missing_ok=True)


def test_asyncio_run_in_executor():
    source = (
        "import asyncio\n"
        "\n"
        "def heavy(x: int) -> int:\n"
        "    return x * 3\n"
        "\n"
        "async def main() -> int:\n"
        "    t = asyncio.run_in_executor(heavy, 7)\n"
        "    return await t\n"
        "\n"
        "def entry() -> int:\n"
        "    task = main()\n"
        "    return asyncio.run(task)\n"
    )
    from pathlib import Path

    entry = Path(__file__).resolve().parent / "_async_executor_probe.magic"
    entry.write_text(source, encoding="utf-8")
    try:
        ir_text = compile_file(entry)
        assert run_jit(ir_text, "entry") == 21
    finally:
        entry.unlink(missing_ok=True)


def test_gather_polls_both_tasks():
    source = (
        "import asyncio\n"
        "\n"
        "async def fetch(n: int) -> int:\n"
        "    _: int = await asyncio.sleep_ms_async(1)\n"
        "    return n\n"
        "\n"
        "async def main() -> int:\n"
        "    xs: list[int] = await asyncio.gather(fetch(2), fetch(5))\n"
        "    return xs[0] + xs[1]\n"
        "\n"
        "def entry() -> int:\n"
        "    return asyncio.run(main())\n"
    )
    from pathlib import Path

    entry = Path(__file__).resolve().parent / "_async_gather2_probe.magic"
    entry.write_text(source, encoding="utf-8")
    try:
        ir_text = compile_file(entry)
        assert run_jit(ir_text, "entry") == 7
        assert "__gather_task_" in ir_text
    finally:
        entry.unlink(missing_ok=True)


def test_asyncio_gather():
    source = (
        "import asyncio\n"
        "\n"
        "async def fetch(n: int) -> int:\n"
        "    _: int = await asyncio.sleep_ms_async(5)\n"
        "    return n * 10\n"
        "\n"
        "async def main() -> int:\n"
        "    combined = asyncio.gather(fetch(2), fetch(3))\n"
        "    xs: list[int] = await combined\n"
        "    return xs[0] + xs[1]\n"
        "\n"
        "def entry() -> int:\n"
        "    t = main()\n"
        "    return asyncio.run(t)\n"
    )
    entry = Path(__file__).resolve().parent / "_async_gather_probe.magic"
    entry.write_text(source, encoding="utf-8")
    try:
        ir_text = compile_file(entry)
        assert run_jit(ir_text, "entry") == 50
    finally:
        entry.unlink(missing_ok=True)
