from __future__ import annotations

from typing import Any, Dict, List, Tuple
from pathlib import Path
import json
import re

import requests

from core.http_header_safety import require_safe_header_value
import streamlit as st

from ui.panels.base_panel import BasePanel
from core.wrap_registry import WRAPS
from core.shared_var import SharedVar
from ui.widgets import Widgets as W
from ui.theme_loader import get_theme_names
from core.i18n import _tr, get_supported_languages, set_lang, _load_catalog
from core.i18n_quality import is_meaningful_translation
from core.layout_catalog import list_layout_names


class ControlPanel(BasePanel):
    key = "control"

    _ENV_LINE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")
    _FENCE_RE = re.compile(r"^```(?:json|JSON|text)?\s*|\s*```$", re.DOTALL)

    def __init__(self, state=None):
        super().__init__(state=state)
        self._key_slot = "control"
        self._theme = SharedVar("ui.theme_name", default="funky", persist=True)
        self._locale = SharedVar("ui.locale", default="english", persist=True)
        self._auto_translate = SharedVar("i18n.auto_translate", default=False, persist=True)
        self._new_lang = SharedVar("control.new_language_name", default="", persist=False)
        self._layout_name = SharedVar("ui.layout_name", default="", persist=True)

    def _set_flash(self, level: str, message: str) -> None:
        st.session_state["control_panel_flash"] = {"level": str(level), "message": str(message)}

    def _consume_flash(self) -> None:
        flash = st.session_state.pop("control_panel_flash", None)
        if not isinstance(flash, dict):
            return
        level = str(flash.get("level") or "info").lower()
        msg = str(flash.get("message") or "").strip()
        if not msg:
            return
        if level == "success":
            W.success(self,msg)
        elif level == "warning":
            W.warning(self,msg)
        else:
            W.info(self,msg)

    @property
    def _base_dir(self) -> Path:
        return Path(__file__).resolve().parents[2]

    @property
    def _i18n_dir(self) -> Path:
        return self._base_dir / "config" / "i18n"

    @property
    def _env_path(self) -> Path:
        return self._base_dir / ".env"

    @staticmethod
    def _panel_prefix(it: Dict[str, Any]) -> str:
        menu_key = it.get("menu_key") or ""
        if menu_key:
            return str(menu_key)
        cls = it.get("panel_class") or ""
        if not cls and it.get("panel_class_path"):
            cls = it["panel_class_path"].split(".")[-1]
        if cls:
            return cls
        return it.get("instance_id") or "Panel"

    @staticmethod
    def _persist_toggle_key(shared_key: str) -> str:
        return f"__ctrl_persist__::{shared_key}__"

    @staticmethod
    def _mk_persist_cb(sv: SharedVar, toggle_key: str):
        def _cb():
            want = bool(W.session_get(toggle_key, False))
            sv.set_persist(want)
        return _cb

    def _load_env(self) -> Dict[str, str]:
        path = self._env_path
        if not path.exists():
            return {}
        out: Dict[str, str] = {}
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = raw.strip()
            if not s or s.startswith("#"):
                continue
            m = self._ENV_LINE.match(s)
            if not m:
                continue
            k, v = m.group(1), m.group(2)
            if len(v) >= 2 and ((v[0] == v[-1] == '"') or (v[0] == v[-1] == "'")):
                v = v[1:-1]
            out[k] = v
        return out

    def _load_json(self, path: Path) -> Dict[str, str]:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"{path.name} is not a JSON object")
        return {str(k): "" if v is None else str(v) for k, v in data.items()}

    def _save_json(self, path: Path, data: Dict[str, str]) -> None:
        ordered = dict(sorted(data.items(), key=lambda kv: kv[0].lower()))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(ordered, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def _get_openai_cfg(self) -> Tuple[str, str, str, float, float]:
        env = self._load_env()
        api_key = str(
            SharedVar(
                "mml.OpenAI.api_key",
                default=(
                    env.get("MML_OPENAI_API_KEY")
                    or env.get("OPENAI_API_KEY")
                    or env.get("AI_API_KEY", "")
                ),
                persist=True,
            ).get(trace="SVGET_CTRL_TR_API")
            or env.get("MML_OPENAI_API_KEY")
            or env.get("OPENAI_API_KEY")
            or env.get("AI_API_KEY", "")
        ).strip()
        base_url = str(
            SharedVar(
                "mml.OpenAI.base_url",
                default=env.get("AI_BASE_URL", "https://api.openai.com/v1"),
                persist=True,
            ).get(trace="SVGET_CTRL_TR_URL")
            or env.get("AI_BASE_URL", "https://api.openai.com/v1")
        ).strip()
        model = str(
            SharedVar("mml.model", default=env.get("MML_MODEL", "gpt-4o-mini"), persist=True)
            .get(trace="SVGET_CTRL_TR_MODEL")
            or env.get("MML_MODEL", "gpt-4o-mini")
            or "gpt-4o-mini"
        ).strip()
        try:
            temp = float(
                SharedVar("mml.temperature", default=float(env.get("MML_TEMPERATURE", "0.2")), persist=True)
                .get(trace="SVGET_CTRL_TR_TEMP")
            )
        except Exception:
            temp = 0.2
        timeout_s = 90.0
        return api_key, base_url, model, temp, timeout_s

    def _strip_fences(self, text: str) -> str:
        t = (text or "").strip()
        if t.startswith("```"):
            lines = t.splitlines()
            if lines:
                lines = lines[1:]
            while lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            t = "\n".join(lines).strip()
        return t

    def _extract_first_json_object(self, text: str) -> str:
        t = self._strip_fences(text)
        start = t.find("{")
        if start < 0:
            raise ValueError("No JSON object start found")
        depth = 0
        in_str = False
        esc = False
        for i, ch in enumerate(t[start:], start=start):
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return t[start:i + 1]
        raise ValueError("No complete JSON object found")

    def _parse_json_object(self, raw: str) -> Dict[str, str]:
        candidate = self._extract_first_json_object(raw)
        obj = json.loads(candidate)
        if not isinstance(obj, dict):
            raise ValueError("Translator did not return a JSON object")
        return {str(k): "" if v is None else str(v) for k, v in obj.items()}

    def _translate_batch(self, batch: Dict[str, str], lang: str) -> Tuple[Dict[str, str], str]:
        api_key, base_url, model, temp, timeout_s = self._get_openai_cfg()
        if not api_key:
            raise RuntimeError("Missing MML_OPENAI_API_KEY")

        payload_json = json.dumps(batch, ensure_ascii=False, indent=2)
        system = (
            "You translate UI catalog JSON values. "
            "Keep every JSON key exactly unchanged. "
            "Translate only the string values into the target language. "
            "Return one valid JSON object only. "
            "No markdown. No code fences. No explanations."
        )
        user = (
            f"Target language: {lang}\n"
            "Input is a JSON object mapping English UI strings to string values.\n"
            "Rules:\n"
            "1. Keep all keys exactly unchanged.\n"
            "2. Translate only values.\n"
            "3. Preserve placeholders like [1], [2], {name}, markdown, emojis, paths and URLs.\n"
            "4. Return only valid JSON with identical keys.\n\n"
            f"JSON:\n{payload_json}"
        )
        safe_api_key = require_safe_header_value(
            api_key,
            field="OpenAI API key",
            required=True,
            reject_whitespace=True,
        )
        req = {
            "model": model,
            "temperature": float(temp),
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        r = requests.post(
            base_url.rstrip("/") + "/chat/completions",
            headers={
                "Authorization": f"Bearer {safe_api_key}",
                "Content-Type": "application/json",
            },
            json=req,
            timeout=timeout_s,
        )
        r.raise_for_status()
        j = r.json()
        raw = str(((j.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        parsed = self._parse_json_object(raw)
        out: Dict[str, str] = {}
        for key, source_value in batch.items():
            candidate = str(parsed.get(key) or "").strip()
            if is_meaningful_translation(
                source_value,
                candidate,
                source_language="english",
                target_language=lang,
            ):
                out[key] = candidate
        return out, raw

    def _chunk_dict(self, source: Dict[str, str], batch_size: int = 40) -> List[Dict[str, str]]:
        items = list(source.items())
        return [dict(items[i:i + batch_size]) for i in range(0, len(items), batch_size)]

    def _create_language_from_english(self, lang: str) -> Tuple[bool, str]:
        lang = (lang or "").strip()
        if not lang:
            return False, _tr("Type a new language name, e.g. 'français'")

        src = self._i18n_dir / "english.json"
        target = self._i18n_dir / f"{lang}.json"
        if target.exists():
            return False, _tr("Language file already exists: {name}", name=target.name)
        if not src.exists():
            return False, _tr("english.json not found.")

        source = self._load_json(src)
        if not source:
            return False, _tr("english.json has invalid format.")

        st.session_state.pop("control_panel_translation_error_raw", None)
        st.session_state.pop("control_panel_translation_error_batch", None)

        api_key, *_ = self._get_openai_cfg()
        if not api_key:
            return False, _tr(
                "No active AI translator is configured. The language catalog was not created."
            )

        chunks = self._chunk_dict(source, batch_size=20)
        out: Dict[str, str] = {}
        failed_batches: List[int] = []
        failed_details: List[str] = []
        last_raw = ""
        last_failed_batch = 0
        progress = st.progress(0.0, text=_tr("Creating new language from english.json"))
        status = st.empty()

        for idx, chunk in enumerate(chunks, start=1):
            status.caption(_tr("Translating batch {current} / {total}", current=idx, total=len(chunks)))
            try:
                translated, raw = self._translate_batch(chunk, lang)
                out.update(translated)
                missing_keys = sorted(set(chunk) - set(translated))
                if missing_keys:
                    failed_batches.append(idx)
                    failed_details.append(
                        f"[{idx}] invalid or missing translations: {', '.join(missing_keys[:8])}"
                    )
                last_raw = ""
                st.session_state.pop("control_panel_translation_error_raw", None)
                st.session_state.pop("control_panel_translation_error_batch", None)
            except Exception as e:
                failed_batches.append(idx)
                last_failed_batch = idx
                last_raw = locals().get("raw", "") or ""
                st.session_state["control_panel_translation_error_raw"] = last_raw
                st.session_state["control_panel_translation_error_batch"] = idx
                err = str(e)
                failed_details.append(f"[{idx}] {err}")
            finally:
                progress.progress(idx / len(chunks), text=_tr("Creating new language from english.json"))

        progress.empty()
        status.empty()

        if not out:
            try:
                if target.exists():
                    target.unlink()
            except Exception:
                pass
            return False, _tr(
                "Failed to create {name}: no valid translation was returned.",
                name=target.name,
            )

        self._save_json(target, out)
        _load_catalog.cache_clear()
        set_lang(lang)

        if failed_batches:
            st.session_state["control_panel_translation_error_raw"] = last_raw
            st.session_state["control_panel_translation_error_batch"] = last_failed_batch
            if failed_details:
                st.session_state["control_panel_translation_error_details"] = "\n".join(failed_details)
            return True, _tr(
                "Language catalog ready: {language}. Skipped batches: {batches}. Missing translations were not written and will fall back to English.",
                language=lang,
                batches=", ".join(map(str, failed_batches)),
            )

        st.session_state.pop("control_panel_translation_error_raw", None)
        st.session_state.pop("control_panel_translation_error_batch", None)
        st.session_state.pop("control_panel_translation_error_details", None)
        return True, _tr("Language catalog ready: {language}", language=lang)

    def _render_create_language(self) -> None:
        langs = get_supported_languages()
        cur_lang = self._locale.get(trace="SVGET_0075") or (langs[0] if langs else "english")
        if langs and cur_lang not in langs:
            cur_lang = langs[0]
            self._locale.set(cur_lang, trace="SVSET_0016")

        if langs:
            before_lang = cur_lang
            W.select(self, label=_tr("Language"), var=self._locale, options=langs, default=cur_lang, widget_id="control.language")
            after_lang = str(self._locale.get(trace="SVGET_CTRL_LANG_AFTER") or before_lang).strip()
            if after_lang and after_lang != before_lang:
                set_lang(after_lang)
                st.rerun()

        with W.expander(self,"Create language", expanded=True):
            W.markdown(self,f"**{_tr('Create new language from english.json')}**")
            W.caption(self, "Creating a new language translates the whole english.json first. The 'Active translator' switch below is only for future missing phrases.")
            W.text(
                self,
                label=_tr("New language name"),
                var=self._new_lang,
                default=str(self._new_lang.get("", trace="SVGET_CTRL_NEW_LANG") or ""),
            )
            if W.button(self, label=_tr("Create"), widget_id="control.create_language"):
                ok, msg = self._create_language_from_english(str(self._new_lang.get("", trace="SVGET_CTRL_NEW_LANG_BTN") or ""))
                if ok:
                    self._new_lang.set("", trace="SVSET_CTRL_NEW_LANG_CLEAR")
                    self._set_flash("success", msg)
                    st.rerun()
                else:
                    self._set_flash("warning", msg)
                    st.rerun()

            raw = str(st.session_state.get("control_panel_translation_error_raw", "") or "").strip()
            batch = int(st.session_state.get("control_panel_translation_error_batch", 0) or 0)
            details = str(st.session_state.get("control_panel_translation_error_details", "") or "").strip()
            if raw or details:
                with W.expander(self,"Raw translator response", expanded=False):
                    if batch > 0:
                        W.caption(self, f"Failed batch: [{batch}]" )
                    if details:
                        W.code(details)
                    if raw:
                        W.code(raw)

    def _render_field(self, panel_prefix: str, label: str, spec: Dict[str, Any]) -> None:
        ftype = (spec.get("type") or "").lower()
        shared = spec.get("shared")
        default = spec.get("default", None)
        opts = spec.get("options", spec.get("choices"))

        if not shared:
            msg = f"⚠️ [{panel_prefix}] • [{label}]: missing 'shared'"
            W.caption(self, msg)
            W.code(str(spec))
            return

        sv = SharedVar(shared, default=default, persist=True)
        col_val, col_persist = W.columns(self,[4, 2])
        pretty_label = str(label)

        with col_val:
            if ftype == "text":
                W.text(self, label=pretty_label, var=sv, default=str(default or sv.get("", trace="SVGET_0065") or ""))
            elif ftype == "number":
                W.number(
                    self,
                    label=pretty_label,
                    var=sv,
                    default=float(default if default is not None else sv.get(0.0, trace="SVGET_0066") or 0.0),
                    min_value=spec.get("min_value"),
                    max_value=spec.get("max_value"),
                    step=spec.get("step"),
                )
            elif ftype in ("toggle", "bool", "boolean"):
                W.toggle(self, label=pretty_label, var=sv, default=bool(default if default is not None else sv.get(False, trace="SVGET_0067")))
            elif ftype == "select":
                options = list(opts or [])
                if options:
                    cur_default = default if default is not None else sv.get(options[0], trace="SVGET_0068")
                    if cur_default not in options:
                        cur_default = options[0]
                    W.select(self, label=pretty_label, var=sv, options=options, default=cur_default)
                else:
                    msg = f"⚠️ [{panel_prefix}] • [{label}]: select needs 'options'"
                    W.caption(self, msg)
            elif ftype == "multiselect":
                options = list(opts or [])
                if options:
                    cur_default = list(default or sv.get([], trace="SVGET_0069") or [])
                    W.multiselect(self, label=pretty_label, var=sv, options=options, default=cur_default)
                else:
                    msg = f"⚠️ [{panel_prefix}] • [{label}]: multiselect needs 'options'"
                    W.caption(self, msg)
            elif ftype == "color":
                cur_default = str(default or sv.get("#000000", trace="SVGET_0070") or "#000000")
                W.color_picker(self, label=pretty_label, var=sv, default=cur_default)
            elif ftype == "date":
                cur_default = default or sv.get(default, trace="SVGET_0071")
                W.date_input(self, label=pretty_label, var=sv, default=cur_default)
            elif ftype == "time":
                cur_default = default or sv.get(default, trace="SVGET_0072")
                W.time_input(self, label=pretty_label, var=sv, default=cur_default)
            elif ftype == "slider":
                mn = spec.get("min", spec.get("min_value"))
                mx = spec.get("max", spec.get("max_value"))
                if mn is None or mx is None:
                    msg = f"⚠️ [{panel_prefix}] • [{label}]: slider needs 'min'/'max'"
                    W.caption(self,msg)
                else:
                    cur_default = default if default is not None else sv.get(float(mn), trace="SVGET_0073")
                    W.slider(self, label=pretty_label, var=sv, min_value=float(mn), max_value=float(mx), default=cur_default, step=spec.get("step"))
            else:
                msg = f"ℹ️ [{panel_prefix}] • [{label}]: unsupported type '{ftype}'"
                W.caption(self, msg)
                W.json(spec)

        with col_persist:
            tkey = self._persist_toggle_key(shared)
            label_persist = _tr("Persist?")
            help_persist = _tr("Persist this value to disk (persist=True).") 
            current_persist = sv.is_persistent()
            if tkey not in st.session_state:
                st.session_state[tkey] = current_persist
            st.toggle(
                label_persist,
                key=tkey,
                value=st.session_state.get(tkey, current_persist),
                on_change=self._mk_persist_cb(sv, tkey),
                help=help_persist,
            )

    def _render_controls_from_spec(self, panel_prefix: str, ctrl_spec: Dict[str, Any]) -> None:
        for label, fspec in (ctrl_spec or {}).items():
            try:
                self._render_field(panel_prefix, str(label), dict(fspec or {}))
            except Exception:
                msg = _tr("Control render failed for {panel}: {label}", panel=panel_prefix, label=label)
                st.exception(msg)

    def render(self, **kwargs) -> None:
        theme_names = get_theme_names()
        if not theme_names:
            W.warning(self, "No themes found in the 'themes' directory.")
            return
        current = self._theme.get(trace="SVGET_0074") or theme_names[0]
        if current not in theme_names:
            current = theme_names[0]

        self._consume_flash()

        W.header(self, "Global settings", icon="⚙️", level=3)
        W.select(self, label=_tr("Theme"), var=self._theme, options=theme_names, default=current, widget_id="control.theme")

        layout_names = list_layout_names({})
        if layout_names:
            current_layout = str(self._layout_name.get(trace="SVGET_CTRL_LAYOUT") or layout_names[0]).strip()
            if current_layout not in layout_names:
                current_layout = layout_names[0]
                self._layout_name.set(current_layout, trace="SVSET_CTRL_LAYOUT_CLAMP")
            before_layout = current_layout
            W.select(self, label=_tr("Layout"), var=self._layout_name, options=layout_names, default=current_layout, widget_id="control.layout_name")
            after_layout = str(self._layout_name.get(trace="SVGET_CTRL_LAYOUT_AFTER") or current_layout).strip()
            if after_layout != before_layout:
                self._set_flash("info", _tr("Layout changed to {layout}", layout=after_layout))
                st.rerun()

        self._render_create_language()

        W.toggle(
            self,
            label=_tr("Active translator"),
            var=self._auto_translate,
            default=bool(self._auto_translate.get(trace="SVGET_0076") or False),
            widget_id="i18n.auto_translate",
        )
        W.caption(self, "When enabled, missing UI labels are added to all JSON dictionaries in `config/i18n/` and translated using your active MML provider.")
        W.caption(self, "Tip: configure provider + keys in 'MML defaults (.env)' first.")

        W.markdown(self,"---")
        items = WRAPS.items()
        if not items:
            W.info(self, "No panels are registered in this render pass.")
            W.caption(self, "Open a tab with panels so they can register, then come back here.")
            return

        W.header(self, "Panel controls", icon="🧩", level=3)
        for it in items:
            prefix = self._panel_prefix(it)
            inst_id = it.get("instance_id") or "inst"
            area = (it.get("area") or "body").lower()
            panel_path = it.get("panel_class_path", "")
            wrappers = list(it.get("wrappers") or [])
            ctrl_spec = dict(it.get("control_spec") or {})
            title = f"{prefix} [{area}] — {inst_id}"
            with W.expander(self,title, expanded=False):
                W.markdown(self,f"**{_tr('Panel class:')}**")
                W.code(self,panel_path or prefix)
                W.markdown(self,f"**{_tr('Wrappers:')}**")
                W.write(" → ".join(wrappers) if wrappers else "—")
                if not ctrl_spec:
                    W.caption(self, "No `control_spec()` provided.")
                else:
                    W.markdown(self, f"**{_tr('Controls:')}**")
                    self._render_controls_from_spec(prefix, ctrl_spec)
