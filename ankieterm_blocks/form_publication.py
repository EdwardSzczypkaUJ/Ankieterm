"""Native published-form responses for generic ``ProjectGraph`` projects.

The module deliberately contains no survey-specific project model and no UI
panel bridge.  A ``form_publication`` artifact is an ordinary block artifact.
Responses are stored under the owning project's runtime directory and can be
consumed by the generic ``response_collector`` executor on the next run.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from .graph import GraphEditorService
from .models import ProjectGraph, RuntimeStatus, VersionMode, safe_slug, utc_now
from .storage import AtomicJsonStore, LibraryRepository, ProjectRepository


class FormSubmissionError(ValueError):
    """Validation failure with field-addressable messages."""

    def __init__(self, errors: Mapping[str, str] | str) -> None:
        self.errors = dict(errors) if isinstance(errors, Mapping) else {"form": str(errors)}
        super().__init__("; ".join(str(value) for value in self.errors.values()))


class PublishedFormResponse(BaseModel):
    """One project-scoped response to a published generic form."""

    model_config = ConfigDict(extra="forbid")

    response_id: str = Field(default_factory=lambda: f"resp_{uuid4().hex[:16]}")
    publication_id: str
    project_id: str
    publisher_instance_id: str
    respondent_id: str | None = None
    token: str | None = None
    consent: bool = False
    answers: dict[str, Any] = Field(default_factory=dict)
    status: str = "COMPLETED"
    submitted_at: str = Field(default_factory=utc_now)
    is_test: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)

    def collector_payload(self) -> dict[str, Any]:
        """Return the neutral payload expected by ``response_collector``."""

        return {
            "response_id": self.response_id,
            "publication_id": self.publication_id,
            "respondent_id": self.respondent_id,
            "token": self.token,
            "consent": self.consent,
            "answers": dict(self.answers),
            "status": self.status,
            "submitted_at": self.submitted_at,
            "is_test": self.is_test,
            "metadata": dict(self.metadata),
        }


class ResponseImportResult(BaseModel):
    """Summary of one bulk response import."""

    model_config = ConfigDict(extra="forbid")

    batch_id: str
    imported_count: int = 0
    skipped_count: int = 0
    error_count: int = 0
    response_ids: list[str] = Field(default_factory=list)
    errors: list[dict[str, Any]] = Field(default_factory=list)


def _blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, set, dict)):
        return len(value) == 0
    return False


def _number(value: Any, *, integer: bool = False) -> int | float:
    number = float(value)
    if integer or number.is_integer():
        return int(number)
    return number


def _iso_value(value: Any) -> str:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value).strip()


def _field_specs(schema: Mapping[str, Any]) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    sections = schema.get("sections") or []
    if not isinstance(sections, list):
        return fields
    for section in sorted(
        (item for item in sections if isinstance(item, Mapping) and item.get("enabled", True)),
        key=lambda item: (int(item.get("order") or 0), str(item.get("section_id") or "")),
    ):
        raw_fields = section.get("fields") or []
        if not isinstance(raw_fields, list):
            continue
        fields.extend(
            dict(item)
            for item in sorted(
                (item for item in raw_fields if isinstance(item, Mapping)),
                key=lambda item: (int(item.get("order") or 0), str(item.get("field_id") or "")),
            )
        )
    return fields


def publication_field_specs(publication: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return ordered field contracts from one published generic form."""

    schema = publication.get("schema") if isinstance(publication.get("schema"), Mapping) else {}
    return _field_specs(schema)


def response_import_columns(publication: Mapping[str, Any]) -> list[str]:
    """Return reserved metadata columns followed by form field identifiers."""

    return [
        "__respondent_id",
        "__token",
        "__consent",
        "__submitted_at",
        *[str(field.get("field_id") or "") for field in publication_field_specs(publication) if field.get("field_id")],
    ]


def _import_value(value: Any) -> Any:
    """Normalize tabular null values without importing pandas as a dependency."""

    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    text = str(value).strip() if isinstance(value, str) else value
    if isinstance(text, str) and text.casefold() in {"", "nan", "none", "null", "<na>"}:
        return None
    return value


def _bool_import_value(value: Any, *, default: bool = False) -> bool:
    value = _import_value(value)
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().casefold() in {"1", "true", "yes", "y", "tak", "t", "on"}


def _rule_matches(actual: Any, operator: str, expected: Any) -> bool:
    op = str(operator or "eq").strip().casefold()
    try:
        if op == "eq":
            return actual == expected
        if op == "ne":
            return actual != expected
        if op == "gt":
            return float(actual) > float(expected)
        if op == "gte":
            return float(actual) >= float(expected)
        if op == "lt":
            return float(actual) < float(expected)
        if op == "lte":
            return float(actual) <= float(expected)
        if op == "contains":
            return str(expected) in str(actual)
        if op == "not_contains":
            return str(expected) not in str(actual)
        if op == "starts_with":
            return str(actual).startswith(str(expected))
        if op == "ends_with":
            return str(actual).endswith(str(expected))
        if op == "in":
            values = expected if isinstance(expected, (list, tuple, set)) else [expected]
            return actual in values
        if op == "not_in":
            values = expected if isinstance(expected, (list, tuple, set)) else [expected]
            return actual not in values
        if op == "between":
            values = list(expected) if isinstance(expected, (list, tuple)) else []
            return len(values) >= 2 and float(values[0]) <= float(actual) <= float(values[1])
        if op == "is_null":
            return _blank(actual)
        if op == "not_null":
            return not _blank(actual)
    except (TypeError, ValueError):
        return False
    return False


def validate_form_answers(
    publication: Mapping[str, Any],
    answers: Mapping[str, Any],
    *,
    respondent_id: str | None = None,
    token: str | None = None,
    consent: bool = False,
) -> dict[str, Any]:
    """Validate and normalize one response against a publication contract."""

    errors: dict[str, str] = {}
    if str(publication.get("status") or "").upper() != "PUBLISHED":
        errors["publication"] = "Formularz nie jest opublikowany."

    expires_at = str(publication.get("expires_at") or "").strip()
    if expires_at:
        try:
            expiry = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=UTC)
            if datetime.now(UTC) > expiry:
                errors["publication"] = "Publikacja formularza wygasła."
        except ValueError:
            errors["publication"] = "Publikacja ma nieprawidłową datę wygaśnięcia."

    token_mode = str(publication.get("token_mode") or "optional").casefold()
    if token_mode in {"required", "per_recipient"} and not str(token or "").strip():
        errors["token"] = "Token formularza jest wymagany."

    allow_anonymous = bool(publication.get("allow_anonymous", True))
    schema = publication.get("schema") if isinstance(publication.get("schema"), Mapping) else {}
    schema_anonymous = bool(schema.get("anonymous", True))
    if not allow_anonymous or not schema_anonymous:
        if not str(respondent_id or "").strip():
            errors["respondent_id"] = "Identyfikator respondenta jest wymagany."

    consent_text = str(schema.get("consent_text") or publication.get("consent_text") or "").strip()
    if consent_text and not consent:
        errors["consent"] = "Zgoda jest wymagana do wysłania odpowiedzi."

    normalized: dict[str, Any] = {}
    for field in _field_specs(schema):
        field_id = str(field.get("field_id") or "").strip()
        if not field_id:
            continue
        value = answers.get(field_id)
        field_type = str(field.get("field_type") or "text").strip().casefold()
        required = bool(field.get("required", False))
        options = list(field.get("options") or [])
        metadata = dict(field.get("metadata") or {})
        if required and _blank(value):
            errors[field_id] = "To pole jest wymagane."
            continue
        if _blank(value):
            normalized[field_id] = [] if field_type in {"multiple_choice", "multiselect", "checkboxes"} else None
            continue
        try:
            if field_type in {"number", "float", "integer", "rating", "scale"}:
                number = _number(value, integer=field_type == "integer")
                minimum = metadata.get("min_value", metadata.get("min"))
                maximum = metadata.get("max_value", metadata.get("max"))
                if minimum is not None and float(number) < float(minimum):
                    raise ValueError(f"Wartość nie może być mniejsza niż {minimum}.")
                if maximum is not None and float(number) > float(maximum):
                    raise ValueError(f"Wartość nie może być większa niż {maximum}.")
                normalized[field_id] = number
            elif field_type in {"single_choice", "select", "radio"}:
                selected = str(value)
                allowed = [str(item) for item in options]
                if allowed and selected not in allowed:
                    raise ValueError("Wybrano wartość spoza listy opcji.")
                normalized[field_id] = selected
            elif field_type in {"multiple_choice", "multiselect", "checkboxes"}:
                values = list(value) if isinstance(value, (list, tuple, set)) else [value]
                selected = [str(item) for item in values]
                allowed = [str(item) for item in options]
                invalid = [item for item in selected if allowed and item not in allowed]
                if invalid:
                    raise ValueError("Wybrano wartość spoza listy opcji.")
                normalized[field_id] = selected
            elif field_type in {"boolean", "checkbox"}:
                normalized[field_id] = bool(value)
            elif field_type in {"date", "datetime"}:
                normalized[field_id] = _iso_value(value)
            elif field_type == "email":
                text = str(value).strip()
                if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", text):
                    raise ValueError("Podaj prawidłowy adres e-mail.")
                normalized[field_id] = text
            elif field_type == "file" and hasattr(value, "getvalue"):
                # The store persists the attachment after a response id exists.
                normalized[field_id] = value
            else:
                normalized[field_id] = str(value).strip()
        except (TypeError, ValueError) as exc:
            errors[field_id] = str(exc)

    rules = publication.get("rules") or []
    if isinstance(rules, list):
        for index, raw_rule in enumerate(rules):
            if not isinstance(raw_rule, Mapping) or not raw_rule.get("enabled", True):
                continue
            if str(raw_rule.get("rule_type") or "validation").casefold() != "validation":
                continue
            field_id = str(raw_rule.get("source_field") or "").strip()
            if not field_id or field_id in errors:
                continue
            actual = normalized.get(field_id)
            if not _rule_matches(actual, str(raw_rule.get("operator") or "eq"), raw_rule.get("value")):
                errors[field_id] = str(raw_rule.get("message") or f"Reguła walidacji {index + 1} nie została spełniona.")

    if errors:
        raise FormSubmissionError(errors)
    return normalized


class FormResponseStore:
    """Atomic, project-local response store keyed by publication id."""

    def __init__(self, project_dir: str | Path, store: AtomicJsonStore | None = None) -> None:
        self.project_dir = Path(project_dir).resolve()
        self.store = store or AtomicJsonStore()

    def publication_dir(self, publication_id: str) -> Path:
        return self.project_dir / "forms" / safe_slug(publication_id, fallback="publication")

    def publication_path(self, publication_id: str) -> Path:
        """Return the durable metadata path for one published form.

        A publication must be discoverable before the first answer exists.
        Earlier releases wrote ``publication.json`` only while saving a
        response, which made a paused ``WAITING_FOR_INPUT`` execution depend
        solely on the latest artifact lookup.  Persisting the publication at
        publish time gives the run screen a stable fallback and keeps the
        exact form available even when a newer publication has subsequently
        been produced by the same publisher block.
        """

        return self.publication_dir(publication_id) / "publication.json"

    def save_publication(self, publication: Mapping[str, Any]) -> Path:
        """Persist a publication contract atomically and return its path."""

        publication_id = str(publication.get("publication_id") or "").strip()
        if not publication_id:
            raise FormSubmissionError("Publikacja nie zawiera publication_id.")
        publisher_instance_id = str(publication.get("publisher_instance_id") or "").strip()
        if not publisher_instance_id:
            raise FormSubmissionError("Publikacja nie wskazuje klocka publikującego.")
        target = self.publication_path(publication_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        # The static HTML preview can be reconstructed from the artifact.  It
        # is deliberately omitted here so the small runtime contract remains
        # quick to load on every Streamlit rerun.
        payload = {str(key): value for key, value in publication.items() if key != "html"}
        self.store.write(target, payload)
        return target

    def load_publication(self, publication_id: str) -> dict[str, Any] | None:
        """Load one durable publication contract, if present and valid."""

        payload = self.store.read(self.publication_path(publication_id))
        if not isinstance(payload, Mapping):
            return None
        result = dict(payload)
        if str(result.get("publication_id") or "") != str(publication_id):
            return None
        return result

    def list_publications(self) -> list[dict[str, Any]]:
        """Return all durable publications in newest-first order."""

        forms_root = self.project_dir / "forms"
        output: list[dict[str, Any]] = []
        for path in forms_root.glob("*/publication.json") if forms_root.exists() else []:
            payload = self.store.read(path)
            if isinstance(payload, Mapping) and payload.get("publication_id"):
                output.append(dict(payload))
        return sorted(
            output,
            key=lambda item: (
                str(item.get("published_at") or ""),
                int(item.get("version") or 0),
                str(item.get("publication_id") or ""),
            ),
            reverse=True,
        )

    def responses_dir(self, publication_id: str) -> Path:
        return self.publication_dir(publication_id) / "responses"

    def _lock_path(self, publication_id: str) -> Path:
        return self.publication_dir(publication_id) / ".responses"

    def response_index_path(self, publication_id: str) -> Path:
        return self.responses_dir(publication_id) / "_index.json"

    def _response_files(self, publication_id: str) -> list[Path]:
        root = self.responses_dir(publication_id)
        if not root.exists():
            return []
        return sorted(path for path in root.glob("*.json") if path.name != "_index.json")

    @staticmethod
    def _count_payload(publication_id: str, responses: Iterable[PublishedFormResponse]) -> dict[str, Any]:
        items = list(responses)
        test_count = sum(bool(item.is_test) for item in items)
        return {
            "publication_id": publication_id,
            "total": len(items),
            "real": len(items) - test_count,
            "test": test_count,
            "latest_response_id": items[-1].response_id if items else None,
            "latest_submitted_at": items[-1].submitted_at if items else None,
            "updated_at": utc_now(),
        }

    def _write_response_index(
        self,
        publication_id: str,
        responses: Iterable[PublishedFormResponse],
    ) -> dict[str, Any]:
        payload = self._count_payload(publication_id, responses)
        target = self.response_index_path(publication_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        self.store.write(target, payload)
        return payload

    def list(self, publication_id: str) -> list[PublishedFormResponse]:
        responses: list[PublishedFormResponse] = []
        for path in self._response_files(publication_id):
            payload = self.store.read(path)
            try:
                responses.append(PublishedFormResponse.model_validate(payload))
            except Exception:
                continue
        return sorted(responses, key=lambda item: (item.submitted_at, item.response_id))

    def counts(self, publication_id: str) -> dict[str, int | str | None]:
        """Return fast, self-healing total/real/test response counts.

        The index is only a cache.  A cheap file-count comparison detects a
        response written by an older release or an interrupted index update and
        rebuilds the cache from durable response files.
        """

        files = self._response_files(publication_id)
        cached = self.store.read(self.response_index_path(publication_id))
        if isinstance(cached, Mapping):
            try:
                if (
                    str(cached.get("publication_id") or "") == str(publication_id)
                    and int(cached.get("total") or 0) == len(files)
                ):
                    return {
                        "total": int(cached.get("total") or 0),
                        "real": int(cached.get("real") or 0),
                        "test": int(cached.get("test") or 0),
                        "latest_response_id": cached.get("latest_response_id"),
                        "latest_submitted_at": cached.get("latest_submitted_at"),
                    }
            except (TypeError, ValueError):
                pass
        rebuilt = self._write_response_index(publication_id, self.list(publication_id))
        return {
            "total": int(rebuilt["total"]),
            "real": int(rebuilt["real"]),
            "test": int(rebuilt["test"]),
            "latest_response_id": rebuilt.get("latest_response_id"),
            "latest_submitted_at": rebuilt.get("latest_submitted_at"),
        }

    def collector_payloads(self, publication_id: str) -> list[dict[str, Any]]:
        return [item.collector_payload() for item in self.list(publication_id)]

    def count(self, publication_id: str) -> int:
        return int(self.counts(publication_id)["total"] or 0)

    @staticmethod
    def _identity(response: PublishedFormResponse) -> tuple[str, str] | None:
        if response.token:
            return "token", response.token
        if response.respondent_id:
            return "respondent", response.respondent_id
        browser_key = str(response.metadata.get("browser_submission_key") or "").strip()
        if browser_key:
            return "browser", browser_key
        return None

    def _persist_attachments(self, response: PublishedFormResponse) -> None:
        attachment_root = self.publication_dir(response.publication_id) / "attachments" / safe_slug(response.response_id)
        for field_id, value in list(response.answers.items()):
            if not hasattr(value, "getvalue"):
                continue
            raw = value.getvalue()
            if not isinstance(raw, bytes):
                raw = bytes(raw)
            original_name = str(getattr(value, "name", "attachment.bin") or "attachment.bin")
            suffix = Path(original_name).suffix[:12]
            target = attachment_root / f"{safe_slug(field_id)}{suffix or '.bin'}"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
            response.answers[field_id] = {
                "file_name": original_name,
                "mime_type": str(getattr(value, "type", "application/octet-stream") or "application/octet-stream"),
                "size": len(raw),
                "path": str(target.relative_to(self.project_dir)),
            }

    def _build_response(
        self,
        publication: Mapping[str, Any],
        answers: Mapping[str, Any],
        *,
        respondent_id: str | None = None,
        token: str | None = None,
        consent: bool = False,
        is_test: bool = False,
        submitted_at: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> PublishedFormResponse:
        publication_id = str(publication.get("publication_id") or "").strip()
        project_id = str(publication.get("project_id") or self.project_dir.name).strip()
        publisher_instance_id = str(publication.get("publisher_instance_id") or "").strip()
        if not publication_id:
            raise FormSubmissionError("Publikacja nie zawiera publication_id.")
        if not publisher_instance_id:
            raise FormSubmissionError("Publikacja nie wskazuje klocka publikującego.")

        normalized = validate_form_answers(
            publication,
            answers,
            respondent_id=respondent_id,
            token=token,
            consent=consent,
        )
        payload: dict[str, Any] = {
            "publication_id": publication_id,
            "project_id": project_id,
            "publisher_instance_id": publisher_instance_id,
            "respondent_id": str(respondent_id).strip() if respondent_id else None,
            "token": str(token).strip() if token else None,
            "consent": bool(consent),
            "answers": normalized,
            "is_test": bool(is_test),
            "metadata": dict(metadata or {}),
        }
        if submitted_at:
            payload["submitted_at"] = str(submitted_at)
        return PublishedFormResponse.model_validate(payload)

    def save(
        self,
        publication: Mapping[str, Any],
        answers: Mapping[str, Any],
        *,
        respondent_id: str | None = None,
        token: str | None = None,
        consent: bool = False,
        is_test: bool = False,
        submitted_at: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> PublishedFormResponse:
        response = self._build_response(
            publication,
            answers,
            respondent_id=respondent_id,
            token=token,
            consent=consent,
            is_test=is_test,
            submitted_at=submitted_at,
            metadata=metadata,
        )
        publication_id = response.publication_id
        self.save_publication(publication)

        with self.store.lock(self._lock_path(publication_id)):
            existing = self.list(publication_id)
            if bool(publication.get("single_response", False)):
                identity = self._identity(response)
                if identity and any(self._identity(item) == identity for item in existing):
                    raise FormSubmissionError({"form": "Dla tego respondenta lub tokenu zapisano już odpowiedź."})
            self._persist_attachments(response)
            target = self.responses_dir(publication_id) / f"{safe_slug(response.response_id)}.json"
            self.store.write(target, response.model_dump(mode="json"))
            self._write_response_index(publication_id, [*existing, response])
        return response

    @staticmethod
    def _row_answer(
        row: Mapping[str, Any],
        field: Mapping[str, Any],
    ) -> Any:
        field_id = str(field.get("field_id") or "").strip()
        label = str(field.get("label") or "").strip()
        value = _import_value(row.get(field_id)) if field_id in row else None
        if value is None and label and label in row:
            value = _import_value(row.get(label))
        field_type = str(field.get("field_type") or "text").casefold()
        if field_type in {"multiple_choice", "multiselect", "checkboxes"} and isinstance(value, str):
            value = [item.strip() for item in re.split(r"[|;]", value) if item.strip()]
        return value

    def import_rows(
        self,
        publication: Mapping[str, Any],
        rows: Iterable[Mapping[str, Any]],
        *,
        source_name: str = "import",
        is_test: bool = True,
        batch_id: str | None = None,
        default_consent: bool = False,
        stop_on_error: bool = False,
    ) -> ResponseImportResult:
        """Validate and persist tabular responses as one auditable batch.

        Reserved columns are ``__respondent_id``, ``__token``, ``__consent``
        and ``__submitted_at``.  Form answers use field identifiers; a field
        label is also accepted when no identifier column exists.
        """

        publication_id = str(publication.get("publication_id") or "").strip()
        if not publication_id:
            raise FormSubmissionError("Publikacja nie zawiera publication_id.")
        fields = publication_field_specs(publication)
        batch = str(batch_id or f"import_{uuid4().hex[:12]}")
        result = ResponseImportResult(batch_id=batch)
        prepared: list[PublishedFormResponse] = []

        schema = publication.get("schema") if isinstance(publication.get("schema"), Mapping) else {}
        requires_respondent = not bool(publication.get("allow_anonymous", True)) or not bool(schema.get("anonymous", True))
        for row_number, raw_row in enumerate(rows, start=1):
            row = {str(key): _import_value(value) for key, value in dict(raw_row).items()}
            answers = {
                str(field.get("field_id")): self._row_answer(row, field)
                for field in fields
                if field.get("field_id")
            }
            if not any(not _blank(value) for value in answers.values()):
                result.skipped_count += 1
                continue
            respondent_id = _import_value(row.get("__respondent_id"))
            if not respondent_id and requires_respondent:
                respondent_id = _import_value(row.get("respondent_id"))
            token = _import_value(row.get("__token"))
            consent = _bool_import_value(row.get("__consent"), default=default_consent)
            submitted_at = _import_value(row.get("__submitted_at"))
            try:
                response = self._build_response(
                    publication,
                    answers,
                    respondent_id=str(respondent_id).strip() if respondent_id else None,
                    token=str(token).strip() if token else None,
                    consent=consent,
                    is_test=is_test,
                    submitted_at=str(submitted_at).strip() if submitted_at else None,
                    metadata={
                        "source": "test_response_import" if is_test else "response_import",
                        "source_name": str(source_name or "import"),
                        "import_batch_id": batch,
                        "import_row_number": row_number,
                    },
                )
                prepared.append(response)
            except FormSubmissionError as exc:
                result.error_count += 1
                result.errors.append({"row": row_number, "errors": dict(exc.errors)})
                if stop_on_error:
                    return result

        self.save_publication(publication)
        with self.store.lock(self._lock_path(publication_id)):
            existing = self.list(publication_id)
            identities = {identity for item in existing if (identity := self._identity(item)) is not None}
            accepted: list[PublishedFormResponse] = []
            for response in prepared:
                identity = self._identity(response)
                if bool(publication.get("single_response", False)) and identity and identity in identities:
                    result.skipped_count += 1
                    result.errors.append(
                        {
                            "row": response.metadata.get("import_row_number"),
                            "errors": {"form": "Dla tego respondenta lub tokenu zapisano już odpowiedź."},
                        }
                    )
                    continue
                target = self.responses_dir(publication_id) / f"{safe_slug(response.response_id)}.json"
                self.store.write(target, response.model_dump(mode="json"))
                accepted.append(response)
                if identity:
                    identities.add(identity)
            all_responses = sorted([*existing, *accepted], key=lambda item: (item.submitted_at, item.response_id))
            self._write_response_index(publication_id, all_responses)

        result.imported_count = len(accepted)
        result.response_ids = [item.response_id for item in accepted]
        return result

    def delete_test_responses(self, publication_id: str, *, batch_id: str | None = None) -> int:
        """Delete only test responses, optionally limited to one import batch."""

        removed = 0
        with self.store.lock(self._lock_path(publication_id)):
            kept: list[PublishedFormResponse] = []
            for response in self.list(publication_id):
                matches_batch = not batch_id or str(response.metadata.get("import_batch_id") or "") == str(batch_id)
                if response.is_test and matches_batch:
                    target = self.responses_dir(publication_id) / f"{safe_slug(response.response_id)}.json"
                    target.unlink(missing_ok=True)
                    removed += 1
                else:
                    kept.append(response)
            self._write_response_index(publication_id, kept)
        return removed



def collector_instances_for_publication(
    project: ProjectGraph,
    library: LibraryRepository,
    publisher_instance_id: str,
) -> list[str]:
    """Return direct response collectors fed by one publisher instance."""

    output: list[str] = []
    for connection in project.connections:
        if connection.source_project_id or connection.source_instance_id != publisher_instance_id:
            continue
        target = project.instances.get(connection.target_instance_id)
        if target is None:
            continue
        definition = library.get(
            target.definition_id,
            version=target.definition_version if target.version_mode == VersionMode.PINNED else None,
        )
        if definition and definition.implementation == "response_collector":
            output.append(target.instance_id)
    return list(dict.fromkeys(output))


def mark_response_pipeline_stale(
    projects: ProjectRepository,
    library: LibraryRepository,
    project_id: str,
    publisher_instance_id: str,
) -> list[str]:
    """Mark collectors and downstream nodes STALE without editing graph logic."""

    project = projects.get(project_id)
    if project is None:
        raise FileNotFoundError(project_id)
    collectors = collector_instances_for_publication(project, library, publisher_instance_id)
    stale_nodes: set[str] = set()
    for collector_id in collectors:
        stale_nodes.add(collector_id)
        stale_nodes.update(GraphEditorService.downstream(project, collector_id))
    for instance_id in stale_nodes:
        instance = project.instances.get(instance_id)
        if instance and not instance.disabled:
            instance.status = RuntimeStatus.STALE
    if stale_nodes:
        project.status = RuntimeStatus.STALE
        projects.save(project, expected_revision=project.graph_revision, increment_revision=False)
    return collectors


__all__ = [
    "FormResponseStore",
    "FormSubmissionError",
    "PublishedFormResponse",
    "ResponseImportResult",
    "publication_field_specs",
    "response_import_columns",
    "collector_instances_for_publication",
    "mark_response_pipeline_stale",
    "validate_form_answers",
]
