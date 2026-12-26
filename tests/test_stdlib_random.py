"""Tests for stdlib random.magic enhancements."""

from magic.compile import compile_file
from magic.jit_runner import run_jit


def _jit(tmp_path, source: str) -> int:
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    return run_jit(compile_file(main_mod), "main")


def test_random_legacy_and_range(tmp_path):
    source = (
        "import random\n\n"
        "def main():\n"
        "    _: int = random.seed(123)\n"
        "    a: int = random.randint(1, 6)\n"
        "    b: int = random.random_below(10)\n"
        "    c: int = random.random_range(5, 5)\n"
        "    if c != 5:\n"
        "        return 0\n"
        "    if a < 1:\n"
        "        return 0\n"
        "    if a > 6:\n"
        "        return 0\n"
        "    if b < 0:\n"
        "        return 0\n"
        "    if b >= 10:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_random_choice(tmp_path):
    source = (
        "import random\n\n"
        "def main():\n"
        "    _: int = random.seed(7)\n"
        "    xs: list[int] = [10, 20, 30]\n"
        "    picked: int = random.choice(xs)\n"
        "    if picked == 10:\n"
        "        return 1\n"
        "    if picked == 20:\n"
        "        return 1\n"
        "    if picked == 30:\n"
        "        return 1\n"
        "    return 0\n"
    )
    assert _jit(tmp_path, source) == 1


def test_random_default_generator_is_reproducible(tmp_path):
    # The module-level generator is Wichmann-Hill, so reseeding replays the
    # same stream (C rand() gave no such guarantee across platforms).
    source = (
        "import random\n\n"
        "def main():\n"
        "    _: int = random.seed(2024)\n"
        "    a1: int = random.next_int()\n"
        "    a2: int = random.next_int()\n"
        "    _: int = random.seed(2024)\n"
        "    b1: int = random.next_int()\n"
        "    b2: int = random.next_int()\n"
        "    if a1 != b1:\n"
        "        return 0\n"
        "    if a2 != b2:\n"
        "        return 0\n"
        "    if a1 == a2:\n"
        "        return 0\n"
        "    _: int = random.seed_auto()\n"
        "    if random.next_int() < 0:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_random_float_distributions(tmp_path):
    source = (
        "import random\n\n"
        "def main():\n"
        "    _: int = random.seed(11)\n"
        "    ok: int = 0\n"
        "    i: int = 0\n"
        "    while i < 50:\n"
        "        u: float64 = random.random_float()\n"
        "        if u >= float64(0.0):\n"
        "            if u < float64(1.0):\n"
        "                ok = ok + 1\n"
        "        i = i + 1\n"
        "    if ok != 50:\n"
        "        return 0\n"
        "    span: float64 = random.uniform(float64(10.0), float64(20.0))\n"
        "    if span < float64(10.0):\n"
        "        return 0\n"
        "    if span >= float64(20.0):\n"
        "        return 0\n"
        "    n: float64 = random.normal(float64(0.0), float64(1.0))\n"
        "    if n < float64(0.0) - float64(50.0):\n"
        "        return 0\n"
        "    if n > float64(50.0):\n"
        "        return 0\n"
        "    e: float64 = random.exponential(float64(2.0))\n"
        "    if e < float64(0.0):\n"
        "        return 0\n"
        "    if random.exponential(float64(0.0)) != float64(0.0):\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_random_shuffle_is_a_permutation(tmp_path):
    source = (
        "import random\n"
        "import list\n\n"
        "def main():\n"
        "    _: int = random.seed(5)\n"
        "    xs: list[int] = [1, 2, 3, 4, 5, 6, 7, 8]\n"
        "    n: int = random.shuffle(xs)\n"
        "    if n != 8:\n"
        "        return 0\n"
        "    if len(xs) != 8:\n"
        "        return 0\n"
        "    if list.sum(xs) != 36:\n"
        "        return 0\n"
        "    i: int = 1\n"
        "    while i <= 8:\n"
        "        if list.contains(xs, i) != 1:\n"
        "            return 0\n"
        "        i = i + 1\n"
        "    src: list[int] = [1, 2, 3, 4, 5]\n"
        "    copy: list[int] = random.shuffled(src)\n"
        "    if len(copy) != 5:\n"
        "        return 0\n"
        "    if list.sum(copy) != 15:\n"
        "        return 0\n"
        "    if src[0] != 1:\n"
        "        return 0\n"
        "    picked: list[int] = random.sample_below(10, 4)\n"
        "    if len(picked) != 4:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_random_prng_state_shuffle_and_float(tmp_path):
    source = (
        "import random\n"
        "import list\n\n"
        "def main():\n"
        "    st: random.PrngState = random.prng_seed(3)\n"
        "    u: float64 = random.prng_float(st)\n"
        "    if u < float64(0.0):\n"
        "        return 0\n"
        "    if u > float64(1.0):\n"
        "        return 0\n"
        "    xs: list[int] = [1, 2, 3, 4]\n"
        "    if random.shuffle_prng(st, xs) != 4:\n"
        "        return 0\n"
        "    if list.sum(xs) != 10:\n"
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_random_prng_deterministic(tmp_path):
    source = (
        "import random\n\n"
        "def main():\n"
        "    st: random.PrngState = random.prng_seed(99)\n"
        "    n1: int = random.prng_next(st)\n"
        "    n2: int = random.prng_next(st)\n"
        "    r: int = random.random_range_prng(st, 0, 9)\n"
        "    xs: list[int] = [4, 5, 6]\n"
        "    c: int = random.choice_prng(st, xs)\n"
        "    if n1 == n2:\n"
        "        return 0\n"
        "    if r < 0:\n"
        "        return 0\n"
        "    if r > 9:\n"
        "        return 0\n"
        "    if c != 4:\n"
        "        if c != 5:\n"
        "            if c != 6:\n"
        "                return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1
