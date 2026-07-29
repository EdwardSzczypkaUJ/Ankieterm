# core/services/providers/base.py
from __future__ import annotations
from abc import ABC, abstractmethod
from typing import Dict, List, Tuple


class MMLProvider(ABC):
    """
    Base class for MML provider definitions.

    - fields():        configuration fields for the UI
    - requires_key():  does this provider need a secret key
    - can_fetch():     is "Fetch models" enabled at the moment
    - fetch_models():  (list_of_models, message_for_UI)
    - load_from_env(): read provider-specific params + model + temperature from env dict
    - build_env_updates(): build dict of env updates when saving defaults
    """

    name: str = "Base"

    @abstractmethod
    def fields(self) -> List[Dict[str, str]]:
        ...

    @abstractmethod
    def requires_key(self) -> bool:
        ...

    @abstractmethod
    def can_fetch(self, params: Dict[str, str]) -> bool:
        ...

    @abstractmethod
    def fetch_models(self, params: Dict[str, str]) -> Tuple[List[str], str]:
        ...

    # --- new helpers, can be overridden by providers ---

    def load_from_env(self, env: Dict[str, str]) -> Tuple[Dict[str, str], str, float]:
        """
        Default implementation:
        - no provider-specific params,
        - model from AI_MODEL,
        - temperature from AI_TEMPERATURE (fallback 0.2).
        Providers should override to map their own env keys.
        """
        model = env.get("AI_MODEL", "")  # GET 231
        try:
            temp = float(env.get("AI_TEMPERATURE", "0.2") or 0.2)  # GET 232
        except Exception:
            temp = 0.2
        return {}, model, temp

    def build_env_updates(
        self,
        params: Dict[str, str],
        model: str,
        temperature: float,
    ) -> Dict[str, str]:
        """
        Default implementation:
        - only global keys; provider-specific ones should be added in overrides.
        """
        return {
            "AI_PROVIDER": self.name,
            "AI_MODEL": (model or "").strip(),
            "AI_TEMPERATURE": f"{float(temperature):.1f}",
        }
