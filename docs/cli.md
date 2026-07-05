# CLI Guide

This guide covers the Strata command-line workflow from first install through
running agents and opening the UI.

## Install

### Windows

From `cmd.exe` at the repo root:

```cmd
scripts\install-windows.cmd
```

With extras:

```cmd
scripts\install-windows.cmd --extras llm-openai
scripts\install-windows.cmd --extras dev,llm-openai
```

This performs a user-scoped editable install, adds the user Scripts directory to
 your persistent PATH, and updates the current `cmd.exe` session too.

### Manual install

```bash
python -m pip install -e .
python -m pip install -e ".[dev]"
python -m pip install -e ".[llm-openai]"
```

## Quickstart

Use the plain-text quickstart if `--help` formatting is awkward in your shell:

```bash
strata help
```

Typical first-run flow:

```bash
strata init
strata config validate --config strata.yml
strata ingest --config strata.yml
strata run all --config strata.yml
strata findings list --store-path .strata/findings.json
strata ui --config strata.yml --findings-store-path .strata/findings.json
```

## Create a config

Write the default starter config:

```bash
strata init
```

Write a starter config with a local LLM block:

```bash
strata init --with-llm-local
```

Write to a different path:

```bash
strata init --output configs/demo.yml
```

Print a template to stdout:

```bash
strata config template
```

Write a local-LLM template to disk:

```bash
strata config template --output strata.yml --with-llm-local
```

Validate a config file:

```bash
strata config validate --config strata.yml
```

## Ingest and inspect the graph

Run ingestion:

```bash
strata ingest --config strata.yml
```

Inspect graph statistics:

```bash
strata graph stats --config strata.yml
```

## Run agents

Legacy commands:

```bash
strata run-agent debt --config strata.yml
strata run-agent security --config strata.yml --no-llm
strata run-all-agents --config strata.yml
```

Simpler aliases:

```bash
strata run debt --config strata.yml
strata run security --config strata.yml --no-llm
strata run all --config strata.yml
```

To store findings in one communal file:

```bash
strata run all --config strata.yml --store-path .strata/findings.json
```

If you rerun just one agent into the same store, Strata replaces only that
agent's findings and preserves the latest results from the others.

## LLM flags

Agent execution can be forced online or offline:

```bash
strata run debt --config strata.yml --llm
strata run security --config strata.yml --no-llm
```

Rules:

- `--llm` forces the LLM-assisted path when the top-level `llm:` config is valid
- `--no-llm` forces deterministic-only execution
- no override respects the `llm.enabled` and `agents.<name>.llm.enabled` settings

## Inspect findings

List all stored findings:

```bash
strata findings list --store-path .strata/findings.json
```

Show one finding:

```bash
strata findings show finding:debt:example --store-path .strata/findings.json
```

If the communal store has recorded agent runs, `findings list` also prints the
latest per-agent run summary, including `0 findings`.

## Open the UI

Start the preloaded UI from the main CLI:

```bash
strata ui --config strata.yml --findings-store-path .strata/findings.json --port 8765
```

The dedicated entrypoint works too:

```bash
strata-ui --config strata.yml --findings-store-path .strata/findings.json --port 8765
```

Then open:

- `http://127.0.0.1:8765/ui/`
- `http://127.0.0.1:8765/ui/graph`

## Troubleshooting

If `strata` is not found after installation:

1. Open a new shell.
2. Run `strata help`.
3. If it still fails, check your scripts directory:

```bash
python -c "import sysconfig; print(sysconfig.get_path('scripts'))"
```

On Windows, the one-step installer is the recommended fix:

```cmd
scripts\install-windows.cmd
```
