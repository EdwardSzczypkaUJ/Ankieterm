# core/services/providers/anthropic_provider.py
from __future__ import annotations
from typing import Dict, List, Tuple
from .base import MMLProvider


class AnthropicProvider(MMLProvider):
    name = "Anthropic"

    def fields(self) -> List[Dict[str, str]]:
        return [
            {
                "name": "api_key",
                "label": "API key",
                "kind": "password",
                "placeholder": "anthropic-...",
                "default": "",
                "secret": True,
                "help": "",
                "optional": False,
            },
        ]

    def requires_key(self) -> bool:
        return True

    def can_fetch(self, params: Dict[str, str]) -> bool:
        # brak publicznego listingu – pokaż referencyjną listę
        return True

    def fetch_models(self, params: Dict[str, str]) -> Tuple[List[str], str]:
        models = [
            "claude-3-5-sonnet",
            "claude-3-5-haiku",
            "claude-3-opus",
            "claude-3-haiku",
        ]
        return models, "Anthropic: lista referencyjna (brak publicznego endpointu listującego)."

    # --- .env helpers ---

    def load_from_env(self, env: Dict[str, str]) -> Tuple[Dict[str, str], str, float]:
        base_params, model, temp = super().load_from_env(env)

        api_key = env.get("ANTHROPIC_API_KEY") or env.get("AI_API_KEY", "")  # GET 221

        base_params.update(
            {
                "api_key": api_key or "",
            }
        )
        return base_params, model, temp

    def build_env_updates(
        self,
        params: Dict[str, str],
        model: str,
        temperature: float,
    ) -> Dict[str, str]:
        u = super().build_env_updates(params, model, temperature)

        api_key = (params.get("api_key") or "").strip()  # GET 222
        if api_key:
            u["ANTHROPIC_API_KEY"] = api_key
            u["AI_API_KEY"] = api_key

        return u
