# API And UI

Strata exposes the same graph and finding data through FastAPI routes and a
server-rendered UI. The API layer serializes internal models; analysis logic stays
in ingestion, graph, and agent modules.

Bind the server to a loopback address for local use. The API accepts requests
without authentication, and its write endpoints accept paths on the server's
filesystem.

## Startup Modes

Run the API directly during development:

```bash
uvicorn strata.api.app:app --reload
```

This starts the default in-memory API service. It is useful for API development,
but it does not preload your local config or findings store.

Start a preloaded API/UI server from the CLI:

```bash
strata ui --config strata.yml --findings-store-path .strata/findings.json --port 8765
```

The dedicated entrypoint is equivalent:

```bash
strata-ui --config strata.yml --findings-store-path .strata/findings.json --port 8765
```

Then open:

- `http://127.0.0.1:8765/ui/`
- `http://127.0.0.1:8765/ui/graph`

## API Routes

| Method | Route | Purpose |
|---|---|---|
| `GET` | `/health` | Basic service health |
| `GET` | `/graph/stats` | Node and edge counts |
| `GET` | `/nodes/{node_id}` | Fetch one graph node |
| `GET` | `/nodes/{node_id}/neighbors` | Fetch neighboring graph nodes |
| `GET` | `/findings` | List current findings |
| `GET` | `/findings/{finding_id}` | Fetch one finding |
| `POST` | `/ingest` | Run ingestion for a config path |
| `POST` | `/agents/debt/run` | Run the debt agent and store findings |
| `POST` | `/agents/security/run` | Run the security agent and store findings |

## Request Bodies

Run ingestion:

```json
{
  "config_path": "strata.yml"
}
```

Run an agent:

```json
{
  "config_path": "strata.yml",
  "findings_store_path": ".strata/findings.json",
  "use_llm": null
}
```

`use_llm` follows the same rules as the CLI:

- `true` forces LLM-assisted execution when the top-level `llm` config is valid.
- `false` forces deterministic-only execution.
- `null` or an omitted value respects `strata.yml`.

Agent responses include a `status` and optional `reason`. A `skipped` or
`incomplete` run leaves the loaded graph and findings view in place. The
ingestion response includes `complete` and any warnings.

## UI Views

| Route | Purpose |
|---|---|
| `/ui/` | Findings list with severity, confidence, provenance, and verification status |
| `/ui/findings/{finding_id}` | Finding detail with affected nodes, evidence, and recommendations |
| `/ui/graph` | Graph statistics |

The UI reads through the same API service layer as JSON routes. It should not
reach directly into extractors, agents, or graph internals.
