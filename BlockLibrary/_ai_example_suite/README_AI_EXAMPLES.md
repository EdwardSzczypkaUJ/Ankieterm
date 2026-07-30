# Ankieterm 3.3.54 — AI LIVE examples without forms

This suite installs four complete projects that require a real external AI provider for the AI demonstration. They do **not** silently replace AI with the deterministic local method.

## Projects

1. **AI LIVE — segmentacja klientów i raport evidence-based**
2. **AI LIVE — audyt jakości danych przed i po naprawie**
3. **AI LIVE — operacyjny raport KPI bez formularza**
4. **AI LIVE — matching klienta bez formularza**

Each report template passes Report Quality Preflight with **100/100**. This is a score of the report template and evidence rules, not a score of a model response.

## Required setup

Open a project → **Overview and management** → **Live AI demonstration readiness** → configure and test OpenAI/OpenAI-compatible or Ollama.

The package contains no API key. Credentials remain global in `.env`, process environment or Streamlit secrets and are never copied into projects.

## Execution policy

- project default: `ai_required`;
- block setting: `inherit`;
- Report runtime AI: enabled;
- silent local fallback in AI LIVE projects: disabled.

To run the same flow offline, duplicate a project and explicitly change the project policy to `Local deterministic`. Do not use the offline result as evidence of external AI quality.
