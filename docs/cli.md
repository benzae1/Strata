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

The [README quickstart](../README.md#quickstart) includes a config you can run
against the Strata checkout. For plain-text command help, run:

```bash
strata help
```

## Create a config

Generate the starter config, then set the repository and incident paths
to match your project. Set `incidents: []` if you have no incident files.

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

With a persistent graph, an unchanged-input checkpoint skips extraction. Use
`--explain-plan` to see whether extraction ran and `--full` to force a refresh.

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

When ingestion is incomplete, the run preserves previous findings and exits
with status 2. A subsequent policy check also exits 2 until the affected
agents have completed a fresh scan.

## Export findings and check CI policy

Capture a baseline from a reference run, then compare later findings against it.

```bash
strata export --output baseline.json
# Run the agents against the change under review.
strata check --baseline baseline.json --minimum-severity high
```

The check exits 0 if policy passes, 1 for a violation, and 2 if it cannot evaluate
the results. The baseline matches findings by their stable IDs.

Use `strata export --sarif --output strata.sarif` to export findings with
repository-relative source paths and line numbers where available.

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

## Exit Codes

| Command | Code | Meaning |
|---|---|---|
| `run ...` | 0 | Completed, or skipped because the agent is disabled |
| `run ...` | 1 | At least one agent failed |
| `run ...` | 3 | Findings were saved, but a requested LLM phase failed |
| `check` | 0 | No untriaged finding at or above `--minimum-severity` |
| `check` | 1 | At least one violation |
| `check` | 2 | No findings store; run the agents first |

Invalid options or configuration exit with 2.

`check` skips findings triaged as `false_positive`, `accepted_risk`, or `ignored` until the
decision expires or the finding becomes more severe than when it was triaged. Triage
decisions stay attached when a finding's measurements change or it disappears and returns.
