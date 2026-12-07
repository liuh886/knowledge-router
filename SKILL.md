---
name: knowledge-router
description: Source-cited retrieval, capture, Forest arbitrary-material ingestion/structuring/internalization (`200_Area` living trees), and Context maintenance over local vaults; local literature discovery, critical evidence review, cross-document synthesis and manuscript research.
---

# KnowledgeRouter

Entry point: `python scripts/knowledge_router.py` (or `kr`).
All state stays outside Vaults at `~/.knowledge-router/vaults` (legacy `~/.ductor/vaults`, env `KNOWLEDGE_ROUTER_STATE_ROOT`; `--state-root` is test temp-dir only). Pass `--vault <name|id|root>` when multiple Vaults exist.

## 4-Layer Architecture

Every kind of knowledge has one unambiguous home ([references/architecture.md](references/architecture.md)):

1. **Raw Intake & Ledgers (`streams`)** — `000_Inbox/{idea,memo,todo}` and protected `Biography/` / `Investment/` record raw facts only.
2. **Living Knowledge (`forest`)** — `200_Area/<Tree>/` domain Book/Wiki trees (`type: branch` chapters + terminal `##`–`######` leaves) plus `<Tree>/_资料/` companion assets (`_` excluded from branch scans).
3. **External Literature (`research`)** — Read-only mirrors, persistent chunk indexes, and source-cited synthesis; distilled insights promote into `forest`.
4. **Scoped Governance (`contexts`)** — Versioned scopes, briefs, link graphs, review agendas, external compiled cards (`<vault>_compiled/`), and knowledge pages (`<vault>_knowledge/`).

## 1. Forest (`200_Area` Book/Wiki Intake, Maintenance & Assembly)

Route evergreen materials (PDFs, articles, Office docs, notes, distilled insights) to **Forest** — not legacy drawers via bare `capture`.
Read [references/forest_protocol.md](references/forest_protocol.md) (`2 containers · 3 bands · 1 MOC`, `Tree → Branch → Leaf`, 4-step conversion `判 → 拆 → 炼 → 验`) and all 7 assets before writing:

- Voice anchor ("自然流畅的网络专栏风"): [assets/forest/voice_calibration.md](assets/forest/voice_calibration.md)
- Mandatory 1-screen pre-write blueprint: [assets/forest/intake_blueprint_template.md](assets/forest/intake_blueprint_template.md)
- 6-point pre/post-commit QA rubric: [assets/forest/style_qa_checklist.md](assets/forest/style_qa_checklist.md)
- Multi-source topic clustering & synthesis: [assets/forest/multi_source_synthesis_sop.md](assets/forest/multi_source_synthesis_sop.md)
- Zero-download folder/cloud scan & dropzone: [assets/forest/dropzone_scan_sop.md](assets/forest/dropzone_scan_sop.md)
- Slide-aware PPTX intake & slide-deck assembly: [assets/forest/pptx_intake_sop.md](assets/forest/pptx_intake_sop.md)
- Lossless migration & refurbishment audit: [assets/forest/lossless_audit_rubric.md](assets/forest/lossless_audit_rubric.md)

**Workflow**: `扫 → 收 → 判 → 蓝图确认 → 拆炼写 → 验与闭环` (run `forest scan` first for mixed folders/cloud drives; confirm the 1-screen blueprint before writing).
Leaves follow SRP across 3 bands: `short <= 60s`, `medium 60–120s`, `deep 120–300s` (`> 300s` warns `oversized_leaf`, never blocks).
Commands accept `--vault NAME`; write commands support `--preview` and `--idempotency-key`:

| Stage | Command | Purpose |
| --- | --- | --- |
| Scan | `forest scan <paths...> [--exclude-dir] [--hash-local]` | Zero-download metadata triage (4 buckets + ledger dedup) |
| Ingest | `forest ingest <path...>` | Parse UTF-8/GB18030/PDF/Office(slide-aware PPTX)/HTML, cluster topics, MinerU hint |
| Suggest | `forest suggest "<topic>" [--file PATH]` | Route Tree/Branch/leaves (append-first; ≥3 leaves/branch, ≥3 branches/tree) |
| Attach | `forest attach <src> --tree TREE` / `forest extract-media <deck.pptx> --tree TREE [--slide N]` | Read-only copy of heavy assets or PPTX slide images to `200_Area/<Tree>/_资料/` |
| Create | `forest init-tree` / `forest add-branch <Tree> <Branch> --body @f` | Create tree or write full `type: branch` chapter |
| Add Leaf | `forest add-leaf <Tree> <Branch> [--under\|--after]` | Append/insert one leaf (`--level 2..6 --heading --body`) |
| Batch | `forest add-leaves <Tree> <Branch> --spec @leaves.json` | Write multiple leaves in one broker transaction |
| Refactor | `forest replace-leaf` / `forest split-leaf` | Update or split leaves inside verified `type: branch` notes |
| Verify | `forest check` / `forest audit` | Structure check; grade branches `A–D`, detect voice/near-duplicates |
| Close | `forest moc sync` / `forest ledger list\|record` | Sync `_Forest_MOC.md` + `<Tree>/_MOC.md`; record external provenance |
| Retrieve | `forest trees\|branches\|leaves` / `forest search "<q>"` / `forest assemble --leaf ... [--format slides]` | Browse, search, or assemble ephemeral stdout bundle / Slide Deck blueprint |

## 2. Shared Evidence Query & Local Literature Research

KnowledgeRouter owns the full local literature workflow (do not load a separate literature-research skill; no Vault/Context required).
Use **Quick** for specific facts/clauses; **Deep** for mechanisms, competing explanations, and synthesis.

- Contracts: [references/evidence_contract.md](references/evidence_contract.md) · [references/research_protocol.md](references/research_protocol.md) · [references/research_evidence.md](references/research_evidence.md) · [references/research_retrieval_contract.md](references/research_retrieval_contract.md)
- Shared query: `query TEXT` with `--vault`, `--context`, `--forest [--tree]`, `--lib`, `--projects [--project]`, `--budget-tokens`
- Expand: `evidence expand --record-file JSON --evidence-id ID`
- Expand chunk: `research expand CHUNK_ID --lib LIB [--before --after --max-chars]`
- Registry: `research attach <mirror-dir> --name LIB [--sources ...]` · `research list`
- Index: `research mirror --lib LIB [--ocr --xberg EXE]` · `research index --lib LIB [--status|--rebuild]`
- Search & extract: `research search "<q>" --lib LIB [--backend sqlite|qmd]` · `research extract <chunk_id|doc_id> --lib LIB`
- Synthesize: `research synthesize --claim "<claim>" --evidence-file CARDS.json --lib LIB [--markdown]`
- Office: `research office inspect <doc>` · `research office verify <doc> --lib LIB` (OfficeCLI; read-only)

## 3. Personal Capture Streams & Vault Ops

Routing, streams, and triage rules: [references/routing_protocol.md](references/routing_protocol.md).
Search before answering Vault questions; cite `path:line_start-line_end`, `source_sha256`, and `stale`.

- Attach & index: `attach <vault-dir> --name NAME [--projects-root DIR] [--write-policy append-create --capture-mode auto]`
- Refresh: `sync [--full] --vault NAME` (reports `build_mode=full|incremental|reused`)
- Retrieve: `search "<q>" [--projects] [--all]` · `brief "<topic>" [--projects] [--budget-tokens N]`
- Route & capture: `route "<text>"` · `capture "<text>"` (preview) → `capture --commit --plan-id ID [--expected-sha256] [--idempotency-key]`
- Streams: `streams list|check` · `streams append idea|memo|todo|biography|investment TEXT [--tier L1|L2|L3] [--date YYYY-MM-DD]`
- Inbox & triage: `inbox append idea|memo|todo TEXT` · `inbox drain` · `triage todo` (`reviewed-edit`)
- Contacts: `contact append TARGET TEXT` (pass exact Vault-relative `.md` path when names/aliases collide)
- Diagnostics: `doctor [--details]` · `quality [--details|--vault-only]` · `maintain [--with-tick|--all|--audit-only]`

## 4. Contexts, Knowledge Pages, Projects & Runtime Releases

Contracts: [references/context_protocol.md](references/context_protocol.md) · [references/knowledge_pages.md](references/knowledge_pages.md) · [references/runtime_layout.md](references/runtime_layout.md) · [docs/runtime-releases.zh.md](docs/runtime-releases.zh.md).

- Discovery & definitions: `contexts discover` · `contexts register --definitions JSON [--expected-revision N]` (`include`/`exclude`/`tags`/`project_ids`/`maintenance`)
- Scope & graph: `contexts plan "<text>"` · `contexts check` · `contexts links NAME_OR_ID [--rebuild]` · `contexts compact` · `contexts coverage`
- Reads & state: `contexts brief NAME_OR_ID [--query Q] [--project ID]` (prefer exact id) · `contexts state ID` · `contexts followups ID [--due-only]`
- Events: `contexts capture` (`--target --primary-context --context-id --state-field/--followup-id/--replaces`) → `contexts commit` · `contexts event` · `contexts history`
- Governance: `contexts due` · `contexts tick` · `contexts deliver --sink <abs-path.jsonl> [--retry-failed]`
- Review & cards: `contexts review [--context --code --limit --no-record]` · `contexts compile [--save|--stage --expected-source-snapshot]`
- Link convergence: `contexts converge [--context] [--create "<target>" --target-path REL.md]`
- Knowledge pages: `contexts page basis SELECTOR [--content-file]` → `contexts page publish --expected-source-snapshot HASH [--overwrite]`
- Page reads: `contexts get SELECTOR [--budget-tokens N]` · `contexts expand PAGE_ID CLAIM_ID [--depth brief|full]` · `contexts page list|show`
- Projects: `projects attach|sync|status|list` (read-only Git metadata + root docs + `docs/*.md`)
- Backups: `checkpoint` · `backup` · `restore --archive ZIP --target TEMP_DIR`
- Frozen runtime: `runtime build|verify|activate|rollback|status` (`--runtime-info`; `KNOWLEDGE_ROUTER_SOURCE_MODE=1` for source mode)

## Non-Negotiable Hard Boundaries

1. **External derived state**: Indexes, journals, plans, mirrors, `<vault>_compiled/`, and `<vault>_knowledge/` stay outside Vaults. Never invent PARA/JD folders, move/rename/delete notes, or execute `*.workflow.md`.
2. **`capture_broker` sole write gate**: Default policy is `off`; never bypass `capture_broker.py` for Vault writes.
3. **`append-create` vs `reviewed-edit`**: `append-create` allows exclusive creates, checked UTF-8 prefix-preserving appends (Windows writer-denying handles; non-Windows fails closed), and scoped Forest writes (`type: branch`, `_Forest_MOC.md`/`<Tree>/_MOC.md`, read-only copy to `_资料/`). Full edits (`triage todo`) require schema-3 plans under `reviewed-edit`.
4. **Preview-first & idempotent commit**: Freeze plans (`--preview`, `--idempotency-key`, `--expected-sha256`); commit only with required policy and explicit intent (or `capture_mode=auto`). On `applied_pending_index` (exit 2), retry the same plan/event/intent key.
5. **Protected directories & raw streams**: `Biography/`, `Investment/`, non-MOC `_`-prefixed files, and unmigrated notes are excluded from Forest overwrites. Streams capture raw input only—never auto-promote achievements or post investment trades.
6. **Fail-closed verification**: Index activation requires two full hash scans + manifest/root/id/schema checks; never hand-create `index.*.verified.json`. Incomplete scans (`tick|review|coverage`, unreadable registries, partial extractions) exit 2—never claim `clear`. Abstain on `evidence_gap`.
7. **Provenance != semantic support**: `source`/`locator`/`hash` and `--expected-source-snapshot` prove file integrity, never truth/support. Research relations stay `unassessed` until explicitly judged; knowledge-page `[src:]` requires existing Vault notes and `[inference]` cites nothing.
8. **Local-only & read-only externals**: Never upload files, auto-register QMD collections/scopes, or download embedding models. Research sources, Office inspections, and Git catalogs are strictly read-only.
9. **Explicit local delivery**: `followups` and `tick` create no timers and imply no remote delivery; `contexts deliver --sink` writes only to an explicit local sink outside Vault and state.
10. **Frozen runtime**: Launchers run `references/local_source.json`; source edits require `runtime build` → `verify` → `activate`. Never patch stale parallel scripts.
11. **Authoritative specs**: Read [references/safety_contract.md](references/safety_contract.md) before changing writes and [references/architecture.md](references/architecture.md) before changing modules/CLI ([TASKS.md](TASKS.md), [EVALUATE.md](EVALUATE.md)).
