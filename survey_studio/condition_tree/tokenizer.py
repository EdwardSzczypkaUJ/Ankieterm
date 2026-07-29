"""Tokenizer for the SQL WHERE subset supplied with the rich tree package."""

from __future__ import annotations

import re
from dataclasses import dataclass


class SqlTokenError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Token:
    kind: str
    value: str
    position: int


class SqlTokenizer:
    """Tokenize a portable SQL predicate subset.

    It keeps the original package's grammar and additionally accepts quoted
    SQLite identifiers, signed/scientific numbers and qualified field names.
    """

    _spec = [
        ("SPACE", r"[ \t\r\n]+"),
        ("LPAREN", r"\("),
        ("RPAREN", r"\)"),
        ("COMMA", r","),
        ("DOT", r"\."),
        ("OP", r"<=|>=|<>|!=|==|=|<|>"),
        ("BACKTICK_ID", r"`(?:[^`]|``)+`"),
        ("DOUBLE_ID", r'"(?:[^"]|"")+"'),
        ("BRACKET_ID", r"\[(?:[^\]]|\]\])+\]"),
        ("STRING", r"'(?:[^']|'')*'"),
        ("NUMBER", r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"),
        (
            "KW",
            r"\b(?:AND|OR|NOT|BETWEEN|IN|LIKE|IS|NULL|TRUE|FALSE)\b",
        ),
        ("ID", r"[^\W\d][\w$]*"),
    ]
    _master = re.compile("|".join(f"(?P<{kind}>{pattern})" for kind, pattern in _spec), re.IGNORECASE)

    def tokenize(self, sql: str) -> list[Token]:
        text = str(sql or "")
        output: list[Token] = []
        position = 0
        while position < len(text):
            match = self._master.match(text, position)
            if not match:
                fragment = text[position : position + 80]
                raise SqlTokenError(f"Unexpected token near position {position}: {fragment!r}")
            kind = str(match.lastgroup or "")
            raw = match.group()
            start = position
            position = match.end()
            if kind == "SPACE":
                continue
            output.append(Token(kind, raw.upper() if kind == "KW" else raw, start))
        return output


__all__ = ["SqlTokenError", "SqlTokenizer", "Token"]
