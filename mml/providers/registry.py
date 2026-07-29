# core/services/providers/registry.py
from __future__ import annotations
from typing import Dict, Optional

import importlib
import inspect
import pkgutil

from core.kernel import AppKernel
from .base import MMLProvider

# cache – żeby nie skanować za każdym razem
_PROVIDERS_REGISTRY: Dict[str, MMLProvider] | None = None


def _resolve_package_from_config() -> str:
    """
    Reads providers package from config.json.

    In config.json:
      "mml": {
        "providers_path": "core/services/providers"
        // or directly "core.services.providers"
      }

    Both forms are accepted – slash or dots.
    """
    kernel = AppKernel.get()  # GET 261
    cfg = getattr(kernel, "config", {}) or {}
    mml_cfg = cfg.get("mml", {}) or {}  # GET 262

    raw = mml_cfg.get("providers_path") or "core/services/providers"  # GET 263
    # allow both "core/services/providers" and "core.services.providers"
    if "/" in raw or "\\" in raw:
        raw = raw.replace("\\", "/").strip("/").replace("/", ".")
    return raw


def _discover_providers() -> Dict[str, MMLProvider]:
    """
    Dynamically scans the providers package and instantiates all subclasses
    of MMLProvider found in modules (excluding base/registry).
    """
    package_name = _resolve_package_from_config()
    providers: Dict[str, MMLProvider] = {}

    try:
        pkg = importlib.import_module(package_name)
    except Exception as e:
        # fail-safe: no providers if import dies
        # (DebugConsole / Status mogą to później wychwycić)
        # print(f"[MML] Failed to import package '{package_name}': {e}")
        return providers

    # iterate over modules in the package directory
    for modinfo in pkgutil.iter_modules(pkg.__path__):
        mod_name = modinfo.name
        if mod_name.startswith("_"):
            continue
        if mod_name in ("base", "registry"):
            continue

        full_name = f"{package_name}.{mod_name}"

        try:
            module = importlib.import_module(full_name)
        except Exception:
            # jeśli jakiś provider się wywali – ignorujemy tylko ten moduł
            continue

        # find subclasses of MMLProvider
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if not issubclass(obj, MMLProvider):
                continue
            if obj is MMLProvider:
                continue

            try:
                inst = obj()
            except Exception:
                continue

            # klucz = inst.name (czyli "OpenAI", "Mistral", "Custom", …)
            key = getattr(inst, "name", None) or obj.__name__
            providers[key] = inst

    return providers


def _get_registry() -> Dict[str, MMLProvider]:
    global _PROVIDERS_REGISTRY
    if _PROVIDERS_REGISTRY is None:
        _PROVIDERS_REGISTRY = _discover_providers()
    return _PROVIDERS_REGISTRY


# public API – zachowujemy stare nazwy

# To, co wcześniej miałeś jako stały słownik.
PROVIDERS_REGISTRY: Dict[str, MMLProvider] = _get_registry()


def get_provider(name: str) -> Optional[MMLProvider]:
    """
    Returns provider instance by name (e.g. "OpenAI", "Mistral").
    """
    return _get_registry().get(name)  # GET 264
