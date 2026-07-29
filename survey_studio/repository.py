from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from core.telemetry import emit_domain_event

from .domain import EvaluatorProfile, ReportTemplate, Survey, SurveyResponse, UserProfile
from .storage import WorkspacePaths, safe_id, utc_now


class StudioRepository:
    """Transactional, per-analysis persistence for surveys, responses and templates."""

    SCHEMA_VERSION = 3

    def __init__(self, analysis_dir: str | Path) -> None:
        self.paths = WorkspacePaths(analysis_dir).ensure()
        self.db_path = self.paths.database
        self._initialize()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("PRAGMA busy_timeout = 30000")
        try:
            yield con
        finally:
            con.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                yield con
            except Exception:
                con.rollback()
                raise
            else:
                con.commit()

    def _initialize(self) -> None:
        with self.transaction() as con:
            con.executescript(
                """
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    locale TEXT NOT NULL,
                    preferences_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS surveys (
                    survey_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    definition_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS responses (
                    response_id TEXT PRIMARY KEY,
                    survey_id TEXT NOT NULL REFERENCES surveys(survey_id) ON DELETE CASCADE,
                    respondent_id TEXT,
                    consent INTEGER NOT NULL DEFAULT 0,
                    answers_json TEXT NOT NULL,
                    submitted_at TEXT NOT NULL,
                    is_test INTEGER NOT NULL DEFAULT 0,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS idx_responses_survey ON responses(survey_id, submitted_at);
                CREATE TABLE IF NOT EXISTS report_templates (
                    template_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    template_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_used_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_templates_owner ON report_templates(owner_id, updated_at);
                CREATE TABLE IF NOT EXISTS evaluator_profiles (
                    evaluator_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    profile_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_used_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_evaluator_profiles_owner
                    ON evaluator_profiles(owner_id, updated_at);
                CREATE TABLE IF NOT EXISTS reports (
                    report_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    dataset_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    spec_json TEXT NOT NULL,
                    artifact_dir TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_reports_owner ON reports(owner_id, created_at);
                CREATE TABLE IF NOT EXISTS audit_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor_id TEXT,
                    action TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    entity_id TEXT,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            # Existing analyses may have been created before synthetic-test
            # response metadata was introduced. SQLite's CREATE TABLE IF NOT
            # EXISTS does not add columns, so migrate the table in place.
            response_columns = {str(row[1]) for row in con.execute("PRAGMA table_info(responses)").fetchall()}
            if "is_test" not in response_columns:
                con.execute("ALTER TABLE responses ADD COLUMN is_test INTEGER NOT NULL DEFAULT 0")
            if "metadata_json" not in response_columns:
                con.execute("ALTER TABLE responses ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}'")

            con.execute(
                "INSERT INTO metadata(key, value) VALUES('schema_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(self.SCHEMA_VERSION),),
            )

    @staticmethod
    def _dumps(value: Any) -> str:
        if hasattr(value, "model_dump"):
            value = value.model_dump(mode="json")
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)

    @staticmethod
    def _loads(value: str, default: Any) -> Any:
        try:
            return json.loads(value)
        except Exception:
            return default

    # ---------- users ----------
    def save_user(self, user: UserProfile) -> UserProfile:
        user.updated_at = utc_now()
        with self.transaction() as con:
            con.execute(
                """
                INSERT INTO users(user_id, display_name, locale, preferences_json, created_at, updated_at)
                VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    display_name=excluded.display_name,
                    locale=excluded.locale,
                    preferences_json=excluded.preferences_json,
                    updated_at=excluded.updated_at
                """,
                (
                    user.user_id,
                    user.display_name,
                    user.locale,
                    self._dumps(user.preferences),
                    user.created_at,
                    user.updated_at,
                ),
            )
        self.audit(user.user_id, "save", "user_profile", user.user_id, {"locale": user.locale})
        return user

    def get_user(self, user_id: str) -> UserProfile | None:
        with self.connection() as con:
            row = con.execute("SELECT * FROM users WHERE user_id=?", (safe_id(user_id),)).fetchone()
        if not row:
            return None
        return UserProfile(
            user_id=row["user_id"],
            display_name=row["display_name"],
            locale=row["locale"],
            preferences=self._loads(row["preferences_json"], {}),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ---------- surveys ----------
    def save_survey(self, survey: Survey) -> Survey:
        survey.updated_at = utc_now()
        with self.transaction() as con:
            con.execute(
                """
                INSERT INTO surveys(survey_id, owner_id, title, status, definition_json, created_at, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(survey_id) DO UPDATE SET
                    owner_id=excluded.owner_id,
                    title=excluded.title,
                    status=excluded.status,
                    definition_json=excluded.definition_json,
                    updated_at=excluded.updated_at
                """,
                (
                    survey.survey_id,
                    survey.owner_id,
                    survey.title,
                    str(survey.status),
                    self._dumps(survey),
                    survey.created_at,
                    survey.updated_at,
                ),
            )
        self.audit(survey.owner_id, "save", "survey", survey.survey_id, {"status": str(survey.status)})
        return survey

    def get_survey(self, survey_id: str) -> Survey | None:
        with self.connection() as con:
            row = con.execute("SELECT definition_json FROM surveys WHERE survey_id=?", (safe_id(survey_id),)).fetchone()
        return Survey.model_validate(self._loads(row[0], {})) if row else None

    def list_surveys(self, owner_id: str | None = None) -> list[Survey]:
        query = "SELECT definition_json FROM surveys"
        params: tuple[Any, ...] = ()
        if owner_id:
            query += " WHERE owner_id=?"
            params = (safe_id(owner_id),)
        query += " ORDER BY updated_at DESC, title COLLATE NOCASE"
        with self.connection() as con:
            rows = con.execute(query, params).fetchall()
        result: list[Survey] = []
        for row in rows:
            try:
                result.append(Survey.model_validate(self._loads(row[0], {})))
            except Exception:
                continue
        return result

    def delete_survey(self, survey_id: str, *, actor_id: str = "default") -> None:
        survey_id = safe_id(survey_id)
        with self.transaction() as con:
            con.execute("DELETE FROM surveys WHERE survey_id=?", (survey_id,))
        self.audit(actor_id, "delete", "survey", survey_id, {})

    # ---------- responses ----------
    def save_response(self, response: SurveyResponse) -> SurveyResponse:
        with self.transaction() as con:
            con.execute(
                """
                INSERT INTO responses(
                    response_id, survey_id, respondent_id, consent, answers_json, submitted_at, is_test, metadata_json
                )
                VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    response.response_id,
                    response.survey_id,
                    response.respondent_id,
                    int(response.consent),
                    self._dumps(response.answers),
                    response.submitted_at,
                    int(response.is_test),
                    self._dumps(response.metadata),
                ),
            )
        self.audit(
            response.respondent_id or "anonymous",
            "submit",
            "survey_response",
            response.response_id,
            {"survey_id": response.survey_id, "is_test": bool(response.is_test)},
        )
        return response

    def save_responses_bulk(
        self,
        responses: list[SurveyResponse],
        *,
        actor_id: str = "test_data_generator",
    ) -> list[SurveyResponse]:
        """Persist many responses in one transaction and one audit event."""

        if not responses:
            return []
        survey_ids = {response.survey_id for response in responses}
        if len(survey_ids) != 1:
            raise ValueError("Bulk response writes must target one survey.")
        with self.transaction() as con:
            con.executemany(
                """
                INSERT INTO responses(
                    response_id, survey_id, respondent_id, consent, answers_json, submitted_at, is_test, metadata_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        response.response_id,
                        response.survey_id,
                        response.respondent_id,
                        int(response.consent),
                        self._dumps(response.answers),
                        response.submitted_at,
                        int(response.is_test),
                        self._dumps(response.metadata),
                    )
                    for response in responses
                ],
            )
        survey_id = next(iter(survey_ids))
        self.audit(
            actor_id,
            "bulk_submit",
            "survey_response",
            survey_id,
            {
                "survey_id": survey_id,
                "count": len(responses),
                "test_count": sum(bool(item.is_test) for item in responses),
            },
        )
        return responses

    def list_responses(self, survey_id: str, *, scope: str = "all") -> list[SurveyResponse]:
        scope_value = str(scope or "all").strip().lower()
        where = "survey_id=?"
        params: list[Any] = [safe_id(survey_id)]
        if scope_value == "real":
            where += " AND COALESCE(is_test, 0)=0"
        elif scope_value == "test":
            where += " AND COALESCE(is_test, 0)=1"
        elif scope_value != "all":
            raise ValueError(f"Unknown response scope: {scope}")
        with self.connection() as con:
            rows = con.execute(
                f"SELECT * FROM responses WHERE {where} ORDER BY submitted_at",
                tuple(params),
            ).fetchall()
        return [
            SurveyResponse(
                response_id=row["response_id"],
                survey_id=row["survey_id"],
                respondent_id=row["respondent_id"],
                consent=bool(row["consent"]),
                answers=self._loads(row["answers_json"], {}),
                submitted_at=row["submitted_at"],
                is_test=bool(row["is_test"]) if "is_test" in row.keys() else False,
                metadata=self._loads(row["metadata_json"], {}) if "metadata_json" in row.keys() else {},
            )
            for row in rows
        ]

    def delete_test_responses(self, survey_id: str, *, actor_id: str = "default") -> int:
        survey_id = safe_id(survey_id)
        with self.transaction() as con:
            row = con.execute(
                "SELECT COUNT(*) FROM responses WHERE survey_id=? AND COALESCE(is_test, 0)=1",
                (survey_id,),
            ).fetchone()
            count = int(row[0] if row else 0)
            con.execute(
                "DELETE FROM responses WHERE survey_id=? AND COALESCE(is_test, 0)=1",
                (survey_id,),
            )
        if count:
            self.audit(actor_id, "delete_test_data", "survey_response", survey_id, {"count": count})
        return count

    def response_count(self, survey_id: str | None = None, *, scope: str = "all") -> int:
        scope_value = str(scope or "all").strip().lower()
        clauses: list[str] = []
        params: list[Any] = []
        if survey_id:
            clauses.append("survey_id=?")
            params.append(safe_id(survey_id))
        if scope_value == "real":
            clauses.append("COALESCE(is_test, 0)=0")
        elif scope_value == "test":
            clauses.append("COALESCE(is_test, 0)=1")
        elif scope_value != "all":
            raise ValueError(f"Unknown response scope: {scope}")
        query = "SELECT COUNT(*) FROM responses"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        with self.connection() as con:
            row = con.execute(query, tuple(params)).fetchone()
        return int(row[0] if row else 0)

    # ---------- evaluator profiles ----------
    def save_evaluator_profile(self, profile: EvaluatorProfile) -> EvaluatorProfile:
        profile.updated_at = utc_now()
        with self.transaction() as con:
            con.execute(
                """
                INSERT INTO evaluator_profiles(
                    evaluator_id, owner_id, name, profile_json, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(evaluator_id) DO UPDATE SET
                    owner_id=excluded.owner_id,
                    name=excluded.name,
                    profile_json=excluded.profile_json,
                    updated_at=excluded.updated_at
                """,
                (
                    profile.evaluator_id,
                    profile.owner_id,
                    profile.name,
                    self._dumps(profile),
                    profile.created_at,
                    profile.updated_at,
                ),
            )
        self.audit(
            profile.owner_id,
            "save",
            "evaluator_profile",
            profile.evaluator_id,
            {"name": profile.name},
        )
        return profile

    def list_evaluator_profiles(self, owner_id: str) -> list[EvaluatorProfile]:
        with self.connection() as con:
            rows = con.execute(
                "SELECT profile_json FROM evaluator_profiles "
                "WHERE owner_id=? ORDER BY COALESCE(last_used_at, updated_at) DESC, name COLLATE NOCASE",
                (safe_id(owner_id),),
            ).fetchall()
        result: list[EvaluatorProfile] = []
        for row in rows:
            try:
                result.append(EvaluatorProfile.model_validate(self._loads(row[0], {})))
            except Exception:
                continue
        return result

    def get_evaluator_profile(self, evaluator_id: str) -> EvaluatorProfile | None:
        with self.connection() as con:
            row = con.execute(
                "SELECT profile_json FROM evaluator_profiles WHERE evaluator_id=?",
                (safe_id(evaluator_id),),
            ).fetchone()
        return EvaluatorProfile.model_validate(self._loads(row[0], {})) if row else None

    def mark_evaluator_profile_used(self, evaluator_id: str) -> None:
        with self.transaction() as con:
            con.execute(
                "UPDATE evaluator_profiles SET last_used_at=? WHERE evaluator_id=?",
                (utc_now(), safe_id(evaluator_id)),
            )

    def delete_evaluator_profile(self, evaluator_id: str, *, actor_id: str = "default") -> None:
        evaluator_id = safe_id(evaluator_id)
        with self.transaction() as con:
            con.execute("DELETE FROM evaluator_profiles WHERE evaluator_id=?", (evaluator_id,))
        self.audit(actor_id, "delete", "evaluator_profile", evaluator_id, {})

    # ---------- templates ----------
    def save_template(self, template: ReportTemplate) -> ReportTemplate:
        template.updated_at = utc_now()
        with self.transaction() as con:
            con.execute(
                """
                INSERT INTO report_templates(template_id, owner_id, name, description, template_json, created_at, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(template_id) DO UPDATE SET
                    owner_id=excluded.owner_id,
                    name=excluded.name,
                    description=excluded.description,
                    template_json=excluded.template_json,
                    updated_at=excluded.updated_at
                """,
                (
                    template.template_id,
                    template.owner_id,
                    template.name,
                    template.description,
                    self._dumps(template),
                    template.created_at,
                    template.updated_at,
                ),
            )
        self.audit(
            template.owner_id,
            "save",
            "report_template",
            template.template_id,
            {"name": template.name, "schema_version": template.format_version},
        )
        return template

    def list_templates(self, owner_id: str) -> list[ReportTemplate]:
        with self.connection() as con:
            rows = con.execute(
                "SELECT template_json FROM report_templates WHERE owner_id=? ORDER BY COALESCE(last_used_at, updated_at) DESC",
                (safe_id(owner_id),),
            ).fetchall()
        result: list[ReportTemplate] = []
        for row in rows:
            try:
                result.append(ReportTemplate.model_validate(self._loads(row[0], {})))
            except Exception:
                continue
        return result

    def get_template(self, template_id: str) -> ReportTemplate | None:
        with self.connection() as con:
            row = con.execute(
                "SELECT template_json FROM report_templates WHERE template_id=?", (safe_id(template_id),)
            ).fetchone()
        return ReportTemplate.model_validate(self._loads(row[0], {})) if row else None

    def mark_template_used(self, template_id: str) -> None:
        with self.transaction() as con:
            con.execute(
                "UPDATE report_templates SET last_used_at=? WHERE template_id=?", (utc_now(), safe_id(template_id))
            )

    def delete_template(self, template_id: str, *, actor_id: str = "default") -> None:
        template_id = safe_id(template_id)
        with self.transaction() as con:
            con.execute("DELETE FROM report_templates WHERE template_id=?", (template_id,))
        self.audit(actor_id, "delete", "report_template", template_id, {})

    # ---------- report manifests ----------
    def save_report_manifest(
        self,
        *,
        report_id: str,
        owner_id: str,
        dataset_id: str,
        title: str,
        spec: dict[str, Any],
        artifact_dir: str,
    ) -> None:
        report_id = safe_id(report_id)
        owner_id = safe_id(owner_id)
        with self.transaction() as con:
            con.execute(
                "INSERT OR REPLACE INTO reports(report_id, owner_id, dataset_id, title, spec_json, artifact_dir, created_at) VALUES(?,?,?,?,?,?,?)",
                (report_id, owner_id, dataset_id, title, self._dumps(spec), artifact_dir, utc_now()),
            )
        self.audit(
            owner_id,
            "generate",
            "report",
            report_id,
            {"dataset_id": dataset_id, "title": title, "artifact_dir": artifact_dir},
        )

    def list_reports(self, owner_id: str | None = None, *, limit: int = 50) -> list[dict[str, Any]]:
        query = "SELECT * FROM reports"
        params: list[Any] = []
        if owner_id:
            query += " WHERE owner_id=?"
            params.append(safe_id(owner_id))
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        with self.connection() as con:
            rows = con.execute(query, tuple(params)).fetchall()
        return [dict(row) | {"spec": self._loads(row["spec_json"], {})} for row in rows]

    # ---------- audit ----------
    def audit(
        self,
        actor_id: str | None,
        action: str,
        entity_type: str,
        entity_id: str | None,
        payload: dict[str, Any],
    ) -> None:
        # Payloads should contain metadata only.  Callers must not pass secrets or raw answers.
        with self.transaction() as con:
            con.execute(
                "INSERT INTO audit_events(actor_id, action, entity_type, entity_id, payload_json, created_at) VALUES(?,?,?,?,?,?)",
                (actor_id, action, entity_type, entity_id, self._dumps(payload), utc_now()),
            )
        emit_domain_event(
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            actor_id=actor_id,
            payload=payload,
        )
