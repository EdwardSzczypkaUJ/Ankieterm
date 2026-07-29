#!/usr/bin/env python3
"""Regenerate executable block-platform examples from the bundled source data.

The generator runs in an isolated temporary workspace. It never writes runtime
state (BlockLibrary or Projects_Graph) into the release tree; only sanitised
graph exports, final rich HTML reports and a machine-readable manifest are
copied back to ``examples/block_platform``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")


def _png_from_dot(dot_path: Path, png_path: Path) -> None:
    executable = shutil.which("dot")
    if not executable:
        raise RuntimeError("Graphviz 'dot' is required to regenerate PNG examples.")
    subprocess.run(
        [executable, "-Tpng", str(dot_path), "-o", str(png_path)],
        check=True,
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def generate(output_root: Path) -> dict[str, Any]:
    from ankieterm_blocks.graph import GraphExporter, GraphValidator
    from ankieterm_blocks.models import ExecutionMode, RuntimeStatus
    from ankieterm_blocks.runtime import ArtifactCodec, ProjectRuntime
    from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
    from ankieterm_blocks.testing import run_interactive_sample_to_ready
    from ankieterm_blocks.storage import (
        ArtifactRepository,
        ExecutionRepository,
        LibraryRepository,
        PlatformPaths,
        ProjectRepository,
    )

    example_root = output_root / "examples" / "block_platform"
    source_data = ROOT / "examples" / "block_platform" / "data"
    graph_dir = example_root / "graphs"
    report_dir = example_root / "reports"
    graph_dir.mkdir(parents=True, exist_ok=True)
    report_dir.mkdir(parents=True, exist_ok=True)

    dataset_manifest: dict[str, Any] = {}
    for name in ("DANE_PRZYKLADOWE_V1.csv", "DANE_PRZYKLADOWE_V2.csv"):
        path = source_data / name
        frame = pd.read_csv(path, sep=None, engine="python")
        dataset_manifest[name] = {
            "path": path.relative_to(ROOT).as_posix(),
            "rows": int(len(frame)),
            "columns": [str(column) for column in frame.columns],
            "separator": ";",
            "bytes": path.stat().st_size,
            "sha256": _sha256(path),
        }

    with tempfile.TemporaryDirectory(prefix="ankieterm-v3-examples-") as temp_dir:
        temp_root = Path(temp_dir)
        temp_data = temp_root / "examples" / "block_platform" / "data"
        shutil.copytree(source_data, temp_data, dirs_exist_ok=True)

        paths = PlatformPaths(temp_root)
        library = LibraryRepository(paths)
        projects = ProjectRepository(paths)
        installation = install_samples(library, projects)
        second_installation = install_samples(library, projects)
        if second_installation != {"definitions": [], "projects": []}:
            raise RuntimeError("Sample installation is not idempotent.")

        artifacts = ArtifactRepository(projects)
        executions = ExecutionRepository(projects)
        runtime = ProjectRuntime(library, projects, artifacts, executions)
        codec = ArtifactCodec(artifacts)
        exporter = GraphExporter(library)
        validator = GraphValidator(library, projects)

        project_entries: list[dict[str, Any]] = []
        # Keep aliases explicit and unique.  ``client_matching_form`` points to
        # the same ProjectGraph as ``client_matching`` and therefore must not
        # be executed twice when generating release evidence.
        run_order = (
            "ankieter",
            "clustering",
            "pycaret",
            "crm_join",
            "client_matching",
            "client_matching_manual",
        )
        for key in run_order:
            project_id = SAMPLE_PROJECT_IDS[key]
            initial_execution, execution, response = run_interactive_sample_to_ready(
                runtime, projects, artifacts, project_id, mode=ExecutionMode.ALL
            )
            if key in {"ankieter", "client_matching"}:
                expected_collector = "ank_collect" if key == "ankieter" else "cm_collect"
                if initial_execution.status != RuntimeStatus.WAITING:
                    raise RuntimeError(
                        f"Interactive example {project_id} did not pause at the published form: "
                        f"{initial_execution.status}"
                    )
                if (
                    str(initial_execution.waiting_details.get("code") or "") != "FORM_RESPONSE_REQUIRED"
                    or initial_execution.waiting_instance_id != expected_collector
                ):
                    raise RuntimeError(
                        f"Interactive example {project_id} returned an unexpected gate: "
                        f"{initial_execution.waiting_details}"
                    )
            if execution.status != RuntimeStatus.READY or execution.error:
                raise RuntimeError(f"Example {project_id} failed: {execution.error}")
            project = projects.get(project_id)
            if project is None:
                raise RuntimeError(f"Example project disappeared: {project_id}")
            validation = validator.validate(project)
            if not validation.valid:
                raise RuntimeError(
                    f"Example graph {project_id} is invalid: "
                    + "; ".join(issue.message for issue in validation.errors)
                )
            view = projects.get_view(project_id) or exporter.auto_layout(project)

            graph_paths = {
                "json": graph_dir / f"{project_id}.json",
                "mermaid": graph_dir / f"{project_id}.mmd",
                "dot": graph_dir / f"{project_id}.dot",
                "svg": graph_dir / f"{project_id}.svg",
                "png": graph_dir / f"{project_id}.png",
            }
            _write_text(graph_paths["json"], exporter.to_json(project, view))
            _write_text(graph_paths["mermaid"], exporter.to_mermaid(project))
            _write_text(graph_paths["dot"], exporter.to_dot(project))
            _write_text(graph_paths["svg"], exporter.to_svg(project, view))
            _png_from_dot(graph_paths["dot"], graph_paths["png"])

            report_artifact = None
            for artifact_id in execution.final_artifact_ids:
                candidate = artifacts.get(project_id, artifact_id)
                if candidate and candidate.artifact_type == "report":
                    report_artifact = candidate
                    break
            if report_artifact is None:
                raise RuntimeError(f"Example {project_id} did not produce a final report artifact.")
            report_payload = codec.load(report_artifact).data
            if not isinstance(report_payload, dict) or not report_payload.get("html_path"):
                raise RuntimeError(f"Example {project_id} returned an invalid report payload.")
            generated_html = Path(str(report_payload["html_path"]))
            html = generated_html.read_text(encoding="utf-8")
            required_tokens = ["Project graph", "Lineage", "Input artifact classes"]
            if any(
                (library.get(instance.definition_id, version=instance.resolved_version) or library.get(instance.definition_id))
                and (library.get(instance.definition_id, version=instance.resolved_version) or library.get(instance.definition_id)).block_type == "chart"
                for instance in project.instances.values()
            ):
                required_tokens.append("plotly")
            missing = [token for token in required_tokens if token.casefold() not in html.casefold()]
            if missing:
                raise RuntimeError(f"Example report {project_id} misses: {', '.join(missing)}")
            report_path = report_dir / f"{project_id}_report.html"
            shutil.copy2(generated_html, report_path)

            graph_exports = {
                fmt: {
                    "path": path.relative_to(output_root).as_posix(),
                    "bytes": path.stat().st_size,
                    "sha256": _sha256(path),
                }
                for fmt, path in graph_paths.items()
            }
            project_entries.append(
                {
                    "key": key,
                    "project_id": project_id,
                    "name": project.name,
                    "status": str(execution.status),
                    "graph_revision": project.graph_revision,
                    "instances": len(project.instances),
                    "connections": len(project.connections),
                    "public_outputs": len(project.public_outputs),
                    "initial_execution_id": initial_execution.execution_id,
                    "initial_status": str(initial_execution.status),
                    "interactive_gate": initial_execution.status == RuntimeStatus.WAITING,
                    "controlled_response_id": getattr(response, "response_id", None),
                    "execution_id": execution.execution_id,
                    "final_artifact_ids": execution.final_artifact_ids,
                    "exports": graph_exports,
                    "report": {
                        "path": report_path.relative_to(output_root).as_posix(),
                        "bytes": report_path.stat().st_size,
                        "sha256": _sha256(report_path),
                        "contains": list(required_tokens),
                    },
                }
            )

    manifest: dict[str, Any] = {
        "format": "ankieterm.block-platform.examples.v3",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "source_data": dataset_manifest,
        "installation": {
            "first": installation,
            "second": second_installation,
            "definition_count": len(installation["definitions"]),
            "project_count": len(installation["projects"]),
        },
        "projects": project_entries,
        "status": "PASS",
    }
    manifest_path = example_root / "example_projects_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", default=str(ROOT), help="Release tree that receives generated examples")
    args = parser.parse_args()
    output_root = Path(args.output_root).expanduser().resolve()
    manifest = generate(output_root)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
