# AI LIVE w wydaniu 3.3.57 — funkcje zachowane z 3.3.56

Funkcje opisane w tym dokumencie zostały wprowadzone w wydaniu 3.3.56:
spójny branding panelu About i raportów, pełnoszerokościowy układ tytułu i
opisu, sześć osobnych wierszy metadanych, powiększony monogram oraz galeria
11 raportów ProjectGraph w formatach HTML i PDF, wygenerowanych przez OpenAI
z modelem `gpt-4.1-mini`. Dwa przebiegi formularzowe użyły danych oznaczonych
`is_test=true`, a tymczasowe odpowiedzi zostały usunięte po zakończeniu.

Wydanie 3.3.57 jest poprawką CI i nie zmienia semantyki projektów AI LIVE,
konfiguracji providerów, zasad bezpieczeństwa kluczy ani sposobu oceny
jakości modelu. Dokument pozostaje aktualną instrukcją dla użytkownika.
Autorem oprogramowania jest Edward Szczypka, kontakt:
[edward@szczypka.guru](mailto:edward@szczypka.guru). Widoczne daty są
prezentowane bez technicznego separatora T.

# AI LIVE examples — Ankieterm Block Platform 3.3.57

The four projects whose names start with **AI LIVE** are intended to test a real external model, not merely the deterministic local fallback.

## Two scores that must not be confused

- **Report template quality: 100/100** checks sections, evidence rules, counterarguments, confidence and the separation of facts, interpretations, risks and recommendations.
- **Live AI quality** can only be evaluated after OpenAI/OpenAI-compatible or Ollama successfully answers the actual project request.

The delivered package never contains an API key. The AI LIVE projects therefore start in `CONFIGURATION REQUIRED` until a provider is configured.

## Configure AI in the application

1. Open one of the **AI LIVE** projects.
2. Choose **Overview and management**.
3. Open **Live AI demonstration readiness**.
4. Expand **Configure and verify the external AI provider**.
5. Select OpenAI/OpenAI-compatible or Ollama.
6. Enter the model and, for OpenAI, the API key.
7. Press **Save and activate this provider**.
8. Press **Test the configured AI provider**.
9. A successful structured response changes the project to ready for an AI demonstration.

The setting is global for the installation and is stored only in `.env` or the process environment. It is not copied to a project, block, report or export.

## How to test actual AI assistance

For design-time assistance:

```text
Edit graph and blocks
→ choose a block
→ Assistance and AI settings
→ Generate
→ Review
→ Apply
→ manual correction
→ Save parameters
```

For runtime AI:

```text
Run project
→ Run whole project
```

The Report block has `allow_runtime_ai=true` and inherits `ai_required` from the project. If the external provider fails, the AI LIVE run fails visibly instead of claiming that a local fallback demonstrates AI quality.

## Offline testing

To test only the deterministic pipeline, duplicate the project and change its project assistance policy to `Local deterministic`. Such a copy is an offline functional test, not an AI-quality demonstration.

**Autor:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru
