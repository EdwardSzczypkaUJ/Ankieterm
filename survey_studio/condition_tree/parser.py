"""Recursive-descent SQL parser based on the user's supplied implementation."""

from __future__ import annotations

from typing import Any

from .ast import And, Between, Compare, InList, IsNotNull, IsNull, Like, Node, Not, Or
from .tokenizer import Token


class SqlParseError(ValueError):
    pass


class SqlParser:
    """Parse parentheses, AND/OR/NOT and common SQL predicates."""

    def __init__(self, tokens: list[Token]):
        self.tokens = tokens
        self.index = 0

    def _peek(self) -> Token | None:
        return self.tokens[self.index] if self.index < len(self.tokens) else None

    def _match(self, kind: str, value: str | None = None) -> Token | None:
        token = self._peek()
        if token is None or token.kind != kind:
            return None
        if value is not None and token.value.upper() != value.upper():
            return None
        self.index += 1
        return token

    def _expect(self, kind: str, value: str | None = None) -> Token:
        token = self._match(kind, value)
        if token is None:
            current = self._peek()
            wanted = f"{kind} {value}" if value else kind
            got = "EOF" if current is None else f"{current.kind}:{current.value}"
            raise SqlParseError(f"Expected {wanted}, got {got}.")
        return token

    def parse(self) -> Node:
        if not self.tokens:
            raise SqlParseError("The SQL condition is empty.")
        node = self._or_expression()
        if self._peek() is not None:
            token = self._peek()
            raise SqlParseError(f"Unexpected token at position {token.position}: {token.value!r}")
        return node

    def _or_expression(self) -> Node:
        children = [self._and_expression()]
        while self._match("KW", "OR"):
            children.append(self._and_expression())
        return children[0] if len(children) == 1 else Or(children)

    def _and_expression(self) -> Node:
        children = [self._unary()]
        while self._match("KW", "AND"):
            children.append(self._unary())
        return children[0] if len(children) == 1 else And(children)

    def _unary(self) -> Node:
        if self._match("KW", "NOT"):
            return Not(self._unary())
        return self._primary()

    def _primary(self) -> Node:
        if self._match("LPAREN"):
            node = self._or_expression()
            self._expect("RPAREN")
            return node
        return self._predicate()

    @staticmethod
    def _unquote_identifier(token: Token) -> str:
        raw = token.value
        if token.kind == "BACKTICK_ID":
            return raw[1:-1].replace("``", "`")
        if token.kind == "DOUBLE_ID":
            return raw[1:-1].replace('""', '"')
        if token.kind == "BRACKET_ID":
            return raw[1:-1].replace("]]", "]")
        return raw

    def _field(self) -> str:
        token = self._peek()
        if token is None or token.kind not in {"ID", "BACKTICK_ID", "DOUBLE_ID", "BRACKET_ID"}:
            got = "EOF" if token is None else f"{token.kind}:{token.value}"
            raise SqlParseError(f"Expected a column name, got {got}.")
        parts = [self._unquote_identifier(self._expect(token.kind))]
        while self._match("DOT"):
            next_token = self._peek()
            if next_token is None or next_token.kind not in {"ID", "BACKTICK_ID", "DOUBLE_ID", "BRACKET_ID"}:
                raise SqlParseError("Expected an identifier after '.'.")
            parts.append(self._unquote_identifier(self._expect(next_token.kind)))
        # A qualifier such as data.age is not part of the DataFrame column name.
        return parts[-1]

    def _value(self) -> Any:
        token = self._peek()
        if token is None:
            raise SqlParseError("Expected a value, got EOF.")
        if token.kind == "NUMBER":
            raw = self._expect("NUMBER").value
            try:
                return float(raw) if any(char in raw.lower() for char in (".", "e")) else int(raw)
            except ValueError as exc:
                raise SqlParseError(f"Invalid number: {raw}") from exc
        if token.kind == "STRING":
            raw = self._expect("STRING").value
            return raw[1:-1].replace("''", "'")
        if token.kind == "KW" and token.value in {"TRUE", "FALSE"}:
            self._expect("KW", token.value)
            return token.value == "TRUE"
        if token.kind == "KW" and token.value == "NULL":
            self._expect("KW", "NULL")
            return None
        if token.kind in {"ID", "BACKTICK_ID", "DOUBLE_ID", "BRACKET_ID"}:
            # The original package deliberately allows unquoted categorical values.
            return self._field()
        raise SqlParseError(f"Expected a literal value, got {token.kind}:{token.value}.")

    def _predicate(self) -> Node:
        field = self._field()

        if self._match("KW", "IS"):
            negated = bool(self._match("KW", "NOT"))
            self._expect("KW", "NULL")
            return IsNotNull(field) if negated else IsNull(field)

        negated = bool(self._match("KW", "NOT"))

        if self._match("KW", "BETWEEN"):
            low = self._value()
            self._expect("KW", "AND")
            high = self._value()
            node: Node = Between(field, low, high)
            return Not(node) if negated else node

        if self._match("KW", "IN"):
            self._expect("LPAREN")
            values: list[Any] = []
            if not self._match("RPAREN"):
                values.append(self._value())
                while self._match("COMMA"):
                    values.append(self._value())
                self._expect("RPAREN")
            if not values:
                raise SqlParseError("IN requires at least one value.")
            node = InList(field, values)
            return Not(node) if negated else node

        if self._match("KW", "LIKE"):
            pattern = self._value()
            node = Like(field, str(pattern or ""))
            return Not(node) if negated else node

        if negated:
            raise SqlParseError("NOT is supported before BETWEEN, IN and LIKE, or before a parenthesized condition.")

        operator = self._expect("OP").value
        value = self._value()
        if value is None and operator in {"=", "=="}:
            return IsNull(field)
        if value is None and operator in {"!=", "<>"}:
            return IsNotNull(field)
        return Compare(field, "=" if operator == "==" else operator, value)


__all__ = ["SqlParseError", "SqlParser"]
