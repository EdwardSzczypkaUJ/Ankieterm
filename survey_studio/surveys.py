from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any
from uuid import uuid4

import pandas as pd

from core.source_registry import SourceRegistry

from .datasets import DatasetLoader
from .domain import Question, QuestionType, Survey, SurveyResponse, SurveyStatus
from .repository import StudioRepository
from .storage import WorkspacePaths, safe_id, utc_now
from .survey_columns import (
    ColumnNameStyle,
    derived_column_name,
    suggest_column_names,
    validate_column_names,
)
from .survey_test_data import SurveyTestDataOptions
from .survey_test_data import generate_test_responses as build_test_responses
from .tabular_contract import TABULAR_CONTRACT_VERSION

RESPONSE_TECHNICAL_COLUMNS: tuple[str, ...] = (
    "response_id",
    "survey_id",
    "respondent_id",
    "submitted_at",
    "consent",
    "is_test",
    "test_batch_id",
)


RESPONSE_TECHNICAL_LABELS: dict[str, str] = {
    "response_id": "Response ID",
    "survey_id": "Survey ID",
    "respondent_id": "Respondent ID",
    "submitted_at": "Submitted at",
    "consent": "Consent",
    "is_test": "Test response",
    "test_batch_id": "Test batch ID",
}


class SurveyValidationError(ValueError):
    def __init__(self, errors: dict[str, str]) -> None:
        super().__init__("Formularz ankiety zawiera błędy.")
        self.errors = errors


class SurveyService:
    """Application service for questionnaire authoring and response collection."""

    def __init__(self, analysis_dir: str | Path) -> None:
        self.analysis_dir = Path(analysis_dir).resolve()
        self.repository = StudioRepository(self.analysis_dir)
        self.datasets = DatasetLoader(self.analysis_dir)
        self.sources = SourceRegistry(self.analysis_dir)

    def create_survey(
        self,
        *,
        title: str,
        owner_id: str = "default",
        description: str = "",
        questions: list[Question | dict[str, Any]] | None = None,
        anonymous: bool = True,
        consent_text: str = "",
    ) -> Survey:
        survey = Survey(
            owner_id=owner_id,
            title=title,
            description=description,
            questions=[q if isinstance(q, Question) else Question.model_validate(q) for q in (questions or [])],
            anonymous=anonymous,
            consent_text=consent_text,
        )
        saved = self.repository.save_survey(survey)
        # Create the analytical response dataset immediately, even for an
        # empty draft.  Its schema is refreshed after every survey edit, so
        # Data Modeler can expose question/answer fields before the first
        # response is collected.
        self.materialize_responses(saved.survey_id, set_active=False)
        return saved

    def duplicate_survey(self, survey_id: str, *, owner_id: str | None = None) -> Survey:
        source = self.repository.get_survey(survey_id)
        if not source:
            raise KeyError(f"Nie znaleziono ankiety: {survey_id}")
        payload = source.model_dump(mode="json")
        payload.update(
            survey_id=f"survey_{uuid4().hex[:12]}",
            owner_id=owner_id or source.owner_id,
            title=f"{source.title} — kopia",
            status=SurveyStatus.DRAFT,
            created_at=utc_now(),
            updated_at=utc_now(),
        )
        duplicate = self.repository.save_survey(Survey.model_validate(payload))
        self.materialize_responses(duplicate.survey_id, set_active=False)
        return duplicate

    def publish(self, survey_id: str) -> Survey:
        survey = self._require_survey(survey_id)
        if not survey.questions:
            raise SurveyValidationError({"questions": "Ankieta musi zawierać co najmniej jedno pytanie."})
        survey.status = SurveyStatus.PUBLISHED
        return self.repository.save_survey(survey)

    def archive(self, survey_id: str) -> Survey:
        survey = self._require_survey(survey_id)
        survey.status = SurveyStatus.ARCHIVED
        return self.repository.save_survey(survey)

    def _require_survey(self, survey_id: str) -> Survey:
        survey = self.repository.get_survey(survey_id)
        if not survey:
            raise KeyError(f"Nie znaleziono ankiety: {survey_id}")
        return survey

    @staticmethod
    def _is_blank(value: Any) -> bool:
        if value is None:
            return True
        if isinstance(value, str):
            return not value.strip()
        if isinstance(value, (list, tuple, set, dict)):
            return len(value) == 0
        return False

    def validate_answers(self, survey: Survey, answers: dict[str, Any], *, consent: bool) -> dict[str, Any]:
        errors: dict[str, str] = {}
        if survey.consent_text and not consent:
            errors["consent"] = "Zgoda jest wymagana do wysłania odpowiedzi."
        normalized: dict[str, Any] = {}
        for question in survey.questions:
            if not question.active:
                continue
            value = answers.get(question.question_id)
            if question.required and self._is_blank(value):
                errors[question.question_id] = "To pole jest wymagane."
                continue
            if self._is_blank(value):
                normalized[question.question_id] = (
                    None if question.question_type != QuestionType.MULTIPLE_CHOICE else []
                )
                continue

            qtype = str(question.question_type)
            try:
                if qtype in {QuestionType.NUMBER.value, QuestionType.RATING.value}:
                    number = float(value)
                    if question.min_value is not None and number < question.min_value:
                        raise ValueError(f"Wartość nie może być mniejsza niż {question.min_value}.")
                    if question.max_value is not None and number > question.max_value:
                        raise ValueError(f"Wartość nie może być większa niż {question.max_value}.")
                    normalized[question.question_id] = int(number) if number.is_integer() else number
                elif qtype == QuestionType.SINGLE_CHOICE.value:
                    text = str(value)
                    if text not in question.options:
                        raise ValueError("Wybrano wartość spoza listy opcji.")
                    normalized[question.question_id] = text
                elif qtype == QuestionType.MULTIPLE_CHOICE.value:
                    values = list(value) if isinstance(value, (list, tuple, set)) else [str(value)]
                    invalid = [item for item in values if item not in question.options]
                    if invalid:
                        raise ValueError("Wybrano wartość spoza listy opcji.")
                    normalized[question.question_id] = values
                elif qtype == QuestionType.BOOLEAN.value:
                    normalized[question.question_id] = bool(value)
                else:
                    normalized[question.question_id] = str(value).strip()
            except (TypeError, ValueError) as exc:
                errors[question.question_id] = str(exc)
        if errors:
            raise SurveyValidationError(errors)
        return normalized

    def submit_response(
        self,
        survey_id: str,
        answers: dict[str, Any],
        *,
        respondent_id: str | None = None,
        consent: bool = False,
        allow_draft: bool = False,
    ) -> SurveyResponse:
        survey = self._require_survey(survey_id)
        if str(survey.status) != SurveyStatus.PUBLISHED.value and not allow_draft:
            raise SurveyValidationError({"survey": "Ankieta nie jest opublikowana."})
        normalized = self.validate_answers(survey, answers, consent=consent)
        response = SurveyResponse(
            survey_id=survey.survey_id,
            respondent_id=None if survey.anonymous else (respondent_id or None),
            consent=consent,
            answers=normalized,
        )
        saved = self.repository.save_response(response)
        # Keep the analytical dataset current after every valid response.
        self.materialize_responses(survey_id, set_active=False)
        return saved

    @staticmethod
    def _responses_to_dataframe(
        survey: Survey,
        responses: list[SurveyResponse],
        *,
        include_one_hot: bool = True,
    ) -> pd.DataFrame:
        question_by_id = {q.question_id: q for q in survey.questions}
        records: list[dict[str, Any]] = []
        for response in responses:
            row: dict[str, Any] = {
                "response_id": response.response_id,
                "survey_id": response.survey_id,
                "respondent_id": response.respondent_id,
                "submitted_at": response.submitted_at,
                "consent": response.consent,
                "is_test": bool(response.is_test),
                "test_batch_id": str(response.metadata.get("test_batch_id") or ""),
            }
            for question_id, question in question_by_id.items():
                value = response.answers.get(question_id)
                if str(question.question_type) == QuestionType.MULTIPLE_CHOICE.value:
                    values = list(value or [])
                    row[question_id] = " | ".join(map(str, values))
                    if include_one_hot:
                        for option in question.options:
                            option_id = safe_id(option, fallback="option")
                            row[f"{question_id}__{option_id}"] = int(option in values)
                else:
                    row[question_id] = value
            records.append(row)

        base_columns = list(RESPONSE_TECHNICAL_COLUMNS)
        question_columns: list[str] = []
        for question in survey.questions:
            question_columns.append(question.question_id)
            if include_one_hot and str(question.question_type) == QuestionType.MULTIPLE_CHOICE.value:
                question_columns.extend(
                    f"{question.question_id}__{safe_id(option, fallback='option')}" for option in question.options
                )
        return pd.DataFrame.from_records(records, columns=base_columns + question_columns)

    def responses_dataframe(
        self,
        survey_id: str,
        *,
        include_one_hot: bool = True,
        response_scope: str = "all",
    ) -> pd.DataFrame:
        survey = self._require_survey(survey_id)
        responses = self.repository.list_responses(survey_id, scope=response_scope)
        return self._responses_to_dataframe(survey, responses, include_one_hot=include_one_hot)

    @staticmethod
    def _deduplicated_display_labels(labels: list[tuple[str, str]]) -> dict[str, str]:
        """Build stable, readable labels without silently losing duplicates."""

        result: dict[str, str] = {}
        used: dict[str, int] = {}
        for raw_name, requested in labels:
            base = str(requested or raw_name).strip() or raw_name
            marker = base.casefold()
            used[marker] = used.get(marker, 0) + 1
            result[raw_name] = base if used[marker] == 1 else f"{base} ({used[marker]})"
        return result

    def response_dataset_schema(self, survey_id: str, *, include_one_hot: bool = True) -> dict[str, Any]:
        """Describe response columns and their role in analytical tools.

        Question identifiers remain the physical keys in SQLite and raw
        response storage. A saved ``Survey.column_names`` alias has priority in
        the logical dataset; otherwise the full question wording is used. CSV
        export can deliberately choose business, question-text or physical
        headers without changing the underlying answer keys.
        """

        survey = self._require_survey(survey_id)
        label_requests: list[tuple[str, str]] = []
        primary_answer_columns: list[str] = []
        derived_answer_columns: list[str] = []
        question_schema: list[dict[str, Any]] = []

        for question in survey.questions:
            primary_answer_columns.append(question.question_id)
            logical_name = str(survey.column_names.get(question.question_id) or question.label).strip() or question.label
            label_requests.append((question.question_id, logical_name))
            derived_columns: list[dict[str, str]] = []
            if include_one_hot and str(question.question_type) == QuestionType.MULTIPLE_CHOICE.value:
                for option in question.options:
                    column = f"{question.question_id}__{safe_id(option, fallback='option')}"
                    derived_answer_columns.append(column)
                    derived_logical_name = (
                        derived_column_name(logical_name, option)
                        if question.question_id in survey.column_names
                        else f"{question.label} — {option}"
                    )
                    derived_columns.append(
                        {
                            "column": column,
                            "option": option,
                            "column_name": derived_logical_name,
                        }
                    )
                    label_requests.append((column, derived_logical_name))
            question_schema.append(
                {
                    "question_id": question.question_id,
                    "label": question.label,
                    "column_name": logical_name,
                    "question_type": str(question.question_type),
                    "required": bool(question.required),
                    "active": bool(question.active),
                    "options": list(question.options),
                    "order": int(question.order),
                    "answer_column": question.question_id,
                    "derived_columns": derived_columns,
                }
            )

        column_labels = self._deduplicated_display_labels(label_requests)
        source_primary_answer_columns = [column_labels[column] for column in primary_answer_columns]
        source_derived_answer_columns = [column_labels[column] for column in derived_answer_columns]
        source_answer_columns = source_primary_answer_columns + source_derived_answer_columns

        # Enrich the question dictionary with both storage-level and source-
        # table names.  Older keys remain unchanged for compatibility.
        for item in question_schema:
            physical = str(item["answer_column"])
            source = column_labels.get(physical, physical)
            item["physical_answer_column"] = physical
            item["source_column"] = source
            for derived in list(item.get("derived_columns") or []):
                physical_derived = str(derived["column"])
                derived["physical_column"] = physical_derived
                derived["source_column"] = column_labels.get(physical_derived, physical_derived)

        physical_column_roles = {
            **{column: "survey_answer" for column in primary_answer_columns},
            **{column: "survey_answer_derived" for column in derived_answer_columns},
            **{column: "survey_metadata" for column in RESPONSE_TECHNICAL_COLUMNS},
        }
        column_roles = {
            **{column: "survey_answer" for column in source_primary_answer_columns},
            **{column: "survey_answer_derived" for column in source_derived_answer_columns},
            **{column: "survey_metadata" for column in RESPONSE_TECHNICAL_COLUMNS},
        }
        physical_to_source = {
            **column_labels,
            **{column: column for column in RESPONSE_TECHNICAL_COLUMNS},
        }
        source_to_physical = {source: physical for physical, source in physical_to_source.items()}
        aliases: dict[str, str] = {}
        for item in question_schema:
            source = str(item["source_column"])
            for alias in (
                item.get("question_id"),
                item.get("label"),
                item.get("column_name"),
                item.get("answer_column"),
                item.get("physical_answer_column"),
                source,
            ):
                value = str(alias or "").strip()
                if value:
                    aliases.setdefault(value, source)
            for derived in list(item.get("derived_columns") or []):
                derived_source = str(derived.get("source_column") or "")
                for alias in (
                    derived.get("column"),
                    derived.get("physical_column"),
                    derived.get("column_name"),
                    derived_source,
                ):
                    value = str(alias or "").strip()
                    if value and derived_source:
                        aliases.setdefault(value, derived_source)
        for column in RESPONSE_TECHNICAL_COLUMNS:
            aliases.setdefault(column, column)
        return {
            "tabular_contract_version": TABULAR_CONTRACT_VERSION,
            "tabular_contract_kind": "flat_source_table",
            "question_schema": question_schema,
            "question_labels": {item["question_id"]: item["label"] for item in question_schema},
            "column_names": {item["question_id"]: item["column_name"] for item in question_schema},
            # Compatibility: physical answer keys remain available under the
            # historical fields.  New source_* fields describe the actual
            # CSV-like table consumed by analytical modules.
            "column_labels": column_labels,
            "physical_to_source_columns": physical_to_source,
            "source_to_physical_columns": source_to_physical,
            "column_aliases": aliases,
            "column_roles": column_roles,
            "physical_column_roles": physical_column_roles,
            "primary_answer_columns": primary_answer_columns,
            "derived_answer_columns": derived_answer_columns,
            "answer_columns": primary_answer_columns + derived_answer_columns,
            "source_primary_answer_columns": source_primary_answer_columns,
            "source_derived_answer_columns": source_derived_answer_columns,
            "source_answer_columns": source_answer_columns,
            "default_visible_columns": source_answer_columns,
            "technical_columns": list(RESPONSE_TECHNICAL_COLUMNS),
        }

    def _format_response_frame(
        self,
        survey: Survey,
        frame: pd.DataFrame,
        *,
        include_one_hot: bool,
        include_metadata: bool,
        naming_mode: str,
    ) -> pd.DataFrame:
        schema = self.response_dataset_schema(survey.survey_id, include_one_hot=include_one_hot)
        answer_columns = [column for column in schema["answer_columns"] if column in frame.columns]
        metadata_columns = [column for column in schema["technical_columns"] if column in frame.columns]
        other_columns = [column for column in frame.columns if column not in answer_columns + metadata_columns]
        ordered = answer_columns + (metadata_columns if include_metadata else []) + other_columns

        mode = str(naming_mode or "business").strip().lower()
        if mode == "physical":
            display_labels: dict[str, str] = {}
        elif mode == "question":
            display_labels = dict(RESPONSE_TECHNICAL_LABELS)
            for question in schema["question_schema"]:
                display_labels[question["answer_column"]] = question["label"]
                for derived in question.get("derived_columns", []):
                    display_labels[str(derived["column"])] = f"{question['label']} — {derived['option']}"
        elif mode == "business":
            # Business/export names are intentionally machine-friendly.
            # Technical columns retain their stable physical identifiers.
            display_labels = dict(schema["physical_to_source_columns"])
        else:
            raise ValueError(f"Unknown response column naming mode: {naming_mode}")

        renamed = frame.loc[:, ordered].rename(columns=display_labels)
        renamed.attrs["survey_response_schema"] = schema
        renamed.attrs["column_naming_mode"] = mode
        renamed.attrs["survey_studio_source_table"] = mode == "business"
        return renamed

    def responses_display_dataframe(
        self,
        survey_id: str,
        *,
        include_one_hot: bool = True,
        include_metadata: bool = True,
        naming_mode: str = "business",
        response_scope: str = "all",
    ) -> pd.DataFrame:
        """Return a readable/exportable response table with question fields first."""

        survey = self._require_survey(survey_id)
        frame = self.responses_dataframe(
            survey_id,
            include_one_hot=include_one_hot,
            response_scope=response_scope,
        )
        return self._format_response_frame(
            survey,
            frame,
            include_one_hot=include_one_hot,
            include_metadata=include_metadata,
            naming_mode=naming_mode,
        )

    def local_column_name_suggestions(
        self,
        survey_id: str,
        *,
        style: ColumnNameStyle | str = ColumnNameStyle.BUSINESS,
    ) -> dict[str, str]:
        survey = self._require_survey(survey_id)
        return suggest_column_names(survey.questions, style=style)

    def set_column_names(
        self,
        survey_id: str,
        mapping: dict[str, Any],
    ) -> tuple[Survey, list[str]]:
        """Persist validated analytical names and refresh the managed dataset."""

        survey = self._require_survey(survey_id)
        normalized, issues = validate_column_names(survey.questions, mapping)
        if len(normalized) != len(survey.questions):
            blocking = [issue for issue in issues if "normalized to" not in issue]
            raise ValueError("; ".join(blocking or issues or ["Column names are incomplete."]))
        survey.column_names = normalized
        saved = self.repository.save_survey(survey)
        self.materialize_responses(saved.survey_id, set_active=False)
        return saved, issues

    def reset_column_names(self, survey_id: str) -> Survey:
        survey = self._require_survey(survey_id)
        survey.column_names = {}
        saved = self.repository.save_survey(survey)
        self.materialize_responses(saved.survey_id, set_active=False)
        return saved

    def export_responses_dataframe(
        self,
        survey_id: str,
        *,
        naming_mode: str = "business",
        include_metadata: bool = True,
        include_one_hot: bool = False,
        response_scope: str = "all",
    ) -> pd.DataFrame:
        return self.responses_display_dataframe(
            survey_id,
            include_one_hot=include_one_hot,
            include_metadata=include_metadata,
            naming_mode=naming_mode,
            response_scope=response_scope,
        )

    def responses_csv_bytes(
        self,
        survey_id: str,
        *,
        naming_mode: str = "business",
        include_metadata: bool = True,
        include_one_hot: bool = False,
        response_scope: str = "all",
        delimiter: str = ",",
        encoding: str = "utf-8-sig",
    ) -> bytes:
        if delimiter not in {",", ";", "\t"}:
            raise ValueError("CSV delimiter must be comma, semicolon or tab.")
        if encoding not in {"utf-8", "utf-8-sig"}:
            raise ValueError("CSV encoding must be utf-8 or utf-8-sig.")
        frame = self.export_responses_dataframe(
            survey_id,
            naming_mode=naming_mode,
            include_metadata=include_metadata,
            include_one_hot=include_one_hot,
            response_scope=response_scope,
        )
        text = frame.to_csv(index=False, sep=delimiter, lineterminator="\n")
        return text.encode(encoding)

    def save_responses_csv(
        self,
        survey_id: str,
        *,
        naming_mode: str = "business",
        include_metadata: bool = True,
        include_one_hot: bool = False,
        response_scope: str = "all",
        delimiter: str = ",",
        encoding: str = "utf-8-sig",
    ) -> dict[str, Any]:
        survey = self._require_survey(survey_id)
        payload = self.responses_csv_bytes(
            survey_id,
            naming_mode=naming_mode,
            include_metadata=include_metadata,
            include_one_hot=include_one_hot,
            response_scope=response_scope,
            delimiter=delimiter,
            encoding=encoding,
        )
        frame = self.export_responses_dataframe(
            survey_id,
            naming_mode=naming_mode,
            include_metadata=include_metadata,
            include_one_hot=include_one_hot,
            response_scope=response_scope,
        )
        paths = WorkspacePaths(self.analysis_dir).ensure()
        export_dir = paths.exports / safe_id(survey_id)
        export_dir.mkdir(parents=True, exist_ok=True)
        stamp = utc_now().replace("-", "").replace(":", "").replace("T", "_").replace("Z", "")
        filename = f"{stamp}_{safe_id(survey.title)}_{safe_id(response_scope)}_{safe_id(naming_mode)}.csv"
        target = export_dir / filename
        temporary = target.with_name(f".{target.name}.tmp")
        temporary.write_bytes(payload)
        os.replace(temporary, target)
        try:
            relative_path = target.relative_to(self.analysis_dir).as_posix()
        except ValueError:
            relative_path = str(target)
        return {
            "path": relative_path,
            "rows": int(len(frame)),
            "columns": int(len(frame.columns)),
            "naming_mode": naming_mode,
            "response_scope": response_scope,
            "encoding": encoding,
            "delimiter": delimiter,
        }

    def preview_test_responses(
        self,
        survey_id: str,
        options: SurveyTestDataOptions,
        *,
        naming_mode: str = "business",
        limit: int = 10,
    ) -> pd.DataFrame:
        survey = self._require_survey(survey_id)
        preview_options = options.model_copy(update={"count": min(options.count, max(1, limit))})
        responses = build_test_responses(survey, preview_options, batch_id="preview")
        for response in responses:
            response.answers = self.validate_answers(survey, response.answers, consent=response.consent)
        frame = self._responses_to_dataframe(survey, responses, include_one_hot=False)
        return self._format_response_frame(
            survey,
            frame,
            include_one_hot=False,
            include_metadata=True,
            naming_mode=naming_mode,
        )

    def generate_test_responses(
        self,
        survey_id: str,
        options: SurveyTestDataOptions,
        *,
        actor_id: str = "default",
    ) -> dict[str, Any]:
        survey = self._require_survey(survey_id)
        removed = 0
        if options.replace_existing_test_data:
            removed = self.repository.delete_test_responses(survey_id, actor_id=actor_id)
        responses = build_test_responses(survey, options)
        for response in responses:
            response.answers = self.validate_answers(survey, response.answers, consent=response.consent)
        self.repository.save_responses_bulk(responses, actor_id=actor_id)
        dataset = self.materialize_responses(survey_id, set_active=False)
        return {
            "generated": len(responses),
            "removed": removed,
            "test_count": self.repository.response_count(survey_id, scope="test"),
            "real_count": self.repository.response_count(survey_id, scope="real"),
            "dataset_id": dataset.get("dataset_id"),
            "batch_id": responses[0].metadata.get("test_batch_id") if responses else "",
        }

    def delete_test_responses(self, survey_id: str, *, actor_id: str = "default") -> int:
        removed = self.repository.delete_test_responses(survey_id, actor_id=actor_id)
        self.materialize_responses(survey_id, set_active=False)
        return removed

    def storage_manifest(self, survey_id: str | None = None) -> dict[str, Any]:
        """Return portable persistence locations for the survey workflow."""

        paths = WorkspacePaths(self.analysis_dir).ensure()

        def relative(path: Path) -> str:
            try:
                return path.relative_to(self.analysis_dir).as_posix()
            except ValueError:
                return str(path)

        payload: dict[str, Any] = {
            "analysis_dir": str(self.analysis_dir),
            "database_path": relative(paths.database),
            "survey_table": "surveys",
            "survey_definition_column": "definition_json",
            "responses_table": "responses",
            "answers_column": "answers_json",
            "dataset_registry_path": ".workflow/datasets_registry.json",
            "dataset_metadata_dir": ".workflow/datasets",
            "source_metadata_dir": ".workflow/sources",
            "survey_exports_dir": ".workflow/studio/exports",
            "portable": True,
        }
        if survey_id:
            dataset_id = f"responses_{safe_id(survey_id)}"
            source_id = f"source_survey_{safe_id(survey_id)}"
            payload.update(
                {
                    "survey_id": survey_id,
                    "dataset_id": dataset_id,
                    "source_id": source_id,
                    "analytical_dataset_path": relative(paths.data / f"{safe_id(dataset_id)}.csv.gz"),
                    "dataset_metadata_path": f".workflow/datasets/{safe_id(dataset_id)}.json",
                    "source_metadata_path": f".workflow/sources/{safe_id(source_id)}.json",
                    "survey_exports_path": f".workflow/studio/exports/{safe_id(survey_id)}",
                }
            )
        return payload

    def materialize_responses(self, survey_id: str, *, set_active: bool = True) -> dict[str, Any]:
        survey = self._require_survey(survey_id)
        # Materialize the same flat source table a user would obtain by
        # importing a CSV: one response per row, one analytical variable per
        # column.  Stable question IDs remain in SQLite and metadata aliases,
        # not as the primary column names exposed to analytical modules.
        frame = self.responses_display_dataframe(
            survey_id,
            include_one_hot=True,
            include_metadata=True,
            naming_mode="business",
        )
        dataset_id = f"responses_{safe_id(survey_id)}"
        source_id = f"source_survey_{safe_id(survey_id)}"
        schema = self.response_dataset_schema(survey_id)
        storage = self.storage_manifest(survey_id)
        real_response_count = self.repository.response_count(survey_id, scope="real")
        test_response_count = self.repository.response_count(survey_id, scope="test")
        default_label = f"Odpowiedzi: {survey.title}"
        existing_source = self.sources.get_source(source_id) or {}
        existing_label = str(existing_source.get("label") or "").strip()
        label_is_default = bool(existing_source.get("label_is_default", True))
        source_label = default_label if not existing_label or label_is_default else existing_label

        # The first data source in a new analysis becomes active automatically.
        # Later survey edits refresh their own analytical table without stealing
        # focus from a source the analyst selected explicitly.
        activate_result = bool(
            set_active
            or (
                not self.sources.active_source_id()
                and not self.datasets.registry.active_dataset_id()
            )
        )

        # The analytical CSV is created first.  Its returned path is the single
        # canonical path copied to source metadata, so Sources and Data Modeler
        # cannot point at two different locations.
        dataset = self.datasets.register_dataframe(
            frame,
            dataset_id=dataset_id,
            label=source_label,
            dataset_kind="survey_responses",
            source_id=source_id,
            source_type="survey",
            metadata={
                "status": "validated",
                "survey_id": survey.survey_id,
                **schema,
                "storage": storage,
                "response_count": int(len(frame)),
                "real_response_count": int(real_response_count),
                "test_response_count": int(test_response_count),
                "survey_title": survey.title,
                "survey_status": str(survey.status),
                "survey_anonymous": bool(survey.anonymous),
                "source_table_columns": [str(column) for column in frame.columns],
                "source_table_contract": "csv_compatible",
                "validated_at": utc_now(),
            },
            set_active=activate_result,
        )
        analytical_path = str(
            dataset.get("materialized_path")
            or dataset.get("data_path")
            or storage["analytical_dataset_path"]
        )
        source_record = {
            "source_id": source_id,
            "label": source_label,
            "default_label": default_label,
            "label_is_default": label_is_default if existing_label else True,
            "source_type": "survey",
            "origin": "managed",
            "managed": True,
            "managed_by": "survey_service",
            "dataset_id": dataset_id,
            "data_path": analytical_path,
            "status": "validated",
            "config": {
                "survey_id": survey.survey_id,
                "dataset_id": dataset_id,
                "path": analytical_path,
                "storage_path": analytical_path,
                "managed_by": "survey_service",
                "read_only": True,
            },
            "preview": {
                "path": analytical_path,
                "dataset_id": dataset_id,
                "rows_preview": int(len(frame)),
                "real_response_count": int(real_response_count),
                "test_response_count": int(test_response_count),
                "columns_count": int(len(frame.columns)),
                "columns": list(map(str, frame.columns)),
                "dtypes": {str(column): str(dtype) for column, dtype in frame.dtypes.items()},
                "answer_columns": list(schema["source_answer_columns"]),
                "physical_answer_columns": list(schema["answer_columns"]),
                "source_answer_columns": list(schema["source_answer_columns"]),
                "technical_columns": list(schema["technical_columns"]),
                "error": None,
                "previewed_at": utc_now(),
            },
            "validation": {
                "status": "valid",
                "validated_at": utc_now(),
                "dataset_id": dataset_id,
                "path": analytical_path,
            },
            "updated_at": utc_now(),
        }
        self.sources.save_source(source_record, set_active=False)
        if activate_result:
            self.sources.set_active(source_id, sync_dataset=True)
        return dataset

    def delete_survey(self, survey_id: str, *, actor_id: str = "default") -> None:
        """Delete a survey together with its derived response dataset."""

        dataset_id = f"responses_{safe_id(survey_id)}"
        source_id = f"source_survey_{safe_id(survey_id)}"
        metadata = self.datasets.registry.get_dataset(dataset_id)
        if metadata:
            path = self.datasets.resolve_data_path(metadata)
            if path and path.exists():
                try:
                    path.unlink()
                except OSError:
                    pass
            self.datasets.registry.delete_dataset(dataset_id)
        self.sources.delete_source(source_id)
        export_dir = WorkspacePaths(self.analysis_dir).ensure().exports / safe_id(survey_id)
        if export_dir.exists():
            shutil.rmtree(export_dir, ignore_errors=True)
        self.repository.delete_survey(survey_id, actor_id=actor_id)

    def create_demo_survey(self, *, owner_id: str = "default") -> Survey:
        return self.create_survey(
            title="Preferencje zawodowe i edukacyjne",
            owner_id=owner_id,
            description="Przykładowa ankieta pokazująca obsługiwane typy pytań.",
            consent_text="Wyrażam zgodę na wykorzystanie anonimowych odpowiedzi do analiz statystycznych.",
            questions=[
                Question(
                    label="Przedział wiekowy",
                    question_type=QuestionType.SINGLE_CHOICE,
                    options=["18–24", "25–34", "35–44", "45+"],
                    required=True,
                    order=1,
                ),
                Question(
                    label="Branża",
                    question_type=QuestionType.SINGLE_CHOICE,
                    options=["IT", "Finanse", "Edukacja", "Zdrowie", "Inna"],
                    required=True,
                    order=2,
                ),
                Question(
                    label="Lata doświadczenia", question_type=QuestionType.NUMBER, min_value=0, max_value=60, order=3
                ),
                Question(
                    label="Preferowane formy nauki",
                    question_type=QuestionType.MULTIPLE_CHOICE,
                    options=["Kurs online", "Warsztaty", "Książki", "ChatGPT", "Projekty własne"],
                    order=4,
                ),
                Question(
                    label="Satysfakcja zawodowa",
                    question_type=QuestionType.RATING,
                    min_value=1,
                    max_value=10,
                    step=1,
                    required=True,
                    order=5,
                ),
                Question(label="Dodatkowy komentarz", question_type=QuestionType.TEXTAREA, order=6),
            ],
        )
