from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Dict, Mapping


class EnvManager:
    """Read and atomically persist small ``.env`` configuration files.

    The manager intentionally does not mutate ``os.environ``.  Values are
    returned to callers and can be applied with an explicit precedence policy.
    Files are written through ``os.replace`` and, where supported, receive
    owner-only permissions because they may contain API credentials.
    """

    _LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")

    def path_for(self, projects_root: str | None, project_name: str | None) -> str:
        if projects_root and project_name:
            return str(Path(projects_root) / project_name / ".env")
        return str(Path(".env"))

    @staticmethod
    def _unquote(value: str) -> str:
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            quote = value[0]
            inner = value[1:-1]
            if quote == '"':
                inner = inner.replace(r"\n", "\n").replace(r"\r", "\r").replace(r"\t", "\t")
                inner = inner.replace(r'\"', '"').replace(r"\\", "\\")
            return inner
        # A comment begins only after whitespace.  This keeps URL fragments and
        # tokens containing ``#`` intact while accepting common .env syntax.
        value = re.split(r"\s+#", value, maxsplit=1)[0]
        return value.strip()

    @staticmethod
    def _quote(value: str) -> str:
        value = str(value)
        if not value:
            return ""
        if re.fullmatch(r"[^\s#'\"\\]+", value):
            return value
        escaped = value.replace("\\", r"\\").replace('"', r'\"').replace("\n", r"\n")
        return f'"{escaped}"'

    def load(self, path: str | os.PathLike[str]) -> Dict[str, str]:
        env_path = Path(path).expanduser()
        if not env_path.exists():
            return {}
        data: Dict[str, str] = {}
        for raw in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            match = self._LINE.match(raw)
            if not match:
                continue
            data[match.group(1)] = self._unquote(match.group(2))
        return data

    def save(
        self,
        path: str | os.PathLike[str],
        updates: Mapping[str, object],
        *,
        replace: bool = False,
    ) -> None:
        """Persist values atomically.

        ``replace=False`` keeps existing keys and applies ``updates``.  With
        ``replace=True`` the supplied mapping becomes the complete file, which
        also makes deliberate key removal possible.
        """

        env_path = Path(path).expanduser()
        current: Dict[str, str] = {} if replace else self.load(env_path)
        for key, value in updates.items():
            normalized_key = str(key).strip()
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", normalized_key):
                raise ValueError(f"Nieprawidłowa nazwa zmiennej środowiskowej: {key!r}")
            current[normalized_key] = "" if value is None else str(value)

        lines = [f"{key}={self._quote(current[key])}" for key in sorted(current, key=str.casefold)]
        payload = "\n".join(lines) + ("\n" if lines else "")
        env_path.parent.mkdir(parents=True, exist_ok=True)

        fd, temporary_name = tempfile.mkstemp(prefix=f".{env_path.name}.", suffix=".tmp", dir=env_path.parent)
        temporary_path = Path(temporary_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                temporary_path.chmod(0o600)
            except OSError:
                pass
            os.replace(temporary_path, env_path)
            try:
                env_path.chmod(0o600)
            except OSError:
                pass
        finally:
            temporary_path.unlink(missing_ok=True)
