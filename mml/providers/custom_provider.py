# core/services/providers/custom_provider.py
from __future__ import annotations
from typing import Dict, List, Tuple
from .base import MMLProvider


class CustomProvider(MMLProvider):
    name = "Custom"

    def fields(self) -> List[Dict[str, str]]:
        return [
            {
                "name": "models_csv",
                "label": "Models (CSV)",
                "kind": "text",
                "placeholder": "my-model-1,my-model-2",
                "default": "",
                "secret": False,
                "help": "Wpisz listę modeli po przecinku i kliknij Fetch.",
                "optional": False,
            },
        ]

    def requires_key(self) -> bool:
        return False

    def can_fetch(self, params: Dict[str, str]) -> bool:
        return bool(params.get("models_csv", "").strip())  # GET 233

    def fetch_models(self, params: Dict[str, str]) -> Tuple[List[str], str]:
        csv = params.get("models_csv", "")  # GET 234
        models = [m.strip() for m in csv.split(",") if m.strip()] if csv else []
        return models, f"Wczytano {len(models)} modeli (CSV)."

    # --- .env helpers ---

    def load_from_env(self, env: Dict[str, str]) -> Tuple[Dict[str, str], str, float]:
        base_params, model, temp = super().load_from_env(env)
        csv_val = env.get("AI_MODELS_CSV", "")  # GET 235
        base_params.update({"models_csv": csv_val or ""})
        return base_params, model, temp

    def build_env_updates(
        self,
        params: Dict[str, str],
        model: str,
        temperature: float,
    ) -> Dict[str, str]:
        u = super().build_env_updates(params, model, temperature)
        csv_val = (params.get("models_csv") or "").strip()  # GET 236
        if csv_val:
            u["AI_MODELS_CSV"] = csv_val
        return u
