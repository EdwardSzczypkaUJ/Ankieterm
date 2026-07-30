# AI LIVE examples — step by step

1. Start Ankieterm and select an **AI LIVE** project.
2. Open **Overview and management**.
3. In **Live AI demonstration readiness**, configure OpenAI/OpenAI-compatible or Ollama.
4. Save the provider and run **Test the configured AI provider**.
5. Open **Edit graph and blocks**.
6. Select Data Model, Transformation, Grouping or Chart.
7. In **Assistance and AI settings**, use `Generate → Review → Apply → Save parameters`.
8. Open Report and review the AI Report Studio settings.
9. Open **Run project**. The run button is enabled only when external AI is configured.
10. Run the project and inspect the final report's AI disclosure section.

Expected disclosure for a successful live run:

```text
AI requested: yes
Actual method: AI
Provider: openai or ollama
Model: configured model
Fallback: no
```

If a provider error occurs in `ai_required` mode, it is stored in AI assistance history and the operation is not labelled as a successful AI demonstration.
