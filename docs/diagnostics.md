# Diagnostics and retention

Strata emits structured diagnostics and run events for ingestion and agent
execution. Events carry a run ID, component, outcome, duration, and aggregate
counts. They intentionally do not carry source text, prompts, API keys, or raw
LLM responses.

CLI output uses the human renderer; API consumers receive structured readiness
results. Context keys associated with credentials, tokens, prompts, and source
content are redacted before rendering.

When LLM assistance is enabled, the selected provider may receive bounded
source excerpts. Run the CLI with `--no-llm` to keep analysis local.

Persisted findings, LLM caches, and fixture records are local project state.
Treat them as operational data: retain only as long as needed for comparison,
restrict access to the project directory, and remove obsolete cache/fixture
files through normal project-state cleanup procedures.
