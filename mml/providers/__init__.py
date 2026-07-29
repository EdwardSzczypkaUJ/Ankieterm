from __future__ import annotations
from typing import Dict, Optional
from importlib import import_module
import pkgutil

from .base import MMLProvider

# Global registry
_PROVIDERS: Dict[str, MMLProvider] = {}
_CONFIGURED: bool = False


def _fallback_registry() -> Dict[str, MMLProvider]:
    """
    Fallback: jeżeli nie skonfigurowano pathu w configu,
    ładujemy providerów „po staremu”, na sztywno.
    """
    from .openai_provider import OpenAIProvider
    from .mistral_provider import MistralProvider
    from .anthropic_provider import AnthropicProvider
    from .ollama_provider import OllamaProvider
    from .azure_openai_provider import AzureOpenAIProvider
    from .custom_provider import CustomProvider

    return {
        "OpenAI":      OpenAIProvider(),
        "Mistral":     MistralProvider(),
        "Anthropic":   AnthropicProvider(),
        "Ollama":      OllamaProvider(),
        "AzureOpenAI": AzureOpenAIProvider(),
        "Custom":      CustomProvider(),
    }


def configure_from_package(package_name: str) -> None:
    """
    Dynamiczne ładowanie wszystkich klas MMLProvider z pakietu,
    np. package_name = "mml.providers".

    W configu wpisujesz nazwę pakietu (DOTTED PATH), a nie ścieżkę katalogu.
    """
    global _PROVIDERS, _CONFIGURED
    try:
        pkg = import_module(package_name)
    except Exception:
        # If dynamic discovery fails, preserve the built-in provider registry.
        _PROVIDERS = _fallback_registry()
        _CONFIGURED = True
        return

    reg: Dict[str, MMLProvider] = {}

    # Przejdź po wszystkich modułach w pakiecie
    for info in pkgutil.iter_modules(pkg.__path__):
        try:
            mod = import_module(f"{package_name}.{info.name}")
        except Exception:
            continue

        for obj in mod.__dict__.values():
            if (
                isinstance(obj, type)
                and issubclass(obj, MMLProvider)
                and obj is not MMLProvider
            ):
                inst = obj()
                reg[inst.name] = inst

    if not reg:
        # nic nie znaleziono → fallback
        reg = _fallback_registry()

    _PROVIDERS = reg
    _CONFIGURED = True


def _ensure_loaded() -> None:
    global _PROVIDERS, _CONFIGURED
    if _CONFIGURED:
        return
    # Jeśli nikt nie zawołał configure_from_package(), ładujemy fallback
    _PROVIDERS = _fallback_registry()
    _CONFIGURED = True


def get_all_providers() -> Dict[str, MMLProvider]:
    _ensure_loaded()
    return dict(_PROVIDERS)


def get_provider(name: str) -> Optional[MMLProvider]:
    _ensure_loaded()
    return _PROVIDERS.get(name)  # GET 265
