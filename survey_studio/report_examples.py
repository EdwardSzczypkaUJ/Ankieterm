from __future__ import annotations

import hashlib
import random
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from core.telemetry import operation, set_object_status

from .domain import (
    ChartSpec,
    ChartType,
    EvaluatorProfile,
    ReportSection,
    ReportSpec,
    ReportTemplate,
    ReportTextBlock,
    ReportTextContent,
    UserProfile,
)
from .profiling import ProfilingService
from .report_design import capture_report_template, content_from_narrative
from .storage import safe_id, utc_now

SAMPLE_PACK_VERSION = "2.6.20"
SAMPLE_DATASET_PREFIX = "demo_report_"
SAMPLE_TEMPLATE_PREFIX = "tpl_demo_"
SAMPLE_EVALUATOR_PREFIX = "eval_demo_"


@dataclass(frozen=True, slots=True)
class SampleDatasetDefinition:
    key: str
    dataset_id: str
    label: str
    description: str


@dataclass(frozen=True, slots=True)
class SampleReportBlueprint:
    key: str
    name: str
    category: str
    description: str
    dataset_key: str | None
    evaluator_key: str
    goal: str
    theme: str = "professional"
    test_focus: tuple[str, ...] = field(default_factory=tuple)


@dataclass(slots=True)
class SamplePackResult:
    datasets_created: list[str] = field(default_factory=list)
    datasets_reused: list[str] = field(default_factory=list)
    profiles_saved: list[str] = field(default_factory=list)
    profiles_reused: list[str] = field(default_factory=list)
    templates_saved: list[str] = field(default_factory=list)
    templates_reused: list[str] = field(default_factory=list)
    reports_generated: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def changed_count(self) -> int:
        return len(self.datasets_created) + len(self.profiles_saved) + len(self.templates_saved)

    def as_dict(self) -> dict[str, Any]:
        return {
            "datasets_created": list(self.datasets_created),
            "datasets_reused": list(self.datasets_reused),
            "profiles_saved": list(self.profiles_saved),
            "profiles_reused": list(self.profiles_reused),
            "templates_saved": list(self.templates_saved),
            "templates_reused": list(self.templates_reused),
            "reports_generated": list(self.reports_generated),
            "errors": list(self.errors),
            "changed_count": self.changed_count,
        }


_DATASETS: tuple[SampleDatasetDefinition, ...] = (
    SampleDatasetDefinition(
        key="employee_pulse",
        dataset_id="demo_report_employee_pulse",
        label="Przykładowe odpowiedzi — puls pracowników",
        description="Syntetyczne odpowiedzi pracowników do testowania raportów HR, ryzyka odejść i jakości badania.",
    ),
    SampleDatasetDefinition(
        key="customer_experience",
        dataset_id="demo_report_customer_experience",
        label="Przykładowe odpowiedzi — doświadczenie klienta",
        description="Syntetyczne odpowiedzi klientów do testowania NPS, CSAT, obsługi reklamacji i ryzyka utraty klienta.",
    ),
    SampleDatasetDefinition(
        key="training_evaluation",
        dataset_id="demo_report_training_evaluation",
        label="Przykładowe odpowiedzi — ocena szkoleń",
        description="Syntetyczne odpowiedzi uczestników do testowania efektywności szkoleń i rekomendacji rozwojowych.",
    ),
)

_BLUEPRINTS: tuple[SampleReportBlueprint, ...] = (
    SampleReportBlueprint(
        key="employee_executive",
        name="Puls pracowników — raport zarządczy",
        category="HR / zarząd",
        description="Krótki raport dla zarządu: satysfakcja, eNPS, obciążenie, wsparcie przełożonego i różnice między działami.",
        dataset_key="employee_pulse",
        evaluator_key="executive",
        goal="Ocenić kondycję organizacji, wskazać obszary wymagające decyzji zarządczej i nadać priorytet działaniom HR.",
        theme="executive",
        test_focus=("kolorowe wykresy", "wnioski AI/lokalne", "profil zarządczy", "edycja tekstu"),
    ),
    SampleReportBlueprint(
        key="employee_retention",
        name="Ryzyko odejść i retencja — raport ostrzegawczy",
        category="HR / ryzyko",
        description="Raport skupiony na osobach o podwyższonym ryzyku odejścia, niskiej satysfakcji lub wysokim obciążeniu.",
        dataset_key="employee_pulse",
        evaluator_key="risk",
        goal="Zidentyfikować sygnały ryzyka odejść, odróżnić fakty od hipotez i zaproponować działania ograniczające ryzyko.",
        theme="operational",
        test_focus=("filtr zapisany we wzorcu", "Tree ↔ SQL", "kontrargumenty", "profil konserwatywny"),
    ),
    SampleReportBlueprint(
        key="employee_methodology",
        name="Badanie pracowników — raport metodologiczny",
        category="Metodologia",
        description="Techniczny raport o jakości próby, brakach danych, rozkładach i ograniczeniach interpretacyjnych.",
        dataset_key="employee_pulse",
        evaluator_key="research",
        goal="Ocenić jakość badania pracowników, wskazać ograniczenia i określić, które wnioski są dobrze podparte danymi.",
        theme="academic",
        test_focus=("jakość danych", "ograniczenia", "standard dowodów strict", "aneks techniczny"),
    ),
    SampleReportBlueprint(
        key="customer_executive",
        name="Doświadczenie klienta — NPS i CSAT",
        category="CX / produkt",
        description="Raport produktowo-zarządczy o satysfakcji, lojalności, wysiłku klienta i różnicach między kanałami.",
        dataset_key="customer_experience",
        evaluator_key="product",
        goal="Określić, które elementy doświadczenia klienta najsilniej wiążą się z oceną i lojalnością oraz ustalić priorytety produktu.",
        theme="executive",
        test_focus=("NPS/CSAT", "wykresy kanałów", "profil product ownera", "rekomendacje"),
    ),
    SampleReportBlueprint(
        key="customer_recovery",
        name="Reklamacje i odzyskiwanie klienta",
        category="CX / operacje",
        description="Raport operacyjny dla spraw nierozwiązanych przy pierwszym kontakcie lub z niską oceną klienta.",
        dataset_key="customer_experience",
        evaluator_key="risk",
        goal="Ocenić skuteczność obsługi problemów, wskazać kategorie reklamacji i kanały wymagające usprawnienia.",
        theme="operational",
        test_focus=("filtr problemowych przypadków", "czas obsługi", "ryzyka", "działania naprawcze"),
    ),
    SampleReportBlueprint(
        key="training_effectiveness",
        name="Efektywność szkoleń — raport L&D",
        category="Rozwój / szkolenia",
        description="Raport o przyroście wiedzy, użyteczności, ocenie trenera i gotowości zastosowania wiedzy.",
        dataset_key="training_evaluation",
        evaluator_key="learning",
        goal="Ocenić wartość programów szkoleniowych i wskazać, które formaty oraz tematy warto rozwijać lub poprawić.",
        theme="professional",
        test_focus=("przyrost wiedzy", "porównanie formatów", "rekomendacje rozwojowe", "profil L&D"),
    ),
    SampleReportBlueprint(
        key="training_followup",
        name="Szkolenia — plan działań po badaniu",
        category="Rozwój / działania",
        description="Raport dla uczestników deklarujących niski przyrost wiedzy, brak planu zastosowania lub niską rekomendację.",
        dataset_key="training_evaluation",
        evaluator_key="learning",
        goal="Wytypować obszary wymagające wsparcia po szkoleniu i zaplanować działania zwiększające transfer wiedzy do pracy.",
        theme="workshop",
        test_focus=("filtr wielowarunkowy", "grupy AND/OR", "plan działań", "pytania dalsze"),
    ),
    SampleReportBlueprint(
        key="employee_storytelling",
        name="Głos pracowników — raport narracyjny",
        category="HR / komunikacja",
        description="Ciepły raport narracyjny łączący najważniejsze wskaźniki z kontekstem, komentarzami i historią doświadczenia pracownika.",
        dataset_key="employee_pulse",
        evaluator_key="communications",
        goal="Opowiedzieć wyniki badania w sposób zrozumiały dla całej organizacji, bez utraty ograniczeń metodologicznych i skali zjawisk.",
        theme="storytelling",
        test_focus=("styl storytelling", "głos respondentów", "czytelny kontekst", "komunikacja wewnętrzna"),
    ),
    SampleReportBlueprint(
        key="employee_one_page",
        name="Puls pracowników — jednostronicowy brief",
        category="HR / szybka decyzja",
        description="Kompaktowy brief ograniczony do najważniejszych liczb, trzech wniosków, trzech ryzyk i trzech działań.",
        dataset_key="employee_pulse",
        evaluator_key="executive",
        goal="Dostarczyć kierownictwu jednostronicowe podsumowanie wymagające minimalnego czasu czytania.",
        theme="one_page",
        test_focus=("one-page", "krótka forma", "priorytety", "decyzje"),
    ),
    SampleReportBlueprint(
        key="customer_public",
        name="Doświadczenie klienta — raport dla szerokiego odbiorcy",
        category="CX / komunikacja publiczna",
        description="Raport w prostym języku, z większą typografią, widocznym kontrastem i objaśnieniem znaczenia wskaźników.",
        dataset_key="customer_experience",
        evaluator_key="communications",
        goal="Wyjaśnić wyniki klientom, pracownikom lub partnerom bez nadmiernego żargonu i bez ukrywania ograniczeń badania.",
        theme="public",
        test_focus=("dostępność", "prosty język", "wysoki kontrast", "odbiorca nietechniczny"),
    ),
    SampleReportBlueprint(
        key="customer_minimal",
        name="CX — minimalistyczne podsumowanie",
        category="CX / szybki odczyt",
        description="Spokojny, oszczędny raport z ograniczoną liczbą elementów dekoracyjnych i naciskiem na dane.",
        dataset_key="customer_experience",
        evaluator_key="product",
        goal="Przedstawić najważniejsze wyniki CX w krótkim i wizualnie neutralnym formacie.",
        theme="minimal",
        test_focus=("minimal", "krótki raport", "bez przeładowania", "czytelność"),
    ),
    SampleReportBlueprint(
        key="customer_operations",
        name="Obsługa klienta — operacyjny przegląd kanałów i SLA",
        category="CX / operacje",
        description="Gęsty raport do cyklicznego przeglądu kanałów, czasów obsługi, pierwszego kontaktu i kategorii reklamacji.",
        dataset_key="customer_experience",
        evaluator_key="operations",
        goal="Wskazać odchylenia operacyjne, kanały wymagające interwencji oraz konkretne działania na kolejny cykl przeglądu.",
        theme="operational",
        test_focus=("dashboard operacyjny", "SLA", "cykliczny przegląd", "działania właścicieli"),
    ),
    SampleReportBlueprint(
        key="training_workshop",
        name="Warsztat po szkoleniu — plan usprawnień",
        category="Rozwój / warsztat",
        description="Szablon do wspólnej sesji z trenerami i L&D: obserwacje, hipotezy, decyzje, właściciele i terminy.",
        dataset_key="training_evaluation",
        evaluator_key="facilitator",
        goal="Przeprowadzić warsztat prowadzący od danych do uzgodnionego planu działań i eksperymentów.",
        theme="workshop",
        test_focus=("warsztat", "action plan", "właściciele", "terminy i hipotezy"),
    ),
    SampleReportBlueprint(
        key="training_academic",
        name="Ewaluacja szkolenia — raport badawczy",
        category="Rozwój / badanie",
        description="Formalny raport z naciskiem na metodę, jakość pomiaru, ograniczenia i odróżnienie satysfakcji od efektu uczenia.",
        dataset_key="training_evaluation",
        evaluator_key="research",
        goal="Ocenić wiarygodność pomiaru efektów szkolenia i przygotować materiał do przeglądu metodologicznego.",
        theme="academic",
        test_focus=("styl akademicki", "metodologia", "ograniczenia", "aneks"),
    ),
    SampleReportBlueprint(
        key="clustering_segmentation",
        name="Klasteryzacja i segmentacja — raport analityczny",
        category="Analiza danych / klasteryzacja",
        description="Raport opisujący liczebność segmentów, cechy wyróżniające, jakość grupowania, ograniczenia i możliwe zastosowania.",
        dataset_key=None,
        evaluator_key="research",
        goal="Opisać klastry lub segmenty, ich liczebność i cechy wyróżniające, ocenić jakość grupowania, ryzyka interpretacji oraz praktyczne zastosowania bez przedstawiania klastrów jako ocen osób.",
        theme="technical",
        test_focus=("klasteryzacja", "profile grup", "jakość modelu", "ograniczenia interpretacji"),
    ),
    SampleReportBlueprint(
        key="matching_similarity",
        name="Podobieństwo i dopasowanie — raport rankingowy",
        category="Analiza danych / dopasowanie",
        description="Raport o rankingach podobieństwa, komplementarności, jakości dopasowania i ograniczeniach wyniku.",
        dataset_key=None,
        evaluator_key="research",
        goal="Wyjaśnić ranking podobieństwa lub komplementarności, wskazać najważniejsze cechy wspólne i uzupełniające, niepewność, progi oraz ryzyka nadinterpretacji.",
        theme="workshop",
        test_focus=("matching", "similar", "complementary", "mixed", "wyjaśnienia rankingu"),
    ),
    SampleReportBlueprint(
        key="survey_form_results",
        name="Wyniki ankiety lub formularza — raport pełny",
        category="Formularze / ankiety",
        description="Raport wyników formularza z opisem próby, jakości danych, rozkładów odpowiedzi, wykresów i rekomendacji.",
        dataset_key=None,
        evaluator_key="research",
        goal="Opisać strukturę odpowiedzi, rozkłady najważniejszych pól, jakość i kompletność danych, różnice między grupami, ograniczenia badania oraz rekomendowane dalsze działania.",
        theme="storytelling",
        test_focus=("formularz", "odpowiedzi", "jakość danych", "wykresy", "rekomendacje"),
    ),
    SampleReportBlueprint(
        key="universal_decision_brief",
        name="Uniwersalny jednostronicowy brief decyzyjny",
        category="Uniwersalny / decyzja",
        description="Wzorzec bez sztywnego kontraktu źródła, który można przypiąć do dowolnego datasetu i ograniczyć do kluczowych decyzji.",
        dataset_key=None,
        evaluator_key="executive",
        goal="Szybko podsumować dowolny zbiór danych w formie: sytuacja, dowody, ryzyka, decyzje i następny krok.",
        theme="one_page",
        test_focus=("dowolne źródło", "one-page", "szybka decyzja", "brak sztywnego kontraktu"),
    ),
    SampleReportBlueprint(
        key="universal_quality",
        name="Uniwersalny audyt jakości danych",
        category="Uniwersalny",
        description="Wzorzec bez kontraktu konkretnego źródła. Można go zastosować do dowolnego datasetu i rozbudować własnymi wykresami.",
        dataset_key=None,
        evaluator_key="data_steward",
        goal="Ocenić kompletność, spójność i przydatność danych przed dalszą analizą lub publikacją raportu.",
        theme="technical",
        test_focus=("dowolne źródło", "brak sztywnego kontraktu", "jakość danych", "własne sekcje"),
    ),
)


def sample_report_catalog() -> list[SampleReportBlueprint]:
    return list(_BLUEPRINTS)


def sample_dataset_catalog() -> list[SampleDatasetDefinition]:
    return list(_DATASETS)


def _owner_token(owner_id: str) -> str:
    normalized = safe_id(owner_id, fallback="default")
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:10]


def sample_template_id(key: str, owner_id: str) -> str:
    return f"{SAMPLE_TEMPLATE_PREFIX}{safe_id(key)}_{_owner_token(owner_id)}"


def sample_evaluator_id(key: str, owner_id: str) -> str:
    return f"{SAMPLE_EVALUATOR_PREFIX}{safe_id(key)}_{_owner_token(owner_id)}"


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _weighted_choice(rng: random.Random, values: list[str], weights: list[float]) -> str:
    return rng.choices(values, weights=weights, k=1)[0]


def _date(rng: random.Random, start: datetime, days: int) -> pd.Timestamp:
    return pd.Timestamp(start + timedelta(days=rng.randint(0, days)))


def _employee_frame() -> pd.DataFrame:
    rng = random.Random(260601)
    departments = ["Sprzedaż", "IT", "Operacje", "Finanse", "HR", "Obsługa klienta"]
    department_weights = [0.20, 0.18, 0.22, 0.12, 0.10, 0.18]
    regions = ["Północ", "Południe", "Centrum", "Zdalnie"]
    modes = ["Biuro", "Hybrydowo", "Zdalnie"]
    comments = {
        "positive": [
            "Dobra współpraca w zespole i jasne priorytety.",
            "Doceniam elastyczność i wsparcie przełożonego.",
            "Widzę możliwości rozwoju i chcę zostać w organizacji.",
        ],
        "neutral": [
            "Potrzebujemy lepszej komunikacji między działami.",
            "Zakres obowiązków jest jasny, ale procesy bywają zbyt wolne.",
            "Przydałoby się więcej informacji zwrotnej i szkoleń.",
        ],
        "negative": [
            "Obciążenie jest zbyt duże i brakuje zasobów.",
            "Nie widzę jasnej ścieżki rozwoju.",
            "Priorytety często się zmieniają, co utrudnia pracę.",
        ],
    }
    rows: list[dict[str, Any]] = []
    start = datetime(2026, 1, 5, tzinfo=UTC)
    for index in range(180):
        department = _weighted_choice(rng, departments, department_weights)
        region = _weighted_choice(rng, regions, [0.24, 0.22, 0.32, 0.22])
        work_mode = _weighted_choice(rng, modes, [0.30, 0.45, 0.25])
        tenure = round(_clamp(rng.gammavariate(2.0, 2.1), 0.1, 18.0), 1)
        age = int(_clamp(22 + tenure * 1.7 + rng.gauss(8.5, 6.5), 20, 64))
        manager = int(round(_clamp(rng.gauss(3.45 + (0.18 if department == "IT" else 0), 0.85), 1, 5)))
        workload = int(round(_clamp(rng.gauss(3.35 + (0.35 if department in {"Operacje", "Obsługa klienta"} else 0), 0.85), 1, 5)))
        development = int(round(_clamp(rng.gauss(3.25 + (0.25 if department in {"IT", "HR"} else 0), 0.9), 1, 5)))
        raw_satisfaction = 3.2 + 0.48 * (manager - 3) - 0.42 * (workload - 3) + 0.28 * (development - 3)
        satisfaction = int(round(_clamp(raw_satisfaction + rng.gauss(0, 0.72), 1, 5)))
        enps = int(round(_clamp((satisfaction - 1) * 2.35 + 0.45 * (manager - 3) + rng.gauss(0, 1.6), 0, 10)))
        if satisfaction <= 2 or (workload >= 5 and manager <= 3) or enps <= 3:
            turnover_risk = "Wysokie"
        elif satisfaction == 3 or workload >= 4 or enps <= 6:
            turnover_risk = "Średnie"
        else:
            turnover_risk = "Niskie"
        comment_group = "negative" if turnover_risk == "Wysokie" else "neutral" if turnover_risk == "Średnie" else "positive"
        comment = rng.choice(comments[comment_group]) if rng.random() > 0.30 else None
        submitted = _date(rng, start, 175)
        manager_value: float | None = manager if rng.random() > 0.035 else None
        rows.append(
            {
                "respondent_id": f"EMP-{index + 1:04d}",
                "department": department,
                "region": region,
                "work_mode": work_mode,
                "tenure_years": tenure,
                "age": age,
                "satisfaction_1_5": satisfaction,
                "manager_support_1_5": manager_value,
                "workload_1_5": workload,
                "development_1_5": development,
                "enps_0_10": enps,
                "turnover_risk": turnover_risk,
                "recommend_employer": bool(enps >= 7),
                "survey_wave": "2026-Q1" if submitted.month <= 3 else "2026-Q2",
                "submitted_at": submitted,
                "comment": comment,
            }
        )
    return pd.DataFrame(rows)


def _customer_frame() -> pd.DataFrame:
    rng = random.Random(260602)
    channels = ["Telefon", "E-mail", "Czat", "Punkt obsługi", "Aplikacja"]
    products = ["Pakiet Standard", "Pakiet Plus", "Pakiet Premium", "Usługa jednorazowa"]
    segments = ["Nowy klient", "Stały klient", "Klient biznesowy", "Klient premium"]
    complaint_categories = ["Brak reklamacji", "Czas obsługi", "Błąd rozliczenia", "Jakość produktu", "Komunikacja"]
    rows: list[dict[str, Any]] = []
    start = datetime(2026, 2, 1, tzinfo=UTC)
    for index in range(220):
        channel = _weighted_choice(rng, channels, [0.20, 0.19, 0.24, 0.14, 0.23])
        product = _weighted_choice(rng, products, [0.35, 0.30, 0.20, 0.15])
        segment = _weighted_choice(rng, segments, [0.27, 0.40, 0.20, 0.13])
        first_contact_probability = 0.83 - (0.12 if channel == "E-mail" else 0.0) - (0.08 if product == "Usługa jednorazowa" else 0.0)
        resolved_first = rng.random() < first_contact_probability
        resolution_minutes = int(round(_clamp(rng.lognormvariate(3.3 if resolved_first else 4.0, 0.55), 4, 360)))
        effort_raw = 2.1 + (0.9 if not resolved_first else 0) + max(0, resolution_minutes - 45) / 100 + rng.gauss(0, 0.65)
        effort = int(round(_clamp(effort_raw, 1, 5)))
        csat_raw = 5.0 - 0.62 * (effort - 1) - (0.55 if not resolved_first else 0) + rng.gauss(0, 0.72)
        csat = int(round(_clamp(csat_raw, 1, 5)))
        nps = int(round(_clamp((csat - 1) * 2.45 - 0.5 * (effort - 3) + rng.gauss(0, 1.55), 0, 10)))
        complaint = "Brak reklamacji"
        if csat <= 3 or not resolved_first:
            complaint = _weighted_choice(
                rng,
                complaint_categories[1:],
                [0.28, 0.22, 0.27, 0.23],
            )
        churn_risk = "Wysokie" if nps <= 3 or csat <= 2 else "Średnie" if nps <= 6 or csat == 3 else "Niskie"
        comment = None
        if rng.random() > 0.35:
            if churn_risk == "Wysokie":
                comment = rng.choice(
                    [
                        "Problem wymagał kilku kontaktów i trwał zbyt długo.",
                        "Nie otrzymałem jasnej informacji o dalszych krokach.",
                        "Sprawa została rozwiązana, ale doświadczenie było frustrujące.",
                    ]
                )
            elif churn_risk == "Niskie":
                comment = rng.choice(
                    [
                        "Szybka i konkretna pomoc.",
                        "Obsługa była uprzejma i rozwiązała sprawę od razu.",
                        "Aplikacja jest wygodna, a komunikaty są czytelne.",
                    ]
                )
            else:
                comment = "Ogólnie poprawnie, ale proces można uprościć."
        rows.append(
            {
                "response_id": f"CUST-{index + 1:04d}",
                "channel": channel,
                "product": product,
                "customer_segment": segment,
                "region": _weighted_choice(rng, ["Północ", "Południe", "Centrum", "Zachód"], [0.23, 0.22, 0.35, 0.20]),
                "journey_stage": _weighted_choice(rng, ["Zakup", "Onboarding", "Obsługa", "Reklamacja", "Odnowienie"], [0.20, 0.15, 0.31, 0.18, 0.16]),
                "csat_1_5": csat,
                "nps_0_10": nps,
                "effort_1_5": effort,
                "resolution_minutes": resolution_minutes,
                "resolved_first_contact": bool(resolved_first),
                "complaint_category": complaint,
                "churn_risk": churn_risk,
                "submitted_at": _date(rng, start, 150),
                "comment": comment,
            }
        )
    return pd.DataFrame(rows)


def _training_frame() -> pd.DataFrame:
    rng = random.Random(260603)
    trainings = ["Analiza danych", "Zarządzanie zespołem", "Cyberbezpieczeństwo", "Obsługa klienta", "Komunikacja"]
    formats = ["Stacjonarnie", "Online na żywo", "E-learning", "Hybrydowo"]
    departments = ["Sprzedaż", "IT", "Operacje", "Finanse", "HR", "Obsługa klienta"]
    trainers = ["Trener A", "Trener B", "Trener C", "Trener D"]
    rows: list[dict[str, Any]] = []
    start = datetime(2026, 3, 1, tzinfo=UTC)
    for index in range(150):
        training = _weighted_choice(rng, trainings, [0.21, 0.18, 0.20, 0.21, 0.20])
        training_format = _weighted_choice(rng, formats, [0.31, 0.30, 0.22, 0.17])
        before = int(round(_clamp(rng.gauss(2.45, 0.8), 1, 5)))
        format_effect = {"Stacjonarnie": 0.55, "Online na żywo": 0.40, "Hybrydowo": 0.48, "E-learning": 0.25}[training_format]
        gain = _clamp(rng.gauss(1.0 + format_effect, 0.65), 0, 3)
        after = int(round(_clamp(before + gain, 1, 5)))
        trainer_rating = int(round(_clamp(rng.gauss(4.25 if training_format != "E-learning" else 3.8, 0.65), 1, 5)))
        usefulness = int(round(_clamp(2.0 + 0.45 * after + 0.25 * trainer_rating + rng.gauss(0, 0.6), 1, 5)))
        exam = int(round(_clamp(42 + after * 10 + gain * 5 + rng.gauss(0, 8.5), 35, 100)))
        planned_application = "Tak" if usefulness >= 4 and after >= 3 else "Częściowo" if usefulness >= 3 else "Nie"
        pace = "Za szybkie" if rng.random() < 0.12 else "Za wolne" if rng.random() < 0.08 else "Odpowiednie"
        would_recommend = bool(usefulness >= 4 and trainer_rating >= 4)
        feedback = None
        if rng.random() > 0.33:
            if planned_application == "Tak":
                feedback = rng.choice(
                    [
                        "Materiały były praktyczne i łatwe do wykorzystania.",
                        "Dobre przykłady i dużo ćwiczeń.",
                        "Szkolenie odpowiadało na realne potrzeby zespołu.",
                    ]
                )
            else:
                feedback = rng.choice(
                    [
                        "Potrzebuję dodatkowych ćwiczeń i konsultacji.",
                        "Zakres był zbyt szeroki jak na dostępny czas.",
                        "Brakowało przykładów dopasowanych do mojej pracy.",
                    ]
                )
        rows.append(
            {
                "participant_id": f"TRN-{index + 1:04d}",
                "training_name": training,
                "format": training_format,
                "department": _weighted_choice(rng, departments, [0.18, 0.19, 0.22, 0.12, 0.11, 0.18]),
                "trainer": rng.choice(trainers),
                "knowledge_before_1_5": before,
                "knowledge_after_1_5": after,
                "knowledge_gain": after - before,
                "usefulness_1_5": usefulness,
                "trainer_rating_1_5": trainer_rating,
                "pace": pace,
                "would_recommend": would_recommend,
                "planned_application": planned_application,
                "exam_score": exam,
                "submitted_at": _date(rng, start, 120),
                "open_feedback": feedback,
            }
        )
    return pd.DataFrame(rows)


def sample_frames() -> dict[str, pd.DataFrame]:
    return {
        "employee_pulse": _employee_frame(),
        "customer_experience": _customer_frame(),
        "training_evaluation": _training_frame(),
    }


def _profile(
    *,
    key: str,
    owner_id: str,
    name: str,
    role: str,
    perspective: str,
    audience: str,
    decision: str,
    priorities: list[str],
    tone: str,
    evidence: str,
    risk: str,
    instructions: str,
) -> EvaluatorProfile:
    now = utc_now()
    return EvaluatorProfile(
        evaluator_id=sample_evaluator_id(key, owner_id),
        owner_id=owner_id,
        name=name,
        role=role,
        perspective=perspective,
        target_audience=audience,
        decision_context=decision,
        priorities=priorities,
        tone=tone,
        evidence_standard=evidence,
        risk_attitude=risk,
        require_counterarguments=True,
        require_confidence=True,
        minimum_evidence_points=3 if evidence == "strict" else 2,
        custom_instructions=instructions,
        created_at=now,
        updated_at=now,
    )


def sample_evaluator_profiles(owner_id: str) -> dict[str, EvaluatorProfile]:
    return {
        "executive": _profile(
            key="executive",
            owner_id=owner_id,
            name="Przykład — zarząd i dyrektor HR",
            role="Członek zarządu / dyrektor HR",
            perspective="Oceniaj znaczenie biznesowe, skalę problemu, różnice między jednostkami i wykonalność działań.",
            audience="Zarząd i liderzy funkcji",
            decision="Ustalenie priorytetów na kolejny kwartał",
            priorities=["ryzyka dla realizacji strategii", "retencja", "efektywność działań", "jasne priorytety"],
            tone="executive",
            evidence="balanced",
            risk="balanced",
            instructions="Zakończ raport krótką listą decyzji: teraz, w ciągu 30 dni oraz do dalszej weryfikacji.",
        ),
        "risk": _profile(
            key="risk",
            owner_id=owner_id,
            name="Przykład — audyt i zarządzanie ryzykiem",
            role="Komitet audytu / właściciel ryzyka",
            perspective="Szukaj sygnałów ostrzegawczych, wyjątków, niepewności oraz konsekwencji zaniechania.",
            audience="Komitet audytu, compliance i właściciele procesów",
            decision="Ocena ryzyka i wybór działań ograniczających ekspozycję",
            priorities=["wczesne ostrzeganie", "kontrole", "kontrargumenty", "mierzalne działania naprawcze"],
            tone="critical",
            evidence="strict",
            risk="conservative",
            instructions="Nie traktuj korelacji jako przyczynowości. Wskaż, jakie dodatkowe dane są konieczne przed decyzją wysokiego ryzyka.",
        ),
        "research": _profile(
            key="research",
            owner_id=owner_id,
            name="Przykład — badacz metodologiczny",
            role="Badacz / metodolog",
            perspective="Oceniaj jakość pomiaru, kompletność próby, możliwość uogólniania i alternatywne wyjaśnienia.",
            audience="Zespół badawczy i osoby zatwierdzające metodologię",
            decision="Ocena, czy dane wystarczają do publikacji i dalszych analiz",
            priorities=["jakość danych", "ograniczenia", "trafność pomiaru", "powtarzalność"],
            tone="technical",
            evidence="strict",
            risk="conservative",
            instructions="Wyraźnie oddziel obserwacje, hipotezy i wnioski. Podaj poziom pewności oraz ograniczenia każdej mocnej tezy.",
        ),
        "product": _profile(
            key="product",
            owner_id=owner_id,
            name="Przykład — product owner i CX",
            role="Product owner / lider doświadczenia klienta",
            perspective="Oceniaj wpływ na klienta, możliwą wartość produktu i priorytety usprawnień w ścieżce klienta.",
            audience="Zespół produktowy, CX i operacje",
            decision="Priorytety backlogu produktu i usprawnień obsługi",
            priorities=["satysfakcja", "wysiłek klienta", "retencja", "szybkie eksperymenty"],
            tone="supportive",
            evidence="balanced",
            risk="opportunity",
            instructions="Rekomendacje podziel na szybkie usprawnienia, eksperymenty i zmiany systemowe. Wskaż miernik sukcesu.",
        ),
        "learning": _profile(
            key="learning",
            owner_id=owner_id,
            name="Przykład — lider rozwoju i szkoleń",
            role="Lider L&D / właściciel programu szkoleniowego",
            perspective="Oceniaj przyrost wiedzy, praktyczność, transfer do pracy i zróżnicowanie rezultatów między formatami.",
            audience="HR, L&D, trenerzy i menedżerowie uczestników",
            decision="Kontynuacja, modyfikacja lub wycofanie programów szkoleniowych",
            priorities=["efektywność uczenia", "zastosowanie wiedzy", "jakość trenera", "koszt alternatywny"],
            tone="supportive",
            evidence="balanced",
            risk="balanced",
            instructions="Nie utożsamiaj wysokiej satysfakcji z przyrostem kompetencji. Wskaż potrzebę pomiaru zachowania po szkoleniu.",
        ),
        "communications": _profile(
            key="communications",
            owner_id=owner_id,
            name="Przykład — komunikacja i szeroki odbiorca",
            role="Lider komunikacji / redaktor raportu",
            perspective="Tłumacz wyniki prostym językiem, zachowując liczebności, niepewność i uczciwe ograniczenia.",
            audience="Pracownicy, klienci, mieszkańcy lub partnerzy bez przygotowania analitycznego",
            decision="Zrozumienie wyników i budowanie wspólnego obrazu sytuacji",
            priorities=["jasność", "dostępność", "kontekst", "brak nadinterpretacji"],
            tone="supportive",
            evidence="balanced",
            risk="balanced",
            instructions="Unikaj żargonu. Każdy wskaźnik krótko wyjaśnij i wskaż, czego nie można z niego wywnioskować.",
        ),
        "operations": _profile(
            key="operations",
            owner_id=owner_id,
            name="Przykład — właściciel operacyjny",
            role="Menedżer operacyjny / właściciel procesu",
            perspective="Oceniaj odchylenia, wolumeny, czasy, kanały, powtarzalność problemów i możliwość szybkiej interwencji.",
            audience="Kierownicy operacji, właściciele procesów i zespoły realizacyjne",
            decision="Wybór działań na następny cykl operacyjny",
            priorities=["SLA", "wolumen", "pierwszy kontakt", "właściciel działania", "termin"],
            tone="technical",
            evidence="balanced",
            risk="balanced",
            instructions="Każde działanie zapisz jako: problem, właściciel, termin, miernik i próg eskalacji.",
        ),
        "facilitator": _profile(
            key="facilitator",
            owner_id=owner_id,
            name="Przykład — moderator warsztatu",
            role="Facylitator / lider warsztatu",
            perspective="Oddziel obserwacje od hipotez, prowadź do decyzji grupowej i zapisuj nierozstrzygnięte pytania.",
            audience="Zespół warsztatowy, trenerzy, menedżerowie i właściciele działań",
            decision="Uzgodnienie planu eksperymentów i działań po sesji",
            priorities=["wspólne rozumienie", "hipotezy", "decyzje", "właściciele", "terminy"],
            tone="supportive",
            evidence="exploratory",
            risk="opportunity",
            instructions="Zakończ sekcjami: co wiemy, czego nie wiemy, co testujemy, kto odpowiada i kiedy wracamy do danych.",
        ),
        "data_steward": _profile(
            key="data_steward",
            owner_id=owner_id,
            name="Przykład — właściciel jakości danych",
            role="Data steward / właściciel danych",
            perspective="Oceniaj kompletność, spójność typów, unikalność, duplikaty, anomalie i gotowość danych do użycia.",
            audience="Właściciele danych, analitycy i administratorzy systemów",
            decision="Dopuszczenie datasetu do analizy lub publikacji",
            priorities=["kompletność", "spójność", "śledzenie pochodzenia", "ryzyko błędnej interpretacji"],
            tone="technical",
            evidence="strict",
            risk="conservative",
            instructions="Każdy problem jakościowy powiąż z możliwym wpływem na wnioski oraz konkretną regułą walidacyjną.",
        ),
    }


def _section_overrides(**instructions: str) -> list[ReportSection]:
    sections = [section.model_copy(deep=True) for section in ReportTemplate().sections]
    for section in sections:
        if section.key in instructions:
            section.instructions = instructions[section.key]
    return sections


def _chart(
    key: str,
    *,
    title: str,
    chart_type: ChartType | str,
    x: str | None = None,
    y: str | None = None,
    color: str | None = None,
    aggregation: str = "count",
    orientation: str = "v",
    top_n: int = 20,
    explanation: str = "",
) -> ChartSpec:
    return ChartSpec(
        chart_id=f"chart_demo_{safe_id(key)}",
        title=title,
        chart_type=chart_type,
        x=x,
        y=y,
        color=color,
        aggregation=aggregation,
        orientation=orientation,
        top_n=top_n,
        explanation=explanation,
    )


def _selection(sql: str, columns: Iterable[str]) -> dict[str, Any]:
    from .condition_tree import sql_to_tree, tree_to_natural, tree_to_select

    tree = sql_to_tree(sql, columns=columns)
    return {
        "format_version": 2,
        "condition_tree": tree,
        "tree": tree,
        "sql": tree_to_select(tree),
        "natural_language": tree_to_natural(tree),
    }


def _content(
    *,
    summary: str,
    methodology: str,
    interpretation: str,
    findings: list[str],
    risks: list[str],
    recommendations: list[str],
    questions: list[str],
    custom_blocks: list[ReportTextBlock] | None = None,
) -> ReportTextContent:
    return ReportTextContent(
        executive_summary=summary,
        methodology=methodology,
        data_quality="Przed interpretacją oceń kompletność, duplikaty, rozkłady oraz pola o małej liczbie odpowiedzi.",
        key_metrics="Najważniejsze wskaźniki powinny być opisane wraz z liczebnością próby i, gdy to możliwe, porównaniem między grupami.",
        visualizations="Wykresy są punktem wyjścia do interpretacji; nie zastępują oceny jakości danych ani kontekstu badania.",
        interpretation=interpretation,
        evaluator_assessment="Oceń wyniki zgodnie z aktywnym profilem oceniającego i jasno wskaż standard dowodów.",
        findings=findings,
        evidence=["Każdy wniosek powinien wskazywać miernik, liczebność lub porównywaną grupę."],
        risks=risks,
        recommendations=recommendations,
        caveats=["Dane są syntetyczne i służą wyłącznie do testowania funkcji aplikacji."],
        follow_up_questions=questions,
        footer=f"Przykładowy wzorzec raportu — pakiet {SAMPLE_PACK_VERSION}. Wszystkie teksty można edytować.",
        custom_blocks=list(custom_blocks or []),
    )


def _template_components(
    blueprint: SampleReportBlueprint,
    frame: pd.DataFrame | None,
) -> tuple[list[ChartSpec], dict[str, Any], ReportTextContent, list[ReportSection], str, bool]:
    key = blueprint.key
    selection: dict[str, Any] = {}
    raw_table = False
    if key == "employee_executive":
        charts = [
            _chart(
                "emp_sat_department",
                title="Średnia satysfakcja według działu",
                chart_type=ChartType.BAR,
                x="department",
                y="satisfaction_1_5",
                aggregation="mean",
                explanation="Porównanie średniej satysfakcji pomaga wskazać obszary wymagające dalszej diagnozy.",
            ),
            _chart(
                "emp_risk",
                title="Struktura ryzyka odejścia",
                chart_type=ChartType.HORIZONTAL_BAR,
                x="turnover_risk",
                aggregation="count",
                orientation="h",
                explanation="Liczebność kategorii ryzyka nie przesądza o przyczynach odejść.",
            ),
            _chart(
                "emp_manager_sat",
                title="Wsparcie przełożonego a satysfakcja",
                chart_type=ChartType.SCATTER,
                x="manager_support_1_5",
                y="satisfaction_1_5",
                color="work_mode",
                aggregation="none",
                explanation="Wykres pokazuje współwystępowanie ocen; nie dowodzi zależności przyczynowej.",
            ),
            _chart(
                "emp_enps",
                title="Rozkład eNPS pracowników",
                chart_type=ChartType.HISTOGRAM,
                x="enps_0_10",
                aggregation="none",
            ),
        ]
        text = _content(
            summary="Podsumuj kondycję organizacji w języku decyzyjnym: co działa, gdzie widać ryzyko i które działania mają najwyższy priorytet.",
            methodology="Raport wykorzystuje syntetyczne odpowiedzi pracowników. Porównania działów należy interpretować z uwzględnieniem liczebności grup.",
            interpretation="Przeanalizuj wspólnie satysfakcję, obciążenie, wsparcie przełożonego, możliwości rozwoju i eNPS.",
            findings=["Wskaż maksymalnie pięć wniosków o największym znaczeniu dla decyzji zarządczych."],
            risks=["Nie wyciągaj wniosków o przyczynowości wyłącznie na podstawie różnic lub korelacji."],
            recommendations=["Nadaj każdej rekomendacji właściciela, termin i miernik rezultatu."],
            questions=["Które działy wymagają pogłębionych wywiadów?", "Jak wyniki zmieniają się między falami badania?"],
            custom_blocks=[
                ReportTextBlock(
                    block_id="block_demo_decisions",
                    title="Decyzje oczekiwane od zarządu",
                    content="Uzupełnij po dyskusji: decyzja, właściciel, termin, miernik i warunki ponownej oceny.",
                    style="callout",
                    order=105,
                )
            ],
        )
        sections = _section_overrides(
            executive_summary="Maksymalnie 8–10 zdań, z trzema priorytetami decyzyjnymi.",
            recommendations="Podziel działania na: natychmiastowe, 30 dni i kolejne badanie.",
        )
    elif key == "employee_retention":
        assert frame is not None
        selection = _selection(
            "WHERE turnover_risk IN ('Wysokie', 'Średnie') OR satisfaction_1_5 <= 2 OR workload_1_5 >= 5",
            frame.columns,
        )
        charts = [
            _chart(
                "retention_department",
                title="Przypadki ryzyka według działu",
                chart_type=ChartType.BAR,
                x="department",
                aggregation="count",
                explanation="Liczebność sygnałów ryzyka według działu w zakresie zapisanym we wzorcu.",
            ),
            _chart(
                "retention_workload",
                title="Obciążenie w grupie ryzyka",
                chart_type=ChartType.BOX,
                x="turnover_risk",
                y="workload_1_5",
                color="turnover_risk",
                aggregation="none",
            ),
            _chart(
                "retention_support",
                title="Wsparcie przełożonego a eNPS w grupie ryzyka",
                chart_type=ChartType.SCATTER,
                x="manager_support_1_5",
                y="enps_0_10",
                color="department",
                aggregation="none",
            ),
        ]
        text = _content(
            summary="Skoncentruj się na skali ekspozycji, segmentach podwyższonego ryzyka i konsekwencjach braku działania.",
            methodology="Zakres raportu jest ograniczony zapisanym filtrem ryzyka. To narzędzie przesiewowe, a nie model predykcyjny odejść.",
            interpretation="Sprawdź, czy ryzyko kumuluje się w konkretnych działach, trybach pracy lub poziomach stażu.",
            findings=["Oddziel sygnały ostrzegawcze od potwierdzonych przyczyn."],
            risks=["Etykieta ryzyka jest syntetycznym wskaźnikiem operacyjnym i nie powinna służyć do decyzji personalnych wobec jednostek."],
            recommendations=["Zaproponuj działania na poziomie procesu i zespołu, nie wobec pojedynczych respondentów."],
            questions=["Jakie dane o faktycznych odejściach są dostępne?", "Czy ryzyko utrzymuje się w kolejnej fali?"],
        )
        sections = _section_overrides(
            risks="Wymień ryzyka błędnej klasyfikacji i ryzyka etyczne.",
            evaluator_assessment="Oceń, czy dowody wystarczają do interwencji i jak ograniczyć ryzyko działania na zbyt słabych przesłankach.",
        )
    elif key == "employee_methodology":
        charts = [
            _chart(
                "method_missing",
                title="Korelacje zmiennych liczbowych",
                chart_type=ChartType.HEATMAP,
                aggregation="none",
                explanation="Macierz korelacji służy do eksploracji współzmienności, nie do dowodzenia przyczyn.",
            ),
            _chart(
                "method_age",
                title="Rozkład wieku respondentów",
                chart_type=ChartType.HISTOGRAM,
                x="age",
                aggregation="none",
            ),
            _chart(
                "method_tenure",
                title="Rozkład stażu pracy",
                chart_type=ChartType.HISTOGRAM,
                x="tenure_years",
                aggregation="none",
            ),
        ]
        text = _content(
            summary="Oceń, czy dane są wystarczająco kompletne i zróżnicowane, aby wspierać deklarowane wnioski.",
            methodology="Opisz zakres danych, sposób ich syntetycznego utworzenia oraz konsekwencje braków i nierównych liczebności grup.",
            interpretation="Przedstaw obserwacje o jakości danych, rozkładach i potencjalnych źródłach błędu pomiaru.",
            findings=["Wnioski metodologiczne powinny być testowalne i powiązane z konkretnymi wskaźnikami jakości."],
            risks=["Małe podgrupy mogą prowadzić do niestabilnych porównań.", "Brak odpowiedzi może nie być losowy."],
            recommendations=["Zaproponuj reguły walidacji, minimalne liczebności i plan kolejnego pomiaru."],
            questions=["Czy próba odpowiada strukturze populacji?", "Czy pytania były rozumiane jednakowo przez wszystkie grupy?"],
        )
        sections = _section_overrides(
            data_quality="Podaj kompletność, duplikaty, nietypowe wartości i potencjalne błędy kodowania.",
            appendix="Włącz słownik pól i techniczne parametry analizy.",
        )
        for section in sections:
            if section.key == "appendix":
                section.enabled = True
        raw_table = True
    elif key == "customer_executive":
        charts = [
            _chart(
                "cx_csat_channel",
                title="Średni CSAT według kanału",
                chart_type=ChartType.BAR,
                x="channel",
                y="csat_1_5",
                aggregation="mean",
            ),
            _chart(
                "cx_nps",
                title="Rozkład NPS klientów",
                chart_type=ChartType.HISTOGRAM,
                x="nps_0_10",
                aggregation="none",
            ),
            _chart(
                "cx_effort",
                title="Wysiłek klienta a satysfakcja",
                chart_type=ChartType.SCATTER,
                x="effort_1_5",
                y="csat_1_5",
                color="channel",
                aggregation="none",
            ),
            _chart(
                "cx_complaints",
                title="Kategorie reklamacji",
                chart_type=ChartType.PIE,
                x="complaint_category",
                aggregation="count",
            ),
        ]
        text = _content(
            summary="Podsumuj doświadczenie klienta, wskazując największe tarcia oraz segmenty i kanały o największym potencjale poprawy.",
            methodology="Raport wykorzystuje syntetyczne odpowiedzi klientów. Wyniki należy interpretować jako przykład procesu analitycznego.",
            interpretation="Połącz CSAT, NPS, wysiłek klienta, czas rozwiązania i skuteczność pierwszego kontaktu.",
            findings=["Wskaż kluczowe momenty ścieżki klienta, a nie tylko ogólne średnie."],
            risks=["Oceny klientów mogą zależeć od typu zgłaszanej sprawy i doboru kanału."],
            recommendations=["Dla każdej propozycji podaj spodziewany wpływ, trudność i miernik eksperymentu."],
            questions=["Które problemy generują ponowne kontakty?", "Czy zmiany poprawiają wynik także w kolejnych miesiącach?"],
        )
        sections = _section_overrides(
            executive_summary="Zacznij od trzech najważniejszych tarć w doświadczeniu klienta.",
            recommendations="Podziel działania na szybkie poprawki, eksperymenty i zmiany systemowe.",
        )
    elif key == "customer_recovery":
        assert frame is not None
        selection = _selection(
            "WHERE resolved_first_contact = FALSE OR csat_1_5 <= 2 OR churn_risk = 'Wysokie'",
            frame.columns,
        )
        charts = [
            _chart(
                "recovery_category",
                title="Problemy wymagające odzyskania klienta",
                chart_type=ChartType.HORIZONTAL_BAR,
                x="complaint_category",
                aggregation="count",
                orientation="h",
            ),
            _chart(
                "recovery_time_channel",
                title="Średni czas rozwiązania według kanału",
                chart_type=ChartType.BAR,
                x="channel",
                y="resolution_minutes",
                aggregation="mean",
            ),
            _chart(
                "recovery_csat_time",
                title="Czas rozwiązania a CSAT",
                chart_type=ChartType.SCATTER,
                x="resolution_minutes",
                y="csat_1_5",
                color="complaint_category",
                aggregation="none",
            ),
        ]
        text = _content(
            summary="Opisz skalę trudnych przypadków, dominujące kategorie i kanały oraz możliwe konsekwencje dla utrzymania klienta.",
            methodology="Zakres raportu obejmuje przypadki spełniające zapisany filtr odzyskiwania klienta.",
            interpretation="Sprawdź relację między czasem rozwiązania, pierwszym kontaktem, wysiłkiem klienta i oceną.",
            findings=["Wskaż procesy, w których problemy są powtarzalne lub kumulują się w jednym kanale."],
            risks=["Niska ocena może wynikać z samej złożoności problemu, a nie wyłącznie z jakości obsługi."],
            recommendations=["Zaproponuj reguły eskalacji i działania zapobiegające ponownym kontaktom."],
            questions=["Jak często klient kontaktował się ponownie?", "Czy rekompensata zmieniła dalsze zachowanie klienta?"],
        )
        sections = _section_overrides(
            risks="Uwzględnij alternatywne wyjaśnienia i ryzyko selekcji przypadków.",
            recommendations="Każdą rekomendację połącz z właścicielem procesu i SLA.",
        )
    elif key == "training_effectiveness":
        charts = [
            _chart(
                "training_gain",
                title="Średni przyrost wiedzy według szkolenia",
                chart_type=ChartType.BAR,
                x="training_name",
                y="knowledge_gain",
                aggregation="mean",
            ),
            _chart(
                "training_usefulness",
                title="Użyteczność według formatu",
                chart_type=ChartType.BAR,
                x="format",
                y="usefulness_1_5",
                aggregation="mean",
            ),
            _chart(
                "training_before_after",
                title="Wiedza przed i po szkoleniu",
                chart_type=ChartType.SCATTER,
                x="knowledge_before_1_5",
                y="knowledge_after_1_5",
                color="format",
                aggregation="none",
            ),
            _chart(
                "training_exam",
                title="Rozkład wyniku testu",
                chart_type=ChartType.HISTOGRAM,
                x="exam_score",
                aggregation="none",
            ),
        ]
        text = _content(
            summary="Oceń, które szkolenia i formaty dają najlepszy przyrost wiedzy i najwyższą deklarowaną użyteczność.",
            methodology="Wyniki łączą samoocenę, deklaracje zastosowania i syntetyczny wynik testu. Każdy z tych mierników ma inne ograniczenia.",
            interpretation="Nie utożsamiaj satysfakcji z efektywnością. Porównuj przyrost wiedzy, test, użyteczność i plan zastosowania.",
            findings=["Wskaż programy o spójnym wyniku w kilku miernikach."],
            risks=["Deklaracja zastosowania wiedzy nie jest dowodem rzeczywistej zmiany zachowania."],
            recommendations=["Zaproponuj pomiar po 30–90 dniach oraz wsparcie menedżera po szkoleniu."],
            questions=["Czy uczestnicy zastosowali wiedzę w pracy?", "Jakie wyniki osiągają osoby nieuczestniczące w szkoleniu?"],
        )
        sections = _section_overrides(
            key_metrics="Pokaż przyrost wiedzy, wynik testu, użyteczność i rekomendację programu.",
            follow_up_questions="Pytania powinny wspierać pomiar transferu do pracy.",
        )
    elif key == "training_followup":
        assert frame is not None
        selection = _selection(
            "WHERE knowledge_gain <= 1 OR planned_application = 'Nie' OR would_recommend = FALSE",
            frame.columns,
        )
        charts = [
            _chart(
                "followup_training",
                title="Przypadki wymagające wsparcia według szkolenia",
                chart_type=ChartType.BAR,
                x="training_name",
                aggregation="count",
            ),
            _chart(
                "followup_format",
                title="Przyrost wiedzy według formatu w grupie wsparcia",
                chart_type=ChartType.BOX,
                x="format",
                y="knowledge_gain",
                color="format",
                aggregation="none",
            ),
            _chart(
                "followup_pace",
                title="Ocena tempa szkolenia",
                chart_type=ChartType.PIE,
                x="pace",
                aggregation="count",
            ),
        ]
        text = _content(
            summary="Skoncentruj się na uczestnikach i programach wymagających wsparcia po szkoleniu.",
            methodology="Zakres jest ograniczony filtrem niskiego przyrostu, braku planu zastosowania lub braku rekomendacji.",
            interpretation="Szukaj różnic między tematami, formatami, trenerami i działami, ale uwzględnij liczebności grup.",
            findings=["Wskaż możliwe bariery transferu wiedzy i elementy programu wymagające korekty."],
            risks=["Niski przyrost może wynikać z wysokiego poziomu wiedzy wejściowej."],
            recommendations=["Zaproponuj konsultacje, zadania wdrożeniowe, materiały uzupełniające i wsparcie menedżera."],
            questions=["Czy uczestnik miał możliwość zastosowania wiedzy?", "Czy zakres szkolenia odpowiadał jego roli?"],
        )
        sections = _section_overrides(
            recommendations="Utwórz konkretny plan działań po szkoleniu z terminami i właścicielami.",
            risks="Uwzględnij efekt wysokiej wiedzy początkowej i dobór uczestników.",
        )
    elif key == "employee_storytelling":
        charts = [
            _chart(
                "story_sat_department",
                title="Jak różni się doświadczenie pracownika między działami",
                chart_type=ChartType.BAR,
                x="department",
                y="satisfaction_1_5",
                aggregation="mean",
                explanation="Różnice między działami są punktem wyjścia do rozmowy, nie oceną pojedynczych zespołów.",
            ),
            _chart(
                "story_work_mode",
                title="Jak pracujemy",
                chart_type=ChartType.PIE,
                x="work_mode",
                aggregation="count",
            ),
            _chart(
                "story_enps",
                title="Gotowość polecenia organizacji",
                chart_type=ChartType.HISTOGRAM,
                x="enps_0_10",
                aggregation="none",
            ),
        ]
        text = _content(
            summary="Rozpocznij od krótkiej opowieści o tym, czego pracownicy doświadczają na co dzień, a następnie pokaż skalę i zróżnicowanie wyników.",
            methodology="Wyjaśnij prostym językiem, kto odpowiedział, jaki jest zakres danych i dlaczego wyników nie należy utożsamiać z pełnym obrazem całej organizacji.",
            interpretation="Połącz liczby z kontekstem: gdzie widać mocne strony, gdzie napięcie i jakie pytania warto zadać pracownikom bez formułowania zbyt mocnych tez.",
            findings=["Każdy wniosek sformułuj jako obserwację popartą liczbą oraz krótkie wyjaśnienie, co może oznaczać dla pracowników."],
            risks=["Komentarze i niskie oceny nie powinny służyć do identyfikowania pojedynczych osób ani zespołów o małej liczebności."],
            recommendations=["Zaproponuj działania komunikacyjne oraz działania badawcze, które pozwolą sprawdzić hipotezy w dialogu z pracownikami."],
            questions=["Jak pracownicy opisują przyczyny swoich ocen?", "Które doświadczenia są wspólne, a które lokalne dla określonych zespołów?"],
            custom_blocks=[
                ReportTextBlock(
                    block_id="block_demo_employee_voice",
                    title="Głos respondenta",
                    content="Wstaw zweryfikowany, zanonimizowany cytat lub krótką syntezę komentarzy. Nie publikuj wypowiedzi umożliwiających identyfikację osoby.",
                    style="quote",
                    order=55,
                )
            ],
        )
        sections = _section_overrides(
            executive_summary="Napisz jako krótkie otwarcie narracyjne, a nie listę technicznych wskaźników.",
            findings="Połącz każdy wniosek z ludzkim znaczeniem i skalą zjawiska.",
        )
    elif key == "employee_one_page":
        charts = [
            _chart(
                "brief_sat",
                title="Satysfakcja według działu",
                chart_type=ChartType.BAR,
                x="department",
                y="satisfaction_1_5",
                aggregation="mean",
                top_n=10,
            ),
            _chart(
                "brief_risk",
                title="Ryzyko odejścia",
                chart_type=ChartType.HORIZONTAL_BAR,
                x="turnover_risk",
                aggregation="count",
                orientation="h",
            ),
        ]
        text = _content(
            summary="W maksymalnie sześciu zdaniach opisz stan, najważniejszy sygnał pozytywny, najważniejsze ryzyko i decyzję oczekiwaną od odbiorcy.",
            methodology="Jedno zdanie o liczbie odpowiedzi, zakresie i najważniejszym ograniczeniu.",
            interpretation="Ogranicz interpretację do dwóch krótkich akapitów i unikaj powtarzania tabel.",
            findings=["Trzy najważniejsze wnioski, każdy w jednym zdaniu."],
            risks=["Trzy najważniejsze ryzyka lub zastrzeżenia."],
            recommendations=["Trzy działania: teraz, w ciągu 30 dni i do sprawdzenia w kolejnej fali."],
            questions=["Jaka jedna decyzja jest potrzebna po przeczytaniu briefu?"],
        )
        sections = _section_overrides()
        enabled = {"executive_summary", "data_quality", "visualizations", "findings", "risks", "recommendations"}
        for section in sections:
            section.enabled = section.key in enabled
        raw_table = False
    elif key == "customer_public":
        charts = [
            _chart(
                "public_csat",
                title="Jak klienci oceniają obsługę",
                chart_type=ChartType.HISTOGRAM,
                x="csat_1_5",
                aggregation="none",
            ),
            _chart(
                "public_channel",
                title="Średnia ocena według kanału kontaktu",
                chart_type=ChartType.BAR,
                x="channel",
                y="csat_1_5",
                aggregation="mean",
            ),
            _chart(
                "public_first_contact",
                title="Czy sprawa została rozwiązana przy pierwszym kontakcie",
                chart_type=ChartType.PIE,
                x="resolved_first_contact",
                aggregation="count",
            ),
        ]
        text = _content(
            summary="Wyjaśnij najważniejsze wyniki prostymi słowami. Zacznij od tego, co działa, następnie wskaż problem i działania podejmowane w odpowiedzi.",
            methodology="Napisz, ile odpowiedzi przeanalizowano, kiedy je zebrano i że wyniki opisują respondentów badania, a nie automatycznie wszystkich klientów.",
            interpretation="Wyjaśnij znaczenie CSAT, NPS i pierwszego kontaktu bez skrótów lub podaj ich rozwinięcie przy pierwszym użyciu.",
            findings=["Używaj krótkich zdań i podawaj liczby bez zbędnego żargonu."],
            risks=["Nie ukrywaj braków danych, małych grup ani zmian metodologii między pomiarami."],
            recommendations=["Opisz, co organizacja zrobi, kto odpowiada i kiedy odbiorcy mogą oczekiwać aktualizacji."],
            questions=["Które wyniki wymagają prostego objaśnienia dla odbiorcy?", "Jak można udostępnić postęp działań po publikacji?"],
        )
        sections = _section_overrides(
            methodology="Użyj prostego języka i wyjaśnij ograniczenia bez terminologii statystycznej.",
            recommendations="Każde działanie opisz jako konkretne zobowiązanie komunikacyjne.",
        )
    elif key == "customer_minimal":
        charts = [
            _chart(
                "minimal_channel",
                title="CSAT według kanału",
                chart_type=ChartType.BAR,
                x="channel",
                y="csat_1_5",
                aggregation="mean",
            ),
            _chart(
                "minimal_nps",
                title="Rozkład NPS",
                chart_type=ChartType.HISTOGRAM,
                x="nps_0_10",
                aggregation="none",
            ),
        ]
        text = _content(
            summary="Podaj najważniejszą obserwację, jej skalę i bezpośrednią konsekwencję dla zespołu produktu.",
            methodology="Krótko: zakres, liczba rekordów i zastosowany filtr.",
            interpretation="Nie powtarzaj wszystkich metryk. Skup się na dwóch lub trzech różnicach mających znaczenie praktyczne.",
            findings=["Maksymalnie trzy krótkie wnioski."],
            risks=["Maksymalnie dwa zastrzeżenia."],
            recommendations=["Maksymalnie trzy działania z miernikiem sukcesu."],
            questions=["Która hipoteza powinna zostać sprawdzona jako pierwsza?"],
        )
        sections = _section_overrides()
        disabled = {"key_metrics", "evaluator_assessment", "appendix"}
        for section in sections:
            section.enabled = section.key not in disabled
    elif key == "customer_operations":
        charts = [
            _chart(
                "ops_volume",
                title="Wolumen odpowiedzi według kanału",
                chart_type=ChartType.BAR,
                x="channel",
                aggregation="count",
            ),
            _chart(
                "ops_resolution",
                title="Średni czas rozwiązania według kanału",
                chart_type=ChartType.BAR,
                x="channel",
                y="resolution_minutes",
                aggregation="mean",
            ),
            _chart(
                "ops_first_contact",
                title="Rozwiązanie przy pierwszym kontakcie",
                chart_type=ChartType.HORIZONTAL_BAR,
                x="resolved_first_contact",
                aggregation="count",
                orientation="h",
            ),
            _chart(
                "ops_complaints",
                title="Kategorie problemów",
                chart_type=ChartType.HORIZONTAL_BAR,
                x="complaint_category",
                aggregation="count",
                orientation="h",
            ),
        ]
        text = _content(
            summary="Podsumuj wolumen, odchylenia czasu, pierwszy kontakt i kanały wymagające natychmiastowej interwencji.",
            methodology="Określ okres, jednostkę obserwacji i sposób liczenia czasu rozwiązania. Wskaż, czy dane obejmują wszystkie kanały.",
            interpretation="Porównaj kanały i kategorie problemów, ale unikaj ocen bez uwzględnienia wolumenu oraz złożoności spraw.",
            findings=["Wskaż odchylenia, które przekraczają ustalony próg lub powtarzają się w kolejnych cyklach."],
            risks=["Niższy wynik kanału może wynikać z obsługi bardziej złożonych spraw."],
            recommendations=["Każde działanie opisz jako: problem, właściciel, termin, miernik i próg eskalacji."],
            questions=["Jaki jest uzgodniony próg SLA?", "Które kategorie spraw powinny mieć osobne ścieżki obsługi?"],
            custom_blocks=[
                ReportTextBlock(
                    block_id="block_demo_ops_actions",
                    title="Rejestr działań operacyjnych",
                    content="Problem | właściciel | termin | miernik | próg eskalacji | status. Uzupełnij po spotkaniu operacyjnym.",
                    style="callout",
                    order=105,
                )
            ],
        )
        sections = _section_overrides(
            key_metrics="Utrzymuj tylko wskaźniki używane w cyklicznym przeglądzie operacyjnym.",
            recommendations="Wymagaj właściciela, terminu, miernika i progu eskalacji.",
        )
        raw_table = True
    elif key == "training_workshop":
        charts = [
            _chart(
                "workshop_gain",
                title="Przyrost wiedzy według programu",
                chart_type=ChartType.BAR,
                x="training_name",
                y="knowledge_gain",
                aggregation="mean",
            ),
            _chart(
                "workshop_format",
                title="Użyteczność według formatu",
                chart_type=ChartType.BAR,
                x="format",
                y="usefulness_1_5",
                aggregation="mean",
            ),
            _chart(
                "workshop_application",
                title="Plan zastosowania wiedzy",
                chart_type=ChartType.PIE,
                x="planned_application",
                aggregation="count",
            ),
        ]
        text = _content(
            summary="Przedstaw fakty potrzebne do warsztatu: co działa, gdzie wynik jest słabszy i jakie różnice wymagają wyjaśnienia.",
            methodology="Przypomnij uczestnikom, które wyniki są obserwacją, a które interpretacją lub hipotezą.",
            interpretation="Sformułuj 3–5 hipotez do dyskusji, każdą wraz z dowodem wspierającym i możliwym kontrargumentem.",
            findings=["Podziel wnioski na: co wiemy, czego nie wiemy i co wymaga sprawdzenia."],
            risks=["Warsztat nie powinien zamieniać korelacji lub opinii w pewne przyczyny."],
            recommendations=["Zapisz eksperyment, właściciela, termin, spodziewany sygnał sukcesu i datę przeglądu."],
            questions=["Która hipoteza ma największe znaczenie i najłatwiej ją sprawdzić?", "Jakie działanie można przetestować w małej skali?"],
            custom_blocks=[
                ReportTextBlock(
                    block_id="block_demo_workshop_agenda",
                    title="Agenda warsztatu",
                    content=(
                        "1. Fakty z danych.\n"
                        "2. Hipotezy i kontrargumenty.\n"
                        "3. Wybór priorytetów.\n"
                        "4. Eksperymenty i właściciele.\n"
                        "5. Termin przeglądu wyników."
                    ),
                    style="callout",
                    order=15,
                ),
                ReportTextBlock(
                    block_id="block_demo_workshop_actions",
                    title="Uzgodniony plan działań",
                    content="Działanie | hipoteza | właściciel | termin | miernik | decyzja po teście.",
                    style="warning",
                    order=105,
                ),
            ],
        )
        sections = _section_overrides(
            evaluator_assessment="Użyj profilu moderatora i oddziel fakty, hipotezy oraz decyzje grupy.",
            recommendations="Rekomendacje zamień na eksperymenty lub działania z właścicielem i datą przeglądu.",
        )
    elif key == "training_academic":
        charts = [
            _chart(
                "academic_before_after",
                title="Wiedza przed i po szkoleniu",
                chart_type=ChartType.SCATTER,
                x="knowledge_before_1_5",
                y="knowledge_after_1_5",
                color="format",
                aggregation="none",
            ),
            _chart(
                "academic_gain",
                title="Rozkład przyrostu wiedzy",
                chart_type=ChartType.HISTOGRAM,
                x="knowledge_gain",
                aggregation="none",
            ),
            _chart(
                "academic_exam",
                title="Wynik testu według formatu",
                chart_type=ChartType.BOX,
                x="format",
                y="exam_score",
                color="format",
                aggregation="none",
            ),
        ]
        text = _content(
            summary="Przedstaw syntetyczną ocenę jakości pomiaru, głównych wyników i stopnia, w jakim dane wspierają tezy o efektywności szkolenia.",
            methodology="Opisz konstrukcję wskaźników, brak grupy kontrolnej, samoopisowy charakter części zmiennych oraz ograniczenia porównywania formatów.",
            interpretation="Oddziel wynik opisowy od wniosków o efekcie. Wskaż alternatywne wyjaśnienia i potrzebę pomiaru zachowania po szkoleniu.",
            findings=["Każdy wniosek powiąż z miernikiem, liczebnością i poziomem pewności."],
            risks=["Bez grupy kontrolnej i randomizacji nie można przypisać zaobserwowanej zmiany wyłącznie szkoleniu."],
            recommendations=["Zaproponuj projekt kolejnego pomiaru, reguły jakości i minimalne liczebności porównań."],
            questions=["Jak mierzyć zachowanie 30–90 dni po szkoleniu?", "Czy grupy formatów różnią się poziomem wejściowym?"],
        )
        sections = _section_overrides(
            methodology="Rozbuduj opis projektu badania, wskaźników, braków i ograniczeń identyfikacji efektu.",
            risks="Przedstaw zagrożenia trafności, alternatywne wyjaśnienia i zakres uogólnienia.",
            appendix="Dołącz słownik zmiennych, konfigurację filtra, profil jakości i informacje o reprodukowalności.",
        )
        for section in sections:
            if section.key == "appendix":
                section.enabled = True
        raw_table = True
    elif key == "universal_decision_brief":
        charts = []
        text = _content(
            summary="W sześciu zdaniach opisz sytuację, najważniejsze dowody, ryzyko, decyzję i następny krok.",
            methodology="Podaj liczbę rekordów, źródło, zakres oraz najważniejsze ograniczenie.",
            interpretation="Ogranicz się do obserwacji mających bezpośrednie znaczenie dla decyzji.",
            findings=["Trzy najważniejsze wnioski."],
            risks=["Dwa najważniejsze ryzyka lub zastrzeżenia."],
            recommendations=["Trzy działania: natychmiast, następny cykl i dodatkowa analiza."],
            questions=["Jaką decyzję ma umożliwić ten raport?"],
            custom_blocks=[
                ReportTextBlock(
                    block_id="block_demo_decision_required",
                    title="Decyzja wymagana",
                    content="Wpisz decyzję, osobę odpowiedzialną, termin i warunek ponownego otwarcia tematu.",
                    style="callout",
                    order=105,
                )
            ],
        )
        sections = _section_overrides()
        enabled = {"executive_summary", "data_quality", "findings", "risks", "recommendations"}
        for section in sections:
            section.enabled = section.key in enabled
        raw_table = False
    else:
        charts = []
        text = _content(
            summary="Oceń, czy wybrany dataset jest gotowy do wiarygodnej analizy i raportowania.",
            methodology="Opisz pochodzenie danych, zakres, jednostkę obserwacji i najważniejsze założenia analizy.",
            interpretation="Skup się na kompletności, typach, rozkładach, duplikatach, anomaliach i ryzyku błędnego użycia.",
            findings=["Wskaż problemy jakościowe według wpływu na dalsze analizy."],
            risks=["Nieznane pochodzenie lub semantyka kolumn może prowadzić do błędnej interpretacji."],
            recommendations=["Zaproponuj reguły walidacji, właścicieli i warunki dopuszczenia danych do użycia."],
            questions=["Jaka jest jednostka obserwacji?", "Które pola są wymagane biznesowo?", "Jak kontrolowana jest aktualność danych?"],
            custom_blocks=[
                ReportTextBlock(
                    block_id="block_demo_data_gate",
                    title="Decyzja o dopuszczeniu danych",
                    content="Wybierz po analizie: dopuszczone, dopuszczone warunkowo albo odrzucone — wraz z uzasadnieniem.",
                    style="warning",
                    order=115,
                )
            ],
        )
        sections = _section_overrides(
            data_quality="Ta sekcja jest główną częścią raportu. Powiąż każdy problem z wpływem i regułą walidacyjną.",
            appendix="Dołącz listę kolumn i techniczne informacje o profilu danych.",
        )
        for section in sections:
            if section.key == "appendix":
                section.enabled = True
        raw_table = True
    return charts, selection, text, sections, blueprint.goal, raw_table


def _build_template(
    analysis_dir: Path,
    *,
    blueprint: SampleReportBlueprint,
    owner_id: str,
    evaluator: EvaluatorProfile,
    frame: pd.DataFrame | None,
    metadata: dict[str, Any] | None,
    dataset_label: str,
) -> ReportTemplate:
    charts, selection, text, sections, goal, raw_table = _template_components(blueprint, frame)
    now = utc_now()
    template = ReportTemplate(
        template_id=sample_template_id(blueprint.key, owner_id),
        owner_id=owner_id,
        name=f"Przykład — {blueprint.name}",
        description=(
            f"{blueprint.description}\n\n"
            f"Pakiet przykładów {SAMPLE_PACK_VERSION}. Ten wzorzec można dowolnie edytować, skopiować i zastosować do innego źródła."
        ),
        format_version=2,
        language="pl",
        sections=sections,
        theme=blueprint.theme,
        include_raw_table=raw_table,
        include_filters=True,
        include_methodology=True,
        default_title=blueprint.name,
        default_description=goal,
        chart_specs=charts,
        selection_definition=selection,
        filter_description=str(selection.get("natural_language") or "Pełny dataset"),
        text_defaults=text,
        evaluator_profile_id=evaluator.evaluator_id,
        evaluator_profile_snapshot=evaluator.model_dump(mode="json"),
        created_at=now,
        updated_at=now,
    )
    if frame is None or metadata is None or blueprint.dataset_key is None:
        return template
    return capture_report_template(
        analysis_dir,
        template=template,
        dataset_id=str(metadata["dataset_id"]),
        dataset_label=dataset_label,
        frame=frame,
        metadata=metadata,
        chart_specs=charts,
        selection_definition=selection,
        filter_description=template.filter_description,
        text_content=text,
        evaluator_profile=evaluator,
        title=template.default_title,
        description=template.default_description,
    )


def install_sample_report_pack(
    studio: Any,
    *,
    owner_id: str,
    selected_keys: Iterable[str] | None = None,
    refresh_existing: bool = False,
) -> SamplePackResult:
    """Install deterministic datasets, evaluator profiles and editable templates.

    The function writes only stable ``demo_*`` objects. Re-running it without
    ``refresh_existing`` keeps any edits made by the user to installed samples.
    User-created copies have different identifiers and are never overwritten.
    """

    selected = {str(key) for key in (selected_keys or [item.key for item in _BLUEPRINTS])}
    blueprints = [item for item in _BLUEPRINTS if item.key in selected]
    if not blueprints:
        raise ValueError("Select at least one sample report.")

    result = SamplePackResult()
    analysis_id = studio.analysis_dir.name
    with operation(
        "sample_reports.install",
        object_type="sample_report_pack",
        object_id=f"{analysis_id}:{_owner_token(owner_id)}",
        source="survey_studio.report_examples",
        started_message="Installing the sample report pack.",
        success_message="The sample report pack is ready.",
        failure_message="Could not install the sample report pack",
        tag="sample-reports",
        metadata={
            "pack_version": SAMPLE_PACK_VERSION,
            "selected_count": len(blueprints),
            "refresh_existing": refresh_existing,
        },
    ) as span:
        dataset_by_key = {item.key: item for item in _DATASETS}
        needed_dataset_keys = {item.dataset_key for item in blueprints if item.dataset_key}
        # The universal template intentionally has no source contract, but a
        # deterministic dataset is still installed so its ready-made preview
        # can be generated when it is the only selected example.
        if any(item.dataset_key is None for item in blueprints):
            needed_dataset_keys.add("employee_pulse")
        generated_frames = sample_frames()
        installed_frames: dict[str, pd.DataFrame] = {}
        installed_metadata: dict[str, dict[str, Any]] = {}

        for dataset_key in sorted(needed_dataset_keys):
            definition = dataset_by_key[dataset_key]
            existing = studio.datasets.registry.get_dataset(definition.dataset_id)
            if existing and not refresh_existing:
                installed_metadata[dataset_key] = studio.datasets.get_metadata(definition.dataset_id)
                installed_frames[dataset_key] = studio.datasets.load(definition.dataset_id)
                result.datasets_reused.append(definition.dataset_id)
                continue
            metadata = studio.datasets.register_dataframe(
                generated_frames[dataset_key],
                dataset_id=definition.dataset_id,
                label=definition.label,
                dataset_kind="sample_report",
                source_id=f"source_{definition.dataset_id}",
                source_type="sample",
                metadata={
                    "display_name": definition.label,
                    "dataset_label": definition.label,
                    "description": definition.description,
                    "sample_pack": True,
                    "sample_pack_version": SAMPLE_PACK_VERSION,
                    "sample_pack_key": dataset_key,
                },
                set_active=False,
            )
            installed_metadata[dataset_key] = metadata
            installed_frames[dataset_key] = generated_frames[dataset_key]
            result.datasets_created.append(definition.dataset_id)

        profiles = sample_evaluator_profiles(owner_id)
        needed_profile_keys = {item.evaluator_key for item in blueprints}
        for profile_key in sorted(needed_profile_keys):
            profile = profiles[profile_key]
            existing = studio.repository.get_evaluator_profile(profile.evaluator_id)
            if existing and not refresh_existing:
                profiles[profile_key] = existing
                result.profiles_reused.append(profile.evaluator_id)
            else:
                studio.repository.save_evaluator_profile(profile)
                result.profiles_saved.append(profile.evaluator_id)

        for blueprint in blueprints:
            template_id = sample_template_id(blueprint.key, owner_id)
            existing = studio.repository.get_template(template_id)
            if existing and not refresh_existing:
                result.templates_reused.append(template_id)
                continue
            dataset_definition = dataset_by_key.get(str(blueprint.dataset_key)) if blueprint.dataset_key else None
            frame = installed_frames.get(str(blueprint.dataset_key)) if blueprint.dataset_key else None
            metadata = installed_metadata.get(str(blueprint.dataset_key)) if blueprint.dataset_key else None
            template = _build_template(
                studio.analysis_dir,
                blueprint=blueprint,
                owner_id=owner_id,
                evaluator=profiles[blueprint.evaluator_key],
                frame=frame,
                metadata=metadata,
                dataset_label=dataset_definition.label if dataset_definition else "Dowolne źródło",
            )
            studio.repository.save_template(template)
            result.templates_saved.append(template.template_id)

        span.add(
            datasets_created=len(result.datasets_created),
            datasets_reused=len(result.datasets_reused),
            profiles_saved=len(result.profiles_saved),
            profiles_reused=len(result.profiles_reused),
            templates_saved=len(result.templates_saved),
            templates_reused=len(result.templates_reused),
        )
        set_object_status(
            object_type="sample_report_pack",
            object_id=f"{analysis_id}:{_owner_token(owner_id)}",
            level="SUCCESS",
            message="Sample datasets, evaluator profiles and report templates are available.",
            source="survey_studio.report_examples",
            tag="sample-reports-ready",
            extra=result.as_dict(),
        )
    return result


def _apply_template_scope(frame: pd.DataFrame, template: ReportTemplate) -> tuple[pd.DataFrame, str]:
    definition = template.selection_definition
    tree = None
    if isinstance(definition, dict):
        tree = definition.get("condition_tree") or definition.get("tree")
    if not isinstance(tree, dict):
        return frame.copy(), "Pełny dataset"
    from .condition_tree import tree_to_mask, tree_to_natural

    mask = tree_to_mask(frame, tree)
    description = str(definition.get("natural_language") or template.filter_description or tree_to_natural(tree))
    return frame.loc[mask].copy(), description


def generate_sample_reports(
    studio: Any,
    *,
    owner_id: str,
    selected_keys: Iterable[str] | None = None,
    prefer_ai: bool = False,
) -> SamplePackResult:
    """Generate ready report artifacts for installed sample templates.

    AI is opt-in. The default uses the deterministic local narrative so the
    examples can be generated without credentials or external calls.
    """

    selected = {str(key) for key in (selected_keys or [item.key for item in _BLUEPRINTS])}
    blueprints = [item for item in _BLUEPRINTS if item.key in selected]
    if not blueprints:
        raise ValueError("Select at least one sample report.")
    result = SamplePackResult()
    dataset_by_key = {item.key: item for item in _DATASETS}
    user = studio.repository.get_user(owner_id) or UserProfile(user_id=owner_id, display_name="Użytkownik")
    analysis_id = studio.analysis_dir.name

    with operation(
        "sample_reports.generate",
        object_type="sample_report_pack",
        object_id=f"{analysis_id}:{_owner_token(owner_id)}",
        source="survey_studio.report_examples",
        started_message="Generating ready sample reports.",
        success_message="Ready sample reports were generated.",
        failure_message="Could not generate the sample reports",
        tag="sample-reports-generate",
        metadata={
            "pack_version": SAMPLE_PACK_VERSION,
            "selected_count": len(blueprints),
            "prefer_ai": bool(prefer_ai),
        },
    ) as span:
        for blueprint in blueprints:
            try:
                template = studio.repository.get_template(sample_template_id(blueprint.key, owner_id))
                if template is None:
                    raise ValueError(f"Sample template is not installed: {blueprint.name}")
                dataset_definition = dataset_by_key.get(str(blueprint.dataset_key)) if blueprint.dataset_key else None
                dataset_id = dataset_definition.dataset_id if dataset_definition else next(
                    (
                        item.dataset_id
                        for item in _DATASETS
                        if studio.datasets.registry.get_dataset(item.dataset_id)
                    ),
                    "",
                )
                if not dataset_id:
                    raise ValueError("No sample dataset is installed for the universal template.")
                metadata = studio.datasets.get_metadata(dataset_id)
                source_frame = studio.datasets.load(dataset_id)
                report_frame, filter_description = _apply_template_scope(source_frame, template)
                profile = studio.profiling.profile(report_frame, dataset_id=dataset_id)
                compact = ProfilingService.compact_context(profile)
                compact["report_context"] = {
                    "goal": template.default_description,
                    "dataset_name": str(metadata.get("display_name") or metadata.get("source_label") or dataset_id),
                    "selection": filter_description,
                    "row_count": len(report_frame),
                    "charts": [spec.model_dump(mode="json") for spec in template.chart_specs],
                    "sample_pack": SAMPLE_PACK_VERSION,
                }
                evaluator = (
                    studio.repository.get_evaluator_profile(template.evaluator_profile_id or "")
                    or EvaluatorProfile.model_validate(template.evaluator_profile_snapshot)
                )
                generation = studio.ai.narrative_with_fallback(
                    report_goal=template.default_description,
                    context=compact,
                    prefer_ai=bool(prefer_ai and studio.ai.available),
                    evaluator_profile=evaluator,
                )
                content = content_from_narrative(generation.narrative, defaults=template.text_defaults)
                dataset_label = str(metadata.get("display_name") or metadata.get("source_label") or dataset_id)
                spec = ReportSpec(
                    title=f"[PRZYKŁAD] {template.default_title or template.name}",
                    owner_id=owner_id,
                    dataset_id=dataset_id,
                    dataset_label=dataset_label,
                    template_id=template.template_id,
                    description=template.default_description,
                    filter_description=filter_description,
                    selection_definition=template.selection_definition,
                    source_bindings={
                        column.source_column: column.source_column
                        for column in (template.source_contract.columns if template.source_contract else [])
                    },
                    chart_specs=template.chart_specs,
                    text_content=content,
                    evaluator_profile_id=evaluator.evaluator_id,
                    evaluator_profile_name=evaluator.name,
                    include_ai_narrative=generation.source == "ai",
                    narrative_source=generation.source,
                    narrative_provider=generation.provider if generation.used_ai else "",
                    narrative_model=generation.model if generation.used_ai else "",
                )
                artifacts = studio.reports.build(
                    report_frame,
                    spec=spec,
                    profile=profile,
                    template=template,
                    narrative=generation.narrative,
                    content=content,
                    evaluator_profile=evaluator,
                    author=user,
                )
                result.reports_generated.append(
                    {
                        "key": blueprint.key,
                        "name": blueprint.name,
                        **artifacts.as_dict(),
                    }
                )
            except Exception as exc:
                result.errors.append(f"{blueprint.name}: {exc}")
        span.add(generated=len(result.reports_generated), errors=len(result.errors))
        if result.errors and not result.reports_generated:
            raise RuntimeError("; ".join(result.errors))
        if result.errors:
            span.complete(
                "Sample reports were generated with some omissions.",
                level="WARNING",
            )
    return result


def installed_sample_state(studio: Any, owner_id: str) -> dict[str, int]:
    templates = sum(
        1
        for item in _BLUEPRINTS
        if studio.repository.get_template(sample_template_id(item.key, owner_id)) is not None
    )
    profiles = sum(
        1
        for key in sample_evaluator_profiles(owner_id)
        if studio.repository.get_evaluator_profile(sample_evaluator_id(key, owner_id)) is not None
    )
    datasets = sum(1 for item in _DATASETS if studio.datasets.registry.get_dataset(item.dataset_id) is not None)
    reports = sum(
        1
        for item in studio.repository.list_reports(owner_id, limit=500)
        if str(item.get("title") or "").startswith("[PRZYKŁAD]")
    )
    return {"datasets": datasets, "profiles": profiles, "templates": templates, "reports": reports}
