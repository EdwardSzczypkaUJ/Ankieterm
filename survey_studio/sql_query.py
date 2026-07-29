from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from typing import Any

import pandas as pd

from core.telemetry import operation


class UnsafeQueryError(ValueError):
    pass


@dataclass(slots=True)
class SqlResult:
    frame: pd.DataFrame
    executed_sql: str
    truncated: bool
    row_count: int


class SafeSqlEngine:
    """Read-only SQL over a DataFrame using an isolated in-memory SQLite DB."""

    _BLOCKED_RE = re.compile(
        r"\b(insert|update|delete|replace|drop|alter|create|attach|detach|vacuum|reindex|analyze|pragma|load_extension)\b",
        re.IGNORECASE,
    )

    def __init__(self, *, max_rows: int = 10_000, timeout_steps: int = 2_000_000) -> None:
        self.max_rows = max(1, int(max_rows))
        self.timeout_steps = max(10_000, int(timeout_steps))

    @staticmethod
    def schema(frame: pd.DataFrame, table_name: str = "data") -> dict[str, Any]:
        return {
            "table": table_name,
            "row_count": int(len(frame)),
            "columns": [{"name": str(column), "dtype": str(dtype)} for column, dtype in frame.dtypes.items()],
        }

    def validate(self, query: str) -> str:
        query = str(query or "").strip()
        if not query:
            raise UnsafeQueryError("Zapytanie SQL jest puste.")
        query = query.rstrip().rstrip(";").strip()
        if ";" in query:
            raise UnsafeQueryError("Dozwolone jest tylko jedno zapytanie SQL.")
        without_comments = re.sub(r"/\*.*?\*/|--[^\n]*", " ", query, flags=re.DOTALL).strip()
        first = re.match(r"([A-Za-z]+)", without_comments)
        if not first or first.group(1).lower() not in {"select", "with"}:
            raise UnsafeQueryError("Dozwolone są wyłącznie zapytania SELECT lub CTE zakończone SELECT-em.")
        if self._BLOCKED_RE.search(without_comments):
            raise UnsafeQueryError("Zapytanie zawiera niedozwoloną operację.")
        return query

    @staticmethod
    def _authorizer(action: int, arg1: str | None, arg2: str | None, database: str | None, trigger: str | None) -> int:
        denied_names = {
            "SQLITE_INSERT",
            "SQLITE_UPDATE",
            "SQLITE_DELETE",
            "SQLITE_CREATE_INDEX",
            "SQLITE_CREATE_TABLE",
            "SQLITE_CREATE_TEMP_INDEX",
            "SQLITE_CREATE_TEMP_TABLE",
            "SQLITE_CREATE_TEMP_TRIGGER",
            "SQLITE_CREATE_TEMP_VIEW",
            "SQLITE_CREATE_TRIGGER",
            "SQLITE_CREATE_VIEW",
            "SQLITE_DROP_INDEX",
            "SQLITE_DROP_TABLE",
            "SQLITE_DROP_TEMP_INDEX",
            "SQLITE_DROP_TEMP_TABLE",
            "SQLITE_DROP_TEMP_TRIGGER",
            "SQLITE_DROP_TEMP_VIEW",
            "SQLITE_DROP_TRIGGER",
            "SQLITE_DROP_VIEW",
            "SQLITE_ALTER_TABLE",
            "SQLITE_REINDEX",
            "SQLITE_ANALYZE",
            "SQLITE_ATTACH",
            "SQLITE_DETACH",
            "SQLITE_PRAGMA",
            "SQLITE_TRANSACTION",
            "SQLITE_SAVEPOINT",
        }
        denied = {getattr(sqlite3, name) for name in denied_names if hasattr(sqlite3, name)}
        if action in denied:
            return sqlite3.SQLITE_DENY
        if action == getattr(sqlite3, "SQLITE_FUNCTION", -1) and str(arg2 or arg1 or "").lower() == "load_extension":
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def execute(self, frame: pd.DataFrame, query: str, *, table_name: str = "data") -> SqlResult:
        safe_table = re.sub(r"[^A-Za-z0-9_]", "_", table_name) or "data"
        with operation(
            "sql.execute",
            object_type="sql_query",
            object_id=safe_table,
            source="safe_sql",
            started_message="Executing a read-only SQL query.",
            success_message="The read-only SQL query completed.",
            failure_message="The read-only SQL query failed",
            tag="sql-query",
            metadata={
                "query_length": len(str(query or "")),
                "table_name": safe_table,
                "input_rows": int(len(frame)),
                "input_columns": int(len(frame.columns)),
                "max_rows": self.max_rows,
            },
        ) as span:
            query = self.validate(query)
            connection = sqlite3.connect(":memory:")
            try:
                connection.enable_load_extension(False)
                frame.to_sql(safe_table, connection, index=False, if_exists="replace")
                connection.set_authorizer(self._authorizer)
                steps = 0

                def progress() -> int:
                    nonlocal steps
                    steps += 1_000
                    return 1 if steps > self.timeout_steps else 0

                connection.set_progress_handler(progress, 1_000)
                wrapped = f'SELECT * FROM ({query}) AS "studio_result" LIMIT {self.max_rows + 1}'
                try:
                    result = pd.read_sql_query(wrapped, connection)
                except Exception as exc:
                    message = str(exc)
                    if "interrupted" in message.lower():
                        raise UnsafeQueryError("Zapytanie przekroczyło bezpieczny limit obliczeń.") from exc
                    raise UnsafeQueryError(f"Błąd SQL: {message}") from exc
                truncated = len(result) > self.max_rows
                if truncated:
                    result = result.head(self.max_rows).copy()
                span.add(
                    result_rows=int(len(result)),
                    result_columns=int(len(result.columns)),
                    truncated=bool(truncated),
                )
                return SqlResult(frame=result, executed_sql=query, truncated=truncated, row_count=int(len(result)))
            finally:
                connection.close()
