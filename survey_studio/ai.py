from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypeVar

import requests
from pydantic import BaseModel, ConfigDict, Field

from core.http_header_safety import first_issue_detail, openai_header_issues
from core.telemetry import emit, set_object_status
from core.telemetry import operation as tracked_operation

from .domain import (
    ChartPlan,
    EvaluatorProfile,
    FilterCondition,
    FilterGroup,
    FilterOperator,
    FilterPlan,
    NarrativePlan,
    Question,
    QuestionType,
    SqlPlan,
    Survey,
    SurveyDraftPlan,
)
from .storage import AtomicJsonStore, WorkspacePaths, utc_now

T = TypeVar("T", bound=BaseModel)


def _streamlit_secret_environment() -> dict[str, str]:
    """Return recognised Streamlit secrets as environment-style keys.

    Streamlit Cloud users commonly configure ``OPENAI_API_KEY`` in
    ``st.secrets`` rather than in a local ``.env`` file.  The AI layer is also
    used outside Streamlit, so importing/accessing secrets is best-effort and
    never required.
    """

    try:
        import streamlit as st

        secrets = st.secrets
    except Exception:
        return {}

    output: dict[str, str] = {}
    direct_keys = (
        "MML_PROVIDER",
        "AI_PROVIDER",
        "MML_MODEL",
        "AI_MODEL",
        "MML_TEMPERATURE",
        "AI_TEMPERATURE",
        "MML_OPENAI_API_KEY",
        "OPENAI_API_KEY",
        "AI_API_KEY",
        "MML_OPENAI_BASE_URL",
        "OPENAI_BASE_URL",
        "AI_BASE_URL",
        "MML_OLLAMA_HOST",
        "OLLAMA_HOST",
        "OLLAMA_BASE_URL",
    )
    try:
        for key in direct_keys:
            value = secrets.get(key)
            if value is not None:
                output[key] = str(value)
    except Exception:
        pass

    nested_maps = {
        "mml": {
            "provider": "MML_PROVIDER",
            "model": "MML_MODEL",
            "temperature": "MML_TEMPERATURE",
            "openai_api_key": "MML_OPENAI_API_KEY",
            "openai_base_url": "MML_OPENAI_BASE_URL",
            "ollama_host": "MML_OLLAMA_HOST",
        },
        "openai": {
            "api_key": "MML_OPENAI_API_KEY",
            "base_url": "MML_OPENAI_BASE_URL",
            "model": "MML_MODEL",
        },
        "ollama": {
            "host": "MML_OLLAMA_HOST",
            "model": "MML_MODEL",
        },
        "ai": {
            "provider": "MML_PROVIDER",
            "model": "MML_MODEL",
            "temperature": "MML_TEMPERATURE",
            "api_key": "MML_OPENAI_API_KEY",
            "base_url": "MML_OPENAI_BASE_URL",
        },
    }
    for section_name, mapping in nested_maps.items():
        try:
            section = secrets.get(section_name)
        except Exception:
            section = None
        if not isinstance(section, dict):
            try:
                section = dict(section or {})
            except Exception:
                section = {}
        for field, env_key in mapping.items():
            value = section.get(field)
            if value is not None and env_key not in output:
                output[env_key] = str(value)
    return output


class StructuredFilterCondition(BaseModel):
    """OpenAI-safe condition schema without untyped/union value properties.

    The Responses API rejected the domain ``FilterCondition`` when ``value``
    was represented by an unconstrained JSON node.  Even a broad scalar union
    is less portable across OpenAI-compatible endpoints.  The AI contract
    therefore uses concrete string/list fields and is converted to typed domain
    values after validation against the dataset profile.
    """

    model_config = ConfigDict(extra="forbid")

    column: str
    operator: FilterOperator
    value_text: str = ""
    value_to_text: str = ""
    values: list[str] = Field(default_factory=list)
    case_sensitive: bool = False


class StructuredFilterGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    combinator: Literal["and", "or"] = "and"
    negated: bool = False
    conditions: list[StructuredFilterCondition] = Field(default_factory=list)
    groups: list[StructuredFilterGroup] = Field(default_factory=list)


class StructuredFilterPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    explanation: str = ""
    filter: StructuredFilterGroup = Field(default_factory=StructuredFilterGroup)




class StructuredColumnNameItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_id: str
    column_name: str


class StructuredColumnNamePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suggestions: list[StructuredColumnNameItem] = Field(default_factory=list)


class StructuredConfigChange(BaseModel):
    """One safe, reviewable proposed configuration change.

    ``path`` is a JSON Pointer relative to the block configuration and
    ``value_json`` is a JSON-encoded value.  Using a string for the value keeps
    the structured-output schema portable across OpenAI-compatible providers
    while the block platform still validates the applied result against its
    strict Pydantic contract.
    """

    model_config = ConfigDict(extra="forbid")

    path: str
    value_json: str
    reason: str = ""
    confidence: float = Field(default=0.7, ge=0.0, le=1.0)


class StructuredBlockConfigPlan(BaseModel):
    """Provider-neutral configuration proposal for one block editor."""

    model_config = ConfigDict(extra="forbid")

    summary: str = ""
    changes: list[StructuredConfigChange] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    explanation: list[str] = Field(default_factory=list)


class AIServiceError(RuntimeError):
    pass


def _exception_payload(exc: BaseException) -> dict[str, Any]:
    """Return the most useful structured API error payload available.

    OpenAI's SDK exposes validation errors slightly differently across
    versions and OpenAI-compatible endpoints: some exceptions have ``body``,
    some expose ``response.json()``, and local compatibility layers may only
    provide a message.  The caller needs a stable way to recognise a single
    unsupported request parameter without treating every HTTP 400 as
    recoverable.
    """

    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        nested = body.get("error")
        return dict(nested) if isinstance(nested, dict) else dict(body)

    response = getattr(exc, "response", None)
    if response is not None:
        try:
            payload = response.json()
        except Exception:
            payload = None
        if isinstance(payload, dict):
            nested = payload.get("error")
            return dict(nested) if isinstance(nested, dict) else dict(payload)

    return {}


def _unsupported_parameter(exc: BaseException, parameter: str) -> bool:
    """Return ``True`` only when the API explicitly rejects ``parameter``.

    This intentionally does not retry arbitrary bad requests.  It covers both
    the OpenAI SDK's structured ``BadRequestError`` and compatible endpoints
    which put the complete diagnostic only in the exception text.
    """

    expected = str(parameter or "").strip().casefold()
    if not expected:
        return False
    if isinstance(exc, TypeError):
        message = str(exc).casefold()
        return expected in message or not message

    payload = _exception_payload(exc)
    rejected = str(payload.get("param") or getattr(exc, "param", "") or "").strip().casefold()
    message = " ".join(
        part
        for part in (
            str(payload.get("message") or ""),
            str(getattr(exc, "message", "") or ""),
            str(exc),
        )
        if part
    ).casefold()
    explicit_rejection = any(
        phrase in message
        for phrase in (
            "unsupported parameter",
            "not supported with this model",
            "does not support",
            "unknown parameter",
            "unrecognized request argument",
            "unexpected keyword argument",
        )
    )
    return explicit_rejection and (rejected == expected or expected in message)


@dataclass(slots=True)
class NarrativeGeneration:
    """Narrative plus provenance and graceful-fallback diagnostics."""

    narrative: NarrativePlan
    source: str = "local"
    provider: str = ""
    model: str = ""
    error: str = ""

    @property
    def used_ai(self) -> bool:
        return self.source == "ai"




@dataclass(slots=True)
class ColumnNameGeneration:
    names: dict[str, str]
    source: str = "local"
    error: str = ""

    @property
    def used_ai(self) -> bool:
        return self.source == "ai"


@dataclass(slots=True)
class AIConfiguration:
    provider: str = "disabled"
    model: str = "gpt-4.1-mini"
    api_key: str = ""
    base_url: str = ""
    temperature: float = 0.1
    ollama_url: str = "http://localhost:11434"
    transcription_model: str = "gpt-4o-transcribe"
    organization: str = ""
    project: str = ""

    @property
    def transport_issues(self) -> tuple[Any, ...]:
        """Return secret-safe problems for values sent as HTTP headers."""

        if self.provider not in {"openai", "openai-compatible"}:
            return ()
        return openai_header_issues(
            api_key=self.api_key,
            organization=self.organization,
            project=self.project,
        )

    @property
    def transport_error(self) -> str:
        return first_issue_detail(self.transport_issues)

    @staticmethod
    def _temperature(value: Any) -> float:
        try:
            return min(2.0, max(0.0, float(value)))
        except (TypeError, ValueError):
            return 0.1

    @classmethod
    def from_environment(cls, env: dict[str, str] | None = None) -> AIConfiguration:
        values = dict(os.environ)
        values.update({str(key): str(value) for key, value in (env or {}).items() if value is not None})
        provider = str(values.get("MML_PROVIDER") or values.get("AI_PROVIDER") or "").strip().lower()
        aliases = {
            "open-ai": "openai",
            "open_ai": "openai",
            "openai-compatible": "openai",
            "local": "ollama",
            "auto": "auto",
        }
        provider = aliases.get(provider, provider)
        api_key = str(
            values.get("MML_OPENAI_API_KEY") or values.get("OPENAI_API_KEY") or values.get("AI_API_KEY") or ""
        ).strip()
        if not provider or provider == "auto":
            provider = "openai" if api_key else "disabled"
        return cls(
            provider=provider,
            model=str(values.get("MML_MODEL") or values.get("AI_MODEL") or "gpt-4.1-mini").strip(),
            api_key=api_key,
            base_url=str(
                values.get("MML_OPENAI_BASE_URL") or values.get("OPENAI_BASE_URL") or values.get("AI_BASE_URL") or ""
            ).strip(),
            temperature=cls._temperature(values.get("MML_TEMPERATURE") or values.get("AI_TEMPERATURE") or 0.1),
            ollama_url=str(
                values.get("MML_OLLAMA_HOST")
                or values.get("OLLAMA_HOST")
                or values.get("OLLAMA_BASE_URL")
                or "http://localhost:11434"
            ).rstrip("/"),
            transcription_model=str(
                values.get("MML_TRANSCRIPTION_MODEL") or values.get("OPENAI_TRANSCRIPTION_MODEL") or "gpt-4o-transcribe"
            ).strip(),
            organization=str(
                values.get("MML_OPENAI_ORGANIZATION")
                or values.get("OPENAI_ORG_ID")
                or values.get("OPENAI_ORGANIZATION")
                or ""
            ).strip(),
            project=str(
                values.get("MML_OPENAI_PROJECT")
                or values.get("OPENAI_PROJECT_ID")
                or values.get("OPENAI_PROJECT")
                or ""
            ).strip(),
        )

    @classmethod
    def discover(
        cls,
        analysis_dir: str | Path | None = None,
        overrides: dict[str, str] | None = None,
    ) -> AIConfiguration:
        """Load global/project ``.env`` files without overriding process env.

        Precedence is: application ``.env`` < project/analysis ``.env`` <
        process environment < explicit ``overrides``.  The method never writes
        values back to ``os.environ``.
        """

        candidates: list[Path] = []
        application_root = Path(__file__).resolve().parents[1]
        try:
            current_dir = Path.cwd()
        except FileNotFoundError:
            # A supervisor/test runner can remove its temporary working
            # directory while the Streamlit process is still alive.  Falling
            # back to the application root keeps configuration discovery
            # deterministic instead of crashing the complete panel.
            current_dir = application_root
        candidates.extend([application_root / ".env", current_dir / ".env"])
        if analysis_dir:
            analysis_path = Path(analysis_dir).expanduser().resolve()
            # Analysis-level settings are most specific.  One parent is also
            # checked because legacy projects stored .env at project level.
            candidates.extend([analysis_path.parent / ".env", analysis_path / ".env"])

        loaded: dict[str, str] = {}
        seen: set[Path] = set()
        try:
            from dotenv import dotenv_values
        except ImportError:  # pragma: no cover - full distribution includes it
            dotenv_values = None
        for candidate in candidates:
            resolved = candidate.resolve()
            if resolved in seen or not resolved.is_file():
                continue
            seen.add(resolved)
            if dotenv_values is not None:
                values = dotenv_values(resolved)
                loaded.update({str(key): str(value) for key, value in values.items() if value is not None})
            else:
                for raw in resolved.read_text(encoding="utf-8", errors="replace").splitlines():
                    line = raw.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, value = line.split("=", 1)
                    loaded[key.strip()] = value.strip().strip('"').strip("'")

        # Streamlit Cloud commonly supplies secrets through ``st.secrets``.
        # Process environment still has higher precedence, followed by
        # explicit call-site overrides.
        loaded.update(_streamlit_secret_environment())
        loaded.update({str(key): str(value) for key, value in os.environ.items()})
        loaded.update({str(key): str(value) for key, value in (overrides or {}).items() if value is not None})
        return cls.from_environment(loaded)

    @property
    def enabled(self) -> bool:
        if self.provider in {"ollama", "local"}:
            return bool(self.model)
        return (
            self.provider not in {"", "none", "disabled"}
            and bool(self.api_key and self.model)
            and not self.transport_issues
        )


class AIService:
    """Privacy-conscious LLM layer for filters, SQL, charts and narratives.

    By default only a compact schema/profile is sent to the configured model.
    Raw survey answers are never included unless a caller explicitly adds them
    to ``context``.
    """

    def __init__(
        self,
        analysis_dir: str | Path | None = None,
        *,
        config: AIConfiguration | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        self.config = config or AIConfiguration.discover(analysis_dir, env)
        self.paths = WorkspacePaths(analysis_dir).ensure() if analysis_dir else None
        self.store = AtomicJsonStore()
        # Remember compatibility discoveries for the lifetime of this service.
        # A reasoning/structured-output model that rejects ``temperature``
        # should not receive the same invalid parameter on every chart/filter
        # request during one Streamlit session.
        self._unsupported_openai_parameters: set[str] = set()
        self.last_operation_outcome: dict[str, dict[str, Any]] = {}

    def _remember_outcome(
        self,
        operation: str,
        *,
        source: str,
        requested_ai: bool,
        error: str = "",
    ) -> None:
        self.last_operation_outcome[str(operation)] = {
            "source": str(source or "local"),
            "requested_ai": bool(requested_ai),
            "provider": str(self.config.provider or ""),
            "model": str(self.config.model or ""),
            "error": str(error or ""),
        }

    @property
    def available(self) -> bool:
        return self.config.enabled

    def _openai_client(self):
        issues = self.config.transport_issues
        if issues:
            raise AIServiceError(
                "Nie można utworzyć bezpiecznego żądania OpenAI: "
                + first_issue_detail(issues)
            )
        try:
            from openai import OpenAI
        except ImportError as exc:  # pragma: no cover - dependency guard
            raise AIServiceError("Brak pakietu openai. Zainstaluj pełne zależności projektu.") from exc
        kwargs: dict[str, Any] = {
            "api_key": self.config.api_key,
            # Explicit empty strings prevent an unrelated OPENAI_ORG_ID or
            # OPENAI_PROJECT_ID process variable from being silently imported
            # by the SDK after our validation step.  Current OpenAI SDKs only
            # emit these headers for truthy values.
            "organization": self.config.organization or "",
            "project": self.config.project or "",
        }
        if self.config.base_url:
            kwargs["base_url"] = self.config.base_url
        try:
            return OpenAI(**kwargs)
        except TypeError:
            # Compatibility with older OpenAI-compatible SDK shims which do
            # not accept organisation/project constructor parameters.  The
            # credential itself was already validated above.
            kwargs.pop("organization", None)
            kwargs.pop("project", None)
            return OpenAI(**kwargs)

    def _structured_openai(self, schema: type[T], system: str, user: str) -> T:
        client = self._openai_client()
        request: dict[str, Any] = {
            "model": self.config.model,
            "input": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "text_format": schema,
        }
        if "temperature" not in self._unsupported_openai_parameters:
            request["temperature"] = self.config.temperature

        def parse_response(kwargs: dict[str, Any]) -> T | None:
            response = client.responses.parse(**kwargs)
            parsed = getattr(response, "output_parsed", None)
            if parsed is None:
                return None
            return parsed if isinstance(parsed, schema) else schema.model_validate(parsed)

        try:
            parsed = parse_response(request)
            if parsed is not None:
                return parsed
        except Exception as exc:
            if "temperature" in request and _unsupported_parameter(exc, "temperature"):
                self._unsupported_openai_parameters.add("temperature")
                emit(
                    "ai.openai.parameter_omitted",
                    message="The selected model rejected temperature; the request was retried without it.",
                    level="WARNING",
                    source="survey_studio.ai",
                    object_type="ai_configuration",
                    object_id=str(self.config.model or "openai"),
                    tag="ai-compatibility",
                    payload={
                        "provider": self.config.provider,
                        "model": self.config.model,
                        "parameter": "temperature",
                    },
                )
                retry_request = dict(request)
                retry_request.pop("temperature", None)
                try:
                    parsed = parse_response(retry_request)
                    if parsed is not None:
                        return parsed
                except Exception as retry_exc:
                    raise AIServiceError(
                        "Model nie zwrócił poprawnej odpowiedzi strukturalnej po ponowieniu bez parametru "
                        f"temperature: {retry_exc}"
                    ) from retry_exc
            else:
                raise AIServiceError(f"Model nie zwrócił poprawnej odpowiedzi strukturalnej: {exc}") from exc
        raise AIServiceError("Model nie zwrócił danych zgodnych ze schematem.")

    def _structured_ollama(self, schema: type[T], system: str, user: str) -> T:
        payload = {
            "model": self.config.model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "format": schema.model_json_schema(),
            "options": {"temperature": self.config.temperature},
        }
        try:
            response = requests.post(f"{self.config.ollama_url}/api/chat", json=payload, timeout=120)
            response.raise_for_status()
            content = response.json().get("message", {}).get("content", "{}")
            return schema.model_validate_json(content)
        except Exception as exc:
            raise AIServiceError(f"Błąd lokalnego modelu Ollama: {exc}") from exc

    def _structured(self, schema: type[T], *, system: str, user: str, operation: str) -> T:
        operation_id = str(operation or "structured")
        if not self.available:
            emit(
                f"ai.{operation_id}.unavailable",
                message="AI is not configured for this operation.",
                level="WARNING",
                source="survey_studio.ai",
                object_type="ai_operation",
                object_id=operation_id,
                tag="ai-unavailable",
                payload={"provider": self.config.provider, "model": self.config.model},
            )
            raise AIServiceError("Model AI nie jest skonfigurowany.")
        with tracked_operation(
            f"ai.{operation_id}",
            object_type="ai_operation",
            object_id=operation_id,
            source="survey_studio.ai",
            started_message=f"AI operation '{operation_id}' started.",
            success_message=f"AI operation '{operation_id}' completed.",
            failure_message=f"AI operation '{operation_id}' failed",
            tag="ai",
            metadata={
                "provider": self.config.provider,
                "model": self.config.model,
                "schema": schema.__name__,
                "request_length": len(user),
            },
        ) as span:
            if self.config.provider in {"ollama", "local"}:
                result = self._structured_ollama(schema, system, user)
            else:
                result = self._structured_openai(schema, system, user)
            response_meta = result.model_dump(mode="json")
            self._trace(operation_id, user, response_meta)
            span.add(response_fields=sorted(response_meta.keys()))
            return result

    def _record_local_result(self, operation: str, request: str, result: BaseModel, *, reason: str) -> None:
        """Record deterministic fallback use without storing the request body."""

        payload = {
            "provider": self.config.provider,
            "model": self.config.model,
            "request_length": len(str(request or "")),
            "response_schema": result.__class__.__name__,
            "reason": reason,
        }
        emit(
            f"ai.{operation}.local",
            message=f"Local deterministic fallback used for '{operation}'.",
            level="INFO" if reason in {"ai-disabled", "local-requested"} else "WARNING",
            source="survey_studio.ai",
            object_type="ai_operation",
            object_id=operation,
            tag="local-fallback",
            payload=payload,
        )

    def _trace(self, operation: str, request: str, response_meta: dict[str, Any]) -> None:
        """Persist one privacy-preserving AI trace on a best-effort basis.

        Trace persistence is observability, never part of the AI business
        operation.  Editor workspaces can be recreated by Streamlit reruns,
        antivirus software can briefly lock directories on Windows, and a
        cleanup can remove an empty ``.workflow`` directory between ``mkdir``
        and ``mkstemp``.  None of those conditions may turn a valid structured
        model response into a local fallback.
        """

        if not self.paths:
            return
        digest = hashlib.sha256(request.encode("utf-8")).hexdigest()
        payload = {
            "operation": operation,
            "provider": self.config.provider,
            "model": self.config.model,
            "request_sha256": digest,
            "response_shape": list(response_meta.keys()),
            "created_at": utc_now(),
        }
        path = self.paths.llm_traces / f"{utc_now().replace(':', '-')}_{operation}_{digest[:10]}.json"
        try:
            # Recreate the trace directory immediately before the atomic write.
            # ``WorkspacePaths.ensure`` ran during service construction, but
            # editor workspaces are intentionally disposable.
            path.parent.mkdir(parents=True, exist_ok=True)
            self.store.write(path, payload)
        except Exception as exc:
            # Diagnostic persistence must never alter the already validated AI
            # result.  Even the event sink is best-effort because it can share
            # the same temporarily unavailable Windows filesystem.
            try:
                emit(
                    f"ai.{operation}.trace_failed",
                    message="The AI result was accepted, but its local trace could not be saved.",
                    level="WARNING",
                    source="survey_studio.ai",
                    object_type="ai_operation",
                    object_id=str(operation),
                    tag="trace-persistence",
                    payload={
                        "provider": self.config.provider,
                        "model": self.config.model,
                        "trace_path": str(path),
                        "error_type": exc.__class__.__name__,
                        "error": str(exc),
                    },
                )
            except Exception:
                pass

    @staticmethod
    def _context_text(context: dict[str, Any]) -> str:
        return json.dumps(context, ensure_ascii=False, indent=2, default=str)

    @staticmethod
    def _column_context(context: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {
            str(item.get("name")): item
            for item in AIService._columns_from_context(context)
            if str(item.get("name") or "").strip()
        }

    @staticmethod
    def _coerce_filter_scalar(value: str, column: dict[str, Any] | None = None) -> Any:
        text = str(value or "").strip()
        if not text:
            return None
        folded = text.casefold()
        if folded in {"null", "none", "brak", "puste", "empty"}:
            return None
        if folded in {"true", "yes", "tak", "1"}:
            semantic = str((column or {}).get("semantic_type") or "").casefold()
            dtype = str((column or {}).get("dtype") or "").casefold()
            if semantic in {"boolean", "binary"} or "bool" in dtype:
                return True
        if folded in {"false", "no", "nie", "0"}:
            semantic = str((column or {}).get("semantic_type") or "").casefold()
            dtype = str((column or {}).get("dtype") or "").casefold()
            if semantic in {"boolean", "binary"} or "bool" in dtype:
                return False

        semantic = str((column or {}).get("semantic_type") or "").casefold()
        dtype = str((column or {}).get("dtype") or "").casefold()
        numeric = semantic in {"numeric", "number", "binary"} or any(
            token in dtype for token in ("int", "float", "double", "decimal")
        )
        if numeric:
            candidate = text.replace(" ", "").replace(",", ".")
            try:
                number = float(candidate)
                return int(number) if number.is_integer() else number
            except ValueError:
                pass

        # Models occasionally quote a value even though the strict contract is
        # textual.  Decode a JSON string without accepting objects or arrays at
        # this scalar layer.
        if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
            try:
                decoded = json.loads(text) if text[0] == '"' else text[1:-1]
                if isinstance(decoded, (str, int, float, bool)) or decoded is None:
                    return decoded
            except (json.JSONDecodeError, TypeError):
                pass
        return text

    @classmethod
    def _structured_filter_to_domain(
        cls,
        plan: StructuredFilterPlan,
        context: dict[str, Any],
    ) -> FilterPlan:
        columns = cls._column_context(context)

        def convert_group(group: StructuredFilterGroup) -> FilterGroup:
            conditions: list[FilterCondition] = []
            for item in group.conditions:
                operator = FilterOperator(str(item.operator))
                column_context = columns.get(str(item.column))
                if operator in {FilterOperator.IS_NULL, FilterOperator.NOT_NULL}:
                    value: Any = None
                    value_to: Any = None
                elif operator in {FilterOperator.IN, FilterOperator.NOT_IN}:
                    source_values = list(item.values)
                    if not source_values and str(item.value_text or "").strip():
                        raw = str(item.value_text).strip()
                        try:
                            parsed = json.loads(raw)
                            source_values = list(parsed) if isinstance(parsed, list) else [str(parsed)]
                        except json.JSONDecodeError:
                            source_values = [part.strip() for part in raw.split(",") if part.strip()]
                    value = [cls._coerce_filter_scalar(str(entry), column_context) for entry in source_values]
                    value_to = None
                else:
                    value = cls._coerce_filter_scalar(item.value_text, column_context)
                    value_to = cls._coerce_filter_scalar(item.value_to_text, column_context)
                conditions.append(
                    FilterCondition(
                        column=str(item.column),
                        operator=operator,
                        value=value,
                        value_to=value_to,
                        case_sensitive=bool(item.case_sensitive),
                    )
                )
            return FilterGroup(
                combinator=str(group.combinator),
                negated=bool(group.negated),
                conditions=conditions,
                groups=[convert_group(child) for child in group.groups],
            )

        return FilterPlan(explanation=str(plan.explanation or ""), filter=convert_group(plan.filter))

    def _recover_filter_via_sql(
        self,
        request: str,
        context: dict[str, Any],
    ) -> FilterPlan | None:
        """Try a simpler structured SQL response and project WHERE to FilterGroup."""

        sql_plan = self._structured(
            SqlPlan,
            operation="filter_sql_recovery",
            system=(
                "Zamień polecenie na jedno bezpieczne zapytanie SQLite SELECT * FROM data z warunkiem WHERE. "
                "Używaj wyłącznie kolumn i wartości z kontekstu. Nie stosuj INSERT, UPDATE, DELETE, PRAGMA, "
                "ATTACH ani wielu instrukcji. Jeżeli polecenie nie zawiera warunku, zwróć SELECT * FROM data."
            ),
            user=f"KONTEKST ZBIORU:\n{self._context_text(context)}\n\nPOLECENIE:\n{request}",
        )
        from .condition_tree import sql_to_tree
        from .condition_tree.bridge import tree_to_filter_group

        columns = [str(item["name"]) for item in self._columns_from_context(context)]
        tree = sql_to_tree(str(sql_plan.sql or ""), columns=columns or None)
        group = tree_to_filter_group(tree)
        if group.is_empty():
            return None
        return FilterPlan(
            explanation=(
                str(sql_plan.explanation or "").strip()
                or "Filtr odzyskano przez bezpieczny plan SQL po błędzie odpowiedzi strukturalnej."
            ),
            filter=group,
        )

    # ------------------------------------------------------------------
    # public planners
    def plan_filter(self, request: str, context: dict[str, Any], *, require_ai: bool = False) -> FilterPlan:
        if not self.available:
            if require_ai:
                self._remember_outcome("filter", source="none", requested_ai=True, error="AI is not configured.")
                raise AIServiceError("Model AI nie jest skonfigurowany.")
            result = self.heuristic_filter(request, context)
            self._record_local_result("filter", request, result, reason="ai-disabled")
            self._remember_outcome("filter", source="local", requested_ai=True, error="AI is not configured.")
            return result
        try:
            structured = self._structured(
                StructuredFilterPlan,
                operation="filter",
                system=(
                    "Jesteś analitykiem danych. Zamień polecenie użytkownika na bezpieczne, zagnieżdżone drzewo filtrów. "
                    "Używaj wyłącznie dokładnych nazw kolumn i wartości widocznych w kontekście. Nie wymyślaj danych. "
                    "Dla wielu warunków dobierz AND/OR i negację zgodnie z sensem zdania. "
                    "Każdy warunek musi uzupełnić wszystkie pola kontraktu. Dla IN/NOT IN wpisz elementy do values. "
                    "Dla BETWEEN/NOT BETWEEN użyj value_text i value_to_text. Dla IS NULL/IS NOT NULL pozostaw "
                    "wartości puste. Liczby i wartości logiczne zapisuj tekstowo; aplikacja nada im typ według schematu."
                ),
                user=f"KONTEKST ZBIORU:\n{self._context_text(context)}\n\nPOLECENIE:\n{request}",
            )
            result = self._structured_filter_to_domain(structured, context)
            self._remember_outcome("filter", source="ai", requested_ai=True)
            return result
        except Exception as primary_error:
            if require_ai:
                self._remember_outcome("filter", source="none", requested_ai=True, error=str(primary_error))
                raise AIServiceError(f"Required AI filter planning failed: {primary_error}") from primary_error
            try:
                recovered = self._recover_filter_via_sql(request, context)
            except Exception as recovery_error:
                recovered = None
                emit(
                    "ai.filter.recovery.failed",
                    message="AI filter recovery through SQL failed; local parsing will be used.",
                    level="WARNING",
                    source="survey_studio.ai",
                    object_type="ai_operation",
                    object_id="filter",
                    tag="local-fallback",
                    payload={
                        "primary_error_type": primary_error.__class__.__name__,
                        "primary_error": str(primary_error),
                        "recovery_error_type": recovery_error.__class__.__name__,
                        "recovery_error": str(recovery_error),
                    },
                )
            if recovered is not None:
                emit(
                    "ai.filter.recovered",
                    message="The filter was recovered through a validated SQL plan.",
                    level="WARNING",
                    source="survey_studio.ai",
                    object_type="ai_operation",
                    object_id="filter",
                    tag="sql-recovery",
                    payload={
                        "primary_error_type": primary_error.__class__.__name__,
                        "primary_error": str(primary_error),
                    },
                )
                self._remember_outcome("filter", source="ai", requested_ai=True, error=str(primary_error))
                return recovered
            result = self.heuristic_filter(request, context)
            self._record_local_result("filter", request, result, reason="ai-error")
            self._remember_outcome("filter", source="local", requested_ai=True, error=str(primary_error))
            return result

    def plan_sql(
        self,
        request: str,
        context: dict[str, Any],
        *,
        table_name: str = "data",
        require_ai: bool = False,
    ) -> SqlPlan:
        if not self.available:
            if require_ai:
                self._remember_outcome("sql", source="none", requested_ai=True, error="AI is not configured.")
                raise AIServiceError("Model AI nie jest skonfigurowany.")
            result = self.heuristic_sql(request, context, table_name=table_name)
            self._record_local_result("sql", request, result, reason="ai-disabled")
            self._remember_outcome("sql", source="local", requested_ai=True, error="AI is not configured.")
            return result
        result = self._structured(
            SqlPlan,
            operation="sql",
            system=(
                f"Tworzysz jedno, tylko do odczytu zapytanie SQLite SELECT dla tabeli {table_name}. "
                "Dozwolone są SELECT i WITH. Nie używaj modyfikacji, PRAGMA, ATTACH ani wielu instrukcji. "
                "Używaj wyłącznie dokładnych nazw kolumn przekazanych w schemacie. Każdą nazwę zawierającą "
                "spację, kropkę, myślnik, nawias, polski znak albo słowo zastrzeżone SQL cytuj podwójnym "
                "cudzysłowem. Nigdy nie zapisuj wielowyrazowej nazwy kolumny bez cudzysłowu. "
                "Ogranicz zwykłe listy do 1000 wierszy."
            ),
            user=f"SCHEMAT I PROFIL:\n{self._context_text(context)}\n\nPOLECENIE:\n{request}",
        )
        # Repair a common model error before the SQL reaches either the
        # executor or the Tree parser: ``Favourite Animals = 'Dogs'`` must be
        # ``"Favourite Animals" = 'Dogs'``.  Existing literals and already
        # quoted identifiers are preserved by the normalizer.
        from .condition_tree import normalize_sql_identifiers

        columns = [str(item["name"]) for item in self._columns_from_context(context)]
        result.sql = normalize_sql_identifiers(result.sql, columns)
        self._remember_outcome("sql", source="ai", requested_ai=True)
        return result

    def plan_charts(self, request: str, context: dict[str, Any]) -> ChartPlan:
        if not self.available:
            result = ChartPlan(explanation="Propozycje heurystyczne są dostępne po wczytaniu DataFrame.", charts=[])
            self._record_local_result("charts", request, result, reason="ai-disabled")
            return result
        return self._structured(
            ChartPlan,
            operation="charts",
            system=(
                "Zaproponuj od 3 do 6 użytecznych, różnych wykresów zgodnych ze schematem ChartSpec, "
                "o ile przekazany zbiór zawiera wystarczające kolumny. Używaj wyłącznie dokładnych nazw "
                "kolumn z kontekstu i nigdy nie zwracaj pustego wykresu. Dla bar, horizontal_bar i pie "
                "zawsze ustaw x; gdy pokazujesz liczebność, ustaw aggregation='count' i pozostaw y pusty. "
                "Dla histogram zawsze ustaw numeryczne x i aggregation='none'. Dla scatter ustaw dwa różne "
                "numeryczne pola x i y. Dla box ustaw numeryczne y, a x może być kategorią. Dla line/area "
                "ustaw x oraz numeryczne y albo świadomie użyj count. Heatmap wybieraj tylko przy co najmniej "
                "dwóch kolumnach liczbowych. Nie duplikuj tej samej kombinacji typu, osi i agregacji. "
                "Każdy wykres musi mieć konkretny tytuł, osie lub pola potrzebne do wykonania oraz krótkie "
                "uzasadnienie biznesowe. Unikaj wykresów kołowych dla wielu kategorii."
            ),
            user=f"KONTEKST ZBIORU:\n{self._context_text(context)}\n\nCEL ANALIZY:\n{request}",
        )

    def plan_block_configuration(
        self,
        *,
        implementation: str,
        request: str,
        current_config: dict[str, Any],
        config_schema: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> StructuredBlockConfigPlan:
        """Propose reviewable changes for any native block configuration.

        The model receives a compact schema/profile rather than the full raw
        dataset.  Every returned JSON-Pointer change is validated again by the
        block platform before it can be applied.  This method never mutates a
        configuration and never writes project state.
        """

        safe_config = {
            str(key): value
            for key, value in dict(current_config or {}).items()
            if str(key) not in {"ai_assistance", "api_key", "password", "secret", "token"}
        }
        payload = {
            "implementation": str(implementation or "passthrough"),
            "goal": str(request or "").strip(),
            "current_config": safe_config,
            "allowed_schema": dict(config_schema or {}),
            "data_context": dict(context or {}),
        }
        system = (
            "You are a configuration assistant for a typed no-code data workflow. "
            "Return only a conservative, reviewable proposal. Do not invent API keys, file paths, secrets, "
            "columns that are absent from the supplied context, or hidden project connections. "
            "Each change path must be an RFC 6901 JSON Pointer relative to the block configuration. "
            "Each value_json must be valid JSON. Prefer a small number of high-confidence changes. "
            "Never modify /ai_assistance. Explain uncertainty in warnings instead of guessing."
        )
        return self._structured(
            StructuredBlockConfigPlan,
            system=system,
            user=json.dumps(payload, ensure_ascii=False, default=str),
            operation=f"block_config_{str(implementation or 'passthrough').strip().casefold()}",
        )

    def draft_survey(self, request: str, *, owner_context: dict[str, Any] | None = None) -> SurveyDraftPlan:
        if not self.available:
            result = self.heuristic_survey(request)
            self._record_local_result("survey", request, result, reason="ai-disabled")
            return result
        return self._structured(
            SurveyDraftPlan,
            operation="survey",
            system=(
                "Jesteś ekspertem badań ankietowych i UX. Zaprojektuj zwięzłą, neutralną ankietę bez pytań sugerujących. "
                "Każde pytanie musi mieć unikalny identyfikator, poprawny typ oraz opcje dla pytań wyboru. "
                "Uwzględnij zgodę, gdy temat może dotyczyć danych osobowych."
            ),
            user=f"PREFERENCJE UŻYTKOWNIKA:\n{self._context_text(owner_context or {})}\n\nCEL ANKIETY:\n{request}",
        )

    def suggest_survey_column_names(
        self,
        survey: Survey,
        *,
        style: str = "business",
        use_ai: bool = True,
    ) -> ColumnNameGeneration:
        """Suggest concise, unique export/analysis names for survey questions.

        The local generator is always available. AI is optional and its output
        is normalized and completed locally, so a provider failure never blocks
        CSV export or survey analysis.
        """

        from .survey_columns import suggest_column_names, validate_column_names

        local = suggest_column_names(survey.questions, style=style)
        if not use_ai or not self.available or not survey.questions:
            if not use_ai:
                reason = "local-requested"
            else:
                reason = "ai-disabled"
            payload = StructuredColumnNamePlan(
                suggestions=[
                    StructuredColumnNameItem(question_id=key, column_name=value)
                    for key, value in local.items()
                ]
            )
            self._record_local_result("survey_column_names", survey.title, payload, reason=reason)
            return ColumnNameGeneration(names=local, source="local")

        context = [
            {
                "question_id": question.question_id,
                "question": question.label,
                "type": str(question.question_type),
                "options": list(question.options)[:20],
            }
            for question in survey.questions
        ]
        try:
            plan = self._structured(
                StructuredColumnNamePlan,
                operation="survey_column_names",
                system=(
                    "Tworzysz krótkie, jednoznaczne nazwy kolumn dla danych ankietowych. "
                    "Każda nazwa musi być unikalna, zapisana ASCII snake_case, zaczynać się literą lub podkreśleniem, "
                    "mieć maksymalnie 63 znaki i zachowywać znaczenie pytania. Pomijaj słowa pytające i zaimki. "
                    "Nie używaj nazw technicznych response_id, survey_id, respondent_id, submitted_at, consent, "
                    "is_test ani test_batch_id. Zwróć dokładnie jeden wpis dla każdego question_id."
                ),
                user=self._context_text({"style": style, "questions": context}),
            )
            requested = {item.question_id: item.column_name for item in plan.suggestions}
            merged = {**local, **{key: value for key, value in requested.items() if key in local}}
            normalized, issues = validate_column_names(survey.questions, merged)
            # Validation may reject duplicates or reserved names. Fill any gaps
            # deterministically without discarding the valid AI suggestions.
            if len(normalized) != len(local):
                used = set(normalized.values())
                for question in survey.questions:
                    if question.question_id in normalized:
                        continue
                    candidate = local[question.question_id]
                    suffix = 2
                    root = candidate
                    while candidate in used:
                        candidate = f"{root}_{suffix}"
                        suffix += 1
                    normalized[question.question_id] = candidate
                    used.add(candidate)
            return ColumnNameGeneration(
                names=normalized,
                source="ai",
                error="; ".join(issues),
            )
        except Exception as exc:
            payload = StructuredColumnNamePlan(
                suggestions=[
                    StructuredColumnNameItem(question_id=key, column_name=value)
                    for key, value in local.items()
                ]
            )
            self._record_local_result("survey_column_names", survey.title, payload, reason="ai-error")
            return ColumnNameGeneration(names=local, source="local", error=str(exc))

    @staticmethod
    def _ensure_evaluator_attribution(
        narrative: NarrativePlan,
        evaluator_profile: EvaluatorProfile | dict[str, Any] | None,
    ) -> NarrativePlan:
        """Keep the selected evaluator visible even when an LLM omits its name.

        The profile is part of the report's provenance, not decorative prompt
        text.  External models can satisfy the requested perspective while
        returning a generic assessment, which makes the UI ambiguous and made
        the release test depend on model wording.  Normalising only this field
        preserves the generated content and adds an explicit, deterministic
        attribution.
        """

        profile = (
            evaluator_profile
            if isinstance(evaluator_profile, EvaluatorProfile)
            else EvaluatorProfile.model_validate(evaluator_profile or {})
        )
        name = str(profile.name or "").strip()
        assessment = str(narrative.evaluator_assessment or "").strip()
        if not name or name.casefold() in assessment.casefold():
            return narrative

        role = str(profile.role or "").strip()
        role_suffix = f" ({role})" if role and role.casefold() != name.casefold() else ""
        prefix = f"Perspektywa profilu „{name}”{role_suffix}:"
        attributed = f"{prefix} {assessment}" if assessment else prefix
        return narrative.model_copy(update={"evaluator_assessment": attributed})

    def narrative(
        self,
        *,
        report_goal: str,
        context: dict[str, Any],
        evaluator_profile: EvaluatorProfile | dict[str, Any] | None = None,
    ) -> NarrativePlan:
        profile = (
            evaluator_profile
            if isinstance(evaluator_profile, EvaluatorProfile)
            else EvaluatorProfile.model_validate(evaluator_profile or {})
        )
        if not self.available:
            result = self.heuristic_narrative(context, evaluator_profile=profile)
            result = self._ensure_evaluator_attribution(result, profile)
            self._record_local_result("narrative", report_goal, result, reason="ai-disabled")
            return result
        profile_context = {
            "name": profile.name,
            "role": profile.role,
            "perspective": profile.perspective,
            "target_audience": profile.target_audience,
            "decision_context": profile.decision_context,
            "priorities": profile.priorities,
            "tone": profile.tone,
            "evidence_standard": profile.evidence_standard,
            "risk_attitude": profile.risk_attitude,
            "require_counterarguments": profile.require_counterarguments,
            "require_confidence": profile.require_confidence,
            "minimum_evidence_points": profile.minimum_evidence_points,
            "custom_instructions": profile.custom_instructions,
        }
        result = self._structured(
            NarrativePlan,
            operation="narrative",
            system=(
                "Tworzysz wnioski do raportu na podstawie WYŁĄCZNIE przekazanych agregatów, profilu danych i metadanych wykresów. "
                "Przyjmij rolę oraz kryteria z profilu oceniającego. Każdy istotny wniosek oprzyj na konkretnej liczebności, "
                "udziale, dominancie, średniej, medianie, zakresie, zmianie lub korelacji faktycznie obecnej w kontekście. "
                "Nie wymyślaj wartości. Oddziel: (1) obserwacje, (2) interpretacje/hipotezy, (3) rekomendacje. "
                "W evaluator_assessment napisz syntetyczną ocenę dokładnie z perspektywy profilu i jawnie podaj nazwę profilu. "
                "W evidence wypisz dowody liczbowe wspierające ocenę. W risks podaj alternatywne wyjaśnienia, ryzyka i kontrargumenty. "
                "W follow_up_questions podaj pytania, których nie da się rozstrzygnąć z obecnych danych. "
                "Postaraj się spełnić minimum_evidence_points z profilu. Jeżeli kontekst nie zawiera wystarczającej liczby "
                "niezależnych dowodów, nie uzupełniaj ich fikcyjnymi wartościami — wskaż niedobór dowodów w risks i caveats. "
                "Jeśli dowody są słabe, napisz to wprost i obniż confidence. Nie przypisuj przyczynowości korelacjom. "
                "Nie ujawniaj danych jednostkowych ani surowych odpowiedzi respondentów."
            ),
            user=(
                f"CEL RAPORTU:\n{report_goal}\n\n"
                f"PROFIL OCENIAJĄCEGO:\n{self._context_text(profile_context)}\n\n"
                f"AGREGATY, PROFIL I KONTEKST RAPORTU:\n{self._context_text(context)}"
            ),
        )
        return self._ensure_evaluator_attribution(result, profile)

    def narrative_with_fallback(
        self,
        *,
        report_goal: str,
        context: dict[str, Any],
        prefer_ai: bool = True,
        evaluator_profile: EvaluatorProfile | dict[str, Any] | None = None,
    ) -> NarrativeGeneration:
        """Use configured AI when possible and never break report creation.

        The fallback is intentionally deterministic and operates on the same
        aggregates/profile.  Raw respondent rows are not added by this method.
        """

        provider = str(self.config.provider or "")
        model = str(self.config.model or "")
        if prefer_ai and self.available:
            try:
                return NarrativeGeneration(
                    narrative=self.narrative(
                        report_goal=report_goal,
                        context=context,
                        evaluator_profile=evaluator_profile,
                    ),
                    source="ai",
                    provider=provider,
                    model=model,
                )
            except Exception as exc:
                fallback = self.heuristic_narrative(context, evaluator_profile=evaluator_profile)
                self._record_local_result("narrative", report_goal, fallback, reason="ai-error")
                set_object_status(
                    object_type="ai_operation",
                    object_id="narrative",
                    level="WARNING",
                    message="AI narrative failed; the local evidence-based fallback was used.",
                    source="survey_studio.ai",
                    tag="local-fallback",
                    extra={
                        "provider": provider,
                        "model": model,
                        "error_type": exc.__class__.__name__,
                    },
                )
                return NarrativeGeneration(
                    narrative=fallback,
                    source="local",
                    provider=provider,
                    model=model,
                    error=str(exc),
                )
        fallback = self.heuristic_narrative(context, evaluator_profile=evaluator_profile)
        self._record_local_result(
            "narrative",
            report_goal,
            fallback,
            reason="ai-disabled" if prefer_ai else "local-requested",
        )
        return NarrativeGeneration(
            narrative=fallback,
            source="local",
            provider=provider if prefer_ai else "",
            model=model if prefer_ai else "",
        )

    # ------------------------------------------------------------------
    # deterministic fallbacks
    @staticmethod
    def _columns_from_context(context: dict[str, Any]) -> list[dict[str, Any]]:
        columns = context.get("columns")
        if isinstance(columns, list):
            return [item for item in columns if isinstance(item, dict) and item.get("name")]
        profile = context.get("profile") if isinstance(context.get("profile"), dict) else context
        columns = profile.get("columns", []) if isinstance(profile, dict) else []
        return [item for item in columns if isinstance(item, dict) and item.get("name")]

    def heuristic_filter(self, request: str, context: dict[str, Any]) -> FilterPlan:
        text = str(request or "").strip()
        folded = text.casefold()
        folded_ascii = "".join(
            character
            for character in unicodedata.normalize("NFKD", folded)
            if not unicodedata.combining(character)
        )
        conditions: list[FilterCondition] = []
        columns = sorted(self._columns_from_context(context), key=lambda item: len(str(item["name"])), reverse=True)
        numeric_ops = [
            (
                r"(?:>=|co najmniej|nie mniej niż|minimum|od|at least|no less than)\s*(-?\d+(?:[.,]\d+)?)",
                FilterOperator.GTE,
            ),
            (
                r"(?:<=|co najwyżej|nie więcej niż|maksymalnie|do|at most|no more than)\s*(-?\d+(?:[.,]\d+)?)",
                FilterOperator.LTE,
            ),
            (
                r"(?:>|więcej niż|powyżej|większ\w* niż|over|above|greater than|older than)\s*(-?\d+(?:[.,]\d+)?)",
                FilterOperator.GT,
            ),
            (
                r"(?:<|mniej niż|poniżej|mniejsz\w* niż|under|below|less than|younger than)\s*(-?\d+(?:[.,]\d+)?)",
                FilterOperator.LT,
            ),
            (r"(?:=|równe|wynosi|equals?|equal to)\s*(-?\d+(?:[.,]\d+)?)", FilterOperator.EQ),
        ]

        # Common business concepts should still work when an external model is
        # unavailable or rejects a structured response.  They are resolved to
        # a concrete mapped column, never to a guessed technical field.
        def normalized_name(item: dict[str, Any]) -> str:
            return re.sub(r"[^a-z0-9ąćęłńóśźż]+", " ", str(item.get("name") or "").casefold()).strip()

        age_column = next(
            (
                item
                for item in columns
                if any(
                    token in normalized_name(item).split()
                    for token in ("age", "wiek", "years", "lata", "lat")
                )
                and (
                    str(item.get("semantic_type") or "").casefold() in {"numeric", "number"}
                    or any(token in str(item.get("dtype") or "").casefold() for token in ("int", "float", "double"))
                )
            ),
            None,
        )
        if age_column is not None:
            age_name = str(age_column["name"])
            if re.search(r"\b(adult|adults|adult person|adult people|pełnoletn\w*|dorosł\w*|18\s*\+)\b", folded):
                conditions.append(
                    FilterCondition(column=age_name, operator=FilterOperator.GTE, value=18)
                )
            elif re.search(r"\b(minor|underage|child|children|niepełnoletn\w*|dziec\w*)\b", folded):
                conditions.append(
                    FilterCondition(column=age_name, operator=FilterOperator.LT, value=18)
                )
            else:
                # People usually describe age without spelling the column
                # name, for example: "chcę tylko osoby powyżej 40 roku życia".
                # Bind such phrases to the concrete mapped age field so the
                # local fallback remains useful when AI is unavailable.
                age_signal = re.search(
                    r"\b(?:wiek\w*|lat(?:a|ach|ami|em)?|roku\s+zycia|rok\s+zycia|"
                    r"years?|years?\s+old|older|younger|starsz\w*|mlodsz\w*)\b",
                    folded_ascii,
                )
                if age_signal:
                    age_numeric_ops = [
                        (
                            r"(?:co\s+najmniej|minimum|od|at\s+least|no\s+less\s+than)\s*"
                            r"(-?\d+(?:[.,]\d+)?)",
                            FilterOperator.GTE,
                        ),
                        (
                            r"(?:co\s+najwyzej|maksymalnie|do|at\s+most|no\s+more\s+than)\s*"
                            r"(-?\d+(?:[.,]\d+)?)",
                            FilterOperator.LTE,
                        ),
                        (
                            r"(?:powyzej|ponad|wiecej\s+niz|starsz\w*(?:\s+niz)?|"
                            r"over|above|greater\s+than|older\s+than)\s*"
                            r"(-?\d+(?:[.,]\d+)?)",
                            FilterOperator.GT,
                        ),
                        (
                            r"(?:ponizej|mniej\s+niz|mlodsz\w*(?:\s+niz)?|"
                            r"under|below|less\s+than|younger\s+than)\s*"
                            r"(-?\d+(?:[.,]\d+)?)",
                            FilterOperator.LT,
                        ),
                    ]
                    for pattern, operator in age_numeric_ops:
                        match = re.search(pattern, folded_ascii)
                        if not match:
                            continue
                        numeric = float(match.group(1).replace(",", "."))
                        value: int | float = int(numeric) if numeric.is_integer() else numeric
                        conditions.append(
                            FilterCondition(column=age_name, operator=operator, value=value)
                        )
                        break

        for column in columns:
            name = str(column["name"])
            position = folded.find(name.casefold())
            if position < 0:
                continue
            nearby = folded[max(0, position - 45) : position + len(name) + 90]
            semantic = str(column.get("semantic_type") or "")
            if (
                semantic in {"numeric", "binary"}
                or "int" in str(column.get("dtype"))
                or "float" in str(column.get("dtype"))
            ):
                for pattern, operator in numeric_ops:
                    match = re.search(pattern, nearby)
                    if match:
                        value = float(match.group(1).replace(",", "."))
                        conditions.append(FilterCondition(column=name, operator=operator, value=value))
                        break
            if not any(c.column == name for c in conditions):
                top_values = [
                    str(item.get("value"))
                    for item in column.get("top_values", [])
                    if item.get("value") not in {None, "<BRAK>"}
                ]
                selected = next((value for value in top_values if value.casefold() in folded), None)
                if selected is not None:
                    conditions.append(FilterCondition(column=name, operator=FilterOperator.EQ, value=selected))
                elif re.search(r"\b(brak|puste|null)\b", nearby):
                    conditions.append(FilterCondition(column=name, operator=FilterOperator.IS_NULL))
        combinator = (
            "or" if re.search(r"\b(lub|albo|or)\b", folded) and not re.search(r"\b(i|oraz|and)\b", folded) else "and"
        )
        explanation = "Utworzono filtr regułowy na podstawie nazw kolumn i widocznych wartości."
        if not conditions:
            explanation = "Nie udało się jednoznacznie rozpoznać warunku. Uzupełnij filtr wizualny."
        return FilterPlan(explanation=explanation, filter=FilterGroup(combinator=combinator, conditions=conditions))

    def heuristic_sql(self, request: str, context: dict[str, Any], *, table_name: str = "data") -> SqlPlan:
        text = str(request or "").casefold()
        columns = [str(item["name"]) for item in self._columns_from_context(context)]
        mentioned = [column for column in columns if column.casefold() in text]

        def quote(identifier: str) -> str:
            return '"' + identifier.replace('"', '""') + '"'

        if any(word in text for word in ("ile", "liczba", "count")) and not mentioned:
            return SqlPlan(
                explanation="Policzono wszystkie rekordy.",
                sql=f'SELECT COUNT(*) AS "liczba_rekordow" FROM "{table_name}"',
            )
        if any(word in text for word in ("średnia", "srednia", "average", "avg")) and mentioned:
            numeric = mentioned[0]
            group = mentioned[1] if len(mentioned) > 1 else None
            if group:
                return SqlPlan(
                    explanation=f"Średnia {numeric} w podziale na {group}.",
                    sql=f'SELECT {quote(group)}, AVG({quote(numeric)}) AS "srednia_{safe_sql_alias(numeric)}", COUNT(*) AS "n" FROM "{table_name}" GROUP BY {quote(group)} ORDER BY 2 DESC LIMIT 1000',
                )
            return SqlPlan(
                explanation=f"Średnia wartości {numeric}.",
                sql=f'SELECT AVG({quote(numeric)}) AS "srednia_{safe_sql_alias(numeric)}" FROM "{table_name}"',
            )
        selected = ", ".join(quote(column) for column in mentioned) if mentioned else "*"
        return SqlPlan(
            explanation="Bezpieczny podgląd danych; doprecyzuj polecenie dla agregacji.",
            sql=f'SELECT {selected} FROM "{table_name}" LIMIT 100',
        )

    @staticmethod
    def heuristic_survey(request: str) -> SurveyDraftPlan:
        subject = str(request or "Badanie opinii").strip()
        return SurveyDraftPlan(
            explanation="Utworzono neutralny szablon startowy bez użycia zewnętrznego modelu.",
            title=subject[:120],
            description=f"Ankieta dotycząca: {subject}",
            consent_text="Wyrażam zgodę na wykorzystanie anonimowych odpowiedzi do celów analitycznych.",
            questions=[
                Question(
                    question_id="q_overall_rating",
                    label="Jak ogólnie oceniasz badany obszar?",
                    question_type=QuestionType.RATING,
                    min_value=1,
                    max_value=10,
                    required=True,
                    order=1,
                ),
                Question(
                    question_id="q_main_reason",
                    label="Co miało największy wpływ na Twoją ocenę?",
                    question_type=QuestionType.TEXTAREA,
                    required=True,
                    order=2,
                ),
                Question(
                    question_id="q_improvements",
                    label="Co warto poprawić?",
                    question_type=QuestionType.TEXTAREA,
                    order=3,
                ),
                Question(
                    question_id="q_recommend",
                    label="Czy polecił(a)byś to innym?",
                    question_type=QuestionType.SINGLE_CHOICE,
                    options=["Zdecydowanie tak", "Raczej tak", "Raczej nie", "Zdecydowanie nie"],
                    required=True,
                    order=4,
                ),
            ],
        )

    @staticmethod
    def heuristic_narrative(
        context: dict[str, Any],
        evaluator_profile: EvaluatorProfile | dict[str, Any] | None = None,
    ) -> NarrativePlan:
        profile = (
            evaluator_profile
            if isinstance(evaluator_profile, EvaluatorProfile)
            else EvaluatorProfile.model_validate(evaluator_profile or {})
        )
        overview = context.get("overview") or context.get("profile", {}).get("overview", {})
        rows = int(overview.get("row_count") or 0)
        column_count = int(overview.get("column_count") or 0)
        missing = float(overview.get("missing_share") or 0)
        quality = overview.get("quality_score")
        column_items = context.get("columns") or context.get("profile", {}).get("columns", []) or []

        findings: list[str] = []
        interpretation_parts: list[str] = []
        recommendations: list[str] = []

        if quality is not None:
            findings.append(f"Syntetyczna ocena jakości danych wynosi {quality}/100.")
        else:
            findings.append("Nie obliczono syntetycznej oceny jakości danych.")

        missing_columns = sorted(
            (
                (str(item.get("name")), float(item.get("missing_share") or 0))
                for item in column_items
                if float(item.get("missing_share") or 0) > 0
            ),
            key=lambda pair: pair[1],
            reverse=True,
        )
        if missing_columns:
            name, share = missing_columns[0]
            findings.append(f"Największy udział braków ma zmienna „{name}”: {share:.1%}.")
            if share >= 0.2:
                recommendations.append(
                    f"Przed decyzjami opartymi na zmiennej „{name}” sprawdź mechanizm powstawania braków danych."
                )

        dominant: list[str] = []
        numeric_notes: list[str] = []
        for item in column_items:
            name = str(item.get("name") or "")
            top_values = item.get("top_values") or []
            if top_values and item.get("semantic_type") in {"categorical", "boolean", "binary"}:
                top = top_values[0]
                share = float(top.get("share") or 0)
                if share >= 0.35:
                    dominant.append(f"„{name}”: {top.get('value')} ({share:.1%})")
            stats = item.get("statistics") or {}
            if item.get("semantic_type") == "numeric" and stats.get("mean") is not None:
                numeric_notes.append(
                    f"„{name}” ma średnią {stats.get('mean')}, medianę {stats.get('median')} "
                    f"i zakres {stats.get('min')}–{stats.get('max')}"
                )
        if dominant:
            findings.append("Najsilniejsze dominanty kategorii: " + "; ".join(dominant[:3]) + ".")
        if numeric_notes:
            findings.append(numeric_notes[0] + ".")

        if rows:
            interpretation_parts.append(
                f"Wyniki opisują {rows} obserwacji. Najbezpieczniej traktować je jako charakterystykę analizowanej próby, "
                "a nie automatycznie całej populacji."
            )
        if dominant:
            interpretation_parts.append(
                "Widoczne dominanty wskazują, które odpowiedzi organizują obraz zbioru; warto jednak porównać je "
                "z liczebnością mniejszych grup, aby nie ukryć istotnych różnic segmentacyjnych."
            )
        if numeric_notes:
            interpretation_parts.append(
                "Różnica między średnią i medianą oraz szerokość zakresu mogą sygnalizować asymetrię albo wartości skrajne; "
                "przed wyciągnięciem wniosków warto obejrzeć histogram lub wykres pudełkowy."
            )
        if missing >= 0.1:
            interpretation_parts.append(
                "Udział braków jest na tyle duży, że może zmieniać porównania między grupami, zwłaszcza gdy braki nie są losowe."
            )

        evidence: list[str] = []
        if rows:
            evidence.append(f"Liczebność analizowanej próby: {rows} rekordów.")
        evidence.append(f"Udział braków w całym zbiorze: {missing:.1%}.")
        if quality is not None:
            evidence.append(f"Syntetyczna ocena jakości danych: {quality}/100.")
        if dominant:
            evidence.append("Dominujące kategorie: " + "; ".join(dominant[:3]) + ".")
        if numeric_notes:
            evidence.append(numeric_notes[0] + ".")

        risks: list[str] = []
        if rows < 30:
            risks.append("Mała liczebność próby zwiększa niepewność i wrażliwość wyników na pojedyncze obserwacje.")
        if missing >= 0.1:
            risks.append("Braki danych mogą zniekształcać porównania, jeżeli nie są losowe.")
        if dominant:
            risks.append("Silna dominacja jednej kategorii może maskować zróżnicowanie mniejszych segmentów.")
        if profile.require_counterarguments:
            risks.append("Zaobserwowany układ może wynikać z doboru próby lub konstrukcji pytań, a nie wyłącznie z badanego zjawiska.")

        priorities = ", ".join(profile.priorities[:5]) if profile.priorities else "jakość danych i użyteczność decyzji"
        evaluator_assessment = (
            f"Z perspektywy profilu „{profile.name}” ({profile.role}), dla odbiorcy „{profile.target_audience}” "
            f"i w kontekście „{profile.decision_context}”, najważniejsze są: {priorities}. "
            f"Dostępne dane pozwalają na opis analizowanej próby"
            + (" z umiarkowaną wiarygodnością" if rows >= 30 and missing < 0.2 else " z ograniczoną wiarygodnością")
            + ". Przed decyzją należy zestawić wnioski z ryzykami oraz ograniczeniami metodologicznymi."
        )

        evidence_shortfall = max(0, int(profile.minimum_evidence_points) - len(evidence))
        if evidence_shortfall:
            risks.append(
                "Profil oceniającego wymaga co najmniej "
                f"{profile.minimum_evidence_points} punktów dowodowych, a bieżący profil danych dostarcza "
                f"{len(evidence)}. Brakujących dowodów nie uzupełniono założeniami."
            )

        if not recommendations:
            recommendations.append("Porównaj liczebności i udziały grup przed formułowaniem wniosków.")
        recommendations.append("Zweryfikuj najważniejsze wnioski na wykresach oraz w tabelach liczebności.")
        if profile.evidence_standard == "strict":
            recommendations.append("Nie wdrażaj decyzji wyłącznie na podstawie opisowej analizy; potwierdź wynik dodatkowym badaniem lub testem statystycznym.")
        elif profile.risk_attitude == "opportunity":
            recommendations.append("Wybierz jeden obiecujący kierunek i zweryfikuj go małym, mierzalnym pilotażem.")
        elif profile.risk_attitude == "conservative":
            recommendations.append("Przed wdrożeniem ogranicz ryzyko przez walidację na niezależnej próbie.")

        follow_up_questions = [
            "Czy wyniki utrzymują się po podziale na najważniejsze segmenty respondentów?",
            "Czy brakujące odpowiedzi różnią się systematycznie od odpowiedzi kompletnych?",
        ]
        if profile.priorities:
            follow_up_questions.append(f"Jak wyniki wpływają na priorytet: {profile.priorities[0]}?")

        confidence = "wysoka" if rows >= 100 and missing < 0.05 else "umiarkowana" if rows >= 30 and missing < 0.2 else "niska"
        caveats = ["Opis automatyczny nie zastępuje oceny metodologicznej badania."]
        if evidence_shortfall:
            caveats.append("Ocena wymaga uzupełnienia o dodatkowe agregaty lub analizę segmentów zgodną z profilem.")
        return NarrativePlan(
            executive_summary=(
                f"Analiza obejmuje {rows} rekordów i {column_count} zmiennych. "
                f"Udział braków danych wynosi {missing:.1%}. Ocena pewności wniosków: {confidence}."
            ),
            interpretation=" ".join(interpretation_parts)
            or "Automatyczna interpretacja wymaga większej liczby agregatów niż obecnie dostępne.",
            evaluator_assessment=evaluator_assessment,
            findings=findings,
            evidence=evidence,
            risks=risks,
            recommendations=recommendations,
            caveats=caveats,
            follow_up_questions=follow_up_questions,
            confidence=confidence,
        )


def safe_sql_alias(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", value).strip("_") or "wartosc"
