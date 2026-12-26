"""Tests for stdlib timezone.magic."""

from magic.compile import compile_file
from magic.jit_runner import run_jit


def _jit(tmp_path, source: str) -> int:
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    return run_jit(compile_file(main_mod), "main")


def test_timezone_utc_roundtrip(tmp_path):
    source = (
        "import datetime\n"
        "import timezone\n\n"
        "def main():\n"
        "    tz: timezone.TimeZone = timezone.utc()\n"
        "    if tz.offset_minutes != 0:\n"
        "        return 0\n"
        "    d: datetime.Date = datetime.Date(2020, 1, 1)\n"
        "    t: datetime.Time = datetime.Time(12, 0, 0, 0)\n"
        "    dt: datetime.DateTime = datetime.DateTime(d, t)\n"
        "    as_utc: datetime.DateTime = timezone.to_utc(dt, tz)\n"
        "    back: datetime.DateTime = timezone.from_utc(as_utc, tz)\n"
        "    diff: int64 = datetime.diff_seconds(dt, back)\n"
        "    if diff != int64(0):\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_timezone_fixed_offset(tmp_path):
    source = (
        "import datetime\n"
        "import timezone\n\n"
        "def main():\n"
        "    tz: timezone.TimeZone = timezone.fixed(120)\n"
        "    if tz.offset_minutes != 120:\n"
        "        return 0\n"
        "    utc_dt: datetime.DateTime = datetime.from_epoch(int64(0))\n"
        "    local_dt: datetime.DateTime = timezone.from_utc(utc_dt, tz)\n"
        "    back: datetime.DateTime = timezone.to_utc(local_dt, tz)\n"
        "    diff: int64 = datetime.diff_seconds(utc_dt, back)\n"
        "    if diff != int64(0):\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_timezone_local_offset(tmp_path):
    source = (
        "import timezone\n\n"
        "def main():\n"
        "    tz: timezone.TimeZone = timezone.local()\n"
        "    off: int = tz.offset_minutes\n"
        "    if off < -12 * 60:\n"
        "        return 0\n"
        "    if off > 14 * 60:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1
