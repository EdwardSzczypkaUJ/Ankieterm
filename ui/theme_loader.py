from __future__ import annotations
from typing import Dict, List
from pathlib import Path
import json
import csv


# Base dir = project root (one level above ui/)
_BASE_DIR = Path(__file__).resolve().parents[1]
_THEMES_DIR = _BASE_DIR / "themes"

_THEMES_CACHE: Dict[str, Dict[str, str]] | None = None


class ColorTheme:
    def __init__(self, tokens: Dict[str, str]):
        self.tokens = tokens

    @classmethod
    def from_csv(cls, path: str) -> "ColorTheme":
        tokens: Dict[str, str] = {}
        with open(path, "r", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                tokens[row["token"]] = row["value"]
        return cls(tokens)

    @classmethod
    def from_json(cls, path: str) -> "ColorTheme":
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError(f"{path} must contain a JSON object (token -> value).")
        tokens = {str(k).strip(): str(v).strip() for k, v in data.items()}
        return cls(tokens)


def _load_tokens(tokens_path: str) -> Dict[str, str]:
    ext = Path(tokens_path).suffix.lower()
    if ext == ".json":
        return ColorTheme.from_json(tokens_path).tokens
    if ext == ".csv":
        return ColorTheme.from_csv(tokens_path).tokens
    raise ValueError(f"Unsupported token file extension: {tokens_path!r}")


def discover_themes() -> Dict[str, Dict[str, str]]:
    """
    Scan the themes directory and build a map:
        display_name -> { "css": <path>, "tokens": <path> }

    - CSS template is assumed to be styles.css in the same directory.
    - Any *.json or *.csv file (except colors.csv) is treated as a theme.
    """
    global _THEMES_CACHE
    if _THEMES_CACHE is not None:
        return _THEMES_CACHE

    themes: Dict[str, Dict[str, str]] = {}

    if not _THEMES_DIR.exists():
        _THEMES_CACHE = themes
        return themes

    css_path = _THEMES_DIR / "styles.css"
    token_files: List[Path] = []

    for p in _THEMES_DIR.iterdir():
        if not p.is_file():
            continue
        ext = p.suffix.lower()
        if ext not in {".json", ".csv"}:
            continue
        if p.name.lower() == "colors.csv":
            # helper file – not a separate theme
            continue
        token_files.append(p)

    for p in sorted(token_files, key=lambda x: x.name.lower()):
        # e.g. dark.json -> Dark, funky.json -> Funky, fun_blue.json -> Fun_blue
        stem = p.stem
        if not stem:
            continue
        display_name = stem[0].upper() + stem[1:]
        themes[display_name] = {
            "css": str(css_path),
            "tokens": str(p),
        }

    _THEMES_CACHE = themes
    return themes


def get_theme_names() -> List[str]:
    """Return sorted list of discovered theme display names."""
    return sorted(discover_themes().keys())


def get_active_theme(name: str | None) -> Dict[str, str]:
    """
    Return theme record for given name, falling back to:
      - first discovered theme, or
      - dummy paths if nothing exists.
    """
    themes = discover_themes()
    if not themes:
        return {
            "css": str(_THEMES_DIR / "styles.css"),
            "tokens": str(_THEMES_DIR / "dark.json"),
        }

    all_names = sorted(themes.keys())
    if not name or name not in themes:
        name = all_names[0]
    return themes[name]


def inject_theme_from_files(st, css_template_path: str, tokens_path: str) -> None:
    """Load tokens, apply them to CSS template and inject into Streamlit."""
    tokens = _load_tokens(tokens_path)
    css_template = Path(css_template_path).read_text(encoding="utf-8")

    try:
        css = css_template.format(**tokens)
    except KeyError as e:
        missing = str(e).strip("'")
        raise KeyError(
            f"Missing token '{missing}' in {tokens_path}. "
            f"Add it to the theme file."
        )

    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)
