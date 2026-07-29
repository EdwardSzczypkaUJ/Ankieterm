"""Locale-aware display labels for built-in reusable definitions and projects.

Business identifiers and user-authored names remain untouched.  Only catalog
items shipped with Ankieterm receive translated *display* labels.  This avoids
mixing Polish example names into an English UI while preserving canonical JSON
and stable IDs used by the runtime.
"""

from __future__ import annotations

from typing import Any

from core.i18n import get_lang


_PROJECT_EN: dict[str, tuple[str, str]] = {
    "project_ankieter_full": (
        "Survey workflow — full flow",
        "Interactive graph: publish a form → wait for a response → dataset → preliminary assessment → charts and report.",
    ),
    "project_client_matching_manual_welcome_v2": (
        "Match a specified client — choose values from CSV",
        "An operator or client selects four values in the Matching editor; the system compares the profile with 229 anonymous CSV records and creates a Top 10 ranking and report.",
    ),
    "project_client_matching_welcome_v2": (
        "Match a client to participants — CSV without consent data",
        "The client completes a profile → the response becomes a queries dataset → the system compares it with 229 anonymous CSV records with technical IDs → chart and report.",
    ),
    "project_clustering_similarity": (
        "Clustering and similarity",
        "Any dataset → data model → mapping → preparation → grouping → matching → report.",
    ),
    "project_pycaret_lesson": (
        "PyCaret lesson example",
        "Demonstration of optional lazy PyCaret import with a working fallback.",
    ),
    "project_responses_crm": (
        "Join responses with CRM",
        "A public survey output and a local CRM source are joined in one generic project graph.",
    ),
}

_INSTANCE_EN: dict[str, dict[str, str]] = {
    "project_ankieter_full": {
        "ank_recipients": "Respondent source",
        "ank_form": "Form schema",
        "ank_rules": "Form rules",
        "ank_publish": "Publish form",
        "ank_collect": "Collect responses",
        "ank_adapter": "Responses dataset",
        "ank_columns": "Map response columns",
        "ank_values": "Map values",
        "ank_filter": "Score filter 3+",
        "ank_chart": "Scores by department",
        "ank_report": "HTML report",
        "ank_assessment": "Preliminary work assessment",
    },
    "project_client_matching_manual_welcome_v2": {
        "cm_source": "Participants V2 with identifier",
        "cm_model": "Participant data model",
        "cm_clean": "Explicit missing-value categories",
        "cm_match": "Enter a profile and match the client",
        "cm_chart": "Ranking chart",
        "cm_report": "Specified-client report",
    },
    "project_client_matching_welcome_v2": {
        "cm_source": "Participants V2 with identifier",
        "cm_model": "Participant data model",
        "cm_clean": "Explicit missing-value categories",
        "cm_form": "Client profile form",
        "cm_rules": "Client profile validation",
        "cm_publish": "Publish profile form",
        "cm_collect": "Current client response",
        "cm_adapter": "Client profile as queries dataset",
        "cm_match": "Match client",
        "cm_chart": "Ranking chart",
        "cm_report": "Matching report",
    },
    "project_clustering_similarity": {
        "cl_source": "Example data source",
        "cl_model": "Data model",
        "cl_map": "Standardize fields",
        "cl_prepare": "Prepare data",
        "cl_group": "Group records",
        "cl_match": "Match records",
        "cl_chart": "Group charts",
        "cl_report": "Clustering report",
    },
    "project_pycaret_lesson": {
        "py_source": "Lesson data",
        "py_group": "PyCaret / KMeans fallback",
        "py_chart": "PyCaret group charts",
        "py_report": "PyCaret report",
    },
    "project_responses_crm": {
        "crm_source": "CRM source",
        "crm_join": "LEFT JOIN responses + CRM",
        "crm_filter": "Active customers",
        "crm_group": "Segment joined data",
        "crm_report": "CRM report",
    },
}

_DEFINITION_EN: dict[str, str] = {
    "def_aggregation": "Response count and average score by department",
    "def_chart": "Response count by department",
    "def_chart_client_matching_welcome_v2": "Matched-record ranking — client",
    "def_chart_groups": "KMeans group sizes",
    "def_chart_pycaret": "PyCaret group sizes",
    "def_column_mapping": "Training responses: satisfaction → score",
    "def_column_mapping_clustering": "Standardize clustering fields",
    "def_data_model": "Demo respondent data model",
    "def_data_model_client_matching_v2": "Client-matching data model V2",
    "def_data_model_clustering": "Clustering feature model V2",
    "def_data_source_client_matching_v2": "Participants V2 with identifier — 229 records",
    "def_data_source_crm": "Demo CRM — 12 customers",
    "def_data_source_csv": "Demo respondents — 480 records",
    "def_data_source_v1": "EXAMPLE_DATA_V1 — 140 records",
    "def_data_source_v2": "EXAMPLE_DATA_V2 — 229 records",
    "def_export": "Export responses with score 3+ to CSV",
    "def_filter": "Training score at least 3",
    "def_filter_active_customers": "Active CRM customers only",
    "def_form_publisher": "Publish participant survey",
    "def_form_publisher_client_profile_no_consent": "Publish client profile form",
    "def_form_rules": "Validate training score 1–5",
    "def_form_rules_client_profile_no_consent": "Validate client profile",
    "def_form_schema": "Participant survey and preliminary work assessment",
    "def_form_schema_client_profile_no_consent": "Client profile for matching — no consent field",
    "def_grouping": "KMeans — 5 respondent groups",
    "def_grouping_crm": "Segment responses joined with CRM",
    "def_grouping_pycaret": "PyCaret / KMeans fallback — 4 groups",
    "def_join": "LEFT JOIN training responses + CRM",
    "def_matching": "Mixed matching within groups",
    "def_matching_client_manual_welcome_v2": "Match a specified client — choose values",
    "def_matching_client_welcome_v2": "Match a client to participants from CSV V2",
    "def_preliminary_assessment": "Preliminary participant work assessment",
    "def_report": "Participant survey report",
    "def_report_client_manual_welcome_v2": "Specified-client report — selected values",
    "def_report_client_matching_welcome_v2": "Client-matching report — CSV without consent data",
    "def_report_clustering": "Clustering and similarity report",
    "def_report_crm": "Responses joined with CRM report",
    "def_report_pycaret": "PyCaret demonstration report",
    "def_response_adapter": "Training responses → dataset",
    "def_response_adapter_client_profile": "Client profile → queries dataset",
    "def_response_collector": "Live response collector — training",
    "def_response_collector_client_profile_demo": "Current client profile — live form",
    "def_result_store": "Materialize processed response dataset",
    "def_transform": "Fill missing favourite-place values",
    "def_value_mapping": "Recommend training: Yes/No → YES/NO",
    "def_value_mapping_client_matching_v2": "Missing responses → explicit category",
}


def _is_english_ui(language: str | None = None) -> bool:
    return str(language or get_lang()).strip().casefold() == "english"


def _origin_project_id(project: Any) -> str:
    project_id = str(getattr(project, "project_id", "") or "")
    if project_id in _PROJECT_EN:
        return project_id
    metadata = getattr(project, "metadata", {}) or {}
    cloned_from = str(metadata.get("cloned_from") or "")
    return cloned_from if cloned_from in _PROJECT_EN else project_id


def project_display_name(project: Any, *, language: str | None = None) -> str:
    raw = str(getattr(project, "name", "") or "")
    if not _is_english_ui(language):
        return raw
    key = _origin_project_id(project)
    return _PROJECT_EN.get(key, (raw, ""))[0] or raw


def project_display_description(project: Any, *, language: str | None = None) -> str:
    raw = str(getattr(project, "description", "") or "")
    if not _is_english_ui(language):
        return raw
    key = _origin_project_id(project)
    return _PROJECT_EN.get(key, ("", raw))[1] or raw


def instance_display_name(project: Any, instance: Any, *, language: str | None = None) -> str:
    raw = str(getattr(instance, "name", "") or "")
    if not _is_english_ui(language):
        return raw
    key = _origin_project_id(project)
    instance_id = str(getattr(instance, "instance_id", "") or "")
    return _INSTANCE_EN.get(key, {}).get(instance_id, raw)


def definition_display_name(definition: Any, *, language: str | None = None) -> str:
    raw = str(getattr(definition, "name", "") or "")
    if not _is_english_ui(language):
        return raw
    definition_id = str(getattr(definition, "definition_id", "") or "")
    return _DEFINITION_EN.get(definition_id, raw)


__all__ = [
    "project_display_name",
    "project_display_description",
    "instance_display_name",
    "definition_display_name",
]
