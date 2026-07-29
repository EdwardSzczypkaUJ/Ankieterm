from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import platform
import sys

import importlib.metadata as importlib_metadata
import pandas as pd
import streamlit as st

from core import event_bus as E
from core import pkg_inspector as PKG
from core import status as S
from core.i18n import _tr
from ui.panels.base_panel import BasePanel
from ui.widgets import Widgets as W


_STATUS_LABELS = {
    "ok": "OK",
    "missing": "MISSING",
    "outdated": "VERSION MISMATCH",
    "unknown": "UNKNOWN",
    "not_applicable": "NOT APPLICABLE",
    "invalid": "INVALID REQUIREMENT",
}

_STATUS_ICONS = {
    "ok": "✅",
    "missing": "❌",
    "outdated": "⚠️",
    "unknown": "❓",
    "not_applicable": "➖",
    "invalid": "🛑",
}


@dataclass
class PackageRow:
    name: str
    required_spec: str
    installed: Optional[str]
    status: str
    reason: str = ""
    source_line: Optional[int] = None
    raw_requirement: str = ""
    description: str = ""
    install_expression: str = ""

    @property
    def status_label(self) -> str:
        return _tr(_STATUS_LABELS.get(self.status, f"UNCLASSIFIED: {self.status}"))

    @property
    def decorated_status(self) -> str:
        return f"{_STATUS_ICONS.get(self.status, '❗')} {self.status_label}"


@dataclass
class PackageSummary:
    rows: List[PackageRow]

    @property
    def total(self) -> int:
        return len(self.rows)

    def count(self, status: str) -> int:
        return sum(1 for row in self.rows if row.status == status)

    @property
    def ok(self) -> int:
        return self.count("ok")

    @property
    def missing(self) -> int:
        return self.count("missing")

    @property
    def outdated(self) -> int:
        return self.count("outdated")

    @property
    def unknown(self) -> int:
        return self.count("unknown")

    @property
    def not_applicable(self) -> int:
        return self.count("not_applicable")

    @property
    def invalid(self) -> int:
        return self.count("invalid")

    @property
    def accounted(self) -> int:
        return sum(
            self.count(status)
            for status in (
                "ok",
                "missing",
                "outdated",
                "unknown",
                "not_applicable",
                "invalid",
            )
        )

    @property
    def unclassified_rows(self) -> List[PackageRow]:
        known = {"ok", "missing", "outdated", "unknown", "not_applicable", "invalid"}
        return [row for row in self.rows if row.status not in known]

    @property
    def unaccounted(self) -> int:
        return self.total - self.accounted

    @property
    def needs_attention(self) -> int:
        return self.missing + self.outdated + self.unknown + self.invalid + len(self.unclassified_rows)


class PackagesPanel(BasePanel):
    """Administrator package inventory with fully reconciled accounting."""

    key = "packages"

    def __init__(self, state, requirements_path: str = "requirements_min.txt") -> None:
        super().__init__(state=state)
        self.requirements_path = requirements_path

    def _build_summary(self) -> tuple[PackageSummary, PKG.RequirementSummary]:
        req_path = Path(self.requirements_path)
        if not req_path.exists():
            S.error(
                f"Requirements file not found: {req_path!s}",
                source="packages_panel",
                object_type="panel",
                object_id="PackagesPanel",
                tag="packages-error",
            )
            empty = PKG.RequirementSummary(
                all=[], missing=[], outdated=[], ok=[], unknown=[], not_applicable=[], invalid=[]
            )
            return PackageSummary(rows=[]), empty

        req_summary = PKG.summarize_requirements(req_path)
        rows = [
            PackageRow(
                name=item.name,
                required_spec=item.required or "",
                installed=item.installed_version,
                status=str(item.status),
                reason=str(item.reason or ""),
                source_line=item.source_line,
                raw_requirement=str(item.raw_requirement or ""),
                description=str(item.description or ""),
                install_expression=item.install_expression,
            )
            for item in req_summary.all
        ]
        return PackageSummary(rows=rows), req_summary

    def _refresh_single_row(self, name: str) -> Optional[PackageRow]:
        new_summary, _ = self._build_summary()
        normalized = name.strip().lower().replace("_", "-")
        for row in new_summary.rows:
            if row.name.strip().lower().replace("_", "-") == normalized:
                return row
        return None

    def _run_pip_all(self, req_summary: PKG.RequirementSummary) -> Tuple[bool, str]:
        targets = [item for item in req_summary.all if item.status in ("missing", "outdated")]
        if not targets:
            return True, _tr("Nothing to install or repair.")
        args = PKG.build_install_args(targets, mode="missing_and_outdated")
        if not args:
            return False, _tr("No install arguments could be built for pip.")
        code, output = PKG.run_pip_install(args, upgrade_outdated=True)
        return code == 0, output

    def _run_pip_single(self, row: PackageRow) -> Tuple[bool, str]:
        import subprocess

        expression = row.install_expression or f"{row.name}{row.required_spec}"
        command = [sys.executable, "-m", "pip", "install", "--upgrade", expression]
        try:
            proc = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except Exception as exc:
            return False, _tr("Failed to run pip: [{error}]").format(error=exc)
        output = (proc.stdout or "") + "\n" + (proc.stderr or "")
        return proc.returncode == 0, output

    @staticmethod
    def _get_description(name: str) -> str:
        try:
            meta = importlib_metadata.metadata(name)
            return str(meta.get("Summary") or meta.get("summary") or meta.get("Home-page") or "")
        except importlib_metadata.PackageNotFoundError:
            return _tr("Package not installed yet - description unavailable.")
        except Exception:
            return ""

    @staticmethod
    def _detail_frame(rows: List[PackageRow]) -> pd.DataFrame:
        return pd.DataFrame(
            [
                {
                    _tr("Status"): row.decorated_status,
                    _tr("Package"): row.name,
                    _tr("Required"): row.required_spec or "—",
                    _tr("Installed"): row.installed or "—",
                    _tr("Reason"): row.reason or "—",
                    _tr("Requirement line"): row.source_line or "—",
                    _tr("Requirement expression"): row.raw_requirement or "—",
                }
                for row in rows
            ]
        )

    def _render_environment(self, req_path: Path) -> None:
        with st.expander(_tr("Inspection source and Python environment"), expanded=False):
            environment = pd.DataFrame(
                [
                    {_tr("Field"): _tr("Requirements file"), _tr("Value"): str(req_path.resolve())},
                    {_tr("Field"): _tr("Python executable"), _tr("Value"): sys.executable},
                    {_tr("Field"): _tr("Python version"), _tr("Value"): platform.python_version()},
                    {_tr("Field"): _tr("Virtual environment"), _tr("Value"): sys.prefix},
                ]
            )
            st.dataframe(environment, use_container_width=True, hide_index=True)
            st.caption(
                _tr(
                    "The result describes the active Python interpreter above. A package installed in another "
                    "Conda environment or virtual environment is intentionally reported as missing here."
                )
            )

    def _render_accounting(self, summary: PackageSummary, req_summary: PKG.RequirementSummary) -> None:
        first = st.columns(4)
        first[0].metric(_tr("Total requirements"), summary.total)
        first[1].metric(_tr("OK"), summary.ok)
        first[2].metric(_tr("Needs attention"), summary.needs_attention)
        first[3].metric(_tr("Accounted"), f"{summary.accounted}/{summary.total}")

        second = st.columns(4)
        second[0].metric(_tr("Missing"), summary.missing)
        second[1].metric(_tr("Version mismatch"), summary.outdated)
        second[2].metric(_tr("Unknown / invalid"), summary.unknown + summary.invalid)
        second[3].metric(_tr("Not applicable"), summary.not_applicable)

        equation = _tr(
            "{total} = {ok} OK + {missing} missing + {outdated} version mismatch + "
            "{unknown} unknown + {not_applicable} not applicable + {invalid} invalid"
        ).format(
            total=summary.total,
            ok=summary.ok,
            missing=summary.missing,
            outdated=summary.outdated,
            unknown=summary.unknown,
            not_applicable=summary.not_applicable,
            invalid=summary.invalid,
        )
        if summary.unaccounted == 0 and not summary.unclassified_rows:
            st.success(
                _tr("Package accounting is complete: {equation}. Unaccounted packages: 0.").format(
                    equation=equation
                )
            )
        else:
            st.error(
                _tr(
                    "Package accounting is inconsistent: {equation}. Unaccounted packages: {count}."
                ).format(equation=equation, count=summary.unaccounted)
            )
            if summary.unclassified_rows:
                st.dataframe(
                    self._detail_frame(summary.unclassified_rows),
                    use_container_width=True,
                    hide_index=True,
                )

        if req_summary.duplicate_names:
            duplicate_rows = [
                {
                    _tr("Package"): name,
                    _tr("Requirement lines"): ", ".join(str(value) for value in lines),
                }
                for name, lines in sorted(req_summary.duplicate_names.items())
            ]
            st.warning(_tr("The requirements file contains duplicate package declarations."))
            st.dataframe(pd.DataFrame(duplicate_rows), use_container_width=True, hide_index=True)

    def _render_attention_table(self, summary: PackageSummary) -> None:
        attention = [row for row in summary.rows if row.status in {"missing", "outdated", "unknown", "invalid"}]
        if attention:
            W.header(self, "Packages requiring attention", icon="⚠️", level=3)
            st.caption(
                _tr(
                    "These are the exact packages included in Total but not included in OK. "
                    "Nothing is hidden from the count."
                )
            )
            st.dataframe(self._detail_frame(attention), use_container_width=True, hide_index=True)
        else:
            st.info(_tr("No required package needs attention."))

    def render(self, area: str = "body") -> None:
        logs_key = "PackagesPanel:pip_logs"
        pip_logs: List[Tuple[str, str, bool]] = st.session_state.get(logs_key, [])
        per_pkg_logs_key = "PackagesPanel:per_pkg_logs"
        per_pkg_logs: Dict[str, str] = st.session_state.get(per_pkg_logs_key, {})
        per_pkg_msgs_key = "PackagesPanel:per_pkg_msgs"
        per_pkg_msgs: Dict[str, str] = st.session_state.get(per_pkg_msgs_key, {})
        last_pkg_key = "PackagesPanel:last_installed_pkg"
        last_installed_pkg: Optional[str] = st.session_state.get(last_pkg_key)

        W.caption(
            self,
            "This panel checks every non-comment requirement line, classifies it exactly once and shows "
            "which packages make up the difference between Total and OK.",
        )

        summary, req_summary = self._build_summary()
        req_path = Path(self.requirements_path)
        self._render_environment(req_path)
        self._render_accounting(summary, req_summary)

        S.upsert(
            object_type="panel",
            object_id="PackagesPanel",
            level=("INFO" if summary.needs_attention == 0 and summary.unaccounted == 0 else "WARN"),
            message=(
                "Packages summary: "
                f"total={summary.total}, ok={summary.ok}, missing={summary.missing}, "
                f"version_mismatch={summary.outdated}, unknown={summary.unknown}, "
                f"not_applicable={summary.not_applicable}, invalid={summary.invalid}, "
                f"unaccounted={summary.unaccounted}"
            ),
            source="packages_panel",
            tag="packages-summary",
        )

        if summary.total == 0:
            W.markdown(self, "No packages found in the requirements file.")
            return

        self._render_attention_table(summary)

        repairable = summary.missing + summary.outdated
        action_cols = st.columns([0.68, 0.32])
        with action_cols[0]:
            st.caption(
                _tr(
                    "Automatic repair covers missing distributions and version mismatches. "
                    "Unknown and invalid rows require manual inspection."
                )
            )
        with action_cols[1]:
            clicked_all = st.button(
                _tr("Repair all missing / version mismatches"),
                use_container_width=True,
                disabled=repairable == 0,
                key=f"pkg-repair-all@{area}",
            )

        if clicked_all:
            E.publish(
                topic="PackagesPanel.install_all.start",
                payload={"message": "Starting pip repair for missing/version-mismatched packages."},
                level="INFO",
                source="packages_panel",
                object_type="panel",
                object_id="PackagesPanel",
            )
            with st.spinner(_tr("Repairing missing packages and version mismatches...")):
                ok_all, log_all = self._run_pip_all(req_summary)
            message = (
                _tr("All repairable package issues were resolved successfully.")
                if ok_all
                else _tr("One or more package repairs failed. Review the pip output.")
            )
            (st.success if ok_all else st.error)(message)
            E.publish(
                topic="PackagesPanel.install_all.done",
                payload={"message": message, "ok": ok_all},
                level=("SUCCESS" if ok_all else "ERROR"),
                source="packages_panel",
                object_type="panel",
                object_id="PackagesPanel",
            )
            pip_logs.append(("Pip output - package repair", log_all, not ok_all))
            st.session_state[logs_key] = pip_logs[-5:]
            st.rerun()

        status_options = list(_STATUS_LABELS)
        selected_statuses = st.multiselect(
            _tr("Show package classes"),
            options=status_options,
            default=status_options,
            format_func=lambda value: _tr(_STATUS_LABELS[value]),
            key=f"pkg-status-filter@{area}",
        )

        filtered = [row for row in summary.rows if row.status in selected_statuses]
        W.header(self, "Detailed package inventory", icon="📦", level=3)
        st.dataframe(self._detail_frame(filtered), use_container_width=True, hide_index=True)

        with st.expander(_tr("Per-package actions and descriptions"), expanded=bool(summary.needs_attention)):
            for row in filtered:
                cols = st.columns([0.56, 0.22, 0.22])
                with cols[0]:
                    st.markdown(f"**{row.name}**")
                    st.caption(row.description or self._get_description(row.name) or _tr("No package description available."))
                    st.caption(row.reason or "—")
                    if per_pkg_msgs.get(row.name):
                        st.info(per_pkg_msgs[row.name])
                with cols[1]:
                    st.markdown(row.decorated_status)
                    st.caption(
                        _tr("required: {required}; installed: {installed}").format(
                            required=row.required_spec or "—",
                            installed=row.installed or "—",
                        )
                    )
                with cols[2]:
                    repairable_row = row.status in {"missing", "outdated"}
                    clicked = st.button(
                        _tr("Install required version"),
                        use_container_width=True,
                        disabled=not repairable_row,
                        key=f"pkg-repair::{row.name}::{row.source_line}@{area}",
                    )
                if clicked:
                    E.publish(
                        topic="PackagesPanel.install_single.start",
                        payload={"message": f"Starting pip repair for '{row.name}'.", "package": row.name},
                        level="INFO",
                        source="packages_panel",
                        object_type="panel",
                        object_id="PackagesPanel",
                    )
                    with st.spinner(_tr("Installing the required package version...")):
                        ok_one, log_one = self._run_pip_single(row)
                    message = (
                        _tr("Package '{name}' now satisfies the requirement.").format(name=row.name)
                        if ok_one
                        else _tr("Package '{name}' could not be repaired.").format(name=row.name)
                    )
                    per_pkg_msgs[row.name] = message
                    per_pkg_logs[row.name] = log_one
                    last_installed_pkg = row.name
                    pip_logs.append((f"Pip output - {row.name}", log_one, not ok_one))
                    E.publish(
                        topic="PackagesPanel.install_single.done",
                        payload={"message": message, "package": row.name, "ok": ok_one},
                        level=("SUCCESS" if ok_one else "ERROR"),
                        source="packages_panel",
                        object_type="panel",
                        object_id="PackagesPanel",
                    )
                    st.session_state[logs_key] = pip_logs[-5:]
                    st.session_state[per_pkg_logs_key] = per_pkg_logs
                    st.session_state[per_pkg_msgs_key] = per_pkg_msgs
                    st.session_state[last_pkg_key] = last_installed_pkg
                    st.rerun()

                package_log = per_pkg_logs.get(row.name)
                if package_log:
                    with st.expander(
                        _tr("Pip output - {name}").format(name=row.name),
                        expanded=row.name == last_installed_pkg,
                    ):
                        st.code(package_log, language="text")
                st.divider()

        st.session_state[logs_key] = pip_logs[-5:]
        st.session_state[per_pkg_logs_key] = per_pkg_logs
        st.session_state[per_pkg_msgs_key] = per_pkg_msgs
        st.session_state[last_pkg_key] = last_installed_pkg

        for title, text, expanded in pip_logs[-5:]:
            with st.expander(title, expanded=expanded):
                st.code(text, language="text")
