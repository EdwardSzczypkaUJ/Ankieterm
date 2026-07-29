from __future__ import annotations
from typing import Any, Dict, List, Tuple
from pathlib import Path
import json  # still here if you later need it for debugging

import streamlit as st

from ui.panels.base_panel import BasePanel
from ui.widgets import Widgets as W
from core.shared_var import SharedVar
from core import status as S
from core import event_bus as E
from core.i18n import _tr

from core.env_manager import EnvManager
from mml.providers import get_all_providers


class MMLSettingsPanel(BasePanel):
    """
    Panel konfiguracji MML (.env):

    - Provider wybierany z dynamicznego registry (mml.providers).
    - Pola konfiguracyjne brane z provider.fields().
    - Fetch models → lista modeli w session_state (mml.models).
    - Model + temperatura → zapis do .env.
    - Ścieżka .env brana z AppState:
        - mml.env_root (jeśli istnieje) + mml.env_name,
        - albo (projects_root, project_name) przez EnvManager.path_for(),
        - albo ".env" w aktualnym katalogu.
    """

    key = "mml_settings"

    def __init__(self, state=None):
        super().__init__(state=state)

        # główne ustawienia (persistent)
        self._provider = SharedVar("mml.provider",    default="OpenAI", persist=True)
        self._model    = SharedVar("mml.model",       default="",       persist=True)
        self._temp     = SharedVar("mml.temperature", default=1.0,      persist=True)

        # flaga: czy już zsynchronizowaliśmy SharedVar z .env
        self._synced_from_env = SharedVar(
            "mml.env.synced", default=False, persist=False
        )

        # centralny manager .env
        self._env_mgr = EnvManager()

    # ---------- ControlPanel spec ----------

    def control_spec(self) -> Dict[str, Any]:
        providers = get_all_providers()
        names = sorted(providers.keys()) or ["OpenAI"]
        current = self._provider.get(trace="SVGET_0166") or names[0]  # GET 409

        return {
            "MML • Provider": {
                "type": "select",
                "shared": self._provider.name(),
                "options": names,
                "default": current,
            },
            "MML • Model": {
                "type": "text",
                "shared": self._model.name(),
                "default": self._model.get(trace="SVGET_0167") or "",  # GET 410
            },
            "MML • Temperature": {
                "type": "number",
                "shared": self._temp.name(),
                "default": float(self._temp.get(trace="SVGET_0168") or 1.0),  # GET 411
                "min_value": 0.0,
                "max_value": 2.0,
                "step": 0.1,
            },
        }

    # ---------- Helpers ----------

    def _env_path_and_data(self) -> Tuple[Path, Dict[str, str]]:
        """
        Ustala ścieżkę do .env na podstawie AppState i wczytuje dane.

        Priorytet:
          1) mml.env_root + mml.env_name (podane w config.json → AppKernel)
          2) EnvManager.path_for(projects_root, project_name)
          3) ".env" w bieżącym katalogu

        Nic nie czytamy z self.state.settings, tylko AppState.
        """
        # 1) Próba z mml.env_root + mml.env_name
        env_root = self.state.get("mml.env_root")  # GET 412
        env_name = self.state.get("mml.env_name") or ".env"  # GET 413

        if env_root:
            root_path = Path(env_root).expanduser()
            env_path = root_path / env_name
        else:
            # 2) Fallback: projects_root + project_name via EnvManager
            projects_root = self.state.get("projects_root")  # GET 414
            project_name = (
                self.state.get("project_name") or self.state.get("current_project")  # GET 415
            )
            env_path_str = self._env_mgr.path_for(projects_root, project_name)
            env_path = Path(env_path_str)

        data = self._env_mgr.load(str(env_path))
        return env_path, data

    def _sync_from_env_once(self, env: Dict[str, str]) -> None:
        """
        Jednorazowo synchronizuje SharedVar z .env (jeśli wartości są puste).
        Nie nadpisuje tego, co użytkownik już ustawił.
        """
        if bool(self._synced_from_env.get(trace="SVGET_0169")):  # GET 416
            return

        prov = env.get("MML_PROVIDER", "").strip()  # GET 417
        if prov and not (self._provider.get(trace="SVGET_0170") or "").strip():  # GET 418
            self._provider.set(prov, trace="SVSET_0020")  # SET 41

        model = env.get("MML_MODEL", "").strip()  # GET 419
        if model and not (self._model.get(trace="SVGET_0171") or "").strip():  # GET 420
            self._model.set(model, trace="SVSET_0021")  # SET 42

        try:
            temp_str = env.get("MML_TEMPERATURE", "").strip()  # GET 421
            if temp_str and (self._temp.get(trace="SVGET_0172") is None or self._temp.get(trace="SVGET_0173") == 1.0):  # GET 422
                self._temp.set(float(temp_str), trace="SVSET_0022")  # SET 43
        except Exception:
            pass

        # provider-specific: MML_<PROV>_<FIELD>
        providers = get_all_providers()
        current_prov_name = self._provider.get(trace="SVGET_0174") or ""  # GET 423
        provider = providers.get(current_prov_name)  # GET 424
        if provider:
            for field in provider.fields():
                fname = field.get("name") or ""  # GET 425
                if not fname:
                    continue
                key = f"MML_{current_prov_name.upper()}_{fname.upper()}"
                val = env.get(key)  # GET 426
                if val is None:
                    continue
                shared = SharedVar(
                    f"mml.{current_prov_name}.{fname}",
                    default=field.get("default", ""),  # GET 427
                    persist=True,
                )
                if not (shared.get(trace="SVGET_0175") or "").strip():  # GET 428
                    shared.set(val, trace="SVSET_0023")  # SET 44

        self._synced_from_env.set(True, trace="SVSET_0024")  # SET 45

    def _build_provider_params(self, provider_name: str) -> Dict[str, str]:
        """
        Tworzy słownik parametrów (name → value) dla aktywnego providera,
        na podstawie SharedVarów (mml.<provider>.<field>).
        """
        params: Dict[str, str] = {}
        providers = get_all_providers()
        provider = providers.get(provider_name)  # GET 429
        if not provider:
            return params

        for field in provider.fields():
            fname = field.get("name") or ""  # GET 430
            if not fname:
                continue
            shared = SharedVar(
                f"mml.{provider_name}.{fname}",
                default=field.get("default", ""),  # GET 431
                persist=True,
            )
            params[fname] = str(shared.get(trace="SVGET_0176") or "").strip()  # GET 432

        return params

    def _save_env(
        self,
        env_path: Path,
        env: Dict[str, str],
        provider_name: str,
        params: Dict[str, str],
        model: str,
        temperature: float,
    ) -> Tuple[bool, str]:
        """
        Zapisuje .env:

        - MML_PROVIDER
        - MML_MODEL
        - MML_TEMPERATURE
        - MML_<PROVIDER>_<FIELD>

        Używa EnvManager.save(), ale poprzednio wczytane `env` traktuje jako bazę,
        więc nie gubimy innych kluczy (np. DB_URL, itp.).
        """
        new_env = dict(env)  # kopiujemy wszystko, nic nie gubimy

        # Provider + model + temperatura
        new_env["MML_PROVIDER"] = provider_name

        if model:
            new_env["MML_MODEL"] = model
        else:
            # usuwamy, jeśli pole jest puste
            new_env.pop("MML_MODEL", None)

        new_env["MML_TEMPERATURE"] = f"{temperature:.3f}"

        # Provider-specific pola
        for fname, value in params.items():
            key = f"MML_{provider_name.upper()}_{fname.upper()}"
            if value:
                new_env[key] = value
            else:
                # puste pole czyści klucz z env
                new_env.pop(key, None)

        try:
            self._env_mgr.save(str(env_path), new_env)
            return True, f".env saved at: {env_path}"
        except Exception as e:
            return False, f".env save failed: {e}"

    # ---------- render ----------

    def render(self, **kwargs) -> None:
        # krótki opis panelu
        W.caption(
            self,
            "Configure default MML provider and model. "
            "Order: [Provider] → [Fields] → [Fetch models] → [Model] → [Temperature] → [Save]."
        )

        # Wysyłamy wysokopoziomową informację do Status + EventBus
        S.upsert(
            object_type="panel",
            object_id="MMLSettingsPanel",
            level="INFO",
            message=(
                "MML defaults panel loaded. "
                "Order: provider → fields → Fetch models → model → temperature → Save."
            ),
            source="mml_settings",
            tag="mml-help",
        )
        E.publish(
            topic="mml.settings.loaded",
            payload={"message": "MMLSettingsPanel rendered."},
            level="INFO",
            source="mml_settings",
            object_type="panel",
            object_id="MMLSettingsPanel",
        )

        # providerzy
        providers = get_all_providers()
        if not providers:
            W.error(self,"No MML providers registered. Check mml.providers configuration.")
            return

        provider_names = sorted(providers.keys())
        current_provider_name = self._provider.get(trace="SVGET_0177") or provider_names[0]  # GET 433
        if current_provider_name not in provider_names:
            current_provider_name = provider_names[0]
            self._provider.set(current_provider_name, trace="SVSET_0025")  # SET 46

        current_provider = providers[current_provider_name]

        # .env path + data
        env_path, env_data = self._env_path_and_data()
        self._sync_from_env_once(env_data)

        W.caption(self, f"ENV file: `{env_path}`")

        # --- Sekcja: wybór providera + fetch models ---

        row1 = W.columns(self,[0.5, 0.5])
        with row1[0]:
            prov_handle = W.select(
                self,
                label="Provider",
                var=self._provider,
                options=provider_names,
                default=current_provider_name,
            )
            selected_provider_name = str(prov_handle.value() or current_provider_name)
            if selected_provider_name != current_provider_name:
                # zmiana providera → zresetuj flagę sync, żeby wczytać pola z env
                self._provider.set(selected_provider_name, trace="SVSET_0026")  # SET 47
                self._synced_from_env.set(False, trace="SVSET_0027")  # SET 48
                st.rerun()
                return

        # dynamiczne pola providera
        provider = providers[selected_provider_name]
        fields = provider.fields()

        row2 = W.columns(self,1)
        with row2[0]:
            W.markdown(self,f"**{selected_provider_name} configuration**")

        params: Dict[str, str] = {}
        for field in fields:
            fname = field.get("name", "")  # GET 434
            label = field.get("label", fname)  # GET 435
            kind = field.get("kind", "text")  # GET 436
            placeholder = field.get("placeholder", "")  # GET 437
            default = field.get("default", "")  # GET 438
            help_txt = field.get("help", "")  # GET 439

            shared = SharedVar(
                f"mml.{selected_provider_name}.{fname}",
                default=str(default or ""),
                persist=True,
            )

            if kind == "password":
                handle = W.password(
                    self,
                    label=label,
                    var=shared,
                    default=str(shared.get(trace="SVGET_0178") or default or ""),  # GET 440
                    name=fname,
                    placeholder=placeholder,
                    help=help_txt,
                )
            else:
                handle = W.text(
                    self,
                    label=label,
                    var=shared,
                    default=str(shared.get(trace="SVGET_0179") or default or ""),  # GET 441
                    name=fname,
                    placeholder=placeholder,
                    help=help_txt,
                )

            params[fname] = str(handle.value() or "").strip()

        # --- Fetch models ---

        can_fetch = provider.can_fetch(params)
        row_fetch = W.columns(self,[0.4, 0.6])
        with row_fetch[0]:
            clicked_fetch = W.button(
                self,
                label="Fetch models",
                widget_id="mml.fetch_models",
                use_container_width=True,
                disabled=not can_fetch,
            )

        models: List[str] = W.session_get("mml.models", [])
        fetch_msg = ""

        if clicked_fetch:
            E.publish(
                topic="mml.settings.fetch_models.start",
                payload={
                    "message": f"Fetching models for provider [{selected_provider_name}]",
                    "provider": selected_provider_name,
                },
                level="INFO",
                source="mml_settings",
                object_type="panel",
                object_id="MMLSettingsPanel",
            )
            with W.spinner("Fetching models…"):
                models, fetch_msg = provider.fetch_models(params)

            W.session_set("mml.models", models)

            level = "SUCCESS" if models else "WARNING"
            E.publish(
                topic="mml.settings.fetch_models.done",
                payload={
                    "message": fetch_msg or f"Fetched {len(models)} models.",
                    "provider": selected_provider_name,
                    "models_count": len(models),
                },
                level=level,
                source="mml_settings",
                object_type="panel",
                object_id="MMLSettingsPanel",
            )

            if fetch_msg:
                if models:
                    W.success(self,fetch_msg)
                else:
                    W.warning(self,fetch_msg)
            else:
                if models:
                    W.success(self,f"Fetched {len(models)} models.")
                else:
                    W.warning(self,"No models fetched.")

        # --- Model + temperatura ---

        model_current = str(self._model.get(trace="SVGET_0180") or "")  # GET 442

        row_model = W.columns(self,[0.6, 0.4])
        with row_model[0]:
            if models:
                # select z modeli
                if model_current and model_current in models:
                    default_model = model_current
                else:
                    default_model = models[0]
                model_handle = W.select(
                    self,
                    label="Default model",
                    var=self._model,
                    options=models,
                    default=default_model,
                )
                model_value = str(model_handle.value() or default_model)
            else:
                # prosty text input
                model_handle = W.text(
                    self,
                    label="Default model (manual)",
                    var=self._model,
                    default=model_current,
                    name="mml.model",
                )
                model_value = str(model_handle.value() or "").strip()

        with row_model[1]:
            # SLIDER zamiast number input
            temp_handle = W.slider(
                self,
                label="Temperature",
                var=self._temp,
                min_value=0.0,
                max_value=2.0,
                default=float(self._temp.get(trace="SVGET_0181") or 1.0),  # GET 443
                step=0.05,
                name="mml.temperature",
            )
            try:
                temperature_value = float(temp_handle.value())
            except Exception:
                temperature_value = 1.0

        # --- Save .env ---

        row_save = W.columns(self,[0.4, 0.6])
        with row_save[0]:
            clicked_save = W.button(
                self,
                label="Save .env",
                widget_id="mml.save_env",
                use_container_width=True,
            )

        if clicked_save:
            ok, msg = self._save_env(
                env_path=env_path,
                env=env_data,
                provider_name=selected_provider_name,
                params=params,
                model=model_value,
                temperature=temperature_value,
            )

            level = "SUCCESS" if ok else "ERROR"
            if ok:
                W.success(self,msg)
            else:
                W.error(self,msg)

            # Status + Events
            if ok:
                S.upsert(
                    object_type="panel",
                    object_id="MMLSettingsPanel",
                    level="SUCCESS",
                    message=msg,
                    source="mml_settings",
                    tag="mml-env",
                )
            else:
                S.error(
                    msg,
                    source="mml_settings",
                    object_type="panel",
                    object_id="MMLSettingsPanel",
                    tag="mml-env",
                )

            E.publish(
                topic="mml.settings.env_save",
                payload={"message": msg, "ok": ok, "path": str(env_path)},
                level=level,
                source="mml_settings",
                object_type="panel",
                object_id="MMLSettingsPanel",
            )

        # Hint na dole
        W.markdown(
            self,
            """
            <div style="font-size:12px;opacity:.75;margin-top:8px">
              • Provider definitions are taken from <code>mml.providers</code> (fields(), can_fetch(), fetch_models()).<br/>
              • Values are stored in <code>.env</code> as <code>MML_*</code> keys.<br/>
              • Check Events / Status panels for a log of fetch/save operations.
            </div>
            """
        )
