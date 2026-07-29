"""Survey Analytics Studio.

The package keeps its top-level import intentionally lightweight so legacy
``core`` modules can use storage primitives without creating circular imports.
Application services are loaded lazily on first access.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

from core.version import APP_AUTHOR, APP_AUTHOR_EMAIL, APP_VERSION

__version__ = APP_VERSION
__author__ = APP_AUTHOR
__author_email__ = APP_AUTHOR_EMAIL

_EXPORTS = {
    "ChartService": ("survey_studio.charts", "ChartService"),
    "ChartSpec": ("survey_studio.domain", "ChartSpec"),
    "DatasetLoader": ("survey_studio.datasets", "DatasetLoader"),
    "FilterCondition": ("survey_studio.domain", "FilterCondition"),
    "FilterEngine": ("survey_studio.filtering", "FilterEngine"),
    "FilterGroup": ("survey_studio.domain", "FilterGroup"),
    "ProfilingService": ("survey_studio.profiling", "ProfilingService"),
    "Question": ("survey_studio.domain", "Question"),
    "QuestionType": ("survey_studio.domain", "QuestionType"),
    "ReportBuilder": ("survey_studio.reports", "ReportBuilder"),
    "ReportTemplate": ("survey_studio.domain", "ReportTemplate"),
    "SafeSqlEngine": ("survey_studio.sql_query", "SafeSqlEngine"),
    "StudioRepository": ("survey_studio.repository", "StudioRepository"),
    "Survey": ("survey_studio.domain", "Survey"),
    "SurveyAnalyticsStudio": ("survey_studio.studio", "SurveyAnalyticsStudio"),
    "SurveyResponse": ("survey_studio.domain", "SurveyResponse"),
    "SurveyService": ("survey_studio.surveys", "SurveyService"),
    "UserProfile": ("survey_studio.domain", "UserProfile"),
}

__all__ = sorted(_EXPORTS)


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if not target:
        raise AttributeError(name)
    module_name, attribute = target
    value = getattr(import_module(module_name), attribute)
    globals()[name] = value
    return value
