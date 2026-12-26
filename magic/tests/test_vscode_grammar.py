"""Regression guard for the VS Code TextMate grammar."""

from __future__ import annotations

import json
import re
from enum import Enum
from pathlib import Path

from magic.lexer import TOKEN_SPEC
from magic.tokens import TokenKind

ROOT = Path(__file__).resolve().parent.parent
GRAMMAR_PATH = ROOT / "editors" / "vscode" / "syntaxes" / "magic.tmLanguage.json"

# A TOKEN_SPEC entry is a keyword exactly when it matches a bare word followed by
# a word boundary. Deriving this from the pattern instead of an exclusion list
# means new operators need no bookkeeping here while new keywords still get
# checked against the grammar.
_KEYWORD_PATTERN_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\\b")


def _keyword_tokens_from_lexer() -> dict[TokenKind, str]:
    keywords: dict[TokenKind, str] = {}
    for name, pattern in TOKEN_SPEC:
        if name in {"SKIP", "MISMATCH", "STRING"}:
            continue
        match = _KEYWORD_PATTERN_RE.fullmatch(pattern)
        if match is None:
            continue
        keywords[TokenKind[name]] = match.group(1)
    return keywords


def test_every_keyword_kind_is_recognised():
    """The pattern-shape heuristic must not silently drop known keywords."""
    keywords = _keyword_tokens_from_lexer()
    for expected in (
        TokenKind.DEF,
        TokenKind.AND,
        TokenKind.OR,
        TokenKind.NOT,
        TokenKind.BREAK,
        TokenKind.CONTINUE,
        TokenKind.TRUE,
        TokenKind.FALSE,
    ):
        assert expected in keywords, f"{expected.name} not derived from TOKEN_SPEC"


def _collect_match_patterns(node: object, patterns: list[str]) -> None:
    if isinstance(node, dict):
        match = node.get("match")
        if isinstance(match, str):
            patterns.append(match)
        for value in node.values():
            _collect_match_patterns(value, patterns)
    elif isinstance(node, list):
        for item in node:
            _collect_match_patterns(item, patterns)


def _pattern_covers_keyword(pattern: str, word: str) -> bool:
    if re.search(rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])", pattern):
        return True
    return False


def _load_grammar() -> dict:
    return json.loads(GRAMMAR_PATH.read_text(encoding="utf-8"))


def test_tmLanguage_is_valid_json():
    grammar = _load_grammar()
    assert grammar["scopeName"] == "source.magic"
    assert grammar["name"] == "Magic"


def test_tmLanguage_has_no_dead_numbers_repository():
    grammar = _load_grammar()
    assert "numbers" not in grammar.get("repository", {})
    top_patterns = json.dumps(grammar.get("patterns", []))
    assert "#numbers" not in top_patterns


def test_tmLanguage_has_no_greedy_type_annotation_rule():
    grammar = _load_grammar()
    patterns: list[str] = []
    _collect_match_patterns(grammar, patterns)
    assert not any(
        pat.startswith("(->|:)") and "[^\\s\\]:]+" in pat for pat in patterns
    )


def test_keyword_tokens_are_covered_by_grammar_patterns():
    grammar = _load_grammar()
    patterns: list[str] = []
    _collect_match_patterns(grammar, patterns)
    assert patterns, "expected at least one TextMate match pattern"

    keywords = _keyword_tokens_from_lexer()
    missing: list[str] = []
    for kind, word in sorted(keywords.items(), key=lambda item: item[0].name):
        if not any(_pattern_covers_keyword(pattern, word) for pattern in patterns):
            missing.append(f"{kind.name} ({word!r})")

    assert not missing, "tmLanguage patterns missing lexer keywords: " + ", ".join(missing)


def test_keyword_guard_fails_when_lexer_keyword_missing_from_grammar():
    """Prove the coverage check is not a no-op."""
    grammar = _load_grammar()
    patterns: list[str] = []
    _collect_match_patterns(grammar, patterns)
    keywords = _keyword_tokens_from_lexer()
    synthetic = "zzzzzzzzzz_not_a_real_magic_keyword"
    assert not any(_pattern_covers_keyword(pattern, synthetic) for pattern in patterns)
    missing = [
        f"SYNTHETIC ({synthetic!r})",
        *(
            f"{kind.name} ({word!r})"
            for kind, word in keywords.items()
            if not any(_pattern_covers_keyword(pattern, word) for pattern in patterns)
        ),
    ]
    assert missing == [f"SYNTHETIC ({synthetic!r})"]


def test_keyword_tokens_match_tokenkind_enum():
    """Lexer keyword table stays aligned with TokenKind."""
    keywords = _keyword_tokens_from_lexer()
    for kind in keywords:
        assert isinstance(kind, Enum)
        assert kind.name in TokenKind.__members__
