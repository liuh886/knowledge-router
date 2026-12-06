# Vault-adaptive routing protocol

## Forest precedence rule

Evergreen materials (articles, PDFs, reports, technical or domain notes, distilled insights)
intended for long-term understanding and reuse route to **Forest**
([references/forest_protocol.md](forest_protocol.md), `200_Area/<Tree>/` `type: branch` books with
`<Tree>/_资料/` companion evidence) — **NOT** to legacy PARA/Johnny Decimal drawers via bare
`kr capture`.

Bare `kr capture` / `kr route` applies only to unmigrated operational drawers (active project logs,
daily/weekly logs, operational streams) or temporary inbox items (`000_Inbox/`) awaiting triage.

## Operational drawer routing

Classification is subordinate to the Vault's detected structure. A semantic category never
authorizes creation of a new directory.

Routing precedence:

1. A named active project plus progress/blocker/milestone signals targets existing
   `PROGRESS.md`; task/todo/issue signals target existing `TASKS.md`. Missing state files become
   new files inside the existing project directory.
2. Daily, meeting, and weekly signals target an existing daily/weekly directory when present,
   otherwise the detected log directory.
3. A named area targets its existing area directory.
4. Reference signals target the detected resource directory.
5. Ambiguous or fleeting input targets the detected inbox; if no inbox exists, use the Vault
   root rather than inventing one.

Creation names are local-date slugs. Existing names receive a collision suffix frozen into the
reviewable plan before commit.
Tags in YAML omit the Markdown `#` prefix. Low-confidence plans remain previews unless capture
was explicitly configured for automatic commit.

## Capture streams, memory workflows & budgeting

- **Personal capture streams (`streams`)**: `streams list --vault NAME`, `streams append TYPE TEXT --vault NAME [--preview] [--idempotency-key KEY]`, and read-only `streams check --vault NAME [--limit N] --json` support types `idea`, `memo`, `todo`, `biography` (`--tier L1|L2|L3`), and `investment` (`--date YYYY-MM-DD` for area occurrence dates). Uses existing Inbox/Biography/Investment parents without creating directories; all new entries get stable block IDs. Legacy `inbox append idea|memo|todo` delegates to the same service. Creation time is not a todo scheduled date; preserve explicit times and report unresolved expressions.
- **Raw-input boundary**: Capture is raw input. Never auto-promote achievements to verified or post investment transactions; `personal_review` joins registered maintained Context agendas and flags missing evidence/review data, invalid financial snapshots, and source-date gaps without certifying truth or reconciling trades.
- **Memory & contact appends**: Explicit `inbox append` or `contact append TARGET TEXT` commits under `append-create` (or accepts `--preview` to freeze a plan only). Appends never reformat earlier sections (repeated trailing month/Log headings are intentional), and only newly captured tasks are classified. Ambiguous contact names/aliases are not write authority—pass an exact Vault-relative contact `.md` path; templates and linked sources are excluded.
- **Legacy buffer & historical triage**: `inbox drain` is the explicit legacy Quick Capture import (preserves buffer bytes and completion markers, uses durable intent keys; capture/triage never trigger it). Historical `triage todo` is preview-first and requires `reviewed-edit` (never `append-create`) for full-document replacement.
- **Token budgeting (`brief --budget-tokens N`)**: Budgets the complete emitted JSON using the disclosed character estimate (not a tokenizer); citations, metadata, and Markdown all count, and omitted sources are explicitly reported.
