"""Semantic version parsing and range matching for mago dependency resolution.

Version syntax follows semver 2.0.0: ``MAJOR.MINOR.PATCH`` with an optional
``-prerelease`` and an optional ``+build`` (build metadata is parsed but ignored
for ordering, as semver requires).

Range syntax, in the order the resolver tries to interpret it:

===================  =========================================================
``*`` / ``x`` / ````  any version
``^1.2.3``            ``>=1.2.3, <2.0.0`` (``^0.2.3`` -> ``<0.3.0``, ``^0.0.3`` -> ``<0.0.4``)
``~1.2.3``            ``>=1.2.3, <1.3.0``; ``~1.2`` -> ``<1.3.0``; ``~1`` -> ``<2.0.0``
``>=1.2.3``           comparator; also ``>``, ``<=``, ``<``, ``==``, ``=``, ``!=``
``1.2.3``             exact match
``>=1.0.0, <2.0.0``   comma-separated conjunction of the above
===================  =========================================================

A bare ``1.2.3`` means *exactly* that version, not ``^1.2.3``. This keeps
``mago add foo 1.0.0`` meaning what it says; widen a requirement by writing the
caret explicitly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import total_ordering

from magic.errors import MagicCompileError

_VERSION_RE = re.compile(
    r"""^
    (?P<major>0|[1-9]\d*)
    (?:\.(?P<minor>0|[1-9]\d*))?
    (?:\.(?P<patch>0|[1-9]\d*))?
    (?:-(?P<prerelease>[0-9A-Za-z.-]+))?
    (?:\+(?P<build>[0-9A-Za-z.-]+))?
    $""",
    re.VERBOSE,
)

_ANY_TOKENS = frozenset({"", "*", "x", "X"})
_OPERATORS = ("<=", ">=", "==", "!=", "<", ">", "=")


class MagoVersionError(MagicCompileError):
    """Raised for malformed version strings or ranges."""


@total_ordering
@dataclass(frozen=True)
class Version:
    """A parsed semantic version. Ordering ignores build metadata."""

    major: int
    minor: int
    patch: int
    prerelease: tuple[str | int, ...] = ()
    build: str = ""
    raw: str = ""

    def __str__(self) -> str:
        return self.raw or self.format()

    def format(self) -> str:
        text = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            text += "-" + ".".join(str(part) for part in self.prerelease)
        if self.build:
            text += "+" + self.build
        return text

    @property
    def is_prerelease(self) -> bool:
        return bool(self.prerelease)

    def _core(self) -> tuple[int, int, int]:
        return (self.major, self.minor, self.patch)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._core() == other._core() and self.prerelease == other.prerelease

    def __hash__(self) -> int:
        return hash((self._core(), self.prerelease))

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        if self._core() != other._core():
            return self._core() < other._core()
        return _compare_prerelease(self.prerelease, other.prerelease) < 0


def _split_prerelease(text: str) -> tuple[str | int, ...]:
    parts: list[str | int] = []
    for part in text.split("."):
        if part.isdigit() and (part == "0" or not part.startswith("0")):
            parts.append(int(part))
        else:
            parts.append(part)
    return tuple(parts)


def _compare_prerelease(left: tuple[str | int, ...], right: tuple[str | int, ...]) -> int:
    """Semver prerelease precedence: absent > present; numeric < alphanumeric."""
    if not left and not right:
        return 0
    if not left:
        return 1
    if not right:
        return -1
    for a, b in zip(left, right):
        if a == b:
            continue
        a_num, b_num = isinstance(a, int), isinstance(b, int)
        if a_num and b_num:
            return -1 if a < b else 1  # type: ignore[operator]
        if a_num != b_num:
            return -1 if a_num else 1
        return -1 if str(a) < str(b) else 1
    if len(left) == len(right):
        return 0
    return -1 if len(left) < len(right) else 1


def parse_version(text: str) -> Version:
    """Parse a semantic version string, tolerating omitted minor/patch."""
    raw = text.strip()
    match = _VERSION_RE.match(raw)
    if match is None:
        raise MagoVersionError(f"invalid version {text!r}: expected MAJOR.MINOR.PATCH")
    prerelease = match.group("prerelease")
    return Version(
        major=int(match.group("major")),
        minor=int(match.group("minor") or 0),
        patch=int(match.group("patch") or 0),
        prerelease=_split_prerelease(prerelease) if prerelease else (),
        build=match.group("build") or "",
        raw=raw,
    )


def compare(left: str, right: str) -> int:
    """Return -1, 0 or 1 comparing two version strings by semver precedence."""
    a, b = parse_version(left), parse_version(right)
    if a == b:
        return 0
    return -1 if a < b else 1


def _next_caret_bound(spec: str) -> Version:
    """Upper bound (exclusive) for a caret range: the next non-zero component."""
    base = parse_version(spec)
    if base.major != 0:
        return Version(base.major + 1, 0, 0)
    if base.minor != 0:
        return Version(0, base.minor + 1, 0)
    return Version(0, 0, base.patch + 1)


def _next_tilde_bound(spec: str) -> Version:
    """Upper bound (exclusive) for a tilde range.

    ``~1.2.3`` and ``~1.2`` allow patch-level changes; ``~1`` allows minor-level
    changes, matching npm.
    """
    base = parse_version(spec)
    components = spec.split("+")[0].split("-")[0].split(".")
    if len(components) == 1:
        return Version(base.major + 1, 0, 0)
    return Version(base.major, base.minor + 1, 0)


def _match_clause(clause: str, version: Version) -> bool:
    clause = clause.strip()
    if clause in _ANY_TOKENS:
        return True

    if clause.startswith("^"):
        lower = parse_version(clause[1:])
        return lower <= version < _next_caret_bound(clause[1:])

    if clause.startswith("~"):
        lower = parse_version(clause[1:])
        return lower <= version < _next_tilde_bound(clause[1:])

    for op in _OPERATORS:
        if clause.startswith(op):
            operand = parse_version(clause[len(op) :])
            if op == "<=":
                return version <= operand
            if op == ">=":
                return version >= operand
            if op in ("==", "="):
                return version == operand
            if op == "!=":
                return version != operand
            if op == "<":
                return version < operand
            return version > operand

    return version == parse_version(clause)


def satisfies(spec: str, version: str) -> bool:
    """Return True when ``version`` satisfies the range ``spec``."""
    parsed = parse_version(version)
    clauses = [clause for clause in spec.split(",")]
    if not clauses:
        return True
    return all(_match_clause(clause, parsed) for clause in clauses)


def satisfies_all(specs: list[str], version: str) -> bool:
    """Return True when ``version`` satisfies every range in ``specs``."""
    return all(satisfies(spec, version) for spec in specs)


def max_satisfying(versions: list[str], specs: list[str]) -> str | None:
    """Highest version satisfying every spec, preferring releases over prereleases.

    A prerelease is only selected when no stable version matches, so a stray
    ``2.0.0-rc.1`` in the cache never shadows ``1.9.0`` for ``*``.
    """
    # A cache directory whose suffix is not a version must not break resolution
    # for every other package, so unparseable candidates are skipped rather than
    # raised on. Malformed *specs* still raise, since those are user typos.
    matching = [
        version
        for version in versions
        if is_valid_version(version) and satisfies_all(specs, version)
    ]
    if not matching:
        return None
    stable = [version for version in matching if not parse_version(version).is_prerelease]
    pool = stable or matching
    return max(pool, key=parse_version)


def is_valid_version(text: str) -> bool:
    """Return True when ``text`` parses as a semantic version."""
    try:
        parse_version(text)
    except MagoVersionError:
        return False
    return True
