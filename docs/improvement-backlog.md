# Strata Improvement Backlog

This document collects concrete ways to improve Strata beyond its current MVP.
It intentionally mixes vertical product work with horizontal platform work,
refactoring, quality engineering, and documentation.

The backlog was reviewed against commit `9337dc1`. At that point Strata has four
built-in extractors, two graph adapters, two analysis agents, CLI/API/UI surfaces,
optional LLM assistance, and 227 test functions. The suggestions below are not
commitments; they are candidate work that can be selected according to the next
product goal.

For a file-oriented division of I01-I11 across four engineers, see the
[four-person execution plan](four-person-plan-i01-i11.md).

## How to read this backlog

- **Priority**: `P0` removes a current correctness or delivery risk, `P1` unlocks
  important product/platform value, and `P2` is useful follow-on work.
- **Effort**: rough relative size for one engineer: `S` (days), `M` (roughly one
  to two weeks), or `L` (multiple weeks or an iterative epic).
- **Type**: `Horizontal` strengthens multiple features; `Vertical` adds a user-
  visible workflow; `Refactor`, `Quality`, and `Docs` are self-explanatory.

These estimates assume the existing architecture is retained. Discovery can
change them.

## Recommended sequence

1. Start with **I01-I06** so later features have reliable orchestration,
   persistence, and delivery checks.
2. Add **I07-I11** to make larger repositories and repeated runs practical.
3. Choose a product direction from **I12-I18** rather than building all of them
   simultaneously.
4. Fold **I19-I22** into the milestones above instead of treating quality and
   documentation as a final cleanup phase.

## Summary

| ID | Suggestion | Type | Priority | Effort |
|---|---|---|---|---|
| I01 | Add continuous integration and a single developer check command | Quality | P0 | S |
| I02 | Unify ingestion and agent-run orchestration | Refactor | P0 | M |
| I03 | Make agent enablement semantics consistent | Horizontal | P0 | S |
| I04 | Add snapshot reconciliation and deletion semantics | Horizontal | P0 | L |
| I05 | Harden local persistence and add schema versioning | Horizontal | P0 | M |
| I06 | Split the largest modules by responsibility | Refactor | P0 | M |
| I07 | Add indexed graph queries, traversal, and pagination | Horizontal | P1 | L |
| I08 | Implement incremental and observable ingestion | Horizontal | P1 | L |
| I09 | Add finding lifecycle, baselines, and result diffs | Vertical | P1 | L |
| I10 | Add CI-oriented reports, policies, and exit codes | Vertical | P1 | M |
| I11 | Add structured telemetry and run diagnostics | Horizontal | P1 | M |
| I12 | Introduce extractor and agent plug-in discovery | Horizontal | P1 | M |
| I13 | Expand code extraction beyond Python | Vertical | P1 | L |
| I14 | Ingest dependency, SBOM, and vulnerability data | Vertical | P1 | L |
| I15 | Improve ownership discovery and organizational risk analysis | Vertical | P1 | M |
| I16 | Add architecture and operational-risk agents | Vertical | P1 | L |
| I17 | Turn the UI into an investigation workspace | Vertical | P1 | L |
| I18 | Prepare the API for multi-user or remote operation | Horizontal | P2 | L |
| I19 | Build an LLM evaluation and safety harness | Quality | P1 | M |
| I20 | Add performance, property, and contract testing | Quality | P1 | M |
| I21 | Generate a machine-readable configuration schema | Docs | P2 | M |
| I22 | Complete contributor, operations, and release documentation | Docs | P1 | M |

## Detailed suggestions

### I01 - Add continuous integration and a single developer check command

**Type:** Quality; **Priority:** P0; **Effort:** S

**Why:** `README.md` documents `pytest`, `ruff check .`, and `mypy strata`, but
the repository contains no CI workflow or checked-in task runner. Local success
therefore depends on each contributor remembering the same commands and Python
environment.

**Work required:**

1. Add a CI workflow that installs `.[dev]` and runs tests, Ruff, and strict
   mypy on the minimum supported Python version and one newer supported version.
2. Add one local entry point such as `scripts/check.py`, a Make target, or a
   `tox`/`nox` session that runs the same checks in the same order.
3. Add a packaging smoke test that builds wheel/sdist, installs the wheel in a
   clean environment, imports `strata`, and runs `strata --help`.
4. Cache dependencies without caching generated project state such as `.strata/`.
5. Enable branch protection only after the checks are stable and deterministic.

**Definition of done:** A clean clone can run one documented command locally,
every pull request runs equivalent checks automatically, and a built wheel passes
the CLI/import smoke test.

### I02 - Unify ingestion and agent-run orchestration

**Type:** Refactor; **Priority:** P0; **Effort:** M

**Why:** `strata/cli/main.py` and `strata/api/services.py` separately load config,
ingest, run agents, project findings, and persist results. The single-agent and
all-agent CLI paths also differ in when they project findings. This duplication
makes it easy for CLI, API, and UI behavior to drift.

**Work required:**

1. Introduce an application service (for example `StrataRuntime`) with explicit
   use cases: `ingest`, `run_agent`, and `run_enabled_agents`.
2. Give it injected graph-store, findings-store, extractor registry, agent
   registry, clock, and LLM-client factory dependencies.
3. Make the service own the complete transaction: config load, ingestion, agent
   selection, finding projection, persistence, and a structured run summary.
4. Reduce Typer commands and FastAPI handlers to input validation, service calls,
   and presentation/serialization.
5. Replace debt/security-specific API service methods with a generic internal run
   method while keeping stable public endpoints until an API-version decision is
   made.
6. Add parity tests that send equivalent CLI and API inputs and compare summaries
   and persisted findings.

**Definition of done:** There is one implementation of the run workflow, CLI and
API produce equivalent state, and adding an agent does not require copying an
orchestration path.

### I03 - Make agent enablement semantics consistent

**Type:** Horizontal; **Priority:** P0; **Effort:** S

**Why:** `agents.security.enabled` is enforced inside the security agent, while
the required `agents.debt.enabled` value is not checked by the debt agent or the
all-agent runner. An all-agent run currently iterates the full registry rather
than an explicitly enabled set. The distinction between "installed",
"configured", and "enabled" is therefore unclear.

**Work required:**

1. Decide and document one rule: explicit single-agent runs either honor
   `enabled` or require a `--force-disabled` override; all-agent runs should skip
   disabled agents.
2. Centralize the rule in the runtime from I02 rather than in individual agents.
3. Return skipped-agent records with a reason so zero findings is not confused
   with a disabled run.
4. Remove agent-specific enablement checks once the central gate exists.
5. Test every combination for `run <name>`, `run all`, and the API.

**Definition of done:** Debt and security obey the same documented state machine,
and run summaries distinguish completed, skipped, failed, and zero-finding runs.

### I04 - Add snapshot reconciliation and deletion semantics

**Type:** Horizontal; **Priority:** P0; **Effort:** L

**Why:** `GraphMutationBatch` only describes upserts. Both graph adapters merge
properties, so a deleted source file, removed service, old label, or obsolete
edge can survive later SQLite ingestion indefinitely. Persistent graph counts can
therefore stop representing the current system.

**Work required:**

1. Add an ingestion run/snapshot identity and record source, repository, and
   observation time on projected entities.
2. Extend the graph mutation contract with explicit node/edge deletes or a
   source-scoped `replace_snapshot` operation.
3. Define reconciliation rules for each source. For example, a successful code
   scan may remove missing files and their contained symbols, while a failed scan
   must preserve the last good snapshot.
4. Define cascading behavior for edges and findings that reference removed
   nodes; enforce referential integrity in both adapters.
5. Apply a whole snapshot atomically in SQLite and emulate the same semantics in
   memory.
6. Add tests for rename, delete, extractor failure, partial repository scan,
   repeated ingestion, and rollback.

**Definition of done:** After a successful re-ingestion, the persistent graph
matches the current source snapshot; failed ingestion leaves the prior snapshot
intact and reports why.

### I05 - Harden local persistence and add schema versioning

**Type:** Horizontal; **Priority:** P0; **Effort:** M

**Why:** `LocalFindingStore` and the LLM cache rewrite JSON files directly. They
have no file locking, atomic replacement, recovery, or payload version. Concurrent
runs or an interrupted write can corrupt state. SQLite also initializes tables
without an explicit application schema version or migration mechanism.

**Work required:**

1. Write JSON state through a same-directory temporary file, flush/fsync it, and
   atomically replace the destination.
2. Add a cross-process lock around read-modify-write operations, with a clear
   timeout error.
3. Add `schema_version` to findings, fixtures, cache, and audit formats; validate
   payload structure at read time and preserve a backup before migration.
4. Introduce SQLite migrations using `PRAGMA user_version` or a migration table.
5. Add corruption handling: actionable errors by default and an explicit repair
   or restore command rather than silently discarding data.
6. Add concurrent-writer, interrupted-write, old-version, and malformed-payload
   tests.

**Definition of done:** Persistence survives process interruption, concurrent
writes cannot silently lose another agent's findings, and every on-disk format
has a tested upgrade path.

### I06 - Split the largest modules by responsibility

**Type:** Refactor; **Priority:** P0; **Effort:** M

**Why:** The debt agent is about 1,345 lines, the security agent about 1,057, the
config loader about 788, and the CLI about 637. Each combines multiple concerns,
which raises review cost and makes isolated extension harder.

**Work required:**

1. Split debt into context/indexing, metric collection, deterministic scoring,
   finding construction, LLM enrichment, and LLM generation modules.
2. Split security into candidate collection, graph signals, verification request
   construction, response validation, and finding/dismissal handling.
3. Split configuration parsing by section and keep cross-reference validation in
   one top-level validator.
4. Move shared CLI option types and renderers out of command registration; use
   the application service from I02 to remove workflow code.
5. Keep the existing public imports as compatibility re-exports during the
   transition.
6. Move tests alongside the new responsibility boundaries without weakening
   end-to-end behavior tests.

**Definition of done:** No public behavior changes, modules have clear ownership,
cyclic imports are absent, and each LLM or scoring component can be tested without
constructing a full CLI/API flow.

### I07 - Add indexed graph queries, traversal, and pagination

**Type:** Horizontal; **Priority:** P1; **Effort:** L

**Why:** Both agents build a full node dictionary and load all edges into memory.
The protocol only supports list-all, type filtering, one outward-neighbor lookup,
and aggregate stats. This limits performance and makes useful graph exploration
awkward.

**Work required:**

1. Design query objects for node/edge type, property predicates, direction,
   cursor pagination, limit, and deterministic ordering.
2. Add efficient incoming and outgoing edge lookups and bounded multi-hop
   traversal with cycle and result limits.
3. Create the corresponding SQLite indexes, including target-edge indexes and
   selected property indexes or normalized columns where justified.
4. Refactor debt/security contexts to request only the subgraph needed for a
   candidate instead of materializing the whole graph.
5. Extend API endpoints with filters and opaque cursors; cap maximum page and
   traversal sizes.
6. Maintain adapter contract tests so memory and SQLite return identical logical
   results.

**Definition of done:** Large graph operations are bounded, agents no longer need
unconditional `list_nodes()`/`list_edges()` calls, and the API can page through
nodes, edges, and findings deterministically.

### I08 - Implement incremental and observable ingestion

**Type:** Horizontal; **Priority:** P1; **Effort:** L

**Why:** Every run scans every file, rereads the Git window, accumulates every
canonical event in a list, sorts it, and applies one batch. The summary only
reports aggregate event/node/edge counts and warnings.

**Work required:**

1. Persist extractor checkpoints such as Git head/window, config hash, incident
   source hash, and per-file content hash plus parser version.
2. Let extractors emit iterators or bounded batches and let projectors apply
   chunks within the snapshot transaction from I04.
3. Skip unchanged inputs while invalidating checkpoints when extractor or schema
   versions change.
4. Capture per-extractor duration, scanned/skipped/changed counts, event counts,
   warning counts, and failure details.
5. Add `--full` and `--explain-plan` modes so users can force rebuilding or see
   what will be scanned and why.
6. Benchmark cold and warm runs on small, medium, and large fixture repositories.

**Definition of done:** A no-change repeat run does materially less work, produces
the same graph, and explains its checkpoint decisions in the run summary.

### I09 - Add finding lifecycle, baselines, and result diffs

**Type:** Vertical; **Priority:** P1; **Effort:** L

**Why:** The findings store only keeps each agent's latest result set and latest
run metadata. Users cannot tell whether a finding is new, persistent, resolved,
accepted, or regressed, and security dismissal records live only on the agent
instance.

**Work required:**

1. Persist immutable runs and associate each finding observation with a run ID,
   while retaining the stable finding ID as the cross-run identity.
2. Add lifecycle states such as `open`, `acknowledged`, `resolved`,
   `false_positive`, and `accepted_risk`, including actor, reason, and expiry.
3. Compute run diffs: new, unchanged, changed severity/confidence, resolved, and
   reopened.
4. Store LLM dismissals as auditable decisions rather than ephemeral state.
5. Add CLI/API/UI flows to compare against the previous run or a named baseline
   and to triage a finding.
6. Ensure snapshot deletion and scoring changes do not incorrectly reuse an
   unrelated finding ID; document identity/version rules.

**Definition of done:** Users can answer "what changed since the baseline?" and
triage results without losing history or editing raw JSON.

### I10 - Add CI-oriented reports, policies, and exit codes

**Type:** Vertical; **Priority:** P1; **Effort:** M

**Why:** Current CLI output is human-readable and commands do not expose a formal
policy gate. CI consumers need stable machine output, source locations, and a way
to fail only on relevant regressions.

**Work required:**

1. Add JSON and SARIF exporters first; optionally add CSV and standalone HTML.
2. Include repository-relative paths, line ranges when known, severity,
   confidence, provenance, evidence, and stable fingerprints.
3. Add policy configuration for minimum severity/confidence, included agents,
   LLM provenance rules, and "new findings only" behavior.
4. Define documented exit codes for success, policy violation, invalid config,
   incomplete ingestion, and execution failure.
5. Add `strata check` and `strata export` commands using the shared runtime.
6. Validate SARIF with a schema/tool and test path handling on Windows and POSIX.

**Definition of done:** A CI job can baseline results, annotate source, and fail
only when a documented Strata policy is violated.

### I11 - Add structured telemetry and run diagnostics

**Type:** Horizontal; **Priority:** P1; **Effort:** M

**Why:** Extractors expose string warnings and most of the application has no
logging. LLM audit records cover token use, but there is no end-to-end run ID or
timing/correlation across ingestion, projection, agents, persistence, and API.

**Work required:**

1. Introduce structured run events with run ID, component, source/repository,
   duration, counts, outcome, and sanitized error information.
2. Configure human-readable CLI logs and JSON logs for automation; never include
   source content, prompts, or API keys by default.
3. Replace ad hoc warning strings with typed diagnostics carrying code, severity,
   source, and remediation while preserving user-friendly rendering.
4. Correlate LLM audit entries with agent and run IDs; report cache hits, tokens,
   and estimated/actual cost when provider data permits.
5. Add readiness checks for writable stores, reachable configured LLM endpoints
   (opt-in), schema compatibility, and graph health.
6. Document retention and redaction behavior.

**Definition of done:** Every execution can be diagnosed from one run ID, and
operators can identify the slow or failed phase without enabling debug prints.

### I12 - Introduce extractor and agent plug-in discovery

**Type:** Horizontal; **Priority:** P1; **Effort:** M

**Why:** Built-ins are registered in tuples/dictionaries in
`IngestionService` and `strata.agents.runtime`. Adding an extension requires
editing core code even though public extractor and agent protocols already exist.

**Work required:**

1. Define versioned extension metadata: name, kind, implementation, compatible
   Strata API version, required config section, and emitted/required graph types.
2. Discover Python entry points for `strata.extractors` and `strata.agents`, while
   preserving an explicit injection path for tests and embedded use.
3. Validate duplicate names, dependency compatibility, and contract conformance
   at startup with actionable errors.
4. Add namespaced extension configuration without weakening strict validation of
   built-in sections.
5. Add `strata plugins list/doctor` and include plug-in versions in run provenance.
6. Publish a minimal separately installable example extension and compatibility
   tests.

**Definition of done:** A third party can install and configure a new extractor or
agent without modifying the Strata package, and each run records exactly which
extension version participated.

### I13 - Expand code extraction beyond Python

**Type:** Vertical; **Priority:** P1; **Effort:** L per language family

**Why:** File discovery is language-neutral, but modules, symbols, imports,
calls, inheritance, and source slicing use Python's `ast`. This limits Strata's
value for polyglot systems and makes some security signals Python-specific.

**Work required:**

1. Separate language-neutral file inventory from language analyzers behind a
   parser protocol with a common symbol/relationship result model.
2. Add language detection and configurable include/exclude rules that respect
   ignore files and generated/vendor classifications.
3. Select the next language from real target repositories; TypeScript/JavaScript,
   Java/Kotlin, Go, and C# are plausible candidates, not an automatic sequence.
4. Use a maintained parser or language server when possible and record parser
   confidence for unresolved/dynamic relationships.
5. Make source-location data first-class in graph nodes so `SourceLocator` is not
   Python-AST-specific.
6. Add cross-language call/import fixtures and define how external and ambiguous
   symbols are represented.

**Definition of done:** One selected non-Python ecosystem produces files,
symbols, imports, and useful relationships under the same graph contract, with
documented accuracy limits.

### I14 - Ingest dependency, SBOM, and vulnerability data

**Type:** Vertical; **Priority:** P1; **Effort:** L

**Why:** Current `Resource` nodes come from manually declared service
`depends_on` strings. Strata does not distinguish package versions, environments,
direct/transitive dependencies, licenses, or known vulnerabilities.

**Work required:**

1. Add extractors for a deliberately small first set of lockfiles and/or CycloneDX
   or SPDX SBOM input.
2. Model `Package`, `PackageVersion`, and `Vulnerability` separately and add
   dependency-scope/directness edges with package URL identifiers where possible.
3. Keep vulnerability intelligence ingestion provider-neutral and record source,
   fetched-at time, aliases, fix versions, and stale-data status.
4. Add an agent that combines exploitability/severity, reachability evidence,
   service criticality, ownership, and incident context without claiming runtime
   reachability when only manifest evidence exists.
5. Add license-policy and stale/unpinned dependency checks as separate signals.
6. Add offline fixture support so tests and deterministic runs do not depend on a
   live vulnerability service.

**Definition of done:** Users can trace a vulnerable package version to the
repositories, services, teams, and capabilities it may affect, with explicit
evidence quality.

### I15 - Improve ownership discovery and organizational risk analysis

**Type:** Vertical; **Priority:** P1; **Effort:** M

**Why:** Service ownership and team members are manually declared in
`strata.yml`; file-level ownership is inferred from Git authorship. Strata does
not ingest CODEOWNERS or represent ownership confidence, time decay, aliases, or
review responsibility.

**Work required:**

1. Add CODEOWNERS ingestion with ordered pattern matching and repository-relative
   file ownership edges.
2. Add configurable identity aliases so multiple Git emails map to one engineer
   without exposing unnecessary personal data.
3. Distinguish declared owner, recent contributor, primary maintainer, and reviewer
   relationships; attach source and confidence.
4. Add time-decayed contribution/share metrics and flag orphaned code, single-
   maintainer hotspots, ownership mismatch, and critical services with no active
   owner.
5. Surface the ownership chain from file to team/service/capability in finding
   evidence and UI.
6. Document privacy, retention, hashing/pseudonymization, and opt-out choices for
   contributor data.

**Definition of done:** Ownership findings explain which ownership source was
used and can distinguish "no declared owner" from "no recent contributor."

### I16 - Add architecture and operational-risk agents

**Type:** Vertical; **Priority:** P1; **Effort:** L, delivered one agent at a time

**Why:** The graph already connects services, capabilities, dependencies,
ownership, code, history, and incidents, but the built-in analyses cover only
technical debt and security review candidates.

**Candidate agents:**

1. **Blast-radius agent:** rank services/resources whose failure reaches many
   services or high-value capabilities; handle cycles explicitly.
2. **Ownership-gap agent:** find critical nodes without an accountable team or
   with ownership evidence that conflicts across sources.
3. **Incident-recurrence agent:** group repeat incidents by service/file and find
   unresolved structural patterns, while exposing link confidence.
4. **Change-risk agent:** combine diff scope, churn, test relationships,
   dependency centrality, ownership, and incidents for a commit or pull request.
5. **Architecture-drift agent:** compare observed imports/calls/dependencies with
   declared boundaries and approved exceptions.

**Work required for each agent:** Write a short threat/decision model, specify
required graph data and missing-data behavior, define transparent deterministic
signals, calibrate thresholds on fixtures/real repositories, emit evidence-backed
recommendations, add evaluation tests, and expose the agent through the common
runtime rather than adding bespoke CLI/API code.

**Definition of done:** The selected agent has an explicit accuracy contract and
evaluation set; it does not convert missing evidence into false certainty.

### I17 - Turn the UI into an investigation workspace

**Type:** Vertical; **Priority:** P1; **Effort:** L

**Why:** The UI currently lists findings, shows finding detail, and displays graph
counts. It has no filtering, pagination, node detail, relationship exploration,
run comparison, or triage controls.

**Work required:**

1. Add server-side filters for severity, agent, provenance, verification status,
   lifecycle state, repository/service/team, and run.
2. Add deterministic pagination and sharable query-string state.
3. Add node pages showing properties, incoming/outgoing relationships, linked
   findings, and safe repository-relative source locations.
4. Add a bounded graph explorer focused on a selected node; never send the whole
   graph to the browser.
5. Add run-diff and triage views after I09, including reasons and audit history.
6. Move the large inline stylesheet into packaged static assets, add accessible
   focus/contrast/table behavior, and test narrow screens and keyboard navigation.
7. Add template security checks and a Content Security Policy before introducing
   client-side graph libraries.

**Definition of done:** A user can start from a new finding, inspect its evidence
and neighborhood, identify the responsible service/team, and record a decision
without using the raw JSON store.

### I18 - Prepare the API for multi-user or remote operation

**Type:** Horizontal; **Priority:** P2; **Effort:** L

**Why:** API requests accept server-local config and findings paths, run expensive
work synchronously, and use mutable in-process service state. There is no auth,
tenant/project boundary, rate limit, request-size policy, or job model. This is
appropriate for localhost use but unsafe as a remotely exposed service.

**Work required:**

1. Decide whether remote/server mode is a real product goal. If not, explicitly
   document and enforce localhost-only operation by default.
2. Replace arbitrary client-supplied filesystem paths with server-registered
   project IDs and allowlisted roots.
3. Introduce durable background jobs with queued/running/succeeded/failed/canceled
   states and per-project concurrency controls.
4. Separate project graph/finding state rather than replacing one global in-memory
   snapshot on each request.
5. Add authentication, authorization, audit events, rate limits, timeouts, request
   size limits, and secret-safe error handling appropriate to the deployment.
6. Version the public API and add OpenAPI compatibility/contract tests.
7. Add graceful SQLite connection lifecycle and choose a more suitable shared
   store before supporting multiple processes.

**Definition of done:** Remote requests cannot select arbitrary server files or
overwrite another project's state, long runs are jobs rather than blocked HTTP
requests, and access decisions are audited.

### I19 - Build an LLM evaluation and safety harness

**Type:** Quality; **Priority:** P1; **Effort:** M

**Why:** Strata already validates structured output, bounds source slices, tracks
provenance, caches responses, limits tokens, and can replay fixtures. It still
lacks a repeatable way to measure whether a prompt/model change improves grounded
accuracy or regresses dismissal/recommendation behavior.

**Work required:**

1. Create versioned deterministic and adversarial evaluation cases with expected
   retain/dismiss/uncertain outcomes, allowed evidence, and recommendation
   constraints.
2. Measure schema-valid response rate, grounding violations, false dismissal,
   false confirmation, abstention, latency, cache behavior, and token/cost usage.
3. Add prompt-injection fixtures inside comments/source text and verify that data
   cannot redefine instructions or expand allowed node/source scope.
4. Compare prompt/model candidates without replacing the approved baseline until
   explicit thresholds pass.
5. Make broad `except Exception` fallback paths observable by reason while keeping
   deterministic degradation safe.
6. Redact or hash sensitive source metadata in fixtures/audit records and define
   retention rules.

**Definition of done:** Any prompt or model upgrade produces a comparable report
and fails automated gates when grounding or false-dismissal limits regress.

### I20 - Add performance, property, and contract testing

**Type:** Quality; **Priority:** P1; **Effort:** M

**Why:** The current suite is broad, but the repository has no benchmark suite,
coverage policy, property-based invariant tests, or CI adapter matrix beyond what
individual tests encode.

**Work required:**

1. Add coverage reporting and ratchet thresholds per package; prioritize branches
   in persistence, config error handling, source security, and LLM fallbacks.
2. Add property tests for deterministic IDs, projector order independence,
   idempotent mutation application, serialization round trips, and path
   containment.
3. Expand shared `GraphStore` contract tests to cover reconciliation,
   transactions, directionality, pagination, and close/lifecycle behavior.
4. Add fault-injection tests for malformed Git output, interrupted files, SQLite
   locks, partial extractor failures, corrupt cache/store data, and LLM timeouts.
5. Add benchmark fixtures and budgets for ingestion, graph queries, and agents;
   report trends before enforcing hard gates.
6. Run a small CLI/API/UI end-to-end test from an installed wheel.

**Definition of done:** Core invariants are tested independently of examples,
memory and SQLite pass one adapter contract, and measurable performance
regressions are visible in pull requests.

### I21 - Generate a machine-readable configuration schema

**Type:** Docs; **Priority:** P2; **Effort:** M

**Why:** Configuration is represented by dataclasses plus a large hand-written
YAML parser and separate Markdown tables/template text. Adding a field requires
several manual edits and editor tooling cannot discover the schema.

**Work required:**

1. Choose one schema source of truth: typed validation models, dataclass metadata
   plus a generator, or a checked-in JSON Schema validated against the loader.
2. Generate JSON Schema with descriptions, defaults, enums, numeric constraints,
   and extension namespaces; publish a stable schema URL when releases exist.
3. Add `strata config schema` and a commented minimal/full template generator.
4. Test that documented keys/defaults and generated examples agree with runtime
   parsing.
5. Add migration diagnostics for renamed/deprecated fields with versions and
   suggested replacements.
6. Preserve cross-reference validation (service/team/capability IDs), which JSON
   Schema alone cannot fully express.

**Definition of done:** Editors can validate and complete `strata.yml`, config
docs/templates are checked against one source, and schema evolution has a
documented compatibility rule.

### I22 - Complete contributor, operations, and release documentation

**Type:** Docs; **Priority:** P1; **Effort:** M

**Why:** The existing architecture, config, extractor, agent, CLI, and API/UI docs
are a strong usage reference. Missing are the project-level workflows that help a
new contributor make safe changes and an operator recover state.

**Work required:**

1. Add `CONTRIBUTING.md` with environment setup, the single check command from
   I01, branch/commit expectations, module ownership, and the public-behavior docs
   checklist.
2. Add a testing guide covering fixture design, deterministic clocks/IDs, fake
   LLM recordings, adapter contracts, and when integration tests are required.
3. Add an operations guide for files created under `.strata/`, backups, locking,
   schema upgrades, corruption recovery, LLM audit retention, and safe cleanup.
4. Record important choices as short ADRs: canonical events, flat string
   properties, deterministic IDs, findings outside/inside the graph, SQLite, and
   LLM grounding boundaries.
5. Add a privacy/security document for Git identities, incident summaries, source
   sent to LLMs, API keys, local-server assumptions, and data retention.
6. Add changelog, semantic-versioning/deprecation policy, release checklist, and
   automated package publishing only after wheel smoke tests pass.
7. Add one realistic example project and a tutorial that follows data from source
   through event, graph edge, finding evidence, CLI, API, and UI.

**Definition of done:** A new contributor can set up, test, and extend Strata
without tribal knowledge; an operator can identify, back up, migrate, and recover
every persistent artifact.

## Suggested first milestone

A coherent first milestone would combine **I01, I02, I03, I05, and the first
slice of I06**. That milestone is intentionally horizontal: it makes current
behavior easier to trust and creates one place to add lifecycle, export, and new
agent features later. Keep I04's data model in view during I05 so persistence
formats do not need an immediate second redesign.

Proposed milestone exit criteria:

- Pull requests automatically run tests, lint, types, and packaging checks.
- CLI and API use one runtime workflow.
- Agent enabled/skipped behavior is explicit and tested.
- Findings/cache writes are atomic, locked, and versioned.
- The largest agent modules have clear internal boundaries without public API
  breakage.
