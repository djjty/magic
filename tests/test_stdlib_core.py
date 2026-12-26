"""Tests for Phase 2 Group B stdlib modules (time/datetime/algo/errors/test/io/sys/os/list)."""

import subprocess
import sys

import pytest

from magic.compile import compile_file, compile_source
from magic.jit_runner import run_jit


def test_stdlib_time_monotonic_and_sleep(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import time\n\n"
        "def main():\n"
        "    before: int64 = time.monotonic()\n"
        "    _: int = time.sleep_ms(50)\n"
        "    after: int64 = time.monotonic()\n"
        "    if after >= before:\n"
        "        wall: int64 = time.now()\n"
        "        if wall > int64(0):\n"
        "            return 1\n"
        "    return 0\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert "time__monotonic" in ir_text or "time__monotonic_ms" in ir_text or "__monotonic_ms" in ir_text
    assert run_jit(ir_text, "main") == 1


def test_stdlib_time_now_ms_and_perf_counter(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import time\n\n"
        "def main():\n"
        "    ms: int64 = time.now_ms()\n"
        "    pc: int64 = time.perf_counter()\n"
        "    if ms > int64(0):\n"
        "        if pc >= int64(0):\n"
        "            return 1\n"
        "    return 0\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 1


def test_stdlib_datetime_from_epoch_format(tmp_path):
    # 946684800 = 2000-01-01 00:00:00 UTC
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import datetime\n"
        "import str\n\n"
        "def main():\n"
        "    dt: datetime.DateTime = datetime.from_epoch(int64(946684800))\n"
        "    s: str = datetime.format(dt, \"%Y-%m-%d %H:%M:%S\")\n"
        "    if str.eq(s, \"2000-01-01 00:00:00\") == 1:\n"
        "        back: int64 = datetime.to_epoch(dt)\n"
        "        if back == int64(946684800):\n"
        "            return 1\n"
        "    return 0\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 1


def test_stdlib_datetime_add_days_and_diff(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import datetime\n\n"
        "def main():\n"
        "    dt: datetime.DateTime = datetime.from_epoch(int64(0))\n"
        "    next: datetime.DateTime = datetime.add_days(dt, 1)\n"
        "    diff: int64 = datetime.diff_seconds(next, dt)\n"
        "    if diff == int64(86400):\n"
        "        return 1\n"
        "    return 0\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 1


def test_stdlib_datetime_leap_year(tmp_path):
    # 1972-02-29 00:00:00 UTC: days from 1970-01-01 = 731 + 31 + 28 = 790? verify via epoch
    # 1972-03-01 00:00:00 UTC = 1972 is leap, Feb has 29 days
    # Epoch for 1972-02-29: from 1970: 2 years (365+365) + Jan 31 + Feb 29 = 730+31+29 = 790 days = 68256000 sec? 
    # Use roundtrip: from_epoch then check month/day
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import datetime\n\n"
        "def main():\n"
        "    dt: datetime.DateTime = datetime.from_epoch(int64(68169600))\n"
        "    if dt.date.year == 1972:\n"
        "        if dt.date.month == 2:\n"
        "            if dt.date.day == 29:\n"
        "                return 1\n"
        "    return 0\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 1


def test_stdlib_datetime_strftime_directives(tmp_path):
    # 946684800 = Saturday 2000-01-01 00:00:00 UTC (day 1 of the year).
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import datetime\n"
        "import str\n\n"
        "def main():\n"
        "    dt: datetime.DateTime = datetime.from_epoch(int64(946684800))\n"
        "    ok: int = 0\n"
        "    if str.eq(datetime.format(dt, \"%Y/%m/%d\"), \"2000/01/01\") == 1:\n"
        "        ok = ok + 1\n"
        "    if str.eq(datetime.format(dt, \"%a %A\"), \"Sat Saturday\") == 1:\n"
        "        ok = ok + 1\n"
        "    if str.eq(datetime.format(dt, \"%b %B\"), \"Jan January\") == 1:\n"
        "        ok = ok + 1\n"
        "    if str.eq(datetime.format(dt, \"%j\"), \"001\") == 1:\n"
        "        ok = ok + 1\n"
        "    if str.eq(datetime.format(dt, \"%y %I %p\"), \"00 12 AM\") == 1:\n"
        "        ok = ok + 1\n"
        "    if str.eq(datetime.format(dt, \"100%%\"), \"100%\") == 1:\n"
        "        ok = ok + 1\n"
        "    if str.eq(datetime.format(dt, \"%s\"), \"946684800\") == 1:\n"
        "        ok = ok + 1\n"
        "    return ok\n",
        encoding="utf-8",
    )
    assert run_jit(compile_file(main_mod), "main") == 7


def test_stdlib_datetime_format_honours_fmt_argument(tmp_path):
    # format() used to ignore `fmt` entirely and always emit ISO-8601.
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import datetime\n"
        "import str\n\n"
        "def main():\n"
        "    dt: datetime.DateTime = datetime.from_epoch(int64(946684800))\n"
        "    only_year: str = datetime.format(dt, \"%Y\")\n"
        "    if str.eq(only_year, \"2000\") == 1:\n"
        "        return 1\n"
        "    return 0\n",
        encoding="utf-8",
    )
    assert run_jit(compile_file(main_mod), "main") == 1


def test_stdlib_datetime_parse_roundtrip(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import datetime\n\n"
        "def main():\n"
        "    dt: datetime.DateTime = datetime.parse(\"2001-02-03 04:05:06\", \"%Y-%m-%d %H:%M:%S\")\n"
        "    if datetime.is_valid(dt) == false:\n"
        "        return 0\n"
        "    if dt.date.year != 2001:\n"
        "        return 0\n"
        "    if dt.date.month != 2:\n"
        "        return 0\n"
        "    if dt.date.day != 3:\n"
        "        return 0\n"
        "    if dt.time.hour != 4:\n"
        "        return 0\n"
        "    if dt.time.minute != 5:\n"
        "        return 0\n"
        "    if dt.time.second != 6:\n"
        "        return 0\n"
        "    if datetime.to_epoch(dt) != int64(981173106):\n"
        "        return 0\n"
        "    return 1\n",
        encoding="utf-8",
    )
    assert run_jit(compile_file(main_mod), "main") == 1


def test_stdlib_datetime_parse_rejects_out_of_range(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import datetime\n\n"
        "def main():\n"
        "    bad: datetime.DateTime = datetime.parse(\"2001-13-40\", \"%Y-%m-%d\")\n"
        "    if datetime.is_valid(bad):\n"
        "        return 0\n"
        "    return 1\n",
        encoding="utf-8",
    )
    assert run_jit(compile_file(main_mod), "main") == 1


def test_stdlib_datetime_micro_participates_in_epoch(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import datetime\n"
        "import str\n\n"
        "def main():\n"
        "    us: int64 = int64(946684800) * int64(1000000) + int64(123456)\n"
        "    dt: datetime.DateTime = datetime.from_epoch_micros(us)\n"
        "    if dt.time.micro != 123456:\n"
        "        return 0\n"
        "    if datetime.to_epoch_micros(dt) != us:\n"
        "        return 0\n"
        "    if datetime.to_epoch(dt) != int64(946684800):\n"
        "        return 0\n"
        "    if datetime.to_epoch_millis(dt) != int64(946684800) * int64(1000) + int64(123):\n"
        "        return 0\n"
        "    if str.eq(datetime.format(dt, \"%f\"), \"123456\") == 0:\n"
        "        return 0\n"
        "    ms: datetime.DateTime = datetime.from_epoch_millis(int64(1500))\n"
        "    if ms.time.micro != 500000:\n"
        "        return 0\n"
        "    return 1\n",
        encoding="utf-8",
    )
    assert run_jit(compile_file(main_mod), "main") == 1


def test_stdlib_datetime_weekday_and_day_of_year(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import datetime\n\n"
        "def main():\n"
        "    epoch: datetime.DateTime = datetime.from_epoch(int64(0))\n"
        "    if datetime.weekday(epoch) != 4:\n"
        "        return 0\n"
        "    leap: datetime.DateTime = datetime.from_epoch(int64(68169600))\n"
        "    if datetime.day_of_year(leap) != 60:\n"
        "        return 0\n"
        "    if datetime.is_leap(1972) != 1:\n"
        "        return 0\n"
        "    if datetime.days_in_month(1972, 2) != 29:\n"
        "        return 0\n"
        "    return 1\n",
        encoding="utf-8",
    )
    assert run_jit(compile_file(main_mod), "main") == 1


def test_stdlib_algo_sort_and_binary_search(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import algo\n\n"
        "def main():\n"
        "    xs: list[int] = [5, 1, 4, 2, 8]\n"
        "    algo.sort_int(xs)\n"
        "    if xs[0] != 1:\n"
        "        return 0\n"
        "    if xs[4] != 8:\n"
        "        return 0\n"
        "    idx: int = algo.binary_search(xs, 4)\n"
        "    if idx != 2:\n"
        "        return 0\n"
        "    rng: list[int] = algo.range(2, 5)\n"
        "    if len(rng) != 3:\n"
        "        return 0\n"
        "    if rng[0] != 2:\n"
        "        return 0\n"
        "    if rng[2] != 4:\n"
        "        return 0\n"
        "    return 1\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 1


def test_stdlib_errors_result(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import errors\n"
        "import str\n\n"
        "def main():\n"
        "    ok: errors.ResultInt = errors.ok_int(42)\n"
        "    if ok.ok:\n"
        "        if ok.value == 42:\n"
        "            bad: errors.ResultInt = errors.err_int(\"fail\")\n"
        "            if bad.ok:\n"
        "                return 0\n"
        "            if str.len(bad.error) > 0:\n"
        "                good: errors.ResultStr = errors.ok_str(\"x\")\n"
        "                if good.ok:\n"
        "                    return 1\n"
        "    return 0\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 1


def test_stdlib_test_assert_success(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import test\n\n"
        "def main():\n"
        "    _: int = test.assert_eq_int(1, 1)\n"
        "    _: int = test.assert_true(true)\n"
        "    _: int = test.assert_false(false)\n"
        "    _: int = test.assert_eq_str(\"a\", \"a\")\n"
        "    return 0\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 0


def test_stdlib_test_assert_failure_exits(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import test\n\n"
        "def main():\n"
        "    _: int = test.assert_eq_int(1, 2)\n"
        "    return 0\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    runner = tmp_path / "run_assert_fail.py"
    runner.write_text(
        "import sys\n"
        "from magic.jit_runner import run_jit\n"
        f"ir_text = {ir_text!r}\n"
        "run_jit(ir_text, 'main')\n",
        encoding="utf-8",
    )
    completed = subprocess.run(
        [sys.executable, str(runner)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 1


def test_stdlib_sys_argv_platform_version(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import sys\n"
        "import str\n\n"
        "def main():\n"
        "    c: int = sys.argc()\n"
        "    args: list[str] = sys.argv()\n"
        "    plat: str = sys.platform()\n"
        "    ver: str = sys.version()\n"
        "    if c >= 0:\n"
        "        if len(args) >= 0:\n"
        "            if str.len(plat) > 0:\n"
        "                if str.len(ver) > 0:\n"
        "                    if str.eq(plat, \"windows\") == 1:\n"
        "                        return 1\n"
        "    return 0\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 1


def test_stdlib_os_cwd_and_pid(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import os\n"
        "import str\n\n"
        "def main():\n"
        "    dir: str = os.cwd()\n"
        "    pid: int = os.get_pid()\n"
        "    if str.len(dir) > 0:\n"
        "        if pid > 0:\n"
        "            return 1\n"
        "    return 0\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 1


def test_stdlib_os_set_env(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import os\n"
        "import str\n\n"
        "def main():\n"
        "    name: str = \"MAGIC_PHASE2_TEST_VAR\"\n"
        "    value: str = \"phase2ok\"\n"
        "    rc: int = os.set_env(name, value)\n"
        "    if rc == 0:\n"
        "        got: str = os.get_env(name)\n"
        "        if str.eq(got, value) == 1:\n"
        "            return 1\n"
        "    return 0\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 1


def test_stdlib_io_buffer(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import io\n"
        "import str\n\n"
        "def main():\n"
        "    buf: io.Buffer = io.open_memory()\n"
        "    _: int = buf.write(\"ab\")\n"
        "    _: int = buf.write(\"cd\")\n"
        "    out: str = buf.getvalue()\n"
        "    if str.eq(out, \"abcd\") == 1:\n"
        "        return 1\n"
        "    return 0\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 1


def test_stdlib_io_write_stderr(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import io\n\n"
        "def main():\n"
        "    rc: int = io.write_stderr(\"magic-stderr-test\\n\")\n"
        "    if rc > 0:\n"
        "        return 1\n"
        "    return 0\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 1


def test_stdlib_list_empty_max_min(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import list\n\n"
        "def main():\n"
        "    xs: list[int] = []\n"
        "    hi: int = list.maximum(xs)\n"
        "    lo: int = list.minimum(xs)\n"
        "    if hi == 0 - 1:\n"
        "        if lo == 0 - 1:\n"
        "            alt: int = list.maximum_or(xs, 99)\n"
        "            if alt == 99:\n"
        "                return 1\n"
        "    return 0\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 1


def test_stdlib_list_extra_int_tools(tmp_path):
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(
        "import list\n\n"
        "def main():\n"
        "    xs: list[int] = [2, 3, 2]\n"
        "    c: int = list.count(xs, 2)\n"
        "    p: int = list.product(xs)\n"
        "    if c != 2:\n"
        "        return 0\n"
        "    if p != 12:\n"
        "        return 0\n"
        "    return 1\n",
        encoding="utf-8",
    )
    ir_text = compile_file(main_mod)
    assert run_jit(ir_text, "main") == 1
