"""AST evaluator used for immediate DataFrame previews."""

from __future__ import annotations

import re
from typing import Any

import pandas as pd

from .ast import And, Between, Compare, InList, IsNotNull, IsNull, Like, Node, Not, Or


class ConditionEvaluationError(ValueError):
    pass


def _coerce(value: Any, series: pd.Series) -> Any:
    if value is None:
        return None
    if pd.api.types.is_bool_dtype(series):
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in {0, 1}:
            return bool(value)
        folded = str(value).strip().casefold()
        if folded in {"1", "true", "yes", "tak", "y"}:
            return True
        if folded in {"0", "false", "no", "nie", "n"}:
            return False
    if pd.api.types.is_numeric_dtype(series):
        parsed = pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0]
        if not pd.isna(parsed):
            if pd.api.types.is_integer_dtype(series) and float(parsed).is_integer():
                return int(parsed)
            return float(parsed)
    if pd.api.types.is_datetime64_any_dtype(series):
        parsed = pd.to_datetime(value, errors="coerce")
        if not pd.isna(parsed):
            return parsed
    return value


def _like_regex(pattern: str) -> str:
    output = ["^"]
    escaped = False
    for char in str(pattern):
        if escaped:
            output.append(re.escape(char))
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "%":
            output.append(".*")
        elif char == "_":
            output.append(".")
        else:
            output.append(re.escape(char))
    if escaped:
        output.append(re.escape("\\"))
    output.append("$")
    return "".join(output)


class SqlEvaluator:
    def __init__(self, frame: pd.DataFrame):
        self.frame = frame

    def _series(self, field: str) -> pd.Series:
        if field not in self.frame.columns:
            raise ConditionEvaluationError(f"Column {field!r} does not exist in the selected dataset.")
        return self.frame[field]

    def evaluate(self, node: Node) -> pd.Series:
        if isinstance(node, And):
            result = pd.Series(True, index=self.frame.index, dtype=bool)
            for child in node.children:
                result &= self.evaluate(child).fillna(False)
            return result.fillna(False)
        if isinstance(node, Or):
            result = pd.Series(False, index=self.frame.index, dtype=bool)
            for child in node.children:
                result |= self.evaluate(child).fillna(False)
            return result.fillna(False)
        if isinstance(node, Not):
            return (~self.evaluate(node.child).fillna(False)).fillna(False)

        series = self._series(node.field)
        if isinstance(node, Between):
            low = _coerce(node.low, series)
            high = _coerce(node.high, series)
            return series.between(low, high, inclusive="both").fillna(False)
        if isinstance(node, InList):
            values = [_coerce(value, series) for value in node.values]
            return series.isin(values).fillna(False)
        if isinstance(node, Like):
            return series.fillna("").astype(str).str.match(_like_regex(node.pattern), case=False, na=False)
        if isinstance(node, Compare):
            value = _coerce(node.value, series)
            if node.operator == "=":
                return (series == value).fillna(False)
            if node.operator in {"!=", "<>"}:
                return (series != value).fillna(False)
            if node.operator == "<":
                return (series < value).fillna(False)
            if node.operator == "<=":
                return (series <= value).fillna(False)
            if node.operator == ">":
                return (series > value).fillna(False)
            if node.operator == ">=":
                return (series >= value).fillna(False)
            raise ConditionEvaluationError(f"Unknown comparison operator: {node.operator}")
        if isinstance(node, IsNull):
            return series.isna()
        if isinstance(node, IsNotNull):
            return series.notna()
        raise TypeError(f"Unsupported AST node: {type(node).__name__}")


__all__ = ["ConditionEvaluationError", "SqlEvaluator"]
