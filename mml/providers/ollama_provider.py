# core/services/providers/ollama_provider.py
from __future__ import annotations
from typing import Dict, List, Tuple
import requests
from .base import MMLProvider


class OllamaProvider(MMLProvider):
    name = "Ollama"

    def fields(self) -> List[Dict[str, str]]:
        return [
            {
                "name": "host",
                "label": "Ollama host",
                "kind": "text",
                "placeholder": "http://localhost:11434",
                "default": "http://localhost:11434",
                "secret": False,
                "help": "",
                "optional": False,
            },
        ]

    def requires_key(self) -> bool:
        return False

    def can_fetch(self, params: Dict[str, str]) -> bool:
        return bool(params.get("host", "").strip())  # GET 246

    def fetch_models(self, params: Dict[str, str]) -> Tuple[List[str], str]:
        host = (params.get("host", "") or "http://localhost:11434").rstrip("/")  # GET 247
        try:
            r = requests.get(f"{host}/api/tags", timeout=10)  # GET 248
            if r.status_code != 200:
                return [], f"HTTP {r.status_code}: {r.text[:200]}"
            data = r.json()
            models = sorted(
                [m.get("name", "") for m in data.get("models", []) if m.get("name")]  # GET 249
            )
            return models, f"Pobrano {len(models)} modeli z Ollama."
        except Exception as e:
            return [], f"Fetch failed: {e}"

    # --- .env helpers ---

    def load_from_env(self, env: Dict[str, str]) -> Tuple[Dict[str, str], str, float]:
        base_params, model, temp = super().load_from_env(env)

        host = env.get("OLLAMA_HOST") or "http://localhost:11434"  # GET 250

        base_params.update(
            {
                "host": host or "http://localhost:11434",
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

        host = (params.get("host") or "").strip()  # GET 251
        if host:
            u["OLLAMA_HOST"] = host

        return u
