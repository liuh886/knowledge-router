# Runtime layout and source ownership

This document describes where rules, executable code and durable state live. It is a
portable description; substitute your own Vault and state-root paths.

## Knowledge Router

| Role | Location | Treatment |
|---|---|---|
| Agent operating instructions | `SKILL.md` | How to invoke commands and interpret results |
| Architecture/safety/routing contracts | `references/architecture.md`, `safety_contract.md`, `routing_protocol.md`, `context_protocol.md` | Hard mutation restrictions are enforced by code, not just prose |
| Executable behavior | `scripts/` | Discovery/matching in `context_manager.py`; storage in `context_store.py`; events in `context_events.py`; writes only through `capture_broker.py` / `secure_io.py` |
| Read/evidence domain | `scripts/fts_indexer.py`, `taxonomy_scanner.py`, `vault_doctor.py`, `context_assembler.py`, `quality_analyzer.py` | Read-only projections and diagnostics |
| Project catalog | `scripts/project_adapter.py` | Read-only Git metadata/docs; no project code is executed |
| Recovery | `scripts/runtime_backup.py` | Allowlisted source/runtime checkpoints and isolated restore |
| Original knowledge | your Vault root | Human-owned source of truth; never restructured by the tool |
| Read-only project sources | your Git project library | Only Git metadata and selected docs are indexed |

## External state root

Production state defaults to `~/.knowledge-router/vaults` (or legacy `~/.ductor/vaults`,
configurable via `KNOWLEDGE_ROUTER_STATE_ROOT`) and is deliberately kept outside the Vault.
The compatibility `--state-root` option accepts only the operating-system temporary directory tree
for isolated tests.
It contains:

- `registry.json`: Vault roots, write policy, active index/catalog pointers.
- `<vault-id>/context_definitions.json`: active full definition set plus retained versions
  and source baselines.
- `taxonomy.json`, `index.<generation>.db`, `projects.<generation>.db`: rebuildable
  projections. The registry chooses the active generation; newest filename is not authority.
- `maintain_audit.jsonl`: maintenance run receipts, not a running scheduler.
- `plan.<id>.json`, `mutations.sqlite3`: frozen capture payloads and the broker recovery journal.
- `workflow.<request-key-hash>.json`: durable command-intent binding to one frozen plan;
  retries reuse its target, timestamp and source basis. Included in runtime backups.
- `context-event.<id>.plan.json|.applied.json|.completed.json`: one broker plan bound to
  multiple Contexts, its application and index completion.
- `context_delivery.jsonl`: optional local-sink delivery ledger created only by an explicit
  `contexts deliver --sink ...`.

Indexes, caches, locks and staging files are rebuildable and are never treated as
authoritative backups. Durable definitions, plans, receipts and the mutation journal are.

Schema 3 edit plans also retain complete original bytes (`original_base64`) for reconciliation;
do not discard them as an index cache. `mutation_service.py` owns commit/index completion for
generic capture, Context events and the optional memory application. `memory_service.py` owns
workflow intent binding; `triage_engine.py` has no source mutation capability. The architecture
decision and recovery limits are recorded in ../docs/decisions/001-unified-memory-workflows.zh.md.

## Boundary between configuration and loaded behavior

A readable skill directory does not mean a runtime has loaded the code. `status --json`
reports `installed` and `loaded` facts it can verify and leaves service enablement
explicit rather than inferring it from files on disk. Notification delivery remains
`configured=false` until an explicit local sink run records a ledger.

## Ductor integration (optional)

The optional Ductor adapter is the workspace bridge in `integrations/ductor/knowledge_router.py`.
It forwards explicit CLI arguments to the installed skill with the same Python interpreter,
without shell interpolation, and never falls back to an unrelated retrieval backend. A host
runtime that embeds the Router may additionally provide a read-only conversation hook; that
hook is opt-in, bounded, and must fail closed (disclose retrieval unavailable rather than
return empty evidence). See `TASKS.md` for the activation/rollback procedure.

## Rule handling

Explicit current-state declarations are stored in canonical event Markdown and the matching
external event plan. `context_state.py` rebuilds the view on demand; there is no second
mutable state database. Corrections reference replaced event ids. Lifecycle retirement is a
declaration, never a physical deletion. Legacy note prose is not automatically converted
into explicit declarations.

Vault `*.workflow.md` documents are evidence/descriptions, not executable automation.
Their path claims may be stale.

## Frozen runtime releases & operations

- **Frozen runtime selection**: Installed launchers and packaged console calls select the verified frozen runtime recorded in `references/local_source.json` when configured; do not patch stale parallel scripts. `--runtime-info` discloses the executing fingerprint; `runtime status` discloses the selected release (read that release's `SKILL.md`/`references/` for its operating contract). Direct `python <editable-repo>/scripts/knowledge_router.py` remains explicit development mode, and `KNOWLEDGE_ROUTER_SOURCE_MODE=1` opts packaged calls into source mode. Source edits require an explicit `runtime build` → `verify` → `activate` cycle (or `rollback`) to reach the active runtime. See [docs/runtime-releases.zh.md](../docs/runtime-releases.zh.md).
- **Maintenance cycles**: `maintain --vault NAME --with-tick --json` runs the sequential cycle (external index refresh/audit → link/orphan diagnostics → `contexts tick`), writes durable started/completed/failed receipts, updates the successful baseline only after a validated complete cycle, and serializes same-Vault callers. `maintain --all [--audit-only] --json` runs attached Vaults in stable order without one failing Vault suppressing later ones; `--details` / `--detail-limit N` control forensic expansion.
- **Backups & checkpoints**: `checkpoint --source-root <skill-root> --backup-root <dir>` and `backup --vault NAME --backup-root <dir>` archive only allowlisted Router files/state (excluding rebuildable indexes and locks). `restore --archive <zip> --target <temp-target>` verifies/rehearses only into an isolated target and never overwrites live state.
- **Latency benchmarking**: `python scripts/context_latency.py --state-root <state> --vault NAME --selector <context-id> --query "..." --budget-ms <budget>` reports process-inclusive p50/p95 and failures; any supplied budget is machine/Vault-specific, not a universal SLA.
