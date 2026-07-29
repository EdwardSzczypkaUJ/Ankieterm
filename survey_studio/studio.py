from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from .ai import AIService
from .charts import ChartService
from .datasets import DatasetLoader
from .filtering import FilterEngine
from .profiling import ProfilingService
from .reports import ReportBuilder
from .repository import StudioRepository
from .speech import SpeechService
from .sql_query import SafeSqlEngine
from .surveys import SurveyService


class SurveyAnalyticsStudio:
    """Convenience façade exposing the complete per-analysis application layer."""

    def __init__(self, analysis_dir: str | Path) -> None:
        self.analysis_dir = Path(analysis_dir).resolve()
        self.repository = StudioRepository(self.analysis_dir)
        self.datasets = DatasetLoader(self.analysis_dir)
        self.surveys = SurveyService(self.analysis_dir)
        self.profiling = ProfilingService(self.analysis_dir)
        self.filters = FilterEngine(self.analysis_dir)
        self.sql = SafeSqlEngine()
        self.charts = ChartService(self.analysis_dir)
        self.ai = AIService(self.analysis_dir)
        self.speech = SpeechService(config=self.ai.config)
        self.reports = ReportBuilder(self.analysis_dir)

    def load_and_profile(
        self, dataset_id: str, *, limit: int | None = None, save: bool = True
    ) -> tuple[pd.DataFrame, dict[str, Any]]:
        frame = self.datasets.load(dataset_id, limit=limit)
        profile = self.profiling.profile(frame, dataset_id=dataset_id)
        if save:
            self.profiling.save(profile)
        return frame, profile
