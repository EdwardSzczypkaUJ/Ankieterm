from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from core import status as S
from core.i18n import _tr
from core.system_integrity import (
    revoke_local_integrity_verification,
    run_system_audit,
    verify_local_integrity_file,
    write_audit_report,
)
from core.version import APP_NAME, APP_VERSION
from ui.widgets import Widgets as W

from .base_panel import BasePanel


class SystemIntegrityPanel(BasePanel):
    """Administrator view for source originality and documentation currency."""

    key = "system-integrity"

    def __init__(self, state: Any = None, instance_id: str | None = None) -> None:
        super().__init__(state=state, instance_id=instance_id)
        self.root = Path(__file__).resolve().parents[2]

    def _session_key(self, suffix: str) -> str:
        return f"{self._instance_id}:system_integrity:{suffix}"

    def _load_or_run(self, *, force: bool = False) -> dict[str, Any]:
        key = self._session_key("result")
        if force or key not in st.session_state:
            with st.spinner(_tr("Checking system integrity and documentation...")):
                result = run_system_audit(self.root)
                try:
                    output = write_audit_report(self.root, result)
                    result["report_path"] = output.relative_to(self.root).as_posix()
                except OSError as exc:
                    result["report_write_error"] = str(exc)
                st.session_state[key] = result
        return dict(st.session_state[key])

    @staticmethod
    def _status_icon(status: str) -> str:
        return {
            "PASS": "✅",
            "WARN": "⚠️",
            "FAIL": "❌",
            "ORIGINAL": "✅",
            "APPROVED_CHANGE": "🛠️",
            "UNEXPECTED_CHANGE": "❌",
            "MISSING": "❌",
            "EXACT": "✅",
            "VERIFIED_LOCAL": "🔐",
            "VERIFIED_LOCAL_OVERRIDE": "🔐",
            "VERIFICATION_STALE": "❌",
            "VERIFICATION_ORPHANED": "⚠️",
            "MODIFIED": "❌",
            "UNTRACKED": "⚠️",
            "CURRENT": "✅",
            "INVALID": "❌",
            "OUTDATED": "⚠️",
            "HISTORICAL": "🗄️",
            "UNREGISTERED": "ℹ️",
            "UNTRANSLATED": "⚠️",
        }.get(status, "ℹ️")

    @classmethod
    def _decorate_status(cls, status: str) -> str:
        return f"{cls._status_icon(status)} {status}"

    def _render_overview(self, result: dict[str, Any]) -> None:
        original = result["original_ui"]
        release = result["release_integrity"]
        documentation = result["documentation"]
        localization = result.get("localization") or {}

        W.header(self, "Administrator verification overview", icon="🛡️", level=3)
        W.caption(
            self,
            "This page distinguishes byte-identical original UI files, approved platform changes, "
            "unexpected modifications, release-manifest differences and outdated documentation.",
        )

        cols = st.columns(5)
        with cols[0]:
            st.metric(_tr("Overall status"), self._decorate_status(str(result["status"])))
        with cols[1]:
            summary = original["summary"]
            st.metric(
                _tr("Original UI compatibility"),
                f"{summary.get('compatible_percent', 0):.1f}%",
                help=_tr("Original files plus approved platform modifications."),
            )
        with cols[2]:
            summary = release["summary"]
            st.metric(
                _tr("Release files exact / locally verified"),
                f"{summary.get('exact', 0)} + {summary.get('verified_local', 0)}",
                help=_tr("Exact release files plus administrator-verified local fingerprints."),
            )
        with cols[3]:
            summary = documentation["summary"]
            st.metric(
                _tr("Current required documents"),
                f"{summary.get('current', 0)}/{summary.get('required', 0)}",
            )
        with cols[4]:
            critical_summary = ((localization.get("critical") or {}).get("summary") or {})
            st.metric(
                _tr("Critical UI translations"),
                f"{critical_summary.get('current', 0)}/{critical_summary.get('required', 0)}",
                help=_tr(
                    "About, package and administrator screens must have complete English and Polish translations."
                ),
            )

        if result.get("report_write_error"):
            st.warning(
                _tr("The audit was completed, but the JSON report could not be written: {error}").format(
                    error=result["report_write_error"]
                )
            )

        if result["status"] == "PASS":
            st.success(_tr("The installation passed the current administrator audit."))
        elif result["status"] == "WARN":
            st.warning(_tr("The installation is usable, but the administrator audit found warnings."))
        else:
            st.error(_tr("The administrator audit found integrity or documentation failures."))

        issues: list[dict[str, str]] = []
        for item in original.get("items", []):
            if item.get("status") in {"UNEXPECTED_CHANGE", "MISSING"}:
                issues.append({"Area": "Original UI", "Status": item["status"], "Item": item["path"], "Details": item.get("reason", "")})
        for item in release.get("items", []):
            if item.get("status") in {"MODIFIED", "MISSING", "VERIFICATION_STALE"}:
                issues.append({"Area": "Release", "Status": item["status"], "Item": item["path"], "Details": item.get("reason", "")})
        for item in release.get("untracked_items", []):
            issues.append({"Area": "Release", "Status": item["status"], "Item": item["path"], "Details": item.get("reason", "")})
        for item in release.get("stale_verification_items", []):
            issues.append({"Area": "Release", "Status": item["status"], "Item": item["path"], "Details": item.get("reason", "")})
        for item in release.get("orphaned_verification_items", []):
            issues.append({"Area": "Release", "Status": item["status"], "Item": item["path"], "Details": item.get("reason", "")})
        for item in documentation.get("required_items", []):
            if item.get("status") != "CURRENT":
                issues.append({"Area": "Documentation", "Status": item["status"], "Item": item["path"], "Details": "; ".join(item.get("issues") or [])})
        for item in documentation.get("catalog_items", []):
            if item.get("status") == "OUTDATED":
                issues.append({"Area": "Documentation", "Status": item["status"], "Item": item["path"], "Details": item.get("reason", "")})
        if localization.get("english_missing"):
            issues.append(
                {
                    "Area": "Localization",
                    "Status": "MISSING",
                    "Item": "english.json",
                    "Details": _tr("Static UI source phrases are missing from the English source catalog."),
                }
            )
        polish = (localization.get("languages") or {}).get("polski") or {}
        if int(polish.get("missing", 0)) > 0:
            issues.append(
                {
                    "Area": "Localization",
                    "Status": "MISSING",
                    "Item": "polski.json",
                    "Details": _tr("Some static UI source phrases do not have a Polish catalog value."),
                }
            )
        critical = localization.get("critical") or {}
        if critical.get("status") == "FAIL":
            issues.append(
                {
                    "Area": "Localization",
                    "Status": "UNEXPECTED_CHANGE",
                    "Item": critical.get("manifest", "critical_ui_keys.json"),
                    "Details": _tr("Critical About, package and administrator strings are missing or not meaningfully translated."),
                }
            )
        if issues:
            W.header(self, "Items requiring attention", icon="⚠️", level=4)
            st.dataframe(pd.DataFrame(issues), width='stretch', hide_index=True)
        else:
            st.info(_tr("No blocking integrity, documentation or localization issues were found."))

    def _render_original_ui(self, result: dict[str, Any]) -> None:
        audit = result["original_ui"]
        summary = audit["summary"]
        W.header(self, "Original UI baseline", icon="🧬", level=3)
        W.caption(
            self,
            "The baseline comes from config/original_ui_manifest.json. Approved changes are shown separately "
            "and are not described as byte-identical originals.",
        )
        cols = st.columns(5)
        metrics = [
            ("Tracked", summary.get("tracked", 0)),
            ("Original", summary.get("original", 0)),
            ("Approved changes", summary.get("approved_changes", 0)),
            ("Unexpected changes", summary.get("unexpected_changes", 0)),
            ("Missing", summary.get("missing", 0)),
        ]
        for column, (label, value) in zip(cols, metrics):
            with column:
                st.metric(_tr(label), value)

        status_filter = st.multiselect(
            _tr("Show statuses"),
            options=["ORIGINAL", "APPROVED_CHANGE", "UNEXPECTED_CHANGE", "MISSING"],
            default=["ORIGINAL", "APPROVED_CHANGE", "UNEXPECTED_CHANGE", "MISSING"],
            format_func=_tr,
            key=self._session_key("original_filter"),
        )
        rows = []
        for item in audit.get("items", []):
            if item["status"] not in status_filter:
                continue
            rows.append(
                {
                    _tr("Status"): self._decorate_status(item["status"]),
                    _tr("Path"): item["path"],
                    _tr("Explanation"): item.get("reason", ""),
                    _tr("Current SHA-256"): item.get("actual_sha256", "")[:16],
                    _tr("Original SHA-256"): item.get("expected_sha256", "")[:16],
                }
            )
        st.dataframe(pd.DataFrame(rows), width='stretch', hide_index=True)
        with st.expander(_tr("How to interpret this result"), expanded=False):
            st.markdown(
                _tr(
                    "- **ORIGINAL**: the current file is byte-identical to the original UI baseline.\n"
                    "- **APPROVED_CHANGE**: the file is intentionally changed by the Block Platform and the reason is registered.\n"
                    "- **UNEXPECTED_CHANGE**: the file differs but no approved reason exists.\n"
                    "- **MISSING**: a baseline file is absent."
                )
            )

    def _render_release_integrity(self, result: dict[str, Any]) -> None:
        audit = result["release_integrity"]
        summary = audit["summary"]
        W.header(self, "Current release integrity", icon="📦", level=3)
        W.caption(
            self,
            "This check compares the installation with FILE_MANIFEST_SHA256.txt. Mutable user state, logs, "
            "cache, responses and project workspaces are excluded. Local files such as .env can be explicitly "
            "verified by an administrator using a SHA-256 fingerprint.",
        )

        flash_key = self._session_key("local_trust_flash")
        flash = st.session_state.pop(flash_key, None)
        if flash:
            level, message = flash
            getattr(st, level)(_tr(message))

        cols = st.columns(6)
        metrics = [
            ("Exact", summary.get("exact", 0)),
            ("Locally verified", summary.get("verified_local", 0)),
            ("Modified", summary.get("modified", 0)),
            ("Missing", summary.get("missing", 0)),
            ("Untracked", summary.get("untracked", 0)),
            ("Verification stale", summary.get("verification_stale", 0)),
        ]
        for column, (label, value) in zip(cols, metrics):
            with column:
                st.metric(_tr(label), value)

        only_problems = st.checkbox(
            _tr("Show only modified, missing, untracked and stale files"),
            value=True,
            key=self._session_key("release_problems_only"),
        )
        rows = []
        for item in audit.get("items", []):
            if only_problems and item["status"] in {"EXACT", "VERIFIED_LOCAL_OVERRIDE"}:
                continue
            rows.append(
                {
                    _tr("Status"): self._decorate_status(item["status"]),
                    _tr("Path"): item["path"],
                    _tr("Size"): item.get("size_bytes", 0),
                    _tr("Current SHA-256"): item.get("actual_sha256", "")[:16],
                    _tr("Expected / verified SHA-256"): item.get("expected_sha256", "")[:16],
                    _tr("Explanation"): item.get("reason", ""),
                }
            )
        for group in ("untracked_items", "stale_verification_items", "orphaned_verification_items"):
            for item in audit.get(group, []):
                rows.append(
                    {
                        _tr("Status"): self._decorate_status(item["status"]),
                        _tr("Path"): item["path"],
                        _tr("Size"): item.get("size_bytes", 0),
                        _tr("Current SHA-256"): item.get("actual_sha256", "")[:16],
                        _tr("Expected / verified SHA-256"): item.get("expected_sha256", "")[:16],
                        _tr("Explanation"): item.get("reason", ""),
                    }
                )
        if rows:
            st.dataframe(pd.DataFrame(rows), width='stretch', hide_index=True)
        else:
            st.success(_tr("All tracked release files match the release manifest or an administrator-verified local fingerprint."))

        verified_rows = []
        for item in audit.get("verified_local_items", []):
            verified_rows.append(
                {
                    _tr("Status"): self._decorate_status(item["status"]),
                    _tr("Path"): item["path"],
                    _tr("Current SHA-256"): item.get("actual_sha256", "")[:16],
                    _tr("Reason"): item.get("reason", ""),
                }
            )
        for item in audit.get("items", []):
            if item.get("status") == "VERIFIED_LOCAL_OVERRIDE":
                verified_rows.append(
                    {
                        _tr("Status"): self._decorate_status(item["status"]),
                        _tr("Path"): item["path"],
                        _tr("Current SHA-256"): item.get("actual_sha256", "")[:16],
                        _tr("Reason"): item.get("reason", ""),
                    }
                )
        if verified_rows:
            W.header(self, "Administrator-verified local files", icon="🔐", level=4)
            st.dataframe(pd.DataFrame(verified_rows), width='stretch', hide_index=True)

        with st.expander(_tr("Verify a local file or local override"), expanded=bool(audit.get("untracked_items") or audit.get("stale_verification_items"))):
            st.info(
                _tr(
                    "The registry stores only the relative path, SHA-256 fingerprint, reason and audit metadata. "
                    "It never stores the contents of .env, API keys or other secrets."
                )
            )
            candidates: dict[str, dict[str, Any]] = {}
            for item in audit.get("items", []):
                if item.get("status") in {"MODIFIED", "VERIFICATION_STALE"} and item.get("actual_sha256"):
                    candidates[item["path"]] = item
            for group in ("untracked_items", "stale_verification_items"):
                for item in audit.get(group, []):
                    if item.get("actual_sha256"):
                        candidates[item["path"]] = item

            if candidates:
                options = sorted(candidates)
                selected = st.selectbox(
                    _tr("File to verify"),
                    options=options,
                    format_func=lambda value: f"{value} · {candidates[value].get('status', '')}",
                    key=self._session_key("trust_candidate"),
                )
                default_reason = (
                    "Local environment and AI provider configuration."
                    if Path(selected).name == ".env"
                    else "Administrator-reviewed local installation file or override."
                )
                reason = st.text_input(
                    _tr("Verification reason"),
                    value=_tr(default_reason),
                    key=self._session_key(f"trust_reason:{selected}"),
                )
                approved_by = st.text_input(
                    _tr("Verified by"),
                    value="administrator",
                    key=self._session_key("trust_approved_by"),
                )
                confirmation = st.checkbox(
                    _tr("I reviewed this file and approve its current SHA-256 fingerprint."),
                    value=False,
                    key=self._session_key(f"trust_confirm:{selected}"),
                )
                st.caption(
                    _tr(
                        "Verification applies only to the current fingerprint. A later file change is reported as VERIFICATION_STALE until it is reviewed again."
                    )
                )
                if st.button(
                    _tr("Verify current file fingerprint"),
                    disabled=not confirmation or not str(reason).strip(),
                    width='stretch',
                    key=self._session_key("trust_verify"),
                ):
                    try:
                        verify_local_integrity_file(
                            self.root,
                            selected,
                            reason=str(reason),
                            approved_by=str(approved_by or "administrator"),
                        )
                    except (OSError, ValueError) as exc:
                        st.error(_tr("The file could not be verified: {error}").format(error=str(exc)))
                    else:
                        st.session_state.pop(self._session_key("result"), None)
                        st.session_state[flash_key] = ("success", "The current file fingerprint was added to local verification.")
                        st.rerun()
            else:
                st.success(_tr("There are no modified, untracked or stale files available for verification."))

        trusted_entries = audit.get("trusted_entries") or {}
        if trusted_entries:
            with st.expander(_tr("Manage local verifications"), expanded=False):
                trusted_path = st.selectbox(
                    _tr("Verified file"),
                    options=sorted(trusted_entries),
                    format_func=lambda value: f"{value} · {trusted_entries[value].get('category', 'LOCAL_FILE')}",
                    key=self._session_key("trust_revoke_path"),
                )
                entry = trusted_entries[trusted_path]
                st.caption(
                    _tr("Verified at: {time} · by: {name} · reason: {reason}").format(
                        time=entry.get("approved_at_utc", ""),
                        name=entry.get("approved_by", ""),
                        reason=entry.get("reason", ""),
                    )
                )
                if st.button(
                    _tr("Revoke local verification"),
                    type="secondary",
                    width='stretch',
                    key=self._session_key("trust_revoke"),
                ):
                    try:
                        revoke_local_integrity_verification(self.root, trusted_path)
                    except (OSError, ValueError) as exc:
                        st.error(_tr("The verification could not be revoked: {error}").format(error=str(exc)))
                    else:
                        st.session_state.pop(self._session_key("result"), None)
                        st.session_state[flash_key] = ("success", "The local file verification was revoked.")
                        st.rerun()

        with st.expander(_tr("How local verification affects integrity status"), expanded=False):
            st.markdown(
                _tr(
                    "- **EXACT**: matches the immutable release manifest.\n"
                    "- **VERIFIED_LOCAL**: an additional local file such as `.env` matches an administrator-approved fingerprint.\n"
                    "- **VERIFIED_LOCAL_OVERRIDE**: a tracked release file differs, but its current fingerprint was explicitly approved locally.\n"
                    "- **VERIFICATION_STALE**: an approved file changed and must be reviewed again.\n"
                    "- Local verification does not change the separate Original UI baseline classification."
                )
            )

    def _render_documentation(self, result: dict[str, Any]) -> None:
        audit = result["documentation"]
        summary = audit["summary"]
        W.header(self, "Documentation validation", icon="📚", level=3)
        W.caption(
            self,
            "The validator checks required documents, product/version metadata, minimum content, required "
            "phrases, local links and stale documentation. Historical files are reported but do not fail the release.",
        )
        cols = st.columns(6)
        metrics = [
            ("Required", summary.get("required", 0)),
            ("Current", summary.get("current", 0)),
            ("Invalid", summary.get("invalid", 0)),
            ("Missing", summary.get("missing", 0)),
            ("Outdated", summary.get("outdated", 0)),
            ("Historical", summary.get("historical", 0)),
        ]
        for column, (label, value) in zip(cols, metrics):
            with column:
                st.metric(_tr(label), value)

        W.header(self, "Required documentation", icon="✅", level=4)
        required_rows = []
        for item in audit.get("required_items", []):
            required_rows.append(
                {
                    _tr("Status"): self._decorate_status(item["status"]),
                    _tr("Document"): item["path"],
                    _tr("Words"): item.get("words", 0),
                    _tr("Size"): item.get("size_bytes", 0),
                    _tr("Issues"): "; ".join(item.get("issues") or []),
                }
            )
        st.dataframe(pd.DataFrame(required_rows), width='stretch', hide_index=True)

        W.header(self, "Outdated and historical documentation", icon="🗄️", level=4)
        catalog_filter = st.multiselect(
            _tr("Show documentation classes"),
            options=["OUTDATED", "HISTORICAL", "UNREGISTERED"],
            default=["OUTDATED", "HISTORICAL"],
            format_func=_tr,
            key=self._session_key("doc_filter"),
        )
        catalog_rows = []
        for item in audit.get("catalog_items", []):
            if item["status"] not in catalog_filter:
                continue
            catalog_rows.append(
                {
                    _tr("Status"): self._decorate_status(item["status"]),
                    _tr("Document"): item["path"],
                    _tr("Detected versions"): ", ".join(item.get("versions") or []),
                    _tr("Explanation"): item.get("reason", ""),
                }
            )
        if catalog_rows:
            st.dataframe(pd.DataFrame(catalog_rows), width='stretch', hide_index=True)
        else:
            st.info(_tr("No documents match the selected classes."))

        metadata_issues = audit.get("metadata_issues") or []
        if metadata_issues:
            W.header(self, "Product metadata inconsistencies", icon="🏷️", level=4)
            for issue in metadata_issues:
                st.error(issue)

    def _render_localization(self, result: dict[str, Any]) -> None:
        audit = result.get("localization") or {}
        languages = audit.get("languages") or {}
        critical = audit.get("critical") or {}
        W.header(self, "Localization coverage", icon="🌍", level=3)
        W.caption(
            self,
            "This audit verifies that static interface text is routed through _tr() or translation-aware Widgets wrappers, exists in english.json and can be resolved by each installed language catalog.",
        )

        polish = languages.get("polski") or {}
        cols = st.columns(5)
        cols[0].metric(_tr("Static UI source phrases"), audit.get("source_keys", 0))
        cols[1].metric(_tr("Missing English source keys"), len(audit.get("english_missing") or []))
        cols[2].metric(
            _tr("Polish catalog values present"),
            f"{polish.get('present', 0)}/{audit.get('source_keys', 0)}",
        )
        cols[3].metric(
            _tr("Polish meaningful translations"),
            f"{polish.get('meaningful', 0)}/{audit.get('source_keys', 0)}",
        )
        critical_summary = critical.get("summary") or {}
        cols[4].metric(
            _tr("Critical UI translations"),
            f"{critical_summary.get('current', 0)}/{critical_summary.get('required', 0)}",
        )

        critical_rows = []
        for item in critical.get("items", []):
            if item.get("status") == "CURRENT":
                continue
            critical_rows.append(
                {
                    _tr("Status"): self._decorate_status(str(item.get("status") or "")),
                    _tr("Language"): item.get("locale", ""),
                    _tr("Localization group"): item.get("group", ""),
                    _tr("Source phrase"): item.get("key", ""),
                    _tr("Translated value"): item.get("value", ""),
                    _tr("Explanation"): item.get("reason", ""),
                }
            )
        if critical_rows:
            st.error(_tr("Critical localization coverage is incomplete."))
            st.dataframe(pd.DataFrame(critical_rows), width='stretch', hide_index=True)
        else:
            st.success(_tr("All critical About, package and administrator strings are translated."))

        rows = []
        for language, item in languages.items():
            rows.append(
                {
                    _tr("Language"): language,
                    _tr("Catalog entries"): item.get("catalog_entries", 0),
                    _tr("Present source phrases"): f"{item.get('present', 0)}/{item.get('source_keys', 0)}",
                    _tr("Meaningful translations"): item.get("meaningful", 0),
                    _tr("Missing"): item.get("missing", 0),
                    _tr("Untranslated copies"): item.get("untranslated_copies", 0),
                    _tr("Placeholder / quality errors"): item.get("placeholder_or_quality_errors", 0),
                }
            )
        st.dataframe(pd.DataFrame(rows), width='stretch', hide_index=True)

        language_options = sorted(languages, key=lambda value: (value != "polski", value.casefold()))
        selected = (
            st.selectbox(
                _tr("Inspect language catalog"),
                options=language_options,
                index=0 if language_options else None,
                format_func=lambda value: _tr(value),
                key=self._session_key("localization_language"),
            )
            if language_options
            else None
        )
        if selected:
            item = languages[selected]
            detail_rows = (
                [{_tr("Status"): _tr("Missing"), _tr("Source phrase"): key} for key in item.get("missing_keys", [])]
                + [{_tr("Status"): _tr("Untranslated copy"), _tr("Source phrase"): key} for key in item.get("untranslated_keys", [])]
                + [{_tr("Status"): _tr("Placeholder / quality error"), _tr("Source phrase"): key} for key in item.get("quality_error_keys", [])]
            )
            if detail_rows:
                st.dataframe(pd.DataFrame(detail_rows), width='stretch', hide_index=True)
            else:
                st.success(_tr("No missing or invalid static UI phrases were found for this language."))

        with st.expander(_tr("Automatic localization and regression policy"), expanded=False):
            st.markdown(
                _tr(
                    "- New static UI text must use `_tr()` or a translation-aware `Widgets` wrapper.\n"
                    "- `english.json` is the canonical source catalog and must contain every static phrase.\n"
                    "- Built-in Polish values are shipped with the release for newly added platform and administration screens.\n"
                    "- Other missing translations may be generated only when the administrator explicitly enables Active translator and configures an AI provider.\n"
                    "- Runtime data, paths, SQL, identifiers and user content are never translated automatically."
                )
            )

    def render(self, **kwargs: Any) -> None:
        top_left, top_right = st.columns([0.72, 0.28])
        with top_left:
            W.caption(
                self,
                f"{APP_NAME} {APP_VERSION} - {_tr('administrator integrity and documentation console')}",
            )
        with top_right:
            refresh = st.button(
                _tr("Run validation now"),
                width='stretch',
                key=self._session_key("refresh"),
            )

        result = self._load_or_run(force=refresh)
        S.upsert(
            object_type="panel",
            object_id="SystemIntegrityPanel",
            level=("INFO" if result["status"] == "PASS" else "WARN" if result["status"] == "WARN" else "ERROR"),
            message=f"Administrator system audit: {result['status']}",
            source="system_integrity_panel",
            tag="system-integrity",
        )

        tabs = st.tabs(
            [
                _tr("Overview"),
                _tr("Original UI"),
                _tr("Current release"),
                _tr("Documentation"),
                _tr("Localization"),
            ]
        )
        with tabs[0]:
            self._render_overview(result)
        with tabs[1]:
            self._render_original_ui(result)
        with tabs[2]:
            self._render_release_integrity(result)
        with tabs[3]:
            self._render_documentation(result)
        with tabs[4]:
            self._render_localization(result)

        st.divider()
        payload = json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8")
        st.download_button(
            _tr("Download complete audit JSON"),
            data=payload,
            file_name=f"ADMIN_SYSTEM_AUDIT_{APP_VERSION}.json",
            mime="application/json",
            width='stretch',
            key=self._session_key("download"),
        )
        report_path = result.get("report_path")
        if report_path:
            st.caption(_tr("The last audit report was also saved to: {path}").format(path=report_path))
