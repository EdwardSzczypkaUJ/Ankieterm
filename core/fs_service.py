from __future__ import annotations

from pathlib import Path
import json
import shutil
import re

ANALYSIS_FILES = (
    "meta.json",
)

_ANALYSIS_META = "meta.json"


class ProjectFS:
    """
    Filesystem service for project / analysis management.
    Analysis directories are identified explicitly by meta.json:
        { "kind": "analysis", "name": "<analysis name>" }
    """

    def _safe_name(self, name: str) -> str:
        s = (name or "").strip()
        s = re.sub(r"[\\/:*?\"<>|]+", "_", s)
        s = re.sub(r"\s+", " ", s).strip()
        return s or "untitled"

    def _ensure_dir(self, path: str | Path) -> Path:
        p = Path(path).resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p

    def create_project(self, root_dir: str | Path, project_name: str) -> str:
        root = self._ensure_dir(root_dir)
        name = self._safe_name(project_name)
        dst = root / name
        dst.mkdir(parents=True, exist_ok=False)
        return str(dst)

    def create_folder(self, parent_dir: str | Path, folder_name: str) -> str:
        parent = self._ensure_dir(parent_dir)
        name = self._safe_name(folder_name)
        dst = parent / name
        dst.mkdir(parents=True, exist_ok=False)
        return str(dst)

    def _write_analysis_meta(self, analysis_dir: Path, analysis_name: str) -> None:
        meta = {
            "kind": "analysis",
            "name": analysis_name,
        }
        (analysis_dir / _ANALYSIS_META).write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def create_analysis(self, parent_dir: str | Path, analysis_name: str) -> str:
        parent = self._ensure_dir(parent_dir)
        name = self._safe_name(analysis_name)
        dst = parent / name
        dst.mkdir(parents=True, exist_ok=False)
        self._write_analysis_meta(dst, name)
        return str(dst)

    def duplicate_analysis(self, src_analysis_dir: str | Path, new_name: str) -> str:
        src = Path(src_analysis_dir).resolve()
        if not src.is_dir():
            raise FileNotFoundError(f"Analysis directory not found: {src}")

        dst = src.parent / self._safe_name(new_name)
        if dst.exists():
            raise FileExistsError(f"Target already exists: {dst}")

        shutil.copytree(src, dst)
        self._write_analysis_meta(dst, dst.name)
        return str(dst)

    def delete_dir(self, abs_dir: str | Path) -> None:
        p = Path(abs_dir).resolve()
        if not p.exists():
            return
        if not p.is_dir():
            raise NotADirectoryError(str(p))
        shutil.rmtree(p)

    def is_analysis_dir(self, abs_dir: str | Path) -> bool:
        p = Path(abs_dir).resolve()
        if not p.is_dir():
            return False
        meta = p / _ANALYSIS_META
        if not meta.exists():
            return False
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
            return isinstance(data, dict) and data.get("kind") == "analysis"
        except Exception:
            return False
