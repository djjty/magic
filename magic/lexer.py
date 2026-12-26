"""Lexical analysis for Magic source code."""

from __future__ import annotations

import re
from dataclasses import dataclass

from magic.errors import MagicSyntaxError
from magic.tokens import Token, TokenKind

TOKEN_SPEC: list[tuple[str, str]] = [
    ("FLOAT", r"\d[\d_]*\.\d[\d_]*([eE][+-]?\d+)?"),
    # Base prefixes must precede the decimal rule, otherwise `0x1f` lexes as `0`
    # followed by the name `x1f`.
    (
        "NUMBER",
        (
            r"0[xX][0-9a-fA-F][0-9a-fA-F_]*"
            r"|0[bB][01][01_]*"
            r"|0[oO][0-7][0-7_]*"
            r"|\d[\d_]*"
        ),
    ),
    ("DEF", r"def\b"),
    ("RETURN", r"return\b"),
    ("IF", r"if\b"),
    ("ELSE", r"else\b"),
    ("ELIF", r"elif\b"),
    ("WHILE", r"while\b"),
    ("FOR", r"for\b"),
    ("IN", r"in\b"),
    ("PRINT", r"print\b"),
    ("CLASS", r"class\b"),
    ("FN", r"fn\b"),
    ("SPAWN", r"spawn\b"),
    ("PAR", r"par\b"),
    ("PARALLEL", r"parallel\b"),
    ("ASYNC", r"async\b"),
    ("AWAIT", r"await\b"),
    ("TYPE", r"type\b"),
    ("PASS", r"pass\b"),
    ("IMPORT", r"import\b"),
    ("FROM", r"from\b"),
    ("AS", r"as\b"),
    ("RANGE", r"range\b"),
    ("TRUE", r"true\b"),
    ("FALSE", r"false\b"),
    ("TRY", r"try\b"),
    ("EXCEPT", r"except\b"),
    ("FINALLY", r"finally\b"),
    ("RAISE", r"raise\b"),
    ("LET", r"let\b"),
    ("CONST", r"const\b"),
    ("STATIC", r"static\b"),
    ("PRIVATE", r"private\b"),
    ("ENUM", r"enum\b"),
    ("MATCH", r"match\b"),
    ("CASE", r"case\b"),
    ("TRAIT", r"trait\b"),
    ("IMPL", r"impl\b"),
    ("DYN", r"dyn\b"),
    ("EXTERN", r"extern\b"),
    ("UNSAFE", r"unsafe\b"),
    ("MACRO", r"macro\b"),
    ("SUPER", r"super\b"),
    ("REF", r"ref\b"),
    ("MUT", r"mut\b"),
    ("AND", r"and\b"),
    ("OR", r"or\b"),
    ("NOT", r"not\b"),
    ("BREAK", r"break\b"),
    ("CONTINUE", r"continue\b"),
    ("NAME", r"[a-zA-Z_]\w*"),
    # Operator alternation is ordered longest-first: every multi-character
    # operator must precede each of its own prefixes or the prefix wins.
    ("DOUBLESTAR_ASSIGN", r"\*\*="),
    ("DOUBLESLASH_ASSIGN", r"//="),
    ("LSHIFT_ASSIGN", r"<<="),
    ("RSHIFT_ASSIGN", r">>="),
    ("PLUS_ASSIGN", r"\+="),
    ("MINUS_ASSIGN", r"-="),
    ("STAR_ASSIGN", r"\*="),
    ("SLASH_ASSIGN", r"/="),
    ("PERCENT_ASSIGN", r"%="),
    ("AMP_ASSIGN", r"&="),
    ("PIPE_ASSIGN", r"\|="),
    ("CARET_ASSIGN", r"\^="),
    ("DOUBLESTAR", r"\*\*"),
    ("DOUBLESLASH", r"//"),
    ("LSHIFT", r"<<"),
    ("RSHIFT", r">>"),
    ("LE", r"<="),
    ("GE", r">="),
    ("EQ", r"=="),
    ("NE", r"!="),
    ("BANG", r"!"),
    ("QUESTION", r"\?"),
    ("LT", r"<"),
    ("GT", r">"),
    ("FAT_ARROW", r"=>"),
    ("ARROW", r"->"),
    ("PLUS", r"\+"),
    ("MINUS", r"-"),
    ("STAR", r"\*"),
    ("SLASH", r"/"),
    ("PERCENT", r"%"),
    ("AMP", r"&"),
    ("PIPE", r"\|"),
    ("CARET", r"\^"),
    ("TILDE", r"~"),
    ("ASSIGN", r"="),
    ("COLON", r":"),
    ("DOT", r"\."),
    ("LPAREN", r"\("),
    ("RPAREN", r"\)"),
    ("LBRACKET", r"\["),
    ("RBRACKET", r"\]"),
    ("COMMA", r","),
    ("SKIP", r"[ \t]+"),
    ("MISMATCH", r"."),
]

KIND_BY_NAME: dict[str, TokenKind] = {
    "NUMBER": TokenKind.NUMBER,
    "FLOAT": TokenKind.FLOAT,
    "TRUE": TokenKind.TRUE,
    "FALSE": TokenKind.FALSE,
    "STRING": TokenKind.STRING,
    "DEF": TokenKind.DEF,
    "RETURN": TokenKind.RETURN,
    "IF": TokenKind.IF,
    "ELSE": TokenKind.ELSE,
    "ELIF": TokenKind.ELIF,
    "WHILE": TokenKind.WHILE,
    "FOR": TokenKind.FOR,
    "IN": TokenKind.IN,
    "PRINT": TokenKind.PRINT,
    "CLASS": TokenKind.CLASS,
    "FN": TokenKind.FN,
    "SPAWN": TokenKind.SPAWN,
    "PAR": TokenKind.PAR,
    "PARALLEL": TokenKind.PARALLEL,
    "ASYNC": TokenKind.ASYNC,
    "AWAIT": TokenKind.AWAIT,
    "TYPE": TokenKind.TYPE,
    "PASS": TokenKind.PASS,
    "IMPORT": TokenKind.IMPORT,
    "FROM": TokenKind.FROM,
    "AS": TokenKind.AS,
    "RANGE": TokenKind.RANGE,
    "TRY": TokenKind.TRY,
    "EXCEPT": TokenKind.EXCEPT,
    "FINALLY": TokenKind.FINALLY,
    "RAISE": TokenKind.RAISE,
    "LET": TokenKind.LET,
    "CONST": TokenKind.CONST,
    "STATIC": TokenKind.STATIC,
    "PRIVATE": TokenKind.PRIVATE,
    "ENUM": TokenKind.ENUM,
    "MATCH": TokenKind.MATCH,
    "CASE": TokenKind.CASE,
    "TRAIT": TokenKind.TRAIT,
    "IMPL": TokenKind.IMPL,
    "DYN": TokenKind.DYN,
    "EXTERN": TokenKind.EXTERN,
    "UNSAFE": TokenKind.UNSAFE,
    "MACRO": TokenKind.MACRO,
    "SUPER": TokenKind.SUPER,
    "REF": TokenKind.REF,
    "MUT": TokenKind.MUT,
    "AND": TokenKind.AND,
    "OR": TokenKind.OR,
    "NOT": TokenKind.NOT,
    "BREAK": TokenKind.BREAK,
    "CONTINUE": TokenKind.CONTINUE,
    "NAME": TokenKind.NAME,
    "DOUBLESTAR_ASSIGN": TokenKind.DOUBLESTAR_ASSIGN,
    "DOUBLESLASH_ASSIGN": TokenKind.DOUBLESLASH_ASSIGN,
    "LSHIFT_ASSIGN": TokenKind.LSHIFT_ASSIGN,
    "RSHIFT_ASSIGN": TokenKind.RSHIFT_ASSIGN,
    "PLUS_ASSIGN": TokenKind.PLUS_ASSIGN,
    "MINUS_ASSIGN": TokenKind.MINUS_ASSIGN,
    "STAR_ASSIGN": TokenKind.STAR_ASSIGN,
    "SLASH_ASSIGN": TokenKind.SLASH_ASSIGN,
    "PERCENT_ASSIGN": TokenKind.PERCENT_ASSIGN,
    "AMP_ASSIGN": TokenKind.AMP_ASSIGN,
    "PIPE_ASSIGN": TokenKind.PIPE_ASSIGN,
    "CARET_ASSIGN": TokenKind.CARET_ASSIGN,
    "DOUBLESTAR": TokenKind.DOUBLESTAR,
    "DOUBLESLASH": TokenKind.DOUBLESLASH,
    "LSHIFT": TokenKind.LSHIFT,
    "RSHIFT": TokenKind.RSHIFT,
    "LE": TokenKind.LE,
    "GE": TokenKind.GE,
    "EQ": TokenKind.EQ,
    "NE": TokenKind.NE,
    "BANG": TokenKind.BANG,
    "QUESTION": TokenKind.QUESTION,
    "LT": TokenKind.LT,
    "GT": TokenKind.GT,
    "FAT_ARROW": TokenKind.FAT_ARROW,
    "ARROW": TokenKind.ARROW,
    "PLUS": TokenKind.PLUS,
    "MINUS": TokenKind.MINUS,
    "STAR": TokenKind.STAR,
    "SLASH": TokenKind.SLASH,
    "PERCENT": TokenKind.PERCENT,
    "AMP": TokenKind.AMP,
    "PIPE": TokenKind.PIPE,
    "CARET": TokenKind.CARET,
    "TILDE": TokenKind.TILDE,
    "ASSIGN": TokenKind.ASSIGN,
    "COLON": TokenKind.COLON,
    "DOT": TokenKind.DOT,
    "LPAREN": TokenKind.LPAREN,
    "RPAREN": TokenKind.RPAREN,
    "LBRACKET": TokenKind.LBRACKET,
    "RBRACKET": TokenKind.RBRACKET,
    "COMMA": TokenKind.COMMA,
}

_LINE_TOKEN_RE = re.compile(
    "|".join(f"(?P<{name}>{pattern})" for name, pattern in TOKEN_SPEC)
)

_ESCAPE_MAP = {
    "n": "\n",
    "t": "\t",
    "\\": "\\",
    '"': '"',
    "'": "'",
}


TRIPLE_DELIMITERS = ('"""', "'''")

_NUMBER_BASES = {"x": 16, "X": 16, "b": 2, "B": 2, "o": 8, "O": 8}


def decode_escapes(text: str, line: int, col: int) -> str:
    """Decode escape sequences in already-unquoted string body text."""
    result: list[str] = []
    index = 0
    while index < len(text):
        ch = text[index]
        if ch == "\\":
            index += 1
            if index >= len(text):
                raise MagicSyntaxError("unterminated escape in string", line=line, col=col)
            esc = text[index]
            if esc not in _ESCAPE_MAP:
                raise MagicSyntaxError(f"unsupported escape sequence: \\{esc}", line=line, col=col)
            result.append(_ESCAPE_MAP[esc])
        else:
            result.append(ch)
        index += 1
    return "".join(result)


def _normalize_number(raw: str, line: int, col: int) -> str:
    """Strip digit separators and decode base prefixes to a decimal string."""
    cleaned = raw.replace("_", "")
    if len(cleaned) > 2 and cleaned[0] == "0" and cleaned[1] in _NUMBER_BASES:
        try:
            return str(int(cleaned[2:], _NUMBER_BASES[cleaned[1]]))
        except ValueError as exc:  # pragma: no cover - regex already constrains digits
            raise MagicSyntaxError(f"invalid numeric literal {raw!r}", line=line, col=col) from exc
    return str(int(cleaned))


@dataclass(frozen=True)
class _StringPrefix:
    length: int
    raw: bool
    formatted: bool


def _string_prefix_at(content: str, pos: int) -> _StringPrefix | None:
    """Classify a string literal opening at ``content[pos]``, prefix included."""
    marker = ""
    index = pos
    while index < len(content) and content[index] in "rRfF" and index - pos < 2:
        marker += content[index].lower()
        index += 1
    if index >= len(content) or content[index] not in "\"'":
        return None
    if len(set(marker)) != len(marker):
        return None
    return _StringPrefix(length=index - pos, raw="r" in marker, formatted="f" in marker)


def _scan_string_body(
    content: str, pos: int, line_no: int, col: int, *, raw: bool
) -> tuple[str, int]:
    """Return the undecoded body of the string opening at ``content[pos]``.

    ``pos`` points at the opening quote (prefix letters already consumed). The
    returned index is one past the closing delimiter.
    """
    delimiter = content[pos : pos + 3]
    if delimiter not in TRIPLE_DELIMITERS:
        delimiter = content[pos]
    index = pos + len(delimiter)
    single_line = len(delimiter) == 1
    while index < len(content):
        ch = content[index]
        if ch == "\\" and not raw:
            index += 2
            continue
        if single_line and ch == "\n":
            break
        if content.startswith(delimiter, index):
            return content[pos + len(delimiter) : index], index + len(delimiter)
        index += 1
    raise MagicSyntaxError("unterminated string literal", line=line_no, col=col)


def _scan_string(content: str, pos: int, line_no: int, col: int) -> tuple[str, str, int]:
    """Scan a string literal starting at content[pos]."""
    body, end = _scan_string_body(content, pos, line_no, col, raw=False)
    return content[pos:end], decode_escapes(body, line_no, col), end


def _open_triple_delimiter(text: str) -> str | None:
    """Return the triple-quote delimiter left unterminated at the end of ``text``.

    Used to decide whether a physical line continues into the next one. Complete
    strings and comments are skipped so that a ``#`` or a one-line ``"..."``
    cannot be mistaken for an opening delimiter.
    """
    index = 0
    while index < len(text):
        ch = text[index]
        if ch == "#":
            newline = text.find("\n", index)
            if newline == -1:
                return None
            index = newline + 1
            continue
        if ch in "\"'":
            delimiter = text[index : index + 3]
            if delimiter in TRIPLE_DELIMITERS:
                end = text.find(delimiter, index + 3)
                if end == -1:
                    return delimiter
                index = end + 3
                continue
            cursor = index + 1
            while cursor < len(text) and text[cursor] not in (ch, "\n"):
                cursor += 2 if text[cursor] == "\\" else 1
            if cursor >= len(text) or text[cursor] == "\n":
                # Unterminated single-line string: let the tokenizer report it.
                return None
            index = cursor + 1
            continue
        index += 1
    return None


@dataclass(frozen=True)
class _LogicalLine:
    line: int
    text: str
    physical_lines: int


def _logical_lines(lines: list[str]) -> list[_LogicalLine]:
    """Group physical lines, joining those continued inside a triple-quoted string."""
    result: list[_LogicalLine] = []
    index = 0
    while index < len(lines):
        start = index
        text = lines[index]
        index += 1
        while _open_triple_delimiter(text) is not None:
            if index >= len(lines):
                raise MagicSyntaxError(
                    "unterminated string literal", line=start + 1, col=1
                )
            text = f"{text}\n{lines[index]}"
            index += 1
        result.append(
            _LogicalLine(line=start + 1, text=text, physical_lines=index - start)
        )
    return result


def _last_line_width(logical: _LogicalLine) -> int:
    return len(logical.text.rsplit("\n", 1)[-1])


def _measure_indent(line: str) -> tuple[int, str]:
    """Return leading whitespace width and the stripped line content."""
    index = 0
    while index < len(line) and line[index] in " \t":
        if line[index] == "\t":
            raise MagicSyntaxError("tabs are not allowed for indentation", line=1, col=index + 1)
        index += 1
    return index, line[index:]


def _tokenize_line(content: str, line_no: int, col_offset: int) -> list[Token]:
    tokens: list[Token] = []
    col = col_offset
    pos = 0
    if content.startswith("#["):
        tokens.append(Token(TokenKind.ATTRIBUTE_START, "#[", line_no, col))
        col += 2
        pos = 2
    while pos < len(content):
        prefix = _string_prefix_at(content, pos)
        if prefix is not None:
            quote_pos = pos + prefix.length
            body, end_pos = _scan_string_body(
                content, quote_pos, line_no, col, raw=prefix.raw
            )
            if prefix.formatted:
                # The body stays undecoded so the parser can split `{expr}` holes
                # before escape processing touches the literal segments.
                tokens.append(Token(TokenKind.FSTRING, body, line_no, col))
            else:
                decoded = body if prefix.raw else decode_escapes(body, line_no, col)
                tokens.append(Token(TokenKind.STRING, decoded, line_no, col))
            col += end_pos - pos
            pos = end_pos
            continue

        match = _LINE_TOKEN_RE.match(content, pos)
        if match is None:
            raise MagicSyntaxError(
                f"unexpected character {content[pos]!r}",
                line=line_no,
                col=col,
            )
        kind_name = match.lastgroup
        assert kind_name is not None
        raw = match.group()
        pos = match.end()

        if kind_name == "SKIP":
            col += len(raw)
            continue
        if kind_name == "MISMATCH":
            raise MagicSyntaxError(
                f"unexpected character {raw!r}",
                line=line_no,
                col=col,
            )

        if kind_name == "NUMBER":
            value = _normalize_number(raw, line_no, col)
        elif kind_name == "FLOAT":
            value = raw.replace("_", "")
        else:
            value = raw
        tokens.append(Token(KIND_BY_NAME[kind_name], value, line_no, col))
        col += len(raw)
    return tokens


def lex(source: str) -> list[Token]:
    """Tokenize Magic source into a list of tokens with INDENT/DEDENT handling."""
    tokens: list[Token] = []
    indent_stack = [0]
    lines = source.splitlines()
    if source and source.endswith("\n"):
        lines.append("")

    last_line = 1
    for logical in _logical_lines(lines):
        line_no = logical.line
        last_line = line_no + logical.physical_lines - 1
        indent, content = _measure_indent(logical.text)

        if not content or (content.startswith("#") and not content.startswith("#[")):
            continue

        current_indent = indent_stack[-1]
        if indent > current_indent:
            indent_stack.append(indent)
            tokens.append(Token(TokenKind.INDENT, "", line_no, 1))
        elif indent < current_indent:
            while len(indent_stack) > 1 and indent < indent_stack[-1]:
                indent_stack.pop()
                tokens.append(Token(TokenKind.DEDENT, "", line_no, 1))
            if indent != indent_stack[-1]:
                raise MagicSyntaxError("inconsistent indentation", line=line_no, col=1)

        tokens.extend(_tokenize_line(content, line_no, indent + 1))
        tokens.append(Token(TokenKind.NEWLINE, "\n", last_line, _last_line_width(logical) + 1))

    while len(indent_stack) > 1:
        indent_stack.pop()
        tokens.append(Token(TokenKind.DEDENT, "", last_line, 1))

    tokens.append(Token(TokenKind.EOF, "", last_line, 1))
    return tokens


@dataclass(frozen=True)
class Trivia:
    """Preserved comment or blank-line text for formatter tooling."""

    kind: str
    text: str
    line: int
    col: int
    end_line: int
    end_col: int


@dataclass(frozen=True)
class LexResult:
    tokens: list[Token]
    trivia: list[Trivia]


def lex_with_trivia(source: str) -> LexResult:
    """Tokenize Magic source and preserve comments/blank lines alongside tokens."""
    tokens: list[Token] = []
    trivia: list[Trivia] = []
    indent_stack = [0]
    lines = source.splitlines()
    if source and source.endswith("\n"):
        lines.append("")

    last_line = 1
    for logical in _logical_lines(lines):
        line_no = logical.line
        last_line = line_no + logical.physical_lines - 1
        line = logical.text
        indent, content = _measure_indent(line)

        if not content:
            trivia.append(
                Trivia(
                    kind="blank_line",
                    text=line,
                    line=line_no,
                    col=1,
                    end_line=line_no,
                    end_col=len(line) + 1,
                )
            )
            continue

        if content.startswith("#") and not content.startswith("#["):
            trivia.append(
                Trivia(
                    kind="comment",
                    text=content,
                    line=line_no,
                    col=indent + 1,
                    end_line=line_no,
                    end_col=len(line) + 1,
                )
            )
            continue

        current_indent = indent_stack[-1]
        if indent > current_indent:
            indent_stack.append(indent)
            tokens.append(Token(TokenKind.INDENT, "", line_no, 1))
        elif indent < current_indent:
            while len(indent_stack) > 1 and indent < indent_stack[-1]:
                indent_stack.pop()
                tokens.append(Token(TokenKind.DEDENT, "", line_no, 1))
            if indent != indent_stack[-1]:
                raise MagicSyntaxError("inconsistent indentation", line=line_no, col=1)

        tokens.extend(_tokenize_line(content, line_no, indent + 1))
        tokens.append(Token(TokenKind.NEWLINE, "\n", last_line, _last_line_width(logical) + 1))

    while len(indent_stack) > 1:
        indent_stack.pop()
        tokens.append(Token(TokenKind.DEDENT, "", last_line, 1))

    tokens.append(Token(TokenKind.EOF, "", last_line, 1))
    return LexResult(tokens=tokens, trivia=trivia)
