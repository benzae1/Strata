# Four-Person Execution Plan for I01-I11

This document turns items I01-I11 from the
[Strata improvement backlog](improvement-backlog.md) into a parallel execution
plan for four engineers. The split is designed around file and interface
ownership so the team can work concurrently without repeatedly resolving the
same merge conflicts.

The plan does not treat all eleven items as independent. Several items cut across
the same runtime, graph, persistence, and presentation layers. Each cross-cutting
item therefore has one lead, and other engineers contribute only through
explicitly assigned integration slices in files they already own.

## Team layout

| Workstream | Primary scope | Backlog responsibility |
|---|---|---|
| A - Runtime and delivery | Application runtime, CLI, API, CI | Leads I01-I03; integrates I07, I08, I10, I11 |
| B - Graph and ingestion | Graph contracts/adapters, snapshots, query engine, ingestion | Leads I04, I07, I08; owns the SQLite slice of I05 |
| C - Persistence and findings | Atomic JSON persistence, finding history/lifecycle, reports, UI | Leads the non-SQLite portion of I05, I09, I10 |
| D - Analysis and diagnostics | Agent/config refactoring, extractor increments, telemetry contracts | Leads I06 and I11; integrates I07 and I08 into agents/extractors |

This is a roughly balanced split over the whole initiative, not necessarily in
every week. B and C own the largest state-model changes; A and D have more small
integration PRs after their foundations land.

## Non-negotiable coordination rules

1. **One owner edits each high-conflict file.** Another workstream requests a
   change through an interface issue or a small owner-authored follow-up PR.
2. **Contracts land before implementations depend on them.** The four contract
   PRs described below are deliberately small and should merge early.
3. **Keep compatibility re-exports during refactors.** Moving code in I06 must
   not force every other branch to update imports at once.
4. **Do not mix movement and behavior changes.** A module-splitting PR should be
   behavior-preserving; a later PR changes semantics.
5. **Cross-cutting instrumentation follows file ownership.** D defines the I11
   diagnostic API, but A, B, and C instrument their own modules.
6. **Shared initialization files are integration files.** Changes to package
   `__init__.py` exports, README indexes, and public registries should be delayed
   to a small integration PR instead of edited in every branch.
7. **Every persistent-format change has a version and migration test.** No team
   may add an unversioned field to SQLite, findings JSON, LLM cache, checkpoints,
   or report baselines.
8. **Merge small vertical slices.** Prefer a sequence of reviewable PRs behind
   stable interfaces over one long-lived branch per engineer.

## File ownership

The paths below are primary ownership for the duration of I01-I11. Ownership is
about who applies changes, not who may review or propose them.

### Workstream A - Runtime and delivery

Owns:

- `.github/` and the chosen local check/task-runner files
- `pyproject.toml` for CI/build-tool changes
- new `strata/application/` runtime package
- `strata/cli/`
- `strata/api/`
- `tests/test_cli.py`, `tests/test_api_import.py`, and new runtime/API parity tests

Does not edit:

- graph adapter implementations
- findings or LLM persistence implementations
- agent internals, extractor internals, or config parsing internals
- UI templates/routes

### Workstream B - Graph and ingestion

Owns:

- `strata/core/graph.py` for mutation/snapshot contracts
- `strata/graph/store.py`
- `strata/graph/memory.py`
- `strata/graph/sqlite.py`
- `strata/graph/models.py`
- `strata/graph/projectors.py`
- `strata/graph/ingestion.py`
- `strata/graph/factory.py`
- graph adapter, projector, and ingestion tests

Carve-out: `strata/graph/findings.py` belongs to C even though it is currently in
the graph package.

Does not edit:

- CLI/API presentation code
- agent or extractor implementations
- findings JSON or LLM cache formats

### Workstream C - Persistence and findings

Owns:

- `strata/graph/findings.py`
- `strata/llm/cache.py` and its persistence-specific tests
- a new shared atomic-file/persistence package if introduced
- new finding-history, lifecycle, diff, baseline, policy, and export modules
- `strata/ui/routes.py` and `strata/ui/templates/`
- finding projection behavior only through a contract agreed with B; B applies
  changes inside `strata/graph/projectors.py`
- finding, UI, report, policy, and persistence tests

Does not edit:

- graph adapters or SQLite schema directly
- CLI commands or API routes directly
- config models/loader directly

### Workstream D - Analysis and diagnostics

Owns:

- `strata/agents/`
- `strata/config/`
- `strata/extractors/`
- new `strata/diagnostics/` or equivalent telemetry-contract package
- agent, config, extractor, and diagnostics tests

Does not edit:

- graph contracts/adapters
- application runtime, CLI, or API
- findings persistence, report generation, or UI

Other workstreams submit config-field proposals to D. D implements them in a
small config PR so `strata/config/loader.py` never becomes a four-way conflict.

## Contract-first start

All four engineers can start on day one. Each prepares one small interface PR
while also working on tests or internal scaffolding that does not depend on the
other contracts.

### A contract: application run model

A defines, without migrating all callers yet:

- `RunId` or a documented string run-ID convention
- `RunStatus`: at minimum `completed`, `skipped`, and `failed`
- `AgentRunResult`: agent name, status, findings, diagnostics, and skip/failure
  reason
- `ExecutionSummary`: ingestion result plus ordered per-agent results
- `StrataRuntime` protocol or public method signatures for `ingest`, `run_agent`,
  and `run_enabled_agents`

The contract must not depend on Typer, FastAPI, or Pydantic. CLI and API adapt
the same application result later.

### B contract: graph store version 2

B defines, before adapter implementation:

- snapshot identity and source scope
- transactional snapshot application or explicit delete semantics
- query/filter objects with deterministic order and opaque cursor types
- incoming/outgoing direction and bounded traversal types
- checkpoint repository boundary needed by incremental ingestion
- adapter lifecycle/close behavior

The first PR may contain protocols and dataclasses with compatibility defaults.
Existing `GraphStore` consumers must continue to work until migrations land.

### C contract: versioned state and finding history

C defines:

- the common on-disk envelope fields, including `schema_version`
- atomic read/modify/write and lock interfaces
- immutable run observation, stable finding identity, lifecycle decision, and
  baseline/diff models
- exporter input protocol so reporting does not read a raw JSON dictionary
- a clear ownership boundary between finding history and finding projection into
  the graph

C should provide example old/new payloads and migration fixtures in the contract
PR.

### D contract: structured diagnostics

D defines:

- `Diagnostic` with stable code, severity, component, message, safe context, and
  optional remediation
- run-event fields for timing/count/outcome correlation
- a sink/emitter protocol that has a no-op default
- redaction rules and fields that must never be logged
- human and JSON rendering expectations

The contract must be cheap to call, must not import application/CLI/API packages,
and must not require every function signature to change at once.

## Detailed workstream assignments

### Workstream A - Runtime and delivery

#### A1. I01: CI and developer checks

1. Add the shared local check command.
2. Add CI for tests, Ruff, strict mypy, and package smoke tests.
3. Keep dependency/tooling edits confined to `pyproject.toml` and the task runner.
4. Publish check names early so the other three streams can use them before their
   first implementation PRs.

This is A's immediate start while the application run-model contract is under
review.

#### A2. I02: unified runtime

1. Implement `StrataRuntime` behind the contract-first API.
2. Move config loading, ingestion dispatch, agent execution, finding projection,
   and persistence orchestration into the runtime without moving the underlying
   graph/agent/store implementations.
3. Inject registries, store factories, LLM factory, and clock rather than importing
   CLI/API globals.
4. Add CLI/API parity tests against fake dependencies.
5. Migrate CLI commands first, then `ApiService`, retaining public command and
   endpoint behavior.

A owns orchestration only. If runtime work exposes a missing graph/store method,
A writes a failing contract test or interface request for B/C rather than editing
their implementation.

#### A3. I03: enablement semantics

1. Implement the enabled/skipped state machine in `StrataRuntime`.
2. Make `run_enabled_agents` skip disabled agents and record the reason.
3. Decide the explicit single-agent behavior and implement any force override in
   the CLI/API layer.
4. Remove security-specific gating only through a D-authored follow-up change in
   the agent package.

#### A4. Integration slices for I07, I08, I10, and I11

- **I07:** expose B's query/pagination contract through API request/response
  models and routes. Do not duplicate cursor logic in the API.
- **I08:** add `--full` and `--explain-plan` options and serialize the ingestion
  plan/metrics produced by B/D.
- **I10:** wire C's policy/export services into `strata check` and
  `strata export`; own the documented process exit-code mapping.
- **I11:** render D's diagnostics as human CLI output and structured API data;
  instrument runtime and presentation files only.

#### A deliverables

- A1: check command and CI
- A2: application contracts and runtime implementation
- A3: CLI migration and agent-state semantics
- A4: API migration and CLI/API parity tests
- A5: query, incremental-ingestion, report, and diagnostic presentation adapters

### Workstream B - Graph and ingestion

#### B1. I04: snapshot reconciliation

1. Add snapshot/source identity to the graph contract.
2. Define deletion versus source-scoped replacement behavior.
3. Implement atomic reconciliation in memory and SQLite.
4. Add SQLite migration/version support for graph-owned tables.
5. Handle rename, delete, partial failure, rollback, and repeated ingestion in
   shared adapter tests.
6. Agree with C on what happens when graph entities referenced by historical
   findings disappear. History should normally remain valid even if the live
   graph projection is reconciled.

B is the only stream that changes SQLite DDL during this initiative. C supplies
requirements and migration fixtures; B authors the actual migration.

#### B2. I07: indexed graph query engine

1. Implement filter, direction, pagination, and bounded traversal contracts.
2. Add target/type indexes and any deliberately selected normalized property
   indexes to SQLite.
3. Match logical ordering and cursor behavior in the in-memory adapter.
4. Add adapter contract tests for invalid cursors, limit caps, cycles, and stable
   ordering.
5. Publish example queries for A's API adapter and D's agent-context migration.

B does not update API routes or agent implementations.

#### B3. I08: incremental ingestion core

1. Add checkpoint repository semantics and version/invalidation metadata.
2. Add bounded event batches or streaming projector input.
3. Apply batches within I04's snapshot transaction so a failed run does not
   commit a partial snapshot.
4. Produce a structured ingestion plan and per-extractor result model.
5. Own cold/warm ingestion benchmark harnesses at the graph/runtime boundary.

D implements content hashes and checkpoint use inside individual extractors. A
only exposes B's plan/results to users.

#### B4. Integration slices for I05 and I11

- **I05:** own only SQLite migration/version/lifecycle behavior. C owns atomic
  JSON utilities and non-SQLite formats.
- **I11:** instrument graph transactions, query durations, batch sizes, checkpoint
  hits/misses, and rollback outcomes using D's diagnostic API.

#### B deliverables

- B1: graph V2 contracts and compatibility layer
- B2: transactional snapshot adapters and SQLite migration
- B3: query/pagination/traversal adapters
- B4: checkpointed/batched ingestion core
- B5: graph and ingestion telemetry plus performance evidence

### Workstream C - Persistence and findings

#### C1. I05: atomic and versioned local state

1. Build the shared same-directory temporary-write, flush/fsync, atomic-replace,
   and lock implementation.
2. Migrate `LocalFindingStore` and LLM cache/fixture writes to it.
3. Add envelopes, schema validation, migration, backup, and explicit recovery
   errors.
4. Test concurrent writers, lock timeout, interrupted write, malformed payload,
   and old-version upgrades.
5. Send SQLite migration requirements to B; do not modify SQLite directly.

#### C2. I09: finding history and lifecycle

1. Persist immutable runs and finding observations using the C contract.
2. Add lifecycle decisions with actor, reason, timestamp, and optional expiry.
3. Add diff computation for new, unchanged, changed, resolved, and reopened
   findings.
4. Persist security dismissal decisions through a protocol D can call without
   importing the storage implementation.
5. Implement baseline selection and read/query services.
6. Build UI list/detail/diff/triage views after the domain behavior is tested.

A owns corresponding API endpoints and CLI commands. C supplies application-
neutral service methods and DTOs plus UI files; it does not edit A-owned routes.

#### C3. I10: reports and policy engine

1. Implement deterministic JSON and SARIF exporters over the history/query
   protocol rather than raw store files.
2. Add source location, severity, confidence, provenance, evidence, and stable
   fingerprint mapping.
3. Implement policy evaluation for thresholds, agents, provenance, and new-only
   baselines.
4. Return semantic outcomes such as pass, violation, invalid/incomplete input;
   A maps these to process exit codes.
5. Validate report schemas and Windows/POSIX path behavior.

#### C4. Integration slice for I11

C instruments lock waits, migrations, recovery, lifecycle decisions, diff counts,
report generation, and policy outcomes using D's diagnostics contract. Sensitive
finding evidence and source content must not enter logs.

#### C deliverables

- C1: versioned atomic-file contract and implementation
- C2: migrated findings and LLM persistence
- C3: run history, lifecycle, baseline, and diff domain/store
- C4: JSON/SARIF exporters and policy engine
- C5: UI investigation/triage slices and persistence/report telemetry

### Workstream D - Analysis and diagnostics

#### D1. I06: behavior-preserving module split

Perform the refactor in this order:

1. Extract config section parsers behind the existing `load_config` import.
2. Split deterministic debt context/metrics/scoring/finding construction.
3. Split debt LLM enrichment/generation.
4. Split security candidate collection/signals from LLM verification.
5. Keep stable imports from `strata.agents.debt` and
   `strata.agents.security` until A/B/C branches no longer rely on old paths.

D does not refactor `strata/cli/main.py`; A owns I06's CLI slice naturally while
migrating commands to the shared runtime.

#### D2. I11: diagnostic and telemetry foundation

1. Implement the contract-first diagnostic model, sink, timers, redaction, and
   human/JSON render helpers.
2. Replace extractor warning strings with typed diagnostics while keeping a
   temporary `warnings` compatibility property.
3. Correlate LLM audits with run and agent IDs through interfaces agreed with A
   and C.
4. Implement readiness check primitives for config validity and optional LLM
   connectivity; A exposes them in API/CLI.
5. Write retention/redaction documentation and adversarial tests ensuring prompts,
   source slices, and secrets are not logged.

D owns the API; every workstream instruments its own files after D2 merges.

#### D3. Integration slice for I07

1. Replace full `list_nodes()`/`list_edges()` context construction in debt and
   security with B's bounded query API.
2. Preserve deterministic ordering and finding IDs.
3. Add equivalence tests comparing old fixture results with the query-based
   implementation.

D must not add convenience methods directly to B's adapters. Missing queries are
requested as B contract cases.

#### D4. Integration slice for I08

1. Add config, Git, incident, and per-file/parser content fingerprints.
2. Consume B's checkpoint interface and return scanned/skipped/changed metrics.
3. Define parser/extractor version invalidation.
4. Keep source-specific failures typed so B can roll back a snapshot and A can
   explain the run.

#### D5. Config support for other streams

D applies config changes from reviewed field specifications:

- B: incremental-ingestion/checkpoint options and query limits if configurable
- C: policy/report/lifecycle settings
- A: any runtime/diagnostic presentation settings that truly belong in
  `strata.yml`

Each request must include key names, types, defaults, validation, template/docs,
and compatibility behavior. This keeps config work centralized and predictable.

#### D deliverables

- D1: diagnostics contract and no-op/default sinks
- D2: config parser split with compatibility exports
- D3: debt/security module split with compatibility exports
- D4: typed extractor diagnostics and checkpoint integration
- D5: query-based agent contexts, LLM correlation, and redaction/readiness tests

## Backlog item ownership matrix

| Item | Lead | Other assigned slices | Main handoff |
|---|---|---|---|
| I01 | A | None | Check command used by everyone |
| I02 | A | B/C/D provide injected interfaces | Runtime consumes, never owns, subsystem implementations |
| I03 | A | D removes old agent-local gate | A defines the state machine |
| I04 | B | C defines historical-finding behavior | Snapshot transaction before incremental ingestion |
| I05 | C | B owns SQLite migrations | One versioning policy, separate file ownership |
| I06 | D | A owns CLI split | Compatibility exports prevent import churn |
| I07 | B | D migrates agents; A exposes API | B publishes query contract and examples |
| I08 | B | D fingerprints extractors; A exposes controls | B owns checkpoint/transaction semantics |
| I09 | C | A exposes CLI/API; D supplies dismissal records | C publishes history/lifecycle protocol |
| I10 | C | A wires commands and exit codes | C returns semantic policy outcomes |
| I11 | D | Every stream instruments owned files; A renders | D publishes safe diagnostic API first |

## Parallel delivery waves

The dates are illustrative. Use dependency completion rather than calendar dates
as the actual gate.

### Wave 0 - Contracts and safety net

All four work simultaneously:

- A: I01 CI/check command and application run-model contract
- B: graph V2 snapshot/query/checkpoint contract
- C: versioned state and finding-history contract plus migration fixtures
- D: diagnostic contract and I06 move map

Exit gate:

- CI is usable.
- All four contracts have owners, compatibility expectations, and focused tests.
- No contract imports presentation-layer code.

Recommended merge order: A's CI, D's diagnostic types, C's state/history models,
then B's graph V2 types. The last three should be independent enough that order
only affects rebase timing.

### Wave 1 - Independent foundations

All four work simultaneously:

- A: implement runtime and migrate one CLI path
- B: implement snapshot reconciliation and graph SQLite migration
- C: implement atomic/versioned JSON persistence
- D: split config and deterministic agent internals without behavior changes

Exit gate:

- One CLI path uses the runtime end to end.
- Graph deletion/rollback adapter tests pass.
- Findings and LLM cache writes are atomic and versioned.
- Old agent/config imports continue to work.

### Wave 2 - Scale and history

All four work simultaneously:

- A: migrate remaining CLI/API paths and implement I03
- B: implement query/pagination/traversal and checkpointed ingestion core
- C: implement immutable runs, lifecycle, baselines, and diffs
- D: implement extractor fingerprints and migrate agents to bounded queries

Exit gate:

- CLI/API runtime parity tests pass.
- Agents return equivalent results using bounded graph queries.
- A repeated unchanged ingestion can use checkpoints without compromising I04
  reconciliation.
- Finding run diffs work independently of presentation surfaces.

### Wave 3 - User-facing workflows and diagnostics

All four work simultaneously:

- A: expose pagination, ingestion plan, diagnostics, check/export, and lifecycle
  operations through CLI/API
- B: tune indexes/batches and add graph/ingestion telemetry and benchmarks
- C: finish SARIF/JSON policy flows and UI history/triage views
- D: finish typed diagnostics, LLM correlation, readiness, and redaction tests

Exit gate:

- `strata check` can evaluate new findings against a baseline and return a stable
  exit code.
- API pagination and all report formats use shared domain/query contracts.
- One run ID connects runtime, graph, persistence, agents, and LLM audit events.
- No source text, prompt text, or API keys appear in default logs.

### Wave 4 - Hardening and removal of compatibility shims

All four work simultaneously in their owned areas:

- run full checks and installed-wheel end-to-end tests
- run concurrency/fault-injection and performance suites
- update owned documentation and examples
- identify, deprecate, or remove temporary compatibility paths in small PRs
- review persistent schema upgrades from a pre-I01-I11 fixture

Compatibility shims should be removed only when all workstreams have migrated and
the deprecation decision is explicit.

## Integration checkpoints

Hold short integration reviews at these points:

1. **After contract PRs:** verify dependency direction and ensure no two contracts
   model the same run, version, or diagnostic concept differently.
2. **Before SQLite migration merges:** B and C review graph schema versioning,
   finding-history references, backup, and recovery together.
3. **Before runtime migration completes:** A demonstrates injected fake graph,
   finding, agent, LLM, and diagnostic dependencies to B/C/D.
4. **Before incremental ingestion is enabled by default:** B and D demonstrate
   no-change, changed-file, deleted-file, parser-version-change, and failed-scan
   scenarios.
5. **Before policy exit codes freeze:** A and C review semantic policy outcomes
   versus shell exit-code mapping.
6. **Before compatibility shims are removed:** all four streams confirm their
   imports and stored fixtures have migrated.

## Branch and pull-request strategy

Use short-lived branches per deliverable, not four initiative-long branches. A
suggested naming pattern is:

- `i01-i11/a-runtime-contract`
- `i01-i11/b-graph-snapshots`
- `i01-i11/c-atomic-state`
- `i01-i11/d-diagnostic-contract`

For dependent work, use stacked PRs against the smallest required predecessor
and retarget to the main integration branch after the predecessor merges. Each PR
description should state:

- backlog item and workstream deliverable
- files owned and any ownership exception approved
- contract version consumed or introduced
- persistent-format effect and migration, if any
- compatibility behavior
- tests run and any deferred integration test

Avoid a permanent integration branch if the team can keep the main branch green.
If one is required, appoint one rotating merge captain; this role resolves order
and runs checks but does not rewrite another owner's subsystem.

## Handling a cross-owner change

When one stream needs another stream's file changed:

1. Open a small interface request with the failing scenario and desired behavior.
2. Add a consumer-side test using a fake or protocol if possible.
3. The owning stream implements the producer-side change and contract test.
4. The requesting stream rebases and finishes its adapter.

Do not solve the problem by reaching across the ownership boundary for a
"one-line fix." Those edits accumulate into the conflicts this plan is meant to
avoid.

## Whole-initiative completion criteria

I01-I11 are complete as a coordinated milestone when:

- one documented local command and CI run tests, lint, types, and packaging
- CLI and API use one runtime and have tested behavioral parity
- agent disabled/skipped/failed/completed states are explicit
- live graph snapshots reconcile deletions atomically in memory and SQLite
- every persistent format is atomic, locked where needed, versioned, and migratable
- the largest agent/config/CLI responsibilities are split without breaking public
  imports unexpectedly
- graph queries, API listings, and agent contexts are bounded and deterministic
- unchanged ingestion uses valid checkpoints and failed ingestion rolls back
- finding history, lifecycle, baselines, and diffs are persisted and queryable
- JSON/SARIF reports and CI policies produce stable semantic outcomes and exit
  codes
- a safe run ID and typed diagnostics connect all phases without leaking secrets
