# core/services/providers/azure_openai_provider.py
from __future__ import annotations
from typing import Dict, List, Tuple
from .base import MMLProvider


class AzureOpenAIProvider(MMLProvider):
    name = "AzureOpenAI"

    def fields(self) -> List[Dict[str, str]]:
        return [
            {
                "name": "endpoint",
                "label": "Azure OpenAI Endpoint",
                "kind": "text",
                "placeholder": "https://<resource>.openai.azure.com",
                "default": "",
                "secret": False,
                "help": "Wymagane.",
                "optional": False,
            },
            {
                "name": "api_key",
                "label": "API key",
                "kind": "password",
                "placeholder": "<azure-key>",
                "default": "",
                "secret": True,
                "help": "Wymagane.",
                "optional": False,
            },
            {
                "name": "api_version",
                "label": "API version",
                "kind": "text",
                "placeholder": "2024-02-01",
                "default": "2024-02-01",
                "secret": False,
                "help": "Wymagane przez Azure.",
                "optional": False,
            },
        ]

    def requires_key(self) -> bool:
        return True

    def can_fetch(self, params: Dict[str, str]) -> bool:
        # brak listingu – tylko komunikat
        return bool(params.get("endpoint", "").strip()) and bool(  # GET 223
            params.get("api_key", "").strip()  # GET 224
        )

    def fetch_models(self, params: Dict[str, str]) -> Tuple[List[str], str]:
        return [], "Azure: wpisz nazwę deploymentu ręcznie (lista przez API użytkownika nie jest wspierana)."

    # --- .env helpers ---

    def load_from_env(self, env: Dict[str, str]) -> Tuple[Dict[str, str], str, float]:
        base_params, model, temp = super().load_from_env(env)

        endpoint = env.get("AZURE_OPENAI_ENDPOINT", "")  # GET 225
        api_key = env.get("AI_API_KEY", "") or env.get("AZURE_OPENAI_API_KEY", "")  # GET 226
        api_version = env.get("AZURE_OPENAI_API_VERSION", "2024-02-01")  # GET 227

        base_params.update(
            {
                "endpoint": endpoint or "",
                "api_key": api_key or "",
                "api_version": api_version or "2024-02-01",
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

        endpoint = (params.get("endpoint") or "").strip()  # GET 228
        api_key = (params.get("api_key") or "").strip()  # GET 229
        api_version = (params.get("api_version") or "").strip()  # GET 230

        if endpoint:
            u["AZURE_OPENAI_ENDPOINT"] = endpoint
        if api_key:
            u["AI_API_KEY"] = api_key
        if api_version:
            u["AZURE_OPENAI_API_VERSION"] = api_version

        return u
