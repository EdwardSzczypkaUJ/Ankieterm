# core/services/providers/openai_provider.py
from __future__ import annotations
from typing import Dict, List, Tuple
import requests

from core.http_header_safety import inspect_header_value, require_safe_header_value

from .base import MMLProvider


class OpenAIProvider(MMLProvider):
    name = "OpenAI"

    def fields(self) -> List[Dict[str, str]]:
        return [
            {
                "name": "api_key",
                "label": "API key",
                "kind": "password",
                "placeholder": "sk-...",
                "default": "",
                "secret": True,
                "help": "",
                "optional": False,
            },
            {
                "name": "base_url",
                "label": "Base URL (optional)",
                "kind": "text",
                "placeholder": "https://api.openai.com/v1",
                "default": "https://api.openai.com/v1",
                "secret": False,
                "help": "",
                "optional": True,
            },
        ]

    def requires_key(self) -> bool:
        return True

    def can_fetch(self, params: Dict[str, str]) -> bool:
        api_key = str(params.get("api_key", "") or "").strip()
        return bool(api_key) and inspect_header_value(
            api_key,
            field="OpenAI API key",
            required=True,
            reject_whitespace=True,
        ) is None  # GET 252

    def fetch_models(self, params: Dict[str, str]) -> Tuple[List[str], str]:
        try:
            api_key = require_safe_header_value(
                params.get("api_key", ""),
                field="OpenAI API key",
                required=True,
                reject_whitespace=True,
            )
        except ValueError as exc:
            return [], f"Invalid provider configuration: {exc}"  # GET 253
        base_url = (params.get("base_url", "") or "https://api.openai.com/v1").rstrip("/")  # GET 254
        try:
            r = requests.get(  # GET 255
                f"{base_url}/models",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=10,
            )
            if r.status_code != 200:
                return [], f"HTTP {r.status_code}: {r.text[:200]}"
            data = r.json()
            ids = sorted(
                [m.get("id", "") for m in data.get("data", []) if m.get("id")]  # GET 256
            )
            return ids, f"Fetched {len(ids)} models from OpenAI."
        except Exception as e:
            return [], f"Fetch failed: {e}"

    # --- .env helpers ---

    def load_from_env(self, env: Dict[str, str]) -> Tuple[Dict[str, str], str, float]:
        base_params, model, temp = super().load_from_env(env)

        api_key = env.get("OPENAI_API_KEY") or env.get("AI_API_KEY", "")  # GET 257
        base_url = env.get("AI_BASE_URL") or "https://api.openai.com/v1"  # GET 258

        base_params.update(
            {
                "api_key": api_key or "",
                "base_url": base_url or "https://api.openai.com/v1",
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

        api_key = (params.get("api_key") or "").strip()  # GET 259
        base_url = (params.get("base_url") or "").strip()  # GET 260

        if api_key:
            u["OPENAI_API_KEY"] = api_key
            u["AI_API_KEY"] = api_key
        if base_url:
            u["AI_BASE_URL"] = base_url

        return u
