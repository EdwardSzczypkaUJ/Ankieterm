"""Lossless SQL ⇄ RAQB tree codec built from the supplied package."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pandas as pd

from .ast import And, Between, Compare, InList, IsNotNull, IsNull, Like, Node, Not, Or
from .evaluator import SqlEvaluator
from .parser import SqlParseError, SqlParser
from .raqb import ast_to_tree, tree_to_ast
from .tokenizer import SqlTokenError, SqlTokenizer
from .tree import condition_fields, empty_tree, ensure_tree, tree_counts


class ConditionTreeError(ValueError):
    pass


class UnsupportedConditionTreeError(ConditionTreeError):
    pass


_SQL_IDENTIFIER_RE = re.compile(r"^[A-Za-z_\u0080-\uffff][A-Za-z0-9_$\u0080-\uffff]*$")
_SQL_RESERVED_WORDS = {
    "AND",
    "AS",
    "BETWEEN",
    "BY",
    "CASE",
    "CAST",
    "COLLATE",
    "DISTINCT",
    "ELSE",
    "END",
    "ESCAPE",
    "EXCEPT",
    "FALSE",
    "FROM",
    "GLOB",
    "GROUP",
    "HAVING",
    "IN",
    "INTERSECT",
    "IS",
    "LIKE",
    "LIMIT",
    "NOT",
    "NULL",
    "OFFSET",
    "ON",
    "OR",
    "ORDER",
    "SELECT",
    "THEN",
    "TRUE",
    "UNION",
    "WHEN",
    "WHERE",
    "WITH",
}


def quote_identifier(name: str) -> str:
    value = str(name or "")
    if not value:
        raise ConditionTreeError("A SQL identifier cannot be empty.")
    return "`" + value.replace("`", "``") + "`"


def sql_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return "NULL"
        return str(value)
    if isinstance(value, (date, datetime, pd.Timestamp)):
        value = value.isoformat()
    return "'" + str(value).replace("'", "''") + "'"


def _protected_sql_end(text: str, index: int) -> int:
    """Return the first index after a quoted value/identifier or comment.

    The identifier normalizer must never rewrite text inside SQL string
    literals, quoted identifiers or comments.  SQLite accepts doubled quote
    delimiters, so those are consumed as part of the protected fragment.
    """

    if text.startswith("--", index):
        newline = text.find("\n", index + 2)
        return len(text) if newline < 0 else newline + 1
    if text.startswith("/*", index):
        end = text.find("*/", index + 2)
        return len(text) if end < 0 else end + 2

    opening = text[index]
    closing = "]" if opening == "[" else opening
    cursor = index + 1
    while cursor < len(text):
        if text[cursor] == closing:
            if cursor + 1 < len(text) and text[cursor + 1] == closing:
                cursor += 2
                continue
            return cursor + 1
        cursor += 1
    return len(text)


def _column_reference_variants(columns: Iterable[str] | None) -> list[tuple[str, str]]:
    """Build accepted unquoted spellings for known DataFrame columns.

    Models occasionally turn ``fav_animals`` into ``fav animals`` or emit a
    business label such as ``Favourite Animals`` without quotes.  The latter
    is invalid SQL and used to fail both Tree parsers with messages such as
    ``Expected OP, got ID:Animals``.  Only variants that genuinely need repair
    are included; normal one-word identifiers are left untouched so table and
    alias names cannot be rewritten accidentally.
    """

    variants: dict[str, str] = {}
    source_columns = [] if columns is None else columns
    for raw in source_columns:
        canonical = str(raw or "")
        if not canonical:
            continue
        candidates = {canonical}
        humanized = re.sub(r"[_-]+", " ", canonical).strip()
        if humanized:
            candidates.add(humanized)
        for candidate in candidates:
            requires_repair = (
                candidate != canonical
                or not _SQL_IDENTIFIER_RE.fullmatch(candidate)
                or candidate.upper() in _SQL_RESERVED_WORDS
            )
            if requires_repair:
                variants.setdefault(candidate.casefold(), canonical)
    return sorted(
        ((variant, canonical) for variant, canonical in variants.items()),
        key=lambda item: len(item[0]),
        reverse=True,
    )


def _column_variant_pattern(value: str) -> str:
    pieces = re.split(r"(\s+)", value.strip())
    body = "".join(r"\s+" if piece.isspace() else re.escape(piece) for piece in pieces)
    left = r"(?<![\w$])" if value and (value[0].isalnum() or value[0] in {"_", "$"}) else ""
    right = r"(?![\w$])" if value and (value[-1].isalnum() or value[-1] in {"_", "$"}) else ""
    return left + body + right


def normalize_sql_identifiers(sql: str, columns: Iterable[str] | None = None) -> str:
    """Quote known business column names outside strings and comments.

    This is intentionally a conservative repair pass.  It handles exact
    logical column names, reserved-word columns and underscore/hyphen names
    humanized by an LLM.  Existing quoted identifiers and string literals are
    preserved byte-for-byte.  The returned SQL remains suitable for execution,
    not merely for parsing the WHERE clause.
    """

    text = str(sql or "")
    variants = _column_reference_variants(columns)
    if not text or not variants:
        return text

    group_names: list[str] = []
    alternatives: list[str] = []
    canonical_by_group: dict[str, str] = {}
    for index, (variant, canonical) in enumerate(variants):
        group_name = f"c{index}"
        group_names.append(group_name)
        alternatives.append(f"(?P<{group_name}>{_column_variant_pattern(variant)})")
        canonical_by_group[group_name] = canonical
    matcher = re.compile("|".join(alternatives), re.IGNORECASE)

    def rewrite(fragment: str) -> str:
        def replacement(match: re.Match[str]) -> str:
            for group_name in group_names:
                if match.group(group_name) is not None:
                    return '"' + canonical_by_group[group_name].replace('"', '""') + '"'
            return match.group(0)

        return matcher.sub(replacement, fragment)

    output: list[str] = []
    normal: list[str] = []

    def flush_normal() -> None:
        if normal:
            output.append(rewrite("".join(normal)))
            normal.clear()

    cursor = 0
    while cursor < len(text):
        protected = text.startswith("--", cursor) or text.startswith("/*", cursor)
        protected = protected or text[cursor] in {"'", '"', "`", "["}
        if protected:
            flush_normal()
            end = _protected_sql_end(text, cursor)
            output.append(text[cursor:end])
            cursor = end
            continue
        normal.append(text[cursor])
        cursor += 1
    flush_normal()
    return "".join(output)


def ast_to_sql(node: Node) -> str:
    if isinstance(node, And):
        return "(" + " AND ".join(ast_to_sql(child) for child in node.children) + ")"
    if isinstance(node, Or):
        return "(" + " OR ".join(ast_to_sql(child) for child in node.children) + ")"
    if isinstance(node, Not):
        return "(NOT " + ast_to_sql(node.child) + ")"
    if isinstance(node, Between):
        return f"{quote_identifier(node.field)} BETWEEN {sql_literal(node.low)} AND {sql_literal(node.high)}"
    if isinstance(node, InList):
        if not node.values:
            raise ConditionTreeError("IN requires at least one value.")
        return f"{quote_identifier(node.field)} IN ({', '.join(sql_literal(item) for item in node.values)})"
    if isinstance(node, Like):
        return f"{quote_identifier(node.field)} LIKE {sql_literal(node.pattern)}"
    if isinstance(node, Compare):
        if node.value is None:
            if node.operator in {"=", "=="}:
                return f"{quote_identifier(node.field)} IS NULL"
            if node.operator in {"!=", "<>"}:
                return f"{quote_identifier(node.field)} IS NOT NULL"
        return f"{quote_identifier(node.field)} {node.operator} {sql_literal(node.value)}"
    if isinstance(node, IsNull):
        return f"{quote_identifier(node.field)} IS NULL"
    if isinstance(node, IsNotNull):
        return f"{quote_identifier(node.field)} IS NOT NULL"
    raise TypeError(f"Unsupported AST node: {type(node).__name__}")


def _top_level_words(sql: str) -> list[tuple[str, int, int]]:
    """Return words outside literals/comments together with top-level depth."""

    words: list[tuple[str, int, int]] = []
    index = 0
    depth = 0
    state = "normal"
    while index < len(sql):
        char = sql[index]
        nxt = sql[index + 1] if index + 1 < len(sql) else ""
        if state == "line_comment":
            if char == "\n":
                state = "normal"
            index += 1
            continue
        if state == "block_comment":
            if char == "*" and nxt == "/":
                state = "normal"
                index += 2
            else:
                index += 1
            continue
        if state in {"single", "double", "backtick"}:
            delimiter = {"single": "'", "double": '"', "backtick": "`"}[state]
            if char == delimiter:
                if nxt == delimiter:
                    index += 2
                    continue
                state = "normal"
            index += 1
            continue
        if state == "bracket":
            if char == "]":
                if nxt == "]":
                    index += 2
                    continue
                state = "normal"
            index += 1
            continue

        if char == "-" and nxt == "-":
            state = "line_comment"
            index += 2
            continue
        if char == "/" and nxt == "*":
            state = "block_comment"
            index += 2
            continue
        if char == "'":
            state = "single"
            index += 1
            continue
        if char == '"':
            state = "double"
            index += 1
            continue
        if char == "`":
            state = "backtick"
            index += 1
            continue
        if char == "[":
            state = "bracket"
            index += 1
            continue
        if char == "(":
            depth += 1
            index += 1
            continue
        if char == ")":
            depth = max(0, depth - 1)
            index += 1
            continue
        if char.isalpha() or char == "_":
            start = index
            index += 1
            while index < len(sql) and (sql[index].isalnum() or sql[index] in {"_", "$"}):
                index += 1
            words.append((sql[start:index].upper(), start, depth))
            continue
        index += 1
    return words


def extract_where_clause(sql: str) -> str:
    """Extract a top-level WHERE expression, or return a bare expression unchanged."""

    text = str(sql or "").strip().rstrip(";").strip()
    if not text:
        return ""
    if re.match(r"(?is)^WHERE\b", text):
        return re.sub(r"(?is)^WHERE\b", "", text, count=1).strip()

    words = _top_level_words(text)
    top_level = [(word, position) for word, position, depth in words if depth == 0]
    is_statement = bool(top_level and top_level[0][0] in {"SELECT", "WITH"})
    if not is_statement:
        return text

    where_entry = next(((word, position) for word, position in top_level if word == "WHERE"), None)
    if where_entry is None:
        return ""
    start = where_entry[1] + len("WHERE")
    terminators = {"GROUP", "ORDER", "HAVING", "LIMIT", "OFFSET", "UNION", "INTERSECT", "EXCEPT"}
    end = len(text)
    seen_where = False
    for word, position in top_level:
        if position == where_entry[1] and word == "WHERE":
            seen_where = True
            continue
        if seen_where and position > start and word in terminators:
            end = position
            break
    return text[start:end].strip()


def tree_to_sql(tree: Any) -> str:
    normalized = ensure_tree(tree)
    rules, _groups, _depth = tree_counts(normalized)
    if rules == 0:
        return "1 = 1"
    try:
        return ast_to_sql(tree_to_ast(normalized))
    except (TypeError, ValueError) as exc:
        raise ConditionTreeError(str(exc)) from exc


def tree_to_select(tree: Any, *, table_name: str = "data", columns: Iterable[str] | None = None) -> str:
    projection = "*" if not columns else ", ".join(quote_identifier(column) for column in columns)
    return f"SELECT {projection} FROM {quote_identifier(table_name)} WHERE {tree_to_sql(tree)}"


def sql_to_tree(
    sql: str,
    *,
    columns: Iterable[str] | None = None,
    field_types: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    normalized_sql = normalize_sql_identifiers(sql, columns)
    where = extract_where_clause(normalized_sql)
    if not where:
        return empty_tree()
    compact = re.sub(r"[\s()]", "", where).upper()
    if compact in {"1=1", "TRUE", "1==1"}:
        return empty_tree()
    try:
        tokens = SqlTokenizer().tokenize(where)
        ast = SqlParser(tokens).parse()
        tree = ast_to_tree(ast, field_types=field_types)
    except (SqlTokenError, SqlParseError, TypeError, ValueError) as exc:
        raise ConditionTreeError(f"SQL → tree failed: {exc}") from exc

    if columns is not None:
        known = {str(column) for column in columns}
        unknown = sorted(condition_fields(tree) - known)
        if unknown:
            raise ConditionTreeError("SQL refers to unknown columns: " + ", ".join(unknown))
    return ensure_tree(tree)


def tree_to_mask(frame: pd.DataFrame, tree: Any) -> pd.Series:
    normalized = ensure_tree(tree)
    rules, _groups, _depth = tree_counts(normalized)
    if rules == 0:
        return pd.Series(True, index=frame.index, dtype=bool)
    try:
        return SqlEvaluator(frame).evaluate(tree_to_ast(normalized)).fillna(False).astype(bool)
    except Exception as exc:
        raise ConditionTreeError(str(exc)) from exc


__all__ = [
    "ConditionTreeError",
    "UnsupportedConditionTreeError",
    "ast_to_sql",
    "extract_where_clause",
    "quote_identifier",
    "normalize_sql_identifiers",
    "sql_literal",
    "sql_to_tree",
    "tree_to_mask",
    "tree_to_select",
    "tree_to_sql",
]
