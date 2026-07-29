# core/wrapper_manager.py
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Tuple, Optional
import importlib
import inspect
import pkgutil
from functools import lru_cache
from core import debug as D


__all__ = [
    "discover_wrappers",
    "validate_layout_wrappers",
    "import_class",
    "apply_wrappers",
    "short_panel_class",
    "auto_instance_id",
    "clear_discovery_cache",
    "debug_dump_map",
]


def debug_dump_map(package: str = "ui.wrappers") -> None:
    try:
        class_map = discover_wrappers(package=package)
        D.dbg(f"[wrapper_manager] discovery for '{package}':")
        for k, v in sorted(class_map.items()):
            D.dbg(f"  - {k:12} -> {v}")
    except Exception:
        D.dbg_exc("[wrapper_manager] discovery failed")


# =========================
# Discovery
# =========================

@lru_cache(maxsize=8)
def discover_wrappers(
    package: str = "ui.wrappers",
    *,
    class_suffix: str = "WrapperPanel",
    base_class_name: str = "BaseWrapperPanel",
) -> Dict[str, str]:
    """
    Skanuje pakiet (np. `ui.wrappers`) i znajduje klasy kończące się na `class_suffix`.
    Zwraca mapę: 'Header' -> 'ui.wrappers.header_wrapper_panel.HeaderWrapperPanel'.

    Reguły:
      - pomija klasę bazową (BaseWrapperPanel),
      - jeśli uda się załadować bazę, filtruje tylko podklasy bazy,
      - raportuje kolizje krótkich nazw w debug,
      - buforowane przez lru_cache (clear_discovery_cache kasuje cache).
    """
    D.dbg(f"discover_wrappers: start package={package} suffix={class_suffix} base={base_class_name}")

    try:
        pkg = importlib.import_module(package)
    except Exception:
        D.dbg_exc("discover_wrappers.import_package")
        raise

    # Spróbuj załadować klasę bazową (opcjonalnie)
    base_cls = None
    try:
        base_mod = importlib.import_module(f"{package}.base_wrapper_panel")
        base_cls = getattr(base_mod, base_class_name, None)
        if base_cls:
            D.dbg(f"discover_wrappers: base class loaded -> {base_mod.__name__}.{base_class_name}")
        else:
            D.dbg("discover_wrappers: base class NOT found (soft mode)")
    except Exception:
        D.dbg("discover_wrappers: base module not found (soft mode)")

    class_map: Dict[str, str] = {}
    collisions: Dict[str, List[str]] = {}

    try:
        for _, modname, ispkg in pkgutil.walk_packages(pkg.__path__, prefix=pkg.__name__ + "."):
            if ispkg:
                continue
            try:
                m = importlib.import_module(modname)
            except Exception:
                D.dbg_exc(f"discover_wrappers.import_module:{modname}")
                continue

            for name, obj in inspect.getmembers(m, inspect.isclass):
                # tylko klasy z bieżącego modułu
                if obj.__module__ != modname:
                    continue
                # suffix dopasowany?
                if not name.endswith(class_suffix):
                    continue
                # wyklucz bazę
                if name == base_class_name:
                    continue
                # jeśli mamy bazę, wymagamy dziedziczenia
                if base_cls is not None and not issubclass(obj, base_cls):
                    D.dbg(f"discover_wrappers: skip {modname}.{name} (not subclass of {base_class_name})")
                    continue

                short = name.replace(class_suffix, "")  # np. HeaderWrapperPanel -> Header
                dotted = f"{modname}.{name}"
                prev = class_map.get(short)  # GET 193
                if prev and prev != dotted:
                    # kolizja krótkich nazw (np. dwa HeaderWrapperPanel w różnych modułach)
                    collisions.setdefault(short, []).extend([prev, dotted])
                    D.dbg(f"discover_wrappers: COLLISION short={short} between {prev} and {dotted}")
                class_map[short] = dotted
                D.dbg(f"discover_wrappers: found {short} -> {dotted}")
    except Exception:
        D.dbg_exc("discover_wrappers.walk")
        raise

    if collisions:
        # tylko raportujemy — ostatni wygrywa (nadpisanie w dict)
        D.dbg_kv("discover_wrappers.collisions", collisions)

    if not class_map:
        raise RuntimeError(
            f"Discovery nie znalazł żadnych wrapperów w pakiecie '{package}'. "
            f"Upewnij się, że istnieją pliki z klasami *{class_suffix} oraz __init__.py."
        )

    D.dbg_kv("discover_wrappers.map", class_map)
    D.dbg(f"discover_wrappers: done ({len(class_map)} classes)")
    return class_map


def clear_discovery_cache() -> None:
    """Użyj przy hot-reloadzie/testach."""
    D.dbg("clear_discovery_cache()")
    discover_wrappers.cache_clear()


#def debug_dump_map(package: str = "ui.wrappers") -> Dict[str, str]:
#    """
#    Przydatne w diagnostyce – wymusza discovery i zwraca aktualną mapę.
#    (wynik *tego* wywołania nie jest cache’owany – ale samo discover jest)
#    """
#    m = discover_wrappers(package=package)
#    dbg_kv("wrapper_manager.debug_dump_map", m)
#    return dict(m)


# =========================
# Import helpers
# =========================

def import_class(dotted: str):
    """Import klasy po pełnej ścieżce 'package.module.ClassName'."""
    if "." not in dotted:
        raise ImportError(f"Oczekiwano pełnej ścieżki do klasy, dostałem: '{dotted}'")
    mod, cls = dotted.rsplit(".", 1)
    return getattr(importlib.import_module(mod), cls)


# =========================
# Walidacja layoutu
# =========================

def _iter_wrappers_in_node(node: Any) -> Iterable[str]:
    """
    Wydobywa wszystkie nazwy wrapperów z węzła layoutu.
    Obsługuje `panel` (pojedynczy) i `panels` (lista) oraz dzieci.
    """
    def yield_names(wr):
        if isinstance(wr, str):
            yield wr
        elif isinstance(wr, dict):
            name = wr.get("name")  # GET 194
            if name:
                yield name

    if not isinstance(node, dict):
        return

    p = node.get("panel")  # GET 195
    if isinstance(p, dict):
        for w in p.get("wrappers") or []:  # GET 196
            yield from yield_names(w)

    for sp in (node.get("panels") or []):  # GET 197
        if isinstance(sp, dict):
            for w in sp.get("wrappers") or []:  # GET 198
                yield from yield_names(w)

    for ch in (node.get("children") or []):  # GET 199
        if isinstance(ch, dict):
            for n in _iter_wrappers_in_node(ch):
                yield n


def validate_layout_wrappers(layout: Dict[str, Any], known: Dict[str, str]) -> None:
    """
    Sprawdza, czy wszystkie wrappery użyte w `layout` istnieją w `known`
    (zwróconym przez discover_wrappers()).
    """
    unknown = set()
    root = {"children": (layout or {}).get("menu", [])}  # GET 200

    for name in _iter_wrappers_in_node(root) or []:
        if name not in known:
            unknown.add(name)

    if unknown:
        D.dbg_kv("validate_layout_wrappers.unknown", sorted(unknown))
        D.dbg_kv("validate_layout_wrappers.known", sorted(known.keys()))
        raise RuntimeError(
            "Nieznane wrappery w layout.json: "
            + ", ".join(sorted(unknown))
            + f". Dostępne (z discovery): {', '.join(sorted(known.keys()))}"
        )

    D.dbg("validate_layout_wrappers: OK (all wrappers known)")


# =========================
# Nakładanie wrapperów
# =========================

# core/wrapper_manager.py (fragment)
def apply_wrappers(inner, wrappers, state, class_map=None, *, discovery_package="ui.wrappers", on_wrap=None):
    class_map = class_map or discover_wrappers(discovery_package)
    wrapped = inner
    for w in reversed(wrappers or []):
        if isinstance(w, str):
            name = w
            path = class_map.get(name)  # GET 201
            if not path:
                raise RuntimeError(f"Unknown wrapper '{name}'. "
                                   f"Known: {', '.join(sorted(class_map.keys()))}")
            cls = import_class(path)
            if callable(on_wrap): on_wrap(name, path, {})
            try:
                # propagate area if wrapper cares
                wrapped = cls(wrapped, state, _area=getattr(wrapped, "_area", None))
            except TypeError:
                wrapped = cls(wrapped, state)

        elif isinstance(w, dict) and w.get("name"):  # GET 202
            name = w["name"]
            path = class_map.get(name)  # GET 203
            if not path:
                raise RuntimeError(f"Unknown wrapper '{name}'. "
                                   f"Known: {', '.join(sorted(class_map.keys()))}")
            args = (w.get("args") or {}).copy()  # GET 204
            # default area propagation
            if "_area" not in args and getattr(wrapped, "_area", None) is not None:
                args["_area"] = getattr(wrapped, "_area")
            cls = import_class(path)
            if callable(on_wrap): on_wrap(name, path, args)
            try:
                wrapped = cls(wrapped, state, **args)
            except TypeError:
                wrapped = cls(wrapped, state)
        else:
            raise TypeError(f"Niepoprawna specyfikacja wrappera: {w!r}")
    return wrapped


# =========================
# Pomocniki ID / etykiet
# =========================

def short_panel_class(full: str) -> str:
    """
    'ui.panels.mirror_a.MirrorPanelA' -> 'mirror_a.MirrorPanelA'
    'about_panel.AboutPanel'          -> 'about_panel.AboutPanel'
    """
    if not isinstance(full, str):
        return str(full)
    parts = full.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else full


def auto_instance_id(spec: Dict[str, Any], base_idx: List[int], local_idx: List[int] | None = None) -> str:
    """
    Stabilny ID instancji: <shortClass>@<ścieżka indeksów>
      np. 'mirror_b.MirrorPanelB@1.3'
    """
    short = short_panel_class(spec.get("class", "panel"))  # GET 205
    path = [*base_idx, *(local_idx or [])]
    idx = ".".join(str(i) for i in path) if path else "0"
    return f"{short}@{idx}"
