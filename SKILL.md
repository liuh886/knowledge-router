---
name: knowledge-router
description: Source-cited retrieval, capture, Forest arbitrary-material ingestion/structuring/internalization (`200_Area` living trees), and Context maintenance over local vaults; local literature discovery, critical evidence review, cross-document synthesis and manuscript research.
---

# KnowledgeRouter

Use `scripts/knowledge_router.py` as the stable entry point. All registry, taxonomy, index,
audit, and idempotency data stays outside Vaults under `~/.knowledge-router/vaults` by default
(with seamless legacy fallback to `~/.ductor/vaults`, or overridden via `KNOWLEDGE_ROUTER_STATE_ROOT`).

## Architecture map (four-layer hierarchy)

KnowledgeRouter separates raw capture, living synthesis, external evidence, and governance views so new knowledge always has one unambiguous home:
1. **Raw Intake & Domain Ledgers (`streams`)**: `000_Inbox/{idea,memo,todo}` and protected `Biography/` / `Investment/` streams record raw facts and ledgers only.
2. **Primary Living Knowledge Layer (`forest`)**: `200_Area/<Tree>/` pure domain Book/Wiki trees (`type: branch` chapters + terminal heading leaves) with `<Tree>/_资料/` companion evidence (`_` prefix excluded from branch scans). **For any knowledge absorption, tree/branch expansion, or traditional-note conversion task, read [references/forest_protocol.md](references/forest_protocol.md) first** (`2 containers · 3 bands · 1 MOC`, 3-step `Tree → Branch → Leaf` routing, and 4-step `判 → 拆 → 炼 → 验` conversion SOP).
3. **External Literature Evidence (`research`)**: Read-only external library mirrors, chunk indexes, and source-cited synthesis; distilled insights promote into `forest`.
4. **Scoped Governance & Read-Only Views (`contexts`)**: Scoped briefs, link/quality diagnostics, and maintenance agendas; external compiled cards (`<vault>_compiled/`) and knowledge pages (`<vault>_knowledge/`) are opt-in read-only audit/review derivatives and do not compete with `forest` as the primary living shelf.

## Forest intake & internalization (primary knowledge workflow)

When the user drops external files (`.pdf`, `.txt`, `.md`, Office docs, HTML, web articles, or notes) to absorb and internalize into the knowledge base, route to **Forest** (`200_Area/<Tree>/`, NOT legacy folders via bare `capture`). Follow [references/forest_protocol.md](references/forest_protocol.md) and its calibration assets:
- Voice anchor ("自然流畅的网络专栏风"): [assets/forest/voice_calibration.md](assets/forest/voice_calibration.md)
- Mandatory 1-screen pre-write blueprint: [assets/forest/intake_blueprint_template.md](assets/forest/intake_blueprint_template.md)
- 6-point pre/post-commit QA rubric: [assets/forest/style_qa_checklist.md](assets/forest/style_qa_checklist.md)
- Multi-source topic clustering & synthesis SOP: [assets/forest/multi_source_synthesis_sop.md](assets/forest/multi_source_synthesis_sop.md)
- Multi-source zero-download scan & dropzone SOP: [assets/forest/dropzone_scan_sop.md](assets/forest/dropzone_scan_sop.md)
- Lossless migration & refurbishment audit rubric: [assets/forest/lossless_audit_rubric.md](assets/forest/lossless_audit_rubric.md)

When facing large/mixed external folders, cloud drives, or dropzones, run `kr forest scan <paths...> --vault <name> [--exclude-dir ...] [--hash-local] [--json]` first for zero-download metadata triage (4 buckets + `ledger` status + folder campaign summary) before running `ingest`.

End-to-end intake & refurbishment cheatsheet (`扫 → 收 → 判 → 蓝图确认 → 拆炼写 → 验与闭环`):

```bash
# 0. Pre-intake read-only scan & 4-bucket triage for mixed folders / cloud drives / dropzones (zero cloud download)
python scripts/knowledge_router.py forest scan "<source-dir>" ["<dropzone-dir>"] --vault <name> [--exclude-dir <dir>] [--max-depth <N>] [--hash-local] [--include-skipped] --json
# 1. Ingest & parse single file or multi-source batch/directory (UTF-8/GB18030, PDF, Office, HTML, clustering + MinerU hint)
python scripts/knowledge_router.py forest ingest "<external-path>" --vault <name> --json
python scripts/knowledge_router.py forest ingest "<path1>" "<path2-or-dir>" --vault <name> --json
# 2. Suggest target Tree / Branch / overlapping leaves & check dedup status
python scripts/knowledge_router.py forest suggest "<topic-or-summary>" --file "<external-path>" --vault <name> --json
python scripts/knowledge_router.py forest ledger list --vault <name> --json
# 3. Present 1-screen Pre-Write Intake Blueprint to user and wait for confirmation
# 4. Offload heavy tables/images/raw PDFs to 200_Area/<Tree>/_资料/ (read-only copy; source untouched)
python scripts/knowledge_router.py forest attach "<external-path>" --tree <Tree> --vault <name> --json
# 5. Write distilled column-voice leaves (single branch, targeted section, or batch transaction)
python scripts/knowledge_router.py forest add-branch <Tree> <Branch> --vault <name> --body @draft.md
python scripts/knowledge_router.py forest add-leaf <Tree> <Branch> --vault <name> --under "<Section>" --heading "<Leaf>" --body @leaf.md
python scripts/knowledge_router.py forest add-leaves <Tree> <Branch> --vault <name> --spec @leaves.json
# 6. Verify structure, refresh two-level _MOC.md, record external provenance ledger, and audit quality/redundancy
python scripts/knowledge_router.py forest check --vault <name> --json
python scripts/knowledge_router.py forest moc sync --vault <name> --json
python scripts/knowledge_router.py forest ledger record --tree <Tree> --branch <Branch> --source "<external-path>" --vault <name> --json
python scripts/knowledge_router.py forest audit --vault <name> --json
```

## Runtime and authoring basis

Installed launchers and packaged console calls select the verified frozen runtime recorded in
`references/local_source.json` when configured. `--runtime-info` discloses the executing fingerprint;
`runtime status` discloses the selected release. Read that release's SKILL/references for its operating
contract. Direct `python <editable-repo>/scripts/knowledge_router.py` remains explicit development mode;
`KNOWLEDGE_ROUTER_SOURCE_MODE=1` opts packaged calls into source mode. Source edits require a new
build/verify/activate cycle to reach the active runtime. See docs/runtime-releases.zh.md.

Before writing a knowledge-page draft, use `contexts page basis SELECTOR --vault NAME --json` and
retain `source_snapshot_sha256`; include `--content-file` when citations extend outside scope.
Review those inputs, then publish with `--expected-source-snapshot HASH`. A mismatch requires
re-reading/reviewing against a new basis. Omitted/legacy bases remain explicitly unverified;
preparing a new hash alone does not review prose or establish semantic support.

## Local literature research (absorbed workflow)

For shared Vault/Context/research/repository queries, read references/evidence_contract.md.
Use `query TEXT --vault NAME [--context ID] [--lib LIBRARY] [--projects] --json` or explicit
`--lib` selections without a Vault. The common `evidence` record is additive in legacy responses;
query returns it directly. `source.id` is path identity, source SHA256 is bytes, and parser/projection
versions are separate. Source currency, extraction completeness and caller judgement are independent.
Unknown check timestamps remain null. Use `evidence expand --record-file JSON --evidence-id ID`
or `research expand CHUNK_ID --lib NAME` for version-checked adjacent context. Respect native
locator/line scope; Excel coordinate context is only a header/row-label candidate. A changed source
requires re-querying. Candidate/display/budget truncation and incomplete extraction remain explicit.

For literature reviews, academic manuscript review, policy/report comparison, supporting and
contrary evidence, or knowledge-gap/hypothesis work, read
[references/research_protocol.md](references/research_protocol.md), then
[references/research_evidence.md](references/research_evidence.md) when assessing evidence.
KnowledgeRouter owns this complete workflow, its tools and templates; do not invoke a separate
literature-research skill or maintain a second implementation.

Use Quick for specific facts/clauses; Deep for mechanisms, competing explanations and synthesis.
Search explicit local scope first; parse selected files on demand. Use `research attach <external directory> --name <name> [--sources <paths...>]` to register a persistent research library in the state registry, `research list`, `research mirror`, `research search`, `research extract`, `research synthesize`, and `research office inspect|verify` through the same CLI. `research --help` describes arguments. Research does not require attaching a Vault or a Context.

The library is a persistent evidence layer. Its source/version/chunk identities, verified native
locators and research workflow are independent of QMD. Read
[references/research_retrieval_contract.md](references/research_retrieval_contract.md) when selecting
or replacing a backend. Mirror sync incrementally builds a reusable chunk index; queries retrieve
candidates and verify only hit sources. Prefer stored chunk references over repeatedly reading a
folder. Use `research attach` to bind a persistent research library; registered libraries allow omitting `--mirror-dir` across search, mirror, index and extract. Use `research index` for explicit repair/rebuild and `research extract <chunk_id>` to reopen evidence. Source freshness covers returned sources, not the entire live library.

QMD is optional BM25 candidate retrieval; do not auto-register source scopes/QMD collections,
download embedding models or upload
files. Office files use OfficeCLI. Hash/locator verification is not semantic support: relations
remain unassessed until explicitly evaluated; missing print pages/years stay unknown. Deliberately
look for contrary evidence without inventing it. Mirrors/reports stay outside Vaults; existing
broker policy governs any requested Vault capture. No manuscript changes occur during inspection.

## Start

Attach and index a Vault without changing any path or byte inside it:

```bash
python scripts/knowledge_router.py attach "/path/to/vault" --name personal
```

Attach the Vault and its Git project library in one command when both are in scope:

```bash
python scripts/knowledge_router.py attach "/path/to/vault" --name personal --projects-root "/path/to/GitHub"
```

Enable capture only when the user wants it:

```bash
python scripts/knowledge_router.py attach "/path/to/vault" --name personal --write-policy append-create --capture-mode auto
```

Production state defaults to `~/.knowledge-router/vaults` (or legacy `~/.ductor/vaults`,
or configured via `KNOWLEDGE_ROUTER_STATE_ROOT`). The compatibility `--state-root` option accepts
only the operating-system temporary directory tree for isolated tests.

## Operate

- Memory workflows use the same broker and projection completion as generic capture. The default
  policy is `off` (including scaffold); `append-create` authorizes only prefix-preserving appends
  and exclusive creates. An explicit `inbox append idea|memo|todo TEXT` or `contact append TARGET TEXT`
  commits, or accepts `--preview` to freeze a plan only. Use `--idempotency-key` for retriable intents.
  Runtime parent directories must exist. Appends never reformat earlier sections; repeated trailing
  month/Log headings are intentional. Only the newly captured task is classified.
- Historical `triage todo` is preview-first. Applying its full-document plan requires the separate
  `reviewed-edit` policy. Source hash/length, original bytes and final payload are frozen; later
  edits refuse commit. Never treat `append-create` as authorization for a rewrite. See
  [ADR-001](docs/decisions/001-unified-memory-workflows.zh.md) and safety_contract.md for the explicit
  in-place edit/interruption boundary.
- Ambiguous contact names/aliases are not write authority. Pass an exact Vault-relative contact
  `.md` path when names collide. Templates and linked sources are excluded.
- `applied_pending_index` means content was already committed but the projection failed. Exit code
  is 2. Retry the returned frozen plan id with `capture --commit --plan-id ID`, or the same workflow
  intent key; do not create a replacement capture. Context commit similarly resumes its event id.
- `inbox drain` is the explicit legacy Quick Capture import. It preserves buffer source bytes and
  task completion, uses durable intent keys and can be retried. Capture/triage never trigger it.
- `brief TOPIC --budget-tokens N` budgets the complete emitted JSON using the disclosed estimate.
  Citations, metadata and Markdown count; omitted sources are reported. This is not a tokenizer.

- Scheduler/monitor callers use `contexts tick --vault <name> --json` for one combined
  maintenance and due-follow-up poll. It includes Context ids from applied events as well
  as registered definitions. Incomplete reads/limits return exit 2, never a false clear.
  `fingerprint` excludes check time; compare it only after a complete scan. Output truncation
  and scan incompleteness are distinct. A poll is not a notification delivery receipt.

- Capture a follow-up with the usual explicit target/Context arguments plus
  `--followup-id <stable-id> --followup-title <title> --due-at <ISO-timestamp-with-offset>`.
  `--state-context <linked-id>` selects the owning Context; default is primary.
  Use `--followup-status done|cancelled|open` and `--replaces <previous-event-id>` for
  completion, cancellation, reopening or rescheduling. These are append-only event updates.
- `contexts followups <context-id> --due-only --json` lists due items and unresolved
  conflicts; omit `--due-only` for all recorded statuses. Capture accepts supported Chinese
  dates such as `--due-at 明天上午9点 --timezone Asia/Shanghai` and displays `due_resolution`.
  Date-only, missing timezone and ambiguous DST times fail; do not guess missing details.
  Reuse the frozen event id for commit/retry rather than re-resolving a relative date later. Listing is not
  scheduling: no notification or timer is created by these commands.

- `contexts deliver --sink <absolute-path> --vault <name-or-id> --json` is the explicit local
  delivery boundary for due follow-ups. It writes a durable pending receipt before appending
  one JSONL notification, then records delivered/failed outcomes. Re-running is idempotent by
  notification id; `--retry-failed` opts into another attempt. Closed or replaced follow-ups
  cancel undelivered intents. The sink must be outside both the Vault and external state. This
  is a verified local sink only; Telegram/Matrix/Ductor transport delivery remains a separate
  adapter and is never implied by `contexts tick`.

- `contexts due --vault <name> --json` returns an opt-in maintenance review queue.
  Registered definitions may include `maintenance` with `enabled` (boolean),
  `review_interval_days` (1-3650), and `check_source_changes` (boolean). Missing policy
  means no periodic maintenance assumption. This command neither repairs nor sends alerts.
  A verified `reviewed_at` state declaration must carry a timezone-aware ISO timestamp;
  file modification time does not count as review. Conflicts and invalid dates require review.

- Read explicitly recorded state with `contexts state <context-id> --vault <name> --json`.
  State declarations can accompany `contexts capture` using `--state-field status
  --state-value <value> --state-context <linked-id>`. For corrections, repeat
  `--replaces <previous-event-id>` for every conflicting declaration being superseded.
  Use `--state-field lifecycle --state-value retired` (or `active`) for logical retirement
  (or reopening). These remain preview-first broker captures, never physical deletion.
  Unresolved declarations yield conflicts; unavailable source evidence yields no current value.

- Read a named Context with `contexts brief <name-or-id> --query <question> --vault <name>`.
  Omit `--query` for a bounded overview; add `--json` for structured citations. This reads
  live scoped sources plus linked event sources, verifies hashes and abstains on a gap.
  It returns extractive evidence, not a reconciled current-state judgment. Name ambiguity
  requires the exact Context id; do not silently choose a same-name person or project.

- For functional Context questions or maintenance planning, start with
  `python scripts/knowledge_router.py contexts discover --vault <name> --json`.
- Preview all named Context impacts (Daily, Project, Contact and custom types) with
  `python scripts/knowledge_router.py contexts plan "<text>" --vault <name> --json`.
  Use `--definitions <json-path>` for explicit purposes, aliases and multiple source scopes.
  Inferred Contexts are candidates, not write authority. M1 previews do not commit events
  or schedule detected follow-ups. Read `references/context_protocol.md` for these limits.
  Continue to use source search for relevant historical answers; scope samples are not briefs.
- Save explicit functional definitions with `contexts register --definitions <json-path>
  --vault <name> --json`. Initial registration expects revision 0. Revisions replace the
  active definition set but preserve prior versions; use `--expected-revision N` for updates.
  Discovery and planning reuse saved definitions automatically. A per-call `--definitions`
  remains a temporary override and does not change the registered version.
- Refine a Context's membership with optional `include`, `exclude` and `tags` in its
  definition. `include`/`exclude` are Vault-relative path prefixes (a note must match an
  `include` when present and must not match any `exclude`); `tags` requires the note's
  frontmatter `tags`/`tag` to contain one of the listed values (nested tags match their
  parent, e.g. `Contact/Person` satisfies `Contact`). Filters apply consistently to
  discovery, briefs, drift checks and `contexts links`; they never rewrite a note.
- A Context brief boosts passages that a topic anchor links to (graph affinity) when a
  stored `link_graph.json` exists. It reports `graph_affinity_used` and
  `graph_affinity_source_count`; without a stored graph, ranking is unchanged.
- Use `contexts check --vault <name> --json` to compare current source paths/content against
  the registered baseline. A changed source may be an ordinary edit; it is not automatically
  a quality defect. Checks do not repair notes, guess moved paths or reset the baseline.
- Read one Context's resolved wikilink neighbourhood with
  `contexts links NAME_OR_ID --vault <name> [--rebuild] [--json]`. It reports the topic
  anchors (MOC/index notes), related Contexts ranked by crossing links, hub notes and
  cross-scope bridges. The graph is a rebuildable external projection (`link_graph.json`)
  over links the Vault already states; `--rebuild` refreshes it from a live scan instead of
  reusing the stored generation. Attachment embeds are counted separately and never become
  note edges. No relationship is inferred from co-occurrence, and no Vault source is written.
- Assemble a compiled Context card with `contexts compile NAME_OR_ID --vault <name> [--query T]
  [--json]`. It returns a read-only bundle: recorded state, open follow-ups, topic anchors,
  bounded cited evidence and a Markdown scaffold whose prose must be written only from those
  sources. The query defaults to the Context name plus aliases, so evidence is about the Context.
  It never synthesizes a judgement and writes nothing.
- Write the reviewed card with `--save --content-file <path> [--name <file.md>] [--overwrite]`.
  This writes into an external compiled area (default `<vault>_compiled/` beside the Vault;
  override with `--out-root`) and never touches the Vault, so no write policy is involved. A
  target inside the Vault or inside an Obsidian Vault is refused.
  Every save records its real output path, the Context definitions fingerprint and the exact
  `{source path: checksum}` set it was built from, so review can later report it as
  `compiled_card_stale` (sources added, removed or edited), `compiled_card_scope_changed` (the
  Context was re-scoped), or `compiled_card_missing` — for custom `--out-root`/`--name` locations too.
  Cards written before this record existed keep a default-path modification-time fallback, and
  are reported as `compiled_card_unregistered`: an older file timestamp is not evidence that such
  a card is still valid, so re-publish it to bring it under the tracked basis.
  Always pass `--expected-source-snapshot <bundle.source_snapshot_sha256>` from the compile bundle the
  draft was written against: it is verified before anything is written, so a draft cannot be vouched
  for by a *later* source state than the one it was authored from (a mismatch is refused and you must
  re-compile). Omitting it records `basis: unverified`, reported as `compiled_card_unverified_basis`;
  such a card never claims "sources unchanged". A card edited outside the tool becomes
  `compiled_card_edited_externally`. An unrelated new Context does not count as a re-scope: a card is
  compared against its own Context fingerprint. If the registry itself cannot be read, review reports
  `card_registry_unreadable`, marks the basis incomplete, refuses to call anything resolved, and
  exits 2 — "no cards registered" and "the registry could not be read" are different claims.
- To write inside the Vault instead, use `--stage --content-file <path> --target <relative.md>`;
  the directory must already exist (no directory is created) and the copy is written only by
  `capture --commit --plan-id <id>` under an explicit `append-create` policy.
- Assemble a bounded review agenda with `contexts review [--context ID] [--limit N]
  [--code CODE] [--no-record] --vault <name> [--json]`. It merges maintenance-due Contexts, due
  follow-ups, stale compiled cards, aggregated in-scope doctor findings (broken/ambiguous targets
  grouped by occurrence, maintained scopes only) and **in-scope orphans** into one prioritized
  list, then appends a durable entry to an external ledger. `counts_by_code` shows the composition
  and `--code` narrows the display only. Re-running reports `new_item_ids` and `resolved_item_ids`
  deltas. The basis is *semantic*: it carries the Context revision, a `definitions_fingerprint` over
  each Context's scopes/filters/aliases and the diagnostics version, so a scope or rule change
  between runs refuses the comparison (`context_definitions_changed`,
  `diagnostics_version_changed`) instead of reporting a repair, and vanished ids move to
  `resolved_suppressed`. Entries predating the semantic basis report `previous_basis_not_semantic`.
  An incomplete basis returns `incomplete`, never `clear`, and the command **exits 2** in that case,
  like `contexts tick` and `contexts coverage`, so a scheduler reading only the exit code cannot
  mistake a truncated scan for a clean one. The Vault is only read: nothing is repaired, deleted or
  rewritten, and unscoped findings stay available through `quality`.
- Collapse repeated unresolved targets into one decision each with
  `contexts converge [--context ID] [--limit N] [--min-occurrences N] [--include-noisy] --vault
  <name> [--json]`. Names are grouped case-insensitively, machine-generated noise is excluded by
  default but counted (`excluded_noisy_*`), and each target carries its evidence plus a suggestion:
  `check_naming_variant` when a unique same-name variant exists, `create_or_relink` when nothing
  resembles it, `needs_judgement` when the name is too generic to guess. Suggestions are evidence,
  not verdicts. Scope and hint are decided over the full occurrence stream, not a truncated sample;
  per-scope counts come from in-scope occurrences and the vault-wide total is reported separately
  (`vault_target_occurrences`). With no registered Context it reports `configured: false` and exits 2
  instead of a clean empty result, and an unknown `--context` is an error.
- Stage a create for one unresolved target with
  `contexts converge --create "<target>" --target-path <relative.md>`; this freezes a normal
  capture plan and writes nothing. Land it with `capture --plan-id <id> --commit` under
  `append-create`. The planned path is re-resolved with the shared resolver before staging: the
  occurrences it would fix are listed (`resolved_occurrence_samples`, `still_unresolved_after_create`)
  and a create that would resolve nothing is refused, because a successful write is not evidence that
  a link was fixed. A path that already exists is refused for the same reason. Alias edits are not
  expressible under `append-create`.
- Drop redundant per-revision binding snapshots from external state with `contexts compact
  --vault <name>`; historical definitions are preserved and the Vault is untouched.
- Publish a versioned **knowledge page** (what a Context currently supports) with
  `contexts page publish <selector> --content-file <draft.md> [--name FILE.md] [--out-root DIR]
  [--overwrite] --vault <name>`. It writes into an external knowledge area (`<vault>_knowledge/`)
  and never touches the Vault. Read [references/knowledge_pages.md](references/knowledge_pages.md)
  for the draft syntax. The rule it enforces: a **sourced** claim must cite at least one real note
  (recorded with its checksum), an **inference** must be labelled and cites nothing, and a citation
  to a note that does not exist is refused — that is indistinguishable from a fabricated citation.
  The tool never writes the prose; the caller authors the claims and the tool validates them.
- Read a page as a **budgeted context pack** with
  `contexts get <selector> [--budget-tokens N] --vault <name> [--json]`. It returns purpose, scope,
  the claims (each marked `sourced`/`conflict`/`inference`), open questions, coverage and the
  estimated token cost. Claims that do not fit the budget are omitted and counted
  (`claims_omitted_by_budget`); the total is always reported.
- Expand one claim to its sources as they are **now** with
  `contexts expand <page_id> <claim_id> [--depth brief|full] --vault <name>`. A citation returns
  `current`, `changed` or `missing`; changed/missing means the page is stale, not that the claim is
  wrong. Inspect the set with `contexts page list` and `contexts page show <page_id>`.
- Link diagnostics and `contexts links` share one resolver (`link_resolver.py`) and follow
  Obsidian's documented behaviour: a target that carries a path is resolved as a path (normalised
  relative to the note, then vault-relative), and a bare target by unique filename and then unique
  alias. Non-Markdown targets must carry their extension. A note-relative path is normalised
  lexically, so `.`/`..` work (`[[../Target]]` from `Area/Sub/` finds `Area/Target.md`) and a target
  that would escape the Vault stays unresolved rather than being matched elsewhere. Each verdict
  records the deciding level; genuinely ambiguous targets stay ambiguous and only carry a proximity
  candidate, and an unresolved path whose basename is unique elsewhere is counted under
  `unresolved_with_unique_basename_fallback` instead of being silently resolved.
- Broken links carry a per-occurrence `triage_hint` (`zotero_generated`, `template_placeholder`,
  `missing_asset_reference`, `needs_review`) plus a reason and `confidence: hint`. Hints are triage
  aids only: no hint means a reference is safe to ignore, and no target is called actionable from its
  name alone. The original totals (`broken_link_occurrences`, `broken_by_hint`) are always retained.

- Search before answering Vault-specific questions:
  `python scripts/knowledge_router.py search "<query>" --vault <name> --json`
- Cite `path:line_start-line_end`, `source_sha256`, and disclose `stale: true`.
- Build project or decision context with:
  `python scripts/knowledge_router.py brief "<topic>" --vault <name>`
- Attach a Git project library as a read-only catalog for one Vault:
  `python scripts/knowledge_router.py projects attach "/path/to/GitHub" --vault <name>`
- Refresh or inspect that catalog with `projects sync`, `projects status`, and `projects list`.
- A reviewed Context may persist exact catalog identities with `project_ids` in its definition.
  Registration rejects unknown ids; later `contexts brief ... --query ...` reuses those bindings
  and marks the selection `origin: reviewed_binding`. Repository moves, missing files and edits
  remain explicit stale evidence; no same-name join is inferred.
- Search Vault notes and repository documentation through one evidence shape with:
  `python scripts/knowledge_router.py search "<query>" --vault <name> --projects --json`
  Use `--project <project-id>` to restrict repository evidence.
- Add repository evidence to a brief with `brief "<topic>" --projects`. Repository citations carry
  project/repository identity, path, lines, content hash, Git revision, dirty state, and staleness.
- Inspect explainable Vault and project quality signals with:
  `python scripts/knowledge_router.py quality --vault <name> --json`
  Output is bounded by default and deliberately has no opaque aggregate score. Use `--details` only
  for the complete forensic list, or `--vault-only` to omit the project catalog. The JSON also
  includes a bounded `context_queue` that prioritizes findings inside reviewed scopes while
  retaining unscoped and historical-hint candidates; it never repairs or deletes sources.
- Preview classification with:
  `python scripts/knowledge_router.py capture "<text>" --vault <name> --json`
- Preview persists a frozen external plan. Commit exactly that reviewed target and payload with:
  `python scripts/knowledge_router.py capture --vault <name> --commit --plan-id <id> --json`
- The compatibility form `capture "<text>" --commit` freezes and commits within one command;
  use it only for a user-authorized automatic capture.
- Commit only if the Vault has the operation's required policy (`append-create`, or `reviewed-edit`
  for full edits) and either the user explicitly requested
  this write or its saved `capture_mode` is `auto` for ordinary captures.
- Use `--expected-sha256 <hash>` when appending to a file previously read by the agent.
  Reuse `--idempotency-key <stable-key>` across retries.
- Refresh and inspect with:
  `python scripts/knowledge_router.py maintain --vault <name> --json`
- Run the complete sequential maintenance cycle with:
  `python scripts/knowledge_router.py maintain --vault <name> --with-tick --json`
  It refreshes/audits the external index, diagnoses link/orphan quality, then polls Contexts.
  It writes durable started/completed/failed receipts and updates the successful baseline only
  after a validated complete cycle; same-Vault callers are serialized.
- Inspect explicit maintenance coverage with:
  `python scripts/knowledge_router.py contexts coverage --vault <name> --json`
  Missing policy is shown as disabled/unconfigured, not silently treated as active coverage;
  truncated Context state is incomplete.
- Create a local source checkpoint or Router runtime backup outside the Vault with:
  `python scripts/knowledge_router.py checkpoint --source-root <skill-root> --backup-root <home-backup>`
  or `python scripts/knowledge_router.py backup --vault <name> --backup-root <home-backup> --json`.
  Verify/rehearse restore only into an isolated temporary target:
  `python scripts/knowledge_router.py restore --archive <zip> --target <temp-target> --json`.
  These commands archive only allowlisted Router files/state; indexes and locks are rebuildable
  exclusions, and restore never overwrites live state.
- A scheduler can safely call all attached Vaults in stable order with:
  `python scripts/knowledge_router.py maintain --all --json`
  Use `--audit-only` for diagnostics without rebuilding projections.
  Each run writes started/completed/failed JSONL events under the external Vault state; one
  failing Vault does not suppress later Vault results.
- Doctor and maintenance JSON are bounded summaries by default. Use `--details --json` only when
  every broken/ambiguous occurrence is needed; use `--detail-limit N` to resize summary samples.
- Measure broad live Context cost with `python scripts/context_latency.py --state-root <state>
  --vault <name> --selector <context-id> --query "..." --budget-ms <machine-budget>`.
  The report is process-inclusive and records p50/p95 plus failures; the supplied budget is
  machine/Vault-specific and is not a universal latency SLA.

With multiple Vaults, specify `--vault <name-or-id-or-root-path>`. Use `search --all` only when
the user wants cross-Vault retrieval.

## Hard boundaries

- Context event capture uses `contexts capture <text> --target <relative.md>
  --primary-context <id> --context-id <id> --idempotency-key <key> --vault <name> --json`.
  Review the exact payload and linked Contexts before `contexts commit <event-id>`.
  Ordinary capture permission rules still apply; code-development permission is not
  permission to write test events into a real Vault.
- `contexts event <event-id>` reports progress; retry the same commit after an interrupted
  run. `contexts history <context-id>` returns historical applied event references.
  A completed event is not a scheduled reminder or a synthesized current-state summary.
- See `references/runtime_layout.md` for rule/state/source locations and the optional
  Ductor workspace bridge (`integrations/ductor/knowledge_router.py`). Install that bridge
  as `tools/user_tools/knowledge_router.py` and prefer it when present. Sub-agent rollout and
  automatic lifecycle hooks are host-specific. Do not infer that an existing conversation has
  reloaded changed rules.

- Never create canonical folders merely because a Vault resembles PARA or Johnny Decimal.
- Never bypass the broker to replace/truncate a user note. A full edit requires a frozen schema 3
  plan under `reviewed-edit` with complete original-byte recovery material. Never move, rename or
  delete user notes. Partial/unknown edits require reconciliation, not a blind retry.
- Capture plans and the SQLite mutation journal are external. A commit records `PREPARED`
  before touching the Vault and reconciles interrupted retries instead of writing twice.
- On this Windows-local release, append commit obtains an OS handle that denies competing
  writers and pins every parent directory against replacement. Other platforms fail closed for
  append until their platform broker supplies equivalent guarantees; exclusive new-file capture
  remains portable.
- Capture may create a new Markdown file in an existing directory or append bytes to an
  existing UTF-8 Markdown file; same-name creation gets a collision-safe suffix. UTF-16 and
  unknown encodings fail before commit.
- Search and doctor are read-only. Indexes are immutable external projections.
- Project attachment, sync, search, brief, and quality checks are read-only against repositories.
  The adapter disables optional Git locks, executes no project code, and catalogs only root
  README/DESIGN/TASKS/AGENTS files plus direct Markdown under `docs/`. It never stages, commits, pushes,
  creates issues, or writes project files.
- `EvidenceRecord` is the shared retrieval Interface for Vault and repository adapters.
  `QualitySignal` reports a reason, severity, evidence, and suggestion; it never triggers an
  automatic note rewrite, merge, deletion, or repository action.
- Index activation fails if any Markdown source is unreadable. Search verifies the database's
  `(path, checksum)` manifest, canonical Vault root, Vault id, and content-addressed generation
  before answering—even for an empty query. The generation hash includes the index schema version,
  so a layout change rebuilds rather than silently reusing an older index.
- If retrieval abstains or a brief reports `evidence_gap`, say that the Vault lacks sufficient
  evidence instead of inventing an answer.

Read [references/safety_contract.md](references/safety_contract.md) before changing capture
behavior. Read [references/routing_protocol.md](references/routing_protocol.md) when adjusting
classification rules.

Read [references/architecture.md](references/architecture.md) before changing module boundaries,
CLI output contracts, sync/maintenance data flow, or the later portable package.

See [TASKS.md](TASKS.md) for current delivery status, acceptance gates, and the explicitly
deferred optional embedding sidecar. See [EVALUATE.md](EVALUATE.md) for the quality gates and
measured results. See [references/runtime_layout.md](references/runtime_layout.md) for state
locations and the optional Ductor integration boundary.

## Personal profile (2026-10-25)

For idea/memo/todo/Biography/Investment workflows, use `streams list --vault NAME`,
`streams append TYPE TEXT --vault NAME [--preview] [--idempotency-key KEY]`,
and read-only `streams check --vault NAME [--limit N] --json`. Types are idea, memo,
todo, biography, investment. The optional profile uses the existing Inbox/Biography/Investment
parents; it creates no directories. Biography accepts --tier L1|L2|L3 and area streams
accept --date YYYY-MM-DD for occurrence dates. All new entries have stable block IDs.
Legacy `inbox append todo|memo|idea` delegates to the same service. Creation time is
not a todo scheduled date; preserve explicit times and report unresolved expressions.

Capture is raw input. Never auto-promote achievements to verified or post investment
transactions. Read the local area schema and Personal_System.md. personal_review joins
registered maintained Context agendas; checks flag missing evidence/review data, invalid
financial snapshots and source-date gaps, without certifying truth or reconciling trades.
Use the existing full regression suite before changing the canonical source. Installed
local launchers may delegate to a reviewed repository; do not patch stale parallel scripts.

For repeated named-Context reads, prefer the exact registered id (e.g. biography:main)
after discovering it. Exact ids use live scoped content reads plus linked event sources;
name/inferred selection keeps full global discovery and ambiguity checks. Read
source_generation_scope before interpreting the digest: a scoped digest is not a
Vault/index generation. No content cache or reduced index-verification guarantee is implied.

Index refresh now reports build_mode=full|incremental|reused, delta counts and fallback_reason.
It still performs two complete source/hash scans. An immutable index byte receipt
(index.*.verified.json) is reconstructible cache, not a fact or manual approval record.
Missing receipts require semantic validation; mismatched receipts/corrupt bases rebuild.
Do not hand-create receipt hashes to bless an unknown cache.
`sync --full --vault NAME` explicitly rebuilds a compact projection; ordinary capture
refreshes automatically. First legacy validation may remain slower.

## Forest content container (`200_Area` expression layer)

Read [references/forest_protocol.md](references/forest_protocol.md) and
[docs/forest-content-container-design.zh.md](docs/forest-content-container-design.zh.md) when working with
`200_Area` Book/Wiki trees, branch notes (`type: branch` in YAML frontmatter), and terminal heading leaves:
- Per-note opt-in & strict isolation: only `.md` notes under `200_Area/<Tree>/` whose YAML frontmatter declares `type: branch` belong to the Forest (automatically recognizing `<Tree>` as a topic tree); `Biography/`, `Investment/`, `_`-prefixed files, and unmigrated notes remain untouched and read-only.
- Hierarchical branches, terminal leaves: branches may use natural `##`..`######` section hierarchy (`section_path`); every terminal heading section (having no deeper sub-heading beneath it) is a Leaf.
- Single Responsibility Principle: each leaf delivers one cognitive increment or coherent module under 3-tier sizing (`short <= 60s`, `medium 60-120s`, `deep 120-300s`, `oversized > 300s` warning + `deep_heavy_branch` info guardrail disclosed via `speaking_rate_basis`; `forest check` inspects without blocking writes).
- Ephemeral assembly: `forest assemble --vault NAME --leaf ...` outputs an ordered bundle and total speaking duration to stdout only; nothing is persisted to the Vault.
- Scoped broker writes: `forest init-tree|add-branch|add-leaf|add-leaves|replace-leaf|split-leaf|moc sync|attach` support `--preview` and `--idempotency-key` where applicable; `add-branch --body <text|@file|->` creates a full hierarchical branch in one transaction; `add-leaf --level 2..6 [--under <section>]` appends at any outline depth or under an existing parent section; `add-leaves` writes multiple leaves in one transaction. Under `append-create`, `capture_broker.py` authorizes `replace_existing` only for live-verified `type: branch` notes under `200_Area/<Tree>/` (preserving `type: branch`) and scoped MOC files (`200_Area/_Forest_MOC.md` and `200_Area/<Tree>/_MOC.md`, excluding `Biography`/`Investment`); `forest attach` safely copies read-only companion files into `200_Area/<Tree>/_资料/` without modifying or deleting external sources.
- Shared queries: `query TEXT --vault NAME --forest [--tree TREE]` integrates Forest leaves into `query_evidence` and `evidence expand`.
- Intake, expansion & legacy-note conversion: follow [references/forest_protocol.md](references/forest_protocol.md), [assets/forest/dropzone_scan_sop.md](assets/forest/dropzone_scan_sop.md), and [assets/forest/voice_calibration.md](assets/forest/voice_calibration.md) for zero-download pre-intake triage (`forest scan`) and arbitrary-material intake (`扫 → 收 → 判 → 蓝图确认 → 拆炼写 → 验与闭环`), 3-step `Tree → Branch → Leaf` routing (append-first; ≥3 leaves for a new branch; ≥3 independent branches for a new tree), `<Tree>/_资料/` companion evidence separation, 4-step legacy conversion (`判 → 拆 → 炼 → 验`), and `contexts register` re-scoping after retiring legacy folders.
