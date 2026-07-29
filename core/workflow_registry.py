from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any, Dict, List


@dataclass(frozen=True)
class WorkflowStep:
    key: str
    title: str
    description: str

    def to_dict(self) -> Dict[str, str]:
        return asdict(self)


DEFAULT_WORKFLOW_STEPS: List[WorkflowStep] = [
    WorkflowStep("workspace", "Workspace", "Select a project and create or attach an analytical workflow."),
    WorkflowStep("source", "Data source", "Choose a reader plugin and load a dataset preview."),
    WorkflowStep("data_modeler", "Data modeler", "Build a logical model from one or more datasets, including joins and projection."),
    WorkflowStep("schema", "Column semantics", "Map raw column names to business-friendly labels."),
    WorkflowStep("values", "Value mapping", "Map coded / bool values to understandable business meanings."),
    WorkflowStep("profiling", "Profiling", "Run an initial profiling plugin and save summary artifacts."),
    WorkflowStep("filters", "Filtering", "Build a canonical filter manually, heuristically or from natural language."),
    WorkflowStep("explain", "Explanation", "Explain why the filter was created and what logic it uses."),
    WorkflowStep("report_intent", "Report intent", "Define what report should be generated."),
    WorkflowStep("report_build", "Report build", "Generate charts, summaries and report artifacts."),
    WorkflowStep("audit", "Audit / debug", "Inspect prompts, traces, outputs and validation of AI calls."),
]


def iter_steps() -> List[WorkflowStep]:
    return list(DEFAULT_WORKFLOW_STEPS)


def step_index(step_key: str) -> int:
    for idx, step in enumerate(DEFAULT_WORKFLOW_STEPS):
        if step.key == step_key:
            return idx
    return 0


def clamp_step_key(step_key: str | None) -> str:
    if not step_key:
        return DEFAULT_WORKFLOW_STEPS[0].key
    for step in DEFAULT_WORKFLOW_STEPS:
        if step.key == step_key:
            return step.key
    return DEFAULT_WORKFLOW_STEPS[0].key
