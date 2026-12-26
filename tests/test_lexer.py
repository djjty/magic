"""Tests for the Magic lexer."""

from magic.lexer import lex
from magic.tokens import TokenKind


def _kinds(source: str) -> list[TokenKind]:
    return [token.kind for token in lex(source)]


def test_comma_in_param_list():
    tokens = lex("def f(x, y):\n    return x\n")
    name_and_comma = [
        (token.kind, token.value)
        for token in tokens
        if token.kind in {TokenKind.NAME, TokenKind.COMMA, TokenKind.LPAREN, TokenKind.RPAREN}
    ]
    assert (TokenKind.LPAREN, "(") in name_and_comma
    assert (TokenKind.NAME, "x") in name_and_comma
    assert (TokenKind.COMMA, ",") in name_and_comma
    assert (TokenKind.NAME, "y") in name_and_comma
    assert (TokenKind.RPAREN, ")") in name_and_comma


def test_indent_and_dedent():
    tokens = _kinds(
        "def f():\n"
        "    a = 1\n"
        "    return a\n"
    )
    assert TokenKind.INDENT in tokens
    assert TokenKind.DEDENT in tokens
    indent_index = tokens.index(TokenKind.INDENT)
    dedent_index = tokens.index(TokenKind.DEDENT)
    assert indent_index < dedent_index


def test_token_line_and_col():
    tokens = lex("def f():\n    return 1\n")
    def_token = next(token for token in tokens if token.kind == TokenKind.DEF)
    return_token = next(token for token in tokens if token.kind == TokenKind.RETURN)
    assert def_token.line == 1
    assert def_token.col == 1
    assert return_token.line == 2
    assert return_token.col == 5
