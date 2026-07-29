from __future__ import annotations

import json
import os
import re
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

try:  # Optional at runtime, but included in the full dependency set.
    from filelock import FileLock
except Exception:  # pragma: no cover - minimal installations
    FileLock = None  # type: ignore[assignment]


_ID_RE = re.compile(r"[^a-zA-Z0-9_.-]+")


def utc_now() -> str:
    """Return a timezone-aware UTC timestamp in an interoperable ISO format."""

    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def safe_id(value: str, *, fallback: str = "item") -> str:
    value = _ID_RE.sub("_", str(value or "").strip()).strip("._-")
    return value or fallback


def ensure_within(root: str | Path, candidate: str | Path) -> Path:
    """Resolve *candidate* and ensure it stays inside *root*.

    This guard is used for all destructive and user-controlled filesystem paths.
    """

    root_path = Path(root).expanduser().resolve()
    path = Path(candidate).expanduser().resolve()
    if path != root_path and root_path not in path.parents:
        raise ValueError(f"Path escapes workspace root: {candidate}")
    return path


@contextmanager
def _lock(path: Path) -> Iterator[None]:
    # A disposable editor workspace may be recreated between Streamlit reruns.
    # Ensure the lock directory exists immediately before creating the lock.
    path.parent.mkdir(parents=True, exist_ok=True)
    if FileLock is None:
        yield
        return
    lock = FileLock(str(path) + ".lock", timeout=15)
    with lock:
        yield


class AtomicJsonStore:
    """Small JSON repository with atomic writes and optional process locking."""

    def read(self, path: str | Path, default: Any = None) -> Any:
        target = Path(path)
        if not target.exists():
            return default
        try:
            return json.loads(target.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return default

    @staticmethod
    def _replace_with_retry(source: str | os.PathLike[str], target: Path, *, attempts: int = 6) -> None:
        delay = 0.04
        for attempt in range(max(1, attempts)):
            try:
                os.replace(source, target)
                return
            except (PermissionError, FileNotFoundError):
                if attempt + 1 >= attempts:
                    raise
                target.parent.mkdir(parents=True, exist_ok=True)
                time.sleep(delay)
                delay = min(delay * 2.0, 0.5)

    def _write_unlocked(self, target: Path, payload: str) -> None:
        """Write one JSON payload while tolerating a recreated parent directory."""

        delay = 0.04
        last_error: OSError | None = None
        for attempt in range(5):
            tmp_name: str | None = None
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp_name = tempfile.mkstemp(
                    prefix=f".{target.name}.",
                    suffix=".tmp",
                    dir=target.parent,
                )
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
                self._replace_with_retry(tmp_name, target)
                return
            except (FileNotFoundError, PermissionError) as exc:
                last_error = exc
                if attempt >= 4:
                    raise
                time.sleep(delay)
                delay = min(delay * 2.0, 0.5)
            finally:
                if tmp_name and os.path.exists(tmp_name):
                    try:
                        os.unlink(tmp_name)
                    except OSError:
                        pass
        if last_error is not None:  # pragma: no cover - defensive guard
            raise last_error

    def write(self, path: str | Path, data: Any) -> None:
        target = Path(path)
        payload = json.dumps(data, ensure_ascii=False, indent=2, default=self._json_default) + "\n"
        with _lock(target):
            self._write_unlocked(target, payload)

    def update(
        self, path: str | Path, patch: dict[str, Any], *, default: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        target = Path(path)
        with _lock(target):
            current = self.read(target, default or {})
            if not isinstance(current, dict):
                current = dict(default or {})
            current.update(patch)
            payload = json.dumps(current, ensure_ascii=False, indent=2, default=self._json_default) + "\n"
            self._write_unlocked(target, payload)
        return current

    @staticmethod
    def _json_default(value: Any) -> Any:
        if hasattr(value, "model_dump"):
            return value.model_dump(mode="json")
        if hasattr(value, "isoformat"):
            return value.isoformat()
        if hasattr(value, "item"):
            return value.item()
        return str(value)


class WorkspacePaths:
    """Canonical locations used by the modern studio inside an analysis folder."""

    def __init__(self, analysis_dir: str | Path) -> None:
        self.analysis_dir = Path(analysis_dir).expanduser().resolve()
        self.workflow = self.analysis_dir / ".workflow"
        self.studio = self.workflow / "studio"
        self.data = self.studio / "data"
        self.artifacts = self.studio / "artifacts"
        self.exports = self.studio / "exports"
        self.filters = self.workflow / "filters"
        self.profiling = self.workflow / "profiling"
        self.charts = self.workflow / "charts"
        self.reports = self.workflow / "reports"
        self.llm_traces = self.workflow / "llm_traces"
        self.database = self.studio / "studio.sqlite3"

    def ensure(self) -> WorkspacePaths:
        for path in (
            self.workflow,
            self.studio,
            self.data,
            self.artifacts,
            self.exports,
            self.filters,
            self.profiling,
            self.charts,
            self.reports,
            self.llm_traces,
        ):
            path.mkdir(parents=True, exist_ok=True)
        return self
