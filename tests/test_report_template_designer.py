from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from core.value_mapping_registry import ValueMappingRegistry
from survey_studio.ai import AIConfiguration, AIService
from survey_studio.condition_tree import add_rule, empty_tree, tree_to_mask
from survey_studio.domain import (
    ChartSpec,
    EvaluatorProfile,
    NarrativePlan,
    ReportColumnContract,
    ReportSection,
    ReportSourceContract,
    ReportSpec,
    ReportTemplate,
    ReportTextBlock,
    ReportTextContent,
    UserProfile,
)
from survey_studio.profiling import ProfilingService
from survey_studio.report_design import (
    adapt_chart_specs,
    adapt_selection_definition,
    adapt_text_content,
    analyze_template_compatibility,
    apply_template_value_mappings,
    build_source_contract,
    capture_report_template,
    split_lines,
)
from survey_studio.reports import ReportBuilder
from survey_studio.repository import StudioRepository


def _template_with_contract() -> ReportTemplate:
    tree = add_rule(empty_tree(), field="age", operator="greater_or_equal", value=18)
    tree = add_rule(tree, field="city", operator="select_any_in", value=["Warszawa", "Kraków"])
    return ReportTemplate(
        owner_id="tester",
        name="Wzorzec oceny",
        source_contract=ReportSourceContract(
            dataset_id="dataset_old",
            dataset_label="Badanie bazowe",
            schema_mapping_name="Mapowanie bazowe",
            value_mapping_name="Kategorie bazowe",
            columns=[
                ReportColumnContract(
                    source_column="age",
                    display_label="Wiek",
                    aliases=["Wiek respondenta"],
                    dtype="int64",
                    type_family="numeric",
                    required=True,
                    used_by=["filter:tree", "chart:age:x"],
                ),
                ReportColumnContract(
                    source_column="city",
                    display_label="Miasto",
                    aliases=["Miejscowość"],
                    dtype="object",
                    type_family="text",
                    required=True,
                    used_by=["filter:tree", "chart:city:x"],
                    expected_values=["Warszawa", "Kraków"],
                ),
                ReportColumnContract(
                    source_column="sex",
                    display_label="Płeć",
                    aliases=["Płeć respondenta"],
                    dtype="object",
                    type_family="text",
                    required=False,
                    value_mapping_name="Kategorie bazowe",
                    value_mapping_rules=[
                        {"from": "F", "to": "Kobieta"},
                        {"from": "M", "to": "Mężczyzna"},
                    ],
                ),
            ],
        ),
        chart_specs=[ChartSpec(chart_id="age", title="Wiek według miasta", x="city", y="age", aggregation="mean")],
        selection_definition={"tree": tree},
        text_defaults=ReportTextContent(
            executive_summary="Analiza pola {{column:age}} według {{field:city}}.",
            findings=["Sprawdź rozkład {{column:age}}."],
        ),
    )


def test_template_source_compatibility_maps_aliases_and_reports_drift(tmp_path: Path) -> None:
    template = _template_with_contract()
    target = pd.DataFrame(
        {
            "wiek_respondenta": [20, 35, 42],
            "miejscowosc": ["Warszawa", "Gdańsk", "Poznań"],
            "plec_kod": ["F", "M", "F"],
        }
    )
    metadata = {
        "display_name": "Nowe badanie",
        "question_labels": {
            "wiek_respondenta": "Wiek respondenta",
            "miejscowosc": "Miejscowość",
            "plec_kod": "Płeć respondenta",
        },
    }

    result = analyze_template_compatibility(
        tmp_path,
        template=template,
        target_dataset_id="dataset_new",
        target_frame=target,
        target_metadata=metadata,
    )

    assert result.ready is True
    assert result.bindings["age"] == "wiek_respondenta"
    assert result.bindings["city"] == "miejscowosc"
    assert result.bindings["sex"] == "plec_kod"
    codes = {issue.code for issue in result.issues}
    assert "source_changed" in codes
    assert "value_domain_drift" in codes
    assert "schema_mapping_missing" in codes
    assert "value_mapping_missing" in codes
    assert "value_mapping_missing_global" in codes


def test_unresolved_required_binding_is_blocking_and_manual_mapping_resolves_it(tmp_path: Path) -> None:
    template = _template_with_contract()
    target = pd.DataFrame({"wiek": [18, 19], "region": ["A", "B"]})

    unresolved = analyze_template_compatibility(
        tmp_path,
        template=template,
        target_dataset_id="new",
        target_frame=target,
    )
    assert unresolved.ready is False
    assert any(issue.code == "missing_required_column" and issue.blocking for issue in unresolved.issues)

    resolved = analyze_template_compatibility(
        tmp_path,
        template=template,
        target_dataset_id="new",
        target_frame=target,
        manual_bindings={"age": "wiek", "city": "region"},
    )
    assert resolved.ready is True
    assert resolved.bindings["age"] == "wiek"
    assert resolved.bindings["city"] == "region"


def test_manual_mapping_can_reject_an_automatic_match_and_validates_target(tmp_path: Path) -> None:
    template = _template_with_contract()
    target = pd.DataFrame(
        {
            "age": [20, 30],
            "city": ["Warszawa", "Kraków"],
            "sex": ["F", "M"],
        }
    )

    automatic = analyze_template_compatibility(
        tmp_path,
        template=template,
        target_dataset_id="new",
        target_frame=target,
    )
    assert automatic.bindings["age"] == "age"

    explicitly_unmapped = analyze_template_compatibility(
        tmp_path,
        template=template,
        target_dataset_id="new",
        target_frame=target,
        manual_bindings={"age": ""},
    )
    assert "age" not in explicitly_unmapped.bindings
    assert any(issue.code == "missing_required_column" and issue.blocking for issue in explicitly_unmapped.issues)
    assert next(item for item in explicitly_unmapped.suggestions if item.source_column == "age").method == "manual-unmapped"

    invalid = analyze_template_compatibility(
        tmp_path,
        template=template,
        target_dataset_id="new",
        target_frame=target,
        manual_bindings={"age": "column_that_does_not_exist"},
    )
    assert "age" not in invalid.bindings
    assert any(issue.code == "invalid_manual_target" and issue.blocking for issue in invalid.issues)


def test_source_contract_keeps_missing_dependencies_and_numeric_category_domains(tmp_path: Path) -> None:
    frame = pd.DataFrame({"likert": [1, 2, 2, 3, 5], "comment": ["a", "b", "a", "c", "a"]})
    content = ReportTextContent(executive_summary="Porównaj {{column:missing_score}} z oceną.")
    contract = build_source_contract(
        tmp_path,
        dataset_id="survey",
        dataset_label="Ankieta",
        frame=frame,
        chart_specs=[
            ChartSpec(
                chart_id="missing_chart",
                title="Brakujące pole",
                x="missing_group",
                y="likert",
                aggregation="mean",
            )
        ],
        text_content=content,
    )

    by_name = {column.source_column: column for column in contract.columns}
    assert set(by_name["likert"].expected_values) == {"1", "2", "3", "5"}
    assert by_name["missing_score"].required is True
    assert by_name["missing_score"].type_family == "unknown"
    assert by_name["missing_score"].used_by == ["text:token"]
    assert by_name["missing_group"].required is True
    assert by_name["missing_group"].used_by == ["chart:missing_chart:x"]


def test_tree_charts_text_and_value_mappings_are_adapted_together() -> None:
    template = _template_with_contract()
    bindings = {"age": "wiek", "city": "miasto", "sex": "plec"}

    adapted_selection = adapt_selection_definition(template.selection_definition, bindings)
    adapted_charts = adapt_chart_specs(template.chart_specs, bindings)
    adapted_text = adapt_text_content(template.text_defaults, bindings)

    assert "`wiek`" in adapted_selection["sql"]
    assert "`miasto`" in adapted_selection["sql"]
    assert adapted_charts[0].x == "miasto"
    assert adapted_charts[0].y == "wiek"
    assert "{{column:wiek}}" in adapted_text.executive_summary
    assert "{{column:miasto}}" in adapted_text.executive_summary

    frame = pd.DataFrame(
        {
            "wiek": [16, 24, 40],
            "miasto": ["Warszawa", "Kraków", "Poznań"],
            "plec": ["F", "M", "F"],
        }
    )
    selected = frame.loc[tree_to_mask(frame, adapted_selection["tree"])]
    assert selected["wiek"].tolist() == [24]

    mapped, messages = apply_template_value_mappings(frame, template.source_contract, bindings)
    assert mapped["plec"].tolist() == ["Kobieta", "Mężczyzna", "Kobieta"]
    assert messages


def test_capture_template_creates_full_contract_and_roundtrips(tmp_path: Path) -> None:
    frame = pd.DataFrame(
        {
            "wiek": [20, 35, 42],
            "miasto": ["Warszawa", "Kraków", "Warszawa"],
            "wynik": [4.0, 4.5, 3.0],
        }
    )
    tree = add_rule(empty_tree(), field="wiek", operator="greater_or_equal", value=25)
    content = ReportTextContent(
        executive_summary="Ocena {{column:wynik}} według {{column:miasto}}.",
        custom_blocks=[ReportTextBlock(title="Komentarz", content="Tekst użytkownika")],
    )
    evaluator = EvaluatorProfile(
        owner_id="tester",
        name="Dyrektor jakości",
        role="Dyrektor jakości",
        evidence_standard="strict",
        priorities=["jakość", "ryzyko"],
    )
    base = ReportTemplate(owner_id="tester", name="Nowy wzorzec")
    captured = capture_report_template(
        tmp_path,
        template=base,
        dataset_id="dataset_target",
        dataset_label="Badanie jakości",
        frame=frame,
        metadata={"question_labels": {"wiek": "Wiek", "miasto": "Miasto", "wynik": "Ocena"}},
        chart_specs=[ChartSpec(title="Średnia", x="miasto", y="wynik", aggregation="mean")],
        selection_definition={"tree": tree},
        filter_description="Wiek co najmniej 25 lat",
        text_content=content,
        evaluator_profile=evaluator,
        title="Raport jakości",
        description="Ocena jakości badania",
    )

    assert captured.format_version == 2
    assert captured.source_contract is not None
    required = {column.source_column for column in captured.source_contract.columns if column.required}
    assert {"wiek", "miasto", "wynik"} <= required
    assert captured.evaluator_profile_snapshot["name"] == "Dyrektor jakości"
    assert captured.text_defaults.custom_blocks[0].content == "Tekst użytkownika"

    restored = ReportTemplate.model_validate_json(captured.model_dump_json())
    assert restored.source_contract.schema_fingerprint == captured.source_contract.schema_fingerprint
    assert restored.selection_definition["tree"]["type"] == "group"


def test_saving_adapted_template_preserves_inherited_value_mapping_on_raw_domain(tmp_path: Path) -> None:
    inherited = _template_with_contract().source_contract
    assert inherited is not None
    raw = pd.DataFrame(
        {
            "wiek": [20, 30],
            "miasto": ["Warszawa", "Kraków"],
            "gender_code": ["F", "M"],
        }
    )
    ValueMappingRegistry(tmp_path).create_mapping(
        mapping_name="Inne mapowanie docelowe",
        dataset_id="dataset_new",
        source_id="source_new",
        column_mappings={"gender_code": [{"from": "F", "to": "Female (target map)"}]},
        status="ready",
    )
    captured = capture_report_template(
        tmp_path,
        template=ReportTemplate(owner_id="tester", name="Wzorzec dostosowany"),
        dataset_id="dataset_new",
        dataset_label="Nowe badanie",
        frame=raw,
        metadata={"source_id": "source_new"},
        chart_specs=[],
        selection_definition={},
        filter_description="Pełny zbiór",
        text_content=ReportTextContent(),
        evaluator_profile=None,
        title="Raport",
        description="Opis",
        inherited_source_contract=inherited,
        source_bindings={"age": "wiek", "city": "miasto", "sex": "gender_code"},
        preserve_inherited_value_mappings=True,
        value_mappings_applied=True,
    )

    assert captured.source_contract is not None
    gender = next(column for column in captured.source_contract.columns if column.source_column == "gender_code")
    assert gender.expected_values == ["F", "M"]
    assert gender.value_mapping_name == "Kategorie bazowe"
    assert gender.value_mapping_rules == [
        {"from": "F", "to": "Kobieta"},
        {"from": "M", "to": "Mężczyzna"},
    ]
    assert captured.source_contract.value_mapping_name == "Kategorie bazowe"
    assert captured.source_contract.value_mappings_applied is True


def test_ai_narrative_explicitly_attributes_the_selected_evaluator(monkeypatch) -> None:
    service = AIService(
        config=AIConfiguration(provider="openai", model="test-model", api_key="test-key")
    )
    profile = EvaluatorProfile(
        owner_id="tester",
        name="Komitet jakości",
        role="Komitet jakości",
    )
    raw = NarrativePlan(evaluator_assessment="Dane wymagają ostrożnej interpretacji.")
    monkeypatch.setattr(service, "_structured", lambda *args, **kwargs: raw)

    generated = service.narrative(
        report_goal="Ocena jakości",
        context={"row_count": 4},
        evaluator_profile=profile,
    )

    assert "Komitet jakości" in generated.evaluator_assessment
    assert "Dane wymagają ostrożnej interpretacji" in generated.evaluator_assessment
    assert raw.evaluator_assessment == "Dane wymagają ostrożnej interpretacji."


def test_evaluator_profile_repository_and_tailored_local_narrative(tmp_path: Path) -> None:
    repository = StudioRepository(tmp_path)
    profile = EvaluatorProfile(
        owner_id="tester",
        name="Komitet audytu",
        role="Audytor",
        target_audience="Rada nadzorcza",
        decision_context="Decyzja o zatwierdzeniu planu naprawczego",
        priorities=["ryzyko operacyjne", "wiarygodność dowodów"],
        evidence_standard="strict",
        risk_attitude="conservative",
        minimum_evidence_points=10,
    )
    repository.save_evaluator_profile(profile)
    assert repository.get_evaluator_profile(profile.evaluator_id).name == "Komitet audytu"
    assert repository.list_evaluator_profiles("tester")[0].evaluator_id == profile.evaluator_id

    frame = pd.DataFrame({"segment": ["A", "A", "B"], "wynik": [2, 5, 4]})
    context = ProfilingService.compact_context(ProfilingService().profile(frame, dataset_id="demo"))
    generated = AIService(config=AIConfiguration(provider="disabled")).narrative_with_fallback(
        report_goal="Ocena ryzyka",
        context=context,
        evaluator_profile=profile,
    )
    assert generated.source == "local"
    assert "Komitet audytu" in generated.narrative.evaluator_assessment
    assert "Rada nadzorcza" in generated.narrative.evaluator_assessment
    assert generated.narrative.evidence
    assert generated.narrative.risks
    assert any("10 punktów dowodowych" in item for item in generated.narrative.risks)
    assert any("nie wdrażaj" in item.casefold() for item in generated.narrative.recommendations)
    assert generated.narrative.follow_up_questions

    repository.delete_evaluator_profile(profile.evaluator_id)
    assert repository.get_evaluator_profile(profile.evaluator_id) is None


def test_report_builder_preserves_manual_text_evaluator_and_compatibility_manifest(tmp_path: Path) -> None:
    frame = pd.DataFrame(
        {
            "segment": ["A", "A", "B", "B"],
            "wynik": [2, 4, 5, 7],
        }
    )
    profile = ProfilingService().profile(frame, dataset_id="dataset_new")
    evaluator = EvaluatorProfile(owner_id="tester", name="Zarząd", role="Członek zarządu")
    content = ReportTextContent(
        executive_summary="Ręcznie zredagowane podsumowanie.",
        interpretation="Ręcznie poprawiona interpretacja.",
        evaluator_assessment="Ocena przygotowana dla Zarządu.",
        findings=["Wniosek zatwierdzony przez autora."],
        evidence=["Średnia i mediana zostały sprawdzone."],
        risks=["Próba jest niewielka."],
        recommendations=["Zweryfikować wynik na kolejnej fali."],
        follow_up_questions=["Czy wynik utrzyma się w następnym kwartale?"],
        custom_blocks=[ReportTextBlock(title="Komentarz eksperta", content="Tekst pozostaje edytowalny.", style="callout")],
        footer="Własna stopka raportu.",
    )
    template = ReportTemplate(owner_id="tester", name="Raport zarządczy")
    spec = ReportSpec(
        title="Raport testowy",
        owner_id="tester",
        dataset_id="dataset_new",
        dataset_label="Nowe badanie",
        description="Cel testowy",
        filter_description="Pełny zbiór",
        text_content=content,
        evaluator_profile_id=evaluator.evaluator_id,
        evaluator_profile_name=evaluator.name,
        narrative_source="manual",
        compatibility_issues=[
            {
                "severity": "warning",
                "code": "value_domain_drift",
                "message": "Zmienił się zakres kategorii.",
                "blocking": False,
            }
        ],
    )
    artifacts = ReportBuilder(tmp_path).build(
        frame,
        spec=spec,
        profile=profile,
        template=template,
        content=content,
        evaluator_profile=evaluator,
        author=UserProfile(user_id="tester", display_name="Autor testu"),
    )

    html = artifacts.html.read_text(encoding="utf-8")
    assert "Ręcznie zredagowane podsumowanie" in html
    assert "Ocena przygotowana dla Zarządu" in html
    assert "Komentarz eksperta" in html
    assert "Własna stopka raportu" in html
    assert "--accent:#2563eb" in html
    assert "white-space:pre-wrap" in html

    manifest = json.loads(artifacts.manifest.read_text(encoding="utf-8"))
    assert manifest["editable_content"]["interpretation"] == "Ręcznie poprawiona interpretacja."
    assert manifest["evaluator_profile"]["name"] == "Zarząd"
    assert manifest["compatibility_issues"][0]["code"] == "value_domain_drift"
    assert manifest["narrative_provenance"]["source"] == "manual"
    assert artifacts.docx is not None and artifacts.docx.exists()
    assert artifacts.bundle.exists()


def test_report_line_editor_keeps_semicolons_inside_one_conclusion() -> None:
    assert split_lines("Pierwszy wniosek; z zastrzeżeniem\nDrugi wniosek") == [
        "Pierwszy wniosek; z zastrzeżeniem",
        "Drugi wniosek",
    ]


def test_personalized_template_copy_gets_fresh_timestamps(tmp_path: Path) -> None:
    builder = ReportBuilder(tmp_path)
    source = ReportTemplate(
        owner_id="tester",
        name="Stary wzorzec",
        created_at="2000-01-01T00:00:00Z",
        updated_at="2000-01-01T00:00:00Z",
    )
    copied = builder.save_personalized_template(
        owner_id="tester",
        name="Nowy wzorzec",
        source=source,
    )
    assert copied.template_id != source.template_id
    assert copied.created_at != source.created_at
    assert copied.updated_at != source.updated_at


def test_section_and_custom_block_order_is_shared_by_html_markdown_and_docx(tmp_path: Path) -> None:
    frame = pd.DataFrame({"wynik": [2, 4, 5]})
    profile = ProfilingService().profile(frame, dataset_id="ordered")
    template = ReportTemplate(
        owner_id="tester",
        name="Kolejność",
        sections=[
            ReportSection(
                key="executive_summary",
                title="Podsumowanie na końcu",
                enabled=True,
                order=90,
            ),
            ReportSection(
                key="recommendations",
                title="Rekomendacje pośrodku",
                enabled=True,
                order=30,
            ),
        ],
    )
    content = ReportTextContent(
        executive_summary="Treść podsumowania.",
        recommendations=["Treść rekomendacji."],
        custom_blocks=[
            ReportTextBlock(
                title="Sekcja własna jako pierwsza",
                content="Treść własna.",
                order=10,
                style="callout",
            )
        ],
    )
    spec = ReportSpec(
        title="Raport uporządkowany",
        owner_id="tester",
        dataset_id="ordered",
        text_content=content,
        narrative_source="manual",
    )

    artifacts = ReportBuilder(tmp_path).build(
        frame,
        spec=spec,
        profile=profile,
        template=template,
        content=content,
    )

    expected = ["Sekcja własna jako pierwsza", "Rekomendacje pośrodku", "Podsumowanie na końcu"]
    for rendered in (
        artifacts.html.read_text(encoding="utf-8"),
        artifacts.markdown.read_text(encoding="utf-8"),
    ):
        positions = [rendered.index(title) for title in expected]
        assert positions == sorted(positions)

    assert artifacts.docx is not None
    from docx import Document

    docx_text = "\n".join(paragraph.text for paragraph in Document(artifacts.docx).paragraphs)
    positions = [docx_text.index(title) for title in expected]
    assert positions == sorted(positions)
