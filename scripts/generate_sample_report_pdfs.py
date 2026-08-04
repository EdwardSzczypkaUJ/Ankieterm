#!/usr/bin/env python3
"""Generate the complete Ankieterm sample-report PDF gallery.

The command uses the real sample-report templates and the deterministic local
narrative. It never calls an external AI provider. Output files are written
under stable names and accompanied by a Markdown index plus a SHA-256 catalog.

The script never deletes repository directories. Existing canonical gallery
files are replaced only when ``--force`` is supplied; unknown files in the
output directory are left untouched.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pypdf import PdfReader  # noqa: E402

from core.version import (  # noqa: E402
    APP_AUTHOR,
    APP_AUTHOR_EMAIL,
    APP_NAME,
    APP_VERSION,
)
from survey_studio.report_examples import (  # noqa: E402
    generate_sample_reports,
    install_sample_report_pack,
    sample_report_catalog,
)
from survey_studio.studio import SurveyAnalyticsStudio  # noqa: E402

CATALOG_FORMAT = "ankieterm.sample-report-pdf-gallery.v1"
OWNER_ID = "sample-report-gallery"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_copy(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp-ankieterm")
    shutil.copy2(source, temporary)
    os.replace(temporary, destination)


def _write_lf(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp-ankieterm")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def _gallery_payload(generated: dict[str, dict[str, Any]], staging: Path) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    blueprints = sample_report_catalog()
    for order, blueprint in enumerate(blueprints, 1):
        artifact = generated.get(blueprint.key)
        if artifact is None:
            raise RuntimeError(f"No generated artifact for {blueprint.key!r}.")
        source_pdf = Path(str(artifact.get("pdf") or ""))
        if not source_pdf.is_file():
            raise RuntimeError(f"Generated PDF is missing for {blueprint.key}: {source_pdf}")

        filename = f"{order:02d}_{blueprint.key}.pdf"
        destination = staging / filename
        shutil.copy2(source_pdf, destination)
        reader = PdfReader(str(destination))
        if not reader.pages:
            raise RuntimeError(f"Generated PDF has no pages: {destination}")
        raw = destination.read_bytes()
        if not raw.startswith(b"%PDF-"):
            raise RuntimeError(f"Generated file is not a PDF: {destination}")

        items.append(
            {
                "order": order,
                "key": blueprint.key,
                "name": blueprint.name,
                "category": blueprint.category,
                "description": blueprint.description,
                "dataset_key": blueprint.dataset_key,
                "evaluator_key": blueprint.evaluator_key,
                "theme": blueprint.theme,
                "test_focus": list(blueprint.test_focus),
                "file": filename,
                "pages": len(reader.pages),
                "size_bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "generation_mode": "deterministic_local_no_external_ai",
            }
        )

    return {
        "format": CATALOG_FORMAT,
        "product": APP_NAME,
        "version": APP_VERSION,
        "author": APP_AUTHOR,
        "author_email": APP_AUTHOR_EMAIL,
        "count": len(items),
        "generation_mode": "deterministic local narrative; no external AI calls",
        "items": items,
    }


def _readme(catalog: dict[str, Any]) -> str:
    lines = [
        f"# Galeria przykładowych raportów PDF - {APP_NAME} {APP_VERSION}",
        "",
        f"> **Autor oprogramowania i dokumentacji:** {APP_AUTHOR}  ",
        f"> **Kontakt:** [{APP_AUTHOR_EMAIL}](mailto:{APP_AUTHOR_EMAIL})  ",
        f"> **Liczba raportów:** {catalog['count']}  ",
        "> **Tryb generowania:** deterministyczna narracja lokalna, bez zewnętrznych wywołań AI.",
        "",
        "Galeria zawiera gotowe pliki PDF wygenerowane z wszystkich wzorców zwracanych przez ",
        "`survey_studio.report_examples.sample_report_catalog()`. Każdy raport używa syntetycznych ",
        "danych demonstracyjnych albo uniwersalnego kontraktu wejścia. Pliki służą do przeglądu ",
        "wyglądu, struktury, motywów, filtrów, sekcji jakości danych i sposobu prezentowania wniosków.",
        "",
        "## Jak korzystać",
        "",
        "- Otwórz PDF bezpośrednio z tabeli poniżej.",
        "- W aplikacji wejdź do `Report templates -> Example report gallery`, aby zainstalować edytowalny wzorzec.",
        "- Aby odtworzyć całą galerię lokalnie, uruchom `python scripts/generate_sample_report_pdfs.py --repo . --force`.",
        "- Suma SHA-256, rozmiar i liczba stron każdego pliku znajdują się w [`catalog.json`](catalog.json).",
        "",
        "## Wszystkie przykładowe raporty",
        "",
        "| Lp. | Raport | Kategoria | Motyw | Źródło | Strony | PDF |",
        "|---:|---|---|---|---|---:|---|",
    ]
    for item in catalog["items"]:
        dataset = item["dataset_key"] or "dowolny dataset"
        name = str(item["name"]).replace("|", "\\|")
        category = str(item["category"]).replace("|", "\\|")
        lines.append(
            f"| {item['order']} | `{item['key']}` - {name} | {category} | "
            f"`{item['theme']}` | `{dataset}` | {item['pages']} | "
            f"[Otwórz PDF]({item['file']}) |"
        )
    lines.extend(
        [
            "",
            "## Zakres galerii",
            "",
            "Galeria obejmuje raporty HR, CX, L&D, raporty narracyjne i publiczne, raporty metodologiczne, ",
            "operacyjne, techniczne, jednostronicowe, a także przykłady dla klasteryzacji, dopasowania, ",
            "wyników formularza i uniwersalnego audytu jakości danych. Wszystkie 19 plików są częścią ",
            "dokumentacji wydania i są sprawdzane przez test `test_sample_report_pdf_gallery_3_3_55.py`.",
            "",
            "## Uwagi o AI i danych",
            "",
            "Do wygenerowania tej galerii nie jest wymagany klucz API. Narracja pochodzi z lokalnego, ",
            "deterministycznego fallbacku aplikacji. Oznaczenie `[PRZYKŁAD]` w nagłówku odróżnia materiały ",
            "demonstracyjne od raportów użytkownika. Zbiory danych są syntetyczne i nie zawierają danych respondentów.",
            "",
        ]
    )
    return "\n".join(lines)


def _verify_gallery(output: Path) -> list[str]:
    problems: list[str] = []
    catalog_path = output / "catalog.json"
    readme_path = output / "README.md"
    if not catalog_path.is_file():
        return [f"Missing catalog: {catalog_path}"]
    if not readme_path.is_file():
        return [f"Missing README: {readme_path}"]
    try:
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - CLI diagnostics
        return [f"Cannot parse catalog: {exc}"]
    expected_keys = [item.key for item in sample_report_catalog()]
    actual_items = list(catalog.get("items") or [])
    actual_keys = [str(item.get("key") or "") for item in actual_items]
    if catalog.get("format") != CATALOG_FORMAT:
        problems.append(f"Unexpected catalog format: {catalog.get('format')}")
    if catalog.get("version") != APP_VERSION:
        problems.append(f"Unexpected gallery version: {catalog.get('version')}")
    if int(catalog.get("count") or 0) != len(expected_keys):
        problems.append(f"Unexpected gallery count: {catalog.get('count')}")
    if actual_keys != expected_keys:
        problems.append("Catalog keys do not match sample_report_catalog().")
    readme = readme_path.read_text(encoding="utf-8")
    for item in actual_items:
        filename = str(item.get("file") or "")
        path = output / filename
        if not path.is_file():
            problems.append(f"Missing PDF: {filename}")
            continue
        raw = path.read_bytes()
        if not raw.startswith(b"%PDF-"):
            problems.append(f"Invalid PDF header: {filename}")
        if len(raw) != int(item.get("size_bytes") or -1):
            problems.append(f"Size mismatch: {filename}")
        if hashlib.sha256(raw).hexdigest() != item.get("sha256"):
            problems.append(f"SHA-256 mismatch: {filename}")
        try:
            pages = len(PdfReader(str(path)).pages)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"Cannot read PDF {filename}: {exc}")
            continue
        if pages != int(item.get("pages") or -1):
            problems.append(f"Page-count mismatch: {filename}")
        if f"]({filename})" not in readme:
            problems.append(f"README has no link to: {filename}")
    return problems


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate all ready-made Ankieterm sample reports as a documented PDF gallery."
    )
    parser.add_argument("--repo", default=str(REPO_ROOT))
    parser.add_argument("--output-dir", default="docs/examples/sample_reports")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--verify-only", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    repo = Path(args.repo).expanduser().resolve()
    if not repo.is_dir():
        raise SystemExit(f"Repository directory does not exist: {repo}")
    output = Path(args.output_dir).expanduser()
    if not output.is_absolute():
        output = repo / output
    output = output.resolve()

    if args.verify_only:
        problems = _verify_gallery(output)
        if problems:
            print("SAMPLE REPORT PDF GALLERY VERIFY: FAIL")
            for problem in problems:
                print(f" - {problem}")
            return 1
        print(f"SAMPLE REPORT PDF GALLERY VERIFY: PASS ({len(sample_report_catalog())} PDFs)")
        return 0

    canonical_names = {
        f"{order:02d}_{blueprint.key}.pdf"
        for order, blueprint in enumerate(sample_report_catalog(), 1)
    } | {"README.md", "catalog.json"}
    existing = [output / name for name in sorted(canonical_names) if (output / name).exists()]
    if existing and not args.force:
        print("Canonical gallery files already exist. Re-run with --force to replace only these files:")
        for path in existing:
            print(f" - {path}")
        return 2

    with tempfile.TemporaryDirectory(prefix="ankieterm_sample_report_gallery_") as temporary_raw:
        temporary = Path(temporary_raw)
        analysis_dir = temporary / "analysis"
        analysis_dir.mkdir(parents=True, exist_ok=True)
        studio = SurveyAnalyticsStudio(analysis_dir)
        keys = [item.key for item in sample_report_catalog()]
        installed = install_sample_report_pack(
            studio,
            owner_id=OWNER_ID,
            selected_keys=keys,
            refresh_existing=True,
        )
        if installed.errors:
            raise RuntimeError("Could not install sample report pack: " + "; ".join(installed.errors))
        result = generate_sample_reports(
            studio,
            owner_id=OWNER_ID,
            selected_keys=keys,
            prefer_ai=False,
        )
        if result.errors:
            raise RuntimeError("Could not generate all sample reports: " + "; ".join(result.errors))
        generated = {str(item.get("key")): item for item in result.reports_generated}
        if len(generated) != len(keys):
            raise RuntimeError(f"Generated {len(generated)} of {len(keys)} expected reports.")

        staging = temporary / "gallery"
        staging.mkdir(parents=True, exist_ok=True)
        catalog = _gallery_payload(generated, staging)
        _write_lf(
            staging / "catalog.json",
            json.dumps(catalog, ensure_ascii=False, indent=2) + "\n",
        )
        _write_lf(staging / "README.md", _readme(catalog))

        output.mkdir(parents=True, exist_ok=True)
        for name in sorted(canonical_names):
            _atomic_copy(staging / name, output / name)

    problems = _verify_gallery(output)
    if problems:
        print("SAMPLE REPORT PDF GALLERY: FAIL")
        for problem in problems:
            print(f" - {problem}")
        return 1
    print(f"SAMPLE REPORT PDF GALLERY: PASS ({len(sample_report_catalog())} PDFs)")
    print(f"Output: {output}")
    return 0


if __name__ == "__main__":
    # Some PDF/plotting backends keep non-daemon helper threads alive after
    # all files are written. The temporary workspace has already been closed
    # when main() returns, so terminate the CLI process explicitly.
    exit_code = int(main())
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(exit_code)
