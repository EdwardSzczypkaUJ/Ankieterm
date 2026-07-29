"""Bidirectional conversion between the canonical filter tree and SQL.

The codec deliberately supports the same operator set as :class:`FilterEngine`.
It accepts a safe, useful subset of SQL WHERE expressions and preserves nested
AND/OR groups.  Full SELECT statements are accepted; only their WHERE clause is
translated into a filter tree.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from .domain import FilterCondition, FilterGroup, FilterOperator


class FilterSqlError(ValueError):
    """Raised when a filter cannot be represented by the supported SQL subset."""


class UnsupportedSqlError(FilterSqlError):
    """Raised for syntactically valid but unsupported SQL filter expressions."""


# ---------------------------------------------------------------------------
# SQL generation
# ---------------------------------------------------------------------------


def quote_identifier(value: str) -> str:
    """Quote one SQLite identifier without interpreting dots as qualifiers."""

    name = str(value or "")
    if not name:
        raise FilterSqlError("Column name cannot be empty.")
    return f'"{name.replace(chr(34), chr(34) * 2)}"'


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def sql_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if _is_number(value):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return "NULL"
        return str(value)
    if isinstance(value, (date, datetime)):
        value = value.isoformat()
    text = str(value)
    return "'" + text.replace("'", "''") + "'"


def _as_values(value: Any) -> list[Any]:
    if isinstance(value, (list, tuple, set)):
        return list(value)
    if value is None:
        return []
    if isinstance(value, str):
        # CSV/newline entry is the UI fallback for high-cardinality columns.
        return [part.strip() for part in re.split(r"[,\n]", value) if part.strip()]
    return [value]


def _escape_like(value: Any) -> str:
    text = str(value or "")
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def condition_to_sql(condition: FilterCondition | dict[str, Any]) -> str:
    condition = condition if isinstance(condition, FilterCondition) else FilterCondition.model_validate(condition)
    column = quote_identifier(condition.column)
    operator = str(condition.operator)
    value = condition.value

    if operator == FilterOperator.IS_NULL.value:
        return f"{column} IS NULL"
    if operator == FilterOperator.NOT_NULL.value:
        return f"{column} IS NOT NULL"

    if operator in {FilterOperator.IN.value, FilterOperator.NOT_IN.value}:
        values = _as_values(value)
        if not values:
            raise FilterSqlError(f"Operator {operator} requires at least one value.")
        keyword = "NOT IN" if operator == FilterOperator.NOT_IN.value else "IN"
        return f"{column} {keyword} ({', '.join(sql_literal(item) for item in values)})"

    if operator in {FilterOperator.BETWEEN.value, FilterOperator.NOT_BETWEEN.value}:
        if value is None or condition.value_to is None:
            raise FilterSqlError("BETWEEN requires both boundary values.")
        not_kw = "NOT " if operator == FilterOperator.NOT_BETWEEN.value else ""
        return f"{column} {not_kw}BETWEEN {sql_literal(value)} AND {sql_literal(condition.value_to)}"

    comparison = {
        FilterOperator.EQ.value: "=",
        FilterOperator.NE.value: "!=",
        FilterOperator.GT.value: ">",
        FilterOperator.GTE.value: ">=",
        FilterOperator.LT.value: "<",
        FilterOperator.LTE.value: "<=",
    }
    if operator in comparison:
        if value is None:
            if operator == FilterOperator.EQ.value:
                return f"{column} IS NULL"
            if operator == FilterOperator.NE.value:
                return f"{column} IS NOT NULL"
            raise FilterSqlError(f"Operator {operator} cannot compare against NULL.")
        return f"{column} {comparison[operator]} {sql_literal(value)}"

    text_ops = {
        FilterOperator.CONTAINS.value,
        FilterOperator.NOT_CONTAINS.value,
        FilterOperator.STARTS_WITH.value,
        FilterOperator.ENDS_WITH.value,
        FilterOperator.LIKE.value,
        FilterOperator.NOT_LIKE.value,
    }
    if operator in text_ops:
        if operator in {FilterOperator.LIKE.value, FilterOperator.NOT_LIKE.value}:
            pattern = str(value or "")
        else:
            escaped = _escape_like(value)
            if operator in {FilterOperator.CONTAINS.value, FilterOperator.NOT_CONTAINS.value}:
                pattern = f"%{escaped}%"
            elif operator == FilterOperator.STARTS_WITH.value:
                pattern = f"{escaped}%"
            else:
                pattern = f"%{escaped}"

        lhs = f"CAST({column} AS TEXT)"
        rhs = sql_literal(pattern)
        if not condition.case_sensitive:
            lhs = f"LOWER({lhs})"
            rhs = f"LOWER({rhs})"
        not_kw = "NOT " if operator in {FilterOperator.NOT_CONTAINS.value, FilterOperator.NOT_LIKE.value} else ""
        escape_clause = "" if operator in {FilterOperator.LIKE.value, FilterOperator.NOT_LIKE.value} else " ESCAPE '\\'"
        return f"{lhs} {not_kw}LIKE {rhs}{escape_clause}"

    raise FilterSqlError(f"Unsupported filter operator: {operator}")


def group_to_where(group: FilterGroup | dict[str, Any] | None) -> str:
    if group is None:
        return "1 = 1"
    group = group if isinstance(group, FilterGroup) else FilterGroup.model_validate(group)
    clauses = [condition_to_sql(condition) for condition in group.conditions]
    clauses.extend(group_to_where(child) for child in group.groups if not child.is_empty())
    if not clauses:
        return "1 = 1"
    glue = " AND " if group.combinator == "and" else " OR "
    expression = "(" + glue.join(clauses) + ")"
    return f"(NOT {expression})" if group.negated else expression


def group_to_select(
    group: FilterGroup | dict[str, Any] | None,
    *,
    table_name: str = "data",
    columns: Sequence[str] | None = None,
) -> str:
    projection = "*" if not columns else ", ".join(quote_identifier(column) for column in columns)
    return f"SELECT {projection} FROM {quote_identifier(table_name)} WHERE {group_to_where(group)}"


# ---------------------------------------------------------------------------
# Lexer
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Token:
    kind: str
    value: Any
    raw: str
    position: int


_KEYWORDS = {
    "AND",
    "OR",
    "NOT",
    "IN",
    "BETWEEN",
    "IS",
    "NULL",
    "LIKE",
    "GLOB",
    "ESCAPE",
    "COLLATE",
    "NOCASE",
    "BINARY",
    "SELECT",
    "FROM",
    "WHERE",
    "GROUP",
    "ORDER",
    "BY",
    "LIMIT",
    "OFFSET",
    "HAVING",
    "UNION",
    "EXCEPT",
    "INTERSECT",
    "AS",
    "TEXT",
    "LOWER",
    "UPPER",
    "CAST",
    "TRUE",
    "FALSE",
    "WITH",
    "DISTINCT",
}


def _read_quoted(sql: str, index: int, delimiter: str) -> tuple[str, int]:
    end_delimiter = "]" if delimiter == "[" else delimiter
    out: list[str] = []
    i = index + 1
    while i < len(sql):
        char = sql[i]
        if char == end_delimiter:
            # SQL escaping uses doubled delimiters for quote/backtick/bracket.
            if i + 1 < len(sql) and sql[i + 1] == end_delimiter:
                out.append(end_delimiter)
                i += 2
                continue
            return "".join(out), i + 1
        out.append(char)
        i += 1
    raise FilterSqlError(f"Unclosed quoted value starting at position {index}.")


def _tokenize(sql: str) -> list[_Token]:
    tokens: list[_Token] = []
    i = 0
    length = len(sql)
    while i < length:
        char = sql[i]
        if char.isspace():
            i += 1
            continue
        if sql.startswith("--", i):
            newline = sql.find("\n", i + 2)
            i = length if newline < 0 else newline + 1
            continue
        if sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            if end < 0:
                raise FilterSqlError(f"Unclosed SQL comment at position {i}.")
            i = end + 2
            continue
        if char == "'":
            value, end = _read_quoted(sql, i, "'")
            tokens.append(_Token("STRING", value, sql[i:end], i))
            i = end
            continue
        if char in {'"', "`", "["}:
            value, end = _read_quoted(sql, i, char)
            tokens.append(_Token("IDENT", value, sql[i:end], i))
            i = end
            continue
        if char == "(":
            tokens.append(_Token("LPAREN", char, char, i))
            i += 1
            continue
        if char == ")":
            tokens.append(_Token("RPAREN", char, char, i))
            i += 1
            continue
        if char == ",":
            tokens.append(_Token("COMMA", char, char, i))
            i += 1
            continue
        if char == ".":
            # A leading dot followed by a digit belongs to a number.
            if i + 1 < length and sql[i + 1].isdigit():
                match = re.match(r"\.\d+(?:[eE][+-]?\d+)?", sql[i:])
                assert match
                raw = match.group(0)
                tokens.append(_Token("NUMBER", float(raw), raw, i))
                i += len(raw)
            else:
                tokens.append(_Token("DOT", char, char, i))
                i += 1
            continue
        if char == ";":
            tokens.append(_Token("SEMICOLON", char, char, i))
            i += 1
            continue
        if char == "*":
            tokens.append(_Token("STAR", char, char, i))
            i += 1
            continue
        two = sql[i : i + 2]
        if two in {">=", "<=", "!=", "<>"}:
            tokens.append(_Token("OP", two, two, i))
            i += 2
            continue
        if char in {"=", ">", "<"}:
            tokens.append(_Token("OP", char, char, i))
            i += 1
            continue
        number_match = re.match(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", sql[i:])
        if number_match:
            raw = number_match.group(0)
            if raw not in {"+", "-"}:
                value: Any = float(raw) if any(mark in raw.lower() for mark in (".", "e")) else int(raw)
                tokens.append(_Token("NUMBER", value, raw, i))
                i += len(raw)
                continue
        ident_match = re.match(r"[A-Za-z_\u0080-\uffff][A-Za-z0-9_$\u0080-\uffff]*", sql[i:])
        if ident_match:
            raw = ident_match.group(0)
            upper = raw.upper()
            kind = "KEYWORD" if upper in _KEYWORDS else "IDENT"
            tokens.append(_Token(kind, upper if kind == "KEYWORD" else raw, raw, i))
            i += len(raw)
            continue
        raise FilterSqlError(f"Unexpected SQL character {char!r} at position {i}.")
    return tokens


# ---------------------------------------------------------------------------
# WHERE extraction
# ---------------------------------------------------------------------------


def _extract_where_tokens(tokens: list[_Token]) -> list[_Token]:
    if not tokens:
        return []
    # An expression without SELECT is accepted directly.
    first_keyword = next((token.value for token in tokens if token.kind == "KEYWORD"), None)
    is_statement = first_keyword in {"SELECT", "WITH"}
    if not is_statement:
        return [token for token in tokens if token.kind != "SEMICOLON"]

    depth = 0
    where_index: int | None = None
    for index, token in enumerate(tokens):
        if token.kind == "LPAREN":
            depth += 1
        elif token.kind == "RPAREN":
            depth = max(0, depth - 1)
        elif depth == 0 and token.kind == "KEYWORD" and token.value == "WHERE":
            where_index = index + 1
    if where_index is None:
        return []

    stop_words = {"GROUP", "ORDER", "LIMIT", "OFFSET", "HAVING", "UNION", "EXCEPT", "INTERSECT"}
    depth = 0
    end = len(tokens)
    for index in range(where_index, len(tokens)):
        token = tokens[index]
        if token.kind == "LPAREN":
            depth += 1
        elif token.kind == "RPAREN":
            depth = max(0, depth - 1)
        elif depth == 0 and token.kind == "KEYWORD" and token.value in stop_words:
            end = index
            break
        elif depth == 0 and token.kind == "SEMICOLON":
            end = index
            break
    return tokens[where_index:end]


# ---------------------------------------------------------------------------
# Recursive-descent parser
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _Operand:
    kind: str  # column | literal
    value: Any
    lowered: bool = False
    cast_text: bool = False


_FilterNode = FilterCondition | FilterGroup


class _Parser:
    def __init__(self, tokens: list[_Token], columns: Iterable[str] | None = None) -> None:
        self.tokens = tokens
        self.index = 0
        self.columns = set(map(str, columns)) if columns is not None else set()

    def _peek(self, offset: int = 0) -> _Token | None:
        idx = self.index + offset
        return self.tokens[idx] if 0 <= idx < len(self.tokens) else None

    def _advance(self) -> _Token:
        token = self._peek()
        if token is None:
            raise FilterSqlError("Unexpected end of SQL expression.")
        self.index += 1
        return token

    def _match(self, *, kind: str | None = None, value: Any | None = None) -> _Token | None:
        token = self._peek()
        if token is None:
            return None
        if kind is not None and token.kind != kind:
            return None
        if value is not None and token.value != value:
            return None
        self.index += 1
        return token

    def _expect(self, *, kind: str | None = None, value: Any | None = None, message: str = "") -> _Token:
        token = self._match(kind=kind, value=value)
        if token is None:
            found = self._peek()
            detail = found.raw if found else "end of expression"
            raise FilterSqlError(message or f"Expected {value or kind}, found {detail}.")
        return token

    def parse(self) -> FilterGroup:
        if not self.tokens:
            return FilterGroup()
        node = self._parse_or()
        if self._peek() is not None:
            token = self._peek()
            raise UnsupportedSqlError(f"Unsupported SQL fragment near {token.raw!r} at position {token.position}.")
        return node if isinstance(node, FilterGroup) else FilterGroup(combinator="and", conditions=[node])

    def _parse_or(self) -> _FilterNode:
        nodes = [self._parse_and()]
        while self._match(kind="KEYWORD", value="OR"):
            nodes.append(self._parse_and())
        return self._combine("or", nodes)

    def _parse_and(self) -> _FilterNode:
        nodes = [self._parse_primary()]
        while self._match(kind="KEYWORD", value="AND"):
            nodes.append(self._parse_primary())
        return self._combine("and", nodes)

    @staticmethod
    def _combine(combinator: str, nodes: list[_FilterNode]) -> _FilterNode:
        if len(nodes) == 1:
            return nodes[0]
        conditions: list[FilterCondition] = []
        groups: list[FilterGroup] = []
        for node in nodes:
            if isinstance(node, FilterCondition):
                conditions.append(node)
            elif node.combinator == combinator:
                conditions.extend(node.conditions)
                groups.extend(node.groups)
            else:
                groups.append(node)
        return FilterGroup(combinator=combinator, conditions=conditions, groups=groups)

    def _parse_primary(self) -> _FilterNode:
        if self._match(kind="LPAREN"):
            node = self._parse_or()
            self._expect(kind="RPAREN", message="Missing closing parenthesis in SQL filter.")
            return node
        if self._match(kind="KEYWORD", value="NOT"):
            if self._match(kind="LPAREN"):
                node = self._parse_or()
                self._expect(kind="RPAREN", message="Missing closing parenthesis after NOT.")
                return self._invert(node)
            # Rewind so predicate parser can report a better unsupported form.
            self.index -= 1
        return self._parse_predicate()

    def _parse_operand(self) -> _Operand:
        token = self._peek()
        if token is None:
            raise FilterSqlError("Missing SQL operand.")

        if token.kind == "KEYWORD" and token.value in {"LOWER", "UPPER"}:
            function = self._advance().value
            self._expect(kind="LPAREN")
            inner = self._parse_operand()
            self._expect(kind="RPAREN")
            if inner.kind == "column":
                inner.lowered = function == "LOWER"
                return inner
            if inner.kind == "literal":
                text = str(inner.value or "")
                return _Operand("literal", text.lower() if function == "LOWER" else text.upper())
            raise UnsupportedSqlError(f"Unsupported operand inside {function}().")

        if token.kind == "KEYWORD" and token.value == "CAST":
            self._advance()
            self._expect(kind="LPAREN")
            inner = self._parse_operand()
            self._expect(kind="KEYWORD", value="AS", message="CAST requires AS.")
            target = self._advance()
            if str(target.value).upper() not in {"TEXT", "CHAR", "VARCHAR", "STRING"}:
                raise UnsupportedSqlError("Only CAST(... AS TEXT) can be translated into a filter tree.")
            self._expect(kind="RPAREN")
            if inner.kind != "column":
                raise UnsupportedSqlError("CAST is supported only around a column.")
            inner.cast_text = True
            return inner

        if token.kind == "STRING":
            self._advance()
            return _Operand("literal", token.value)
        if token.kind == "NUMBER":
            self._advance()
            return _Operand("literal", token.value)
        if token.kind == "KEYWORD" and token.value in {"NULL", "TRUE", "FALSE"}:
            self._advance()
            return _Operand("literal", {"NULL": None, "TRUE": True, "FALSE": False}[token.value])
        if token.kind in {"IDENT", "KEYWORD"}:
            parts = [str(self._advance().value)]
            while self._match(kind="DOT"):
                next_token = self._advance()
                if next_token.kind not in {"IDENT", "KEYWORD"}:
                    raise FilterSqlError("Expected an identifier after '.'.")
                parts.append(str(next_token.value))
            candidate = ".".join(parts)
            # For table-qualified SQL prefer the exact DataFrame column, then the
            # unqualified final segment.
            if self.columns:
                if candidate in self.columns:
                    column = candidate
                elif parts[-1] in self.columns:
                    column = parts[-1]
                else:
                    column = candidate
            else:
                column = parts[-1] if len(parts) > 1 else candidate
            return _Operand("column", column)
        raise UnsupportedSqlError(f"Unsupported operand {token.raw!r}.")

    def _parse_literal(self) -> Any:
        operand = self._parse_operand()
        if operand.kind != "literal":
            raise UnsupportedSqlError("The right-hand side of a filter must be a literal value.")
        return operand.value

    def _parse_predicate(self) -> _FilterNode:
        left = self._parse_operand()
        if left.kind != "column":
            # Permit literal <operator> column by swapping common comparisons.
            op = self._match(kind="OP")
            if not op:
                raise UnsupportedSqlError("A filter predicate must reference a column.")
            right = self._parse_operand()
            if right.kind != "column":
                raise UnsupportedSqlError("At least one side of a comparison must be a column.")
            inverse = {">": "<", ">=": "<=", "<": ">", "<=": ">=", "=": "=", "!=": "!=", "<>": "!="}
            return self._comparison_condition(right, inverse[op.value], left.value)

        # IS [NOT] NULL
        if self._match(kind="KEYWORD", value="IS"):
            negated = bool(self._match(kind="KEYWORD", value="NOT"))
            self._expect(kind="KEYWORD", value="NULL", message="Only IS NULL / IS NOT NULL are supported.")
            return FilterCondition(
                column=left.value,
                operator=FilterOperator.NOT_NULL if negated else FilterOperator.IS_NULL,
            )

        negated = bool(self._match(kind="KEYWORD", value="NOT"))

        if self._match(kind="KEYWORD", value="BETWEEN"):
            low = self._parse_literal()
            self._expect(kind="KEYWORD", value="AND", message="BETWEEN requires AND.")
            high = self._parse_literal()
            condition = FilterCondition(
                column=left.value,
                operator=FilterOperator.BETWEEN,
                value=low,
                value_to=high,
            )
            return self._invert(condition) if negated else condition

        if self._match(kind="KEYWORD", value="IN"):
            self._expect(kind="LPAREN", message="IN requires a parenthesized value list.")
            values: list[Any] = []
            if not self._match(kind="RPAREN"):
                values.append(self._parse_literal())
                while self._match(kind="COMMA"):
                    values.append(self._parse_literal())
                self._expect(kind="RPAREN", message="Missing closing parenthesis after IN list.")
            if not values:
                raise UnsupportedSqlError("An empty IN list cannot be represented by the filter tree.")
            return FilterCondition(
                column=left.value,
                operator=FilterOperator.NOT_IN if negated else FilterOperator.IN,
                value=values,
            )

        like_kind = None
        if self._match(kind="KEYWORD", value="LIKE"):
            like_kind = "LIKE"
        elif self._match(kind="KEYWORD", value="GLOB"):
            like_kind = "GLOB"
        if like_kind:
            pattern_operand = self._parse_operand()
            # Canonical output wraps case-insensitive string literals in LOWER().
            if pattern_operand.kind != "literal":
                raise UnsupportedSqlError("LIKE/GLOB patterns must be literal values.")
            escape = "\\"
            if self._match(kind="KEYWORD", value="ESCAPE"):
                escape_value = self._parse_literal()
                escape = str(escape_value or "\\")
            if self._match(kind="KEYWORD", value="COLLATE"):
                self._advance()  # NOCASE / BINARY / custom name
            return self._like_condition(
                left,
                str(pattern_operand.value or ""),
                negated=negated,
                glob=like_kind == "GLOB",
                escape=escape,
            )

        if negated:
            raise UnsupportedSqlError("NOT is supported only with IN, LIKE, BETWEEN, NULL or parenthesized filters.")

        op = self._expect(kind="OP", message="Expected a comparison operator after the column.")
        value = self._parse_literal()
        return self._comparison_condition(left, str(op.value), value)

    @staticmethod
    def _comparison_condition(left: _Operand, operator: str, value: Any) -> FilterCondition:
        mapping = {
            "=": FilterOperator.EQ,
            "!=": FilterOperator.NE,
            "<>": FilterOperator.NE,
            ">": FilterOperator.GT,
            ">=": FilterOperator.GTE,
            "<": FilterOperator.LT,
            "<=": FilterOperator.LTE,
        }
        if value is None and operator in {"=", "!=", "<>"}:
            return FilterCondition(
                column=left.value,
                operator=FilterOperator.IS_NULL if operator == "=" else FilterOperator.NOT_NULL,
            )
        return FilterCondition(column=left.value, operator=mapping[operator], value=value)

    @staticmethod
    def _unescape_pattern(pattern: str, escape: str, wildcard: str) -> tuple[str, bool, bool]:
        leading = pattern.startswith(wildcard)
        trailing = pattern.endswith(wildcard) and (len(pattern) > 1 or not leading)
        core = pattern[1:] if leading else pattern
        if trailing and core:
            core = core[:-1]
        if wildcard == "%":
            if escape:
                core = core.replace(escape + "%", "%").replace(escape + "_", "_").replace(escape + escape, escape)
        return core, leading, trailing

    def _like_condition(
        self,
        left: _Operand,
        pattern: str,
        *,
        negated: bool,
        glob: bool,
        escape: str,
    ) -> FilterCondition:
        wildcard = "*" if glob else "%"
        value, leading, trailing = self._unescape_pattern(pattern, escape, wildcard)
        if leading and trailing:
            operator = FilterOperator.NOT_CONTAINS if negated else FilterOperator.CONTAINS
        elif trailing and not leading:
            if negated:
                raise UnsupportedSqlError("NOT LIKE 'value%' cannot be represented by the current operator set.")
            operator = FilterOperator.STARTS_WITH
        elif leading and not trailing:
            if negated:
                raise UnsupportedSqlError("NOT LIKE '%value' cannot be represented by the current operator set.")
            operator = FilterOperator.ENDS_WITH
        else:
            operator = FilterOperator.NE if negated else FilterOperator.EQ
        return FilterCondition(
            column=left.value,
            operator=operator,
            value=value,
            case_sensitive=glob and not left.lowered,
        )

    def _invert(self, node: _FilterNode) -> _FilterNode:
        if isinstance(node, FilterGroup):
            inverted_children = [self._invert(condition) for condition in node.conditions]
            inverted_children.extend(self._invert(group) for group in node.groups)
            return self._combine("or" if node.combinator == "and" else "and", inverted_children)

        inverse = {
            FilterOperator.EQ.value: FilterOperator.NE,
            FilterOperator.NE.value: FilterOperator.EQ,
            FilterOperator.GT.value: FilterOperator.LTE,
            FilterOperator.GTE.value: FilterOperator.LT,
            FilterOperator.LT.value: FilterOperator.GTE,
            FilterOperator.LTE.value: FilterOperator.GT,
            FilterOperator.IN.value: FilterOperator.NOT_IN,
            FilterOperator.NOT_IN.value: FilterOperator.IN,
            FilterOperator.CONTAINS.value: FilterOperator.NOT_CONTAINS,
            FilterOperator.NOT_CONTAINS.value: FilterOperator.CONTAINS,
            FilterOperator.IS_NULL.value: FilterOperator.NOT_NULL,
            FilterOperator.NOT_NULL.value: FilterOperator.IS_NULL,
        }
        operator = str(node.operator)
        if operator == FilterOperator.BETWEEN.value:
            return FilterGroup(
                combinator="or",
                conditions=[
                    FilterCondition(column=node.column, operator=FilterOperator.LT, value=node.value),
                    FilterCondition(column=node.column, operator=FilterOperator.GT, value=node.value_to),
                ],
            )
        if operator not in inverse:
            raise UnsupportedSqlError(f"NOT cannot be translated for operator {operator}.")
        copied = node.model_copy(deep=True)
        copied.operator = inverse[operator]
        return copied


def sql_to_group(sql: str, *, columns: Iterable[str] | None = None) -> FilterGroup:
    """Parse a SQL WHERE expression or a full SELECT statement into a filter tree."""

    text = str(sql or "").strip()
    if not text:
        raise FilterSqlError("SQL is empty.")
    tokens = _extract_where_tokens(_tokenize(text))
    if not tokens:
        # SELECT without WHERE means no additional filter.
        if re.match(r"(?is)^\s*(SELECT|WITH)\b", text):
            return FilterGroup()
        raise FilterSqlError("No filter expression was found.")
    return _Parser(tokens, columns=columns).parse()


__all__ = [
    "FilterSqlError",
    "UnsupportedSqlError",
    "condition_to_sql",
    "group_to_where",
    "group_to_select",
    "quote_identifier",
    "sql_literal",
    "sql_to_group",
]
