# Shared evidence contract (schema 1)

The common JSON record is produced by `evidence_contract.py`. Vault FTS, live Context passages,
repository documents and research cards expose it under `evidence`, alongside their existing
fields. The shared `query` response contains these records directly. Adapter algorithms and legacy
ranking remain in their current modules; query composition, identity/status meanings and expansion
use the common boundary. This is a JSON contract; internal Python classes remain implementation APIs.

**Identity and positions.**

| Field | Meaning |
| --- | --- |
| `source.id` | Normalized absolute local-path identity, shared across adapters; not a DOI, business ID or cross-move identity |
| `source.path`, `source.sha256` | Absolute original file path and complete original-byte version |
| `evidence_id` | Source identity + byte version + typed locator/range + quote hash; independent of scores, backend, check time, generation and origin |
| `locator.kind`, `value` | `source_lines` / `pdf_page` / `office_dom` / `image` / `section`, with actual native position |
| `line_start/end`, `line_scope` | 1-based inclusive original text lines or lines within one extracted native unit; these scopes are distinct |
| `start_char/end_char` | Optional 0-based half-open Unicode-character offsets within a decoded native unit; unknown stays null, never called byte offsets |
| `physical_page` | Positive physical PDF page only; Word/slide/cell positions never become guessed pages |
| `quote.text`, `quote.sha256`, `truncated` | Source-bound extracted quotation and UTF-8 text hash; truncation/unknown is explicit |
| `projection.parser/version/generation` | Parser identity, extraction-projection version and retrieval snapshot; independent of original-byte version |
| `origins` | Adapter kind and selected collection, with Vault path, cataloged repository identity or research document/chunk reference |

Research projection versions use the verified artifact hash; text adapters disclose `utf8-lines/v1`.
Existing research chunk IDs remain unchanged. Equivalence requires the same locator precision and
quotation: an unknown character range is not silently equated to a known one. Different paths with
identical bytes remain distinct sources, including hardlinks; moving a source requires a new path
identity until explicit lineage is implemented. No business metadata is rewritten.

**Independent states.**

`verification.source_status` is `current`, `changed`, `missing`, `unreadable` or `unverified`.
An index-only query without original-file I/O reports `unverified` in the common record, regardless
of the compatibility `stale` boolean. `freshness_scope=returned_source` covers that record only.
Legacy adapters do not retain an exact check timestamp, so `checked_at` is null; shared queries also
report their actual operation interval. Modification time is never used as the verification time.

`projection.complete` is true/false/null for the parser's **reported text units**. It does not certify
reading every figure, table, image or OCR glyph correctly. A current PDF with an unread page can be
`current` and `complete=false` simultaneously. OCR remains `extraction_kind=ocr_transcription` and
needs image review for verbatim confidence. Null means unknown, not complete.

`assessment.status` is initially `unassessed`. Explicit synthesis evaluations become
`caller_assessed`, with a known relation and nonempty reason after provenance/quote checks.
The program does not certify semantic support. Synthesis reconstructs the common evidence from
verified inputs, rather than accepting a caller-supplied nested source/assessment object.

**Explicit shared query.**

```bash
kr query "question" --vault personal --json
kr query "question" --vault personal --context project:example --lib papers --json
kr query "question" --lib papers --lib reports --budget-tokens 4000 --json
kr query "question" --vault personal --projects --project PROJECT_ID --json
```

Select a Vault and/or up to eight registered libraries explicitly. A Context refines the selected
Vault view; it is optional. Exact repository IDs and reviewed Context project bindings retain their
existing meanings. Unknown selections do not fall back to all sources. Queries do not synchronize,
re-parse PDF/Office originals, attach sources or download models.

Each scope reports its snapshot, result/error state and bounded-candidate diagnostics. Context
scopes add `read_basis=live_scoped_scan`; source revalidation still describes returned evidence.
Native candidates are combined by reciprocal ranks (`1/(60+rank)`), preserving each route's order;
raw engine scores are not compared or interpreted as probabilities. Exact evidence IDs merge origins.
Observations from several routes are not independent supporting studies. Conflicting source checks
within one query conservatively retain the less-current state for all matching source/version records.

Counts distinguish observed evidence records and distinct source/version pairs. They do not claim
the complete live-library size. `candidate_truncated=null` means unknown; reaching a requested limit
is separately disclosed. `omitted_by_limit` counts only observed records removed by the final limit.
`results_omitted_by_budget` counts additional whole records omitted by the budget.

`--budget-tokens` covers the complete indented JSON plus its newline, including metadata and
accounting fields, using the disclosed character estimate. Metadata that cannot fit produces an
explicit error. A budget-omitted result is distinguishable from no evidence found.

Response status is `ok`, `no_hits`, `no_current_evidence` or `partial`. Scope read/index errors and
known partial extraction produce `partial`, `incomplete=true`, exit 2; successful other scopes remain
available. Display/budget truncation alone is not an operational failure. No hits describe the selected
snapshots, not proof that the live folder has no relevant material.

**Version-checked context expansion.**

Save shared query JSON or a legacy result containing `evidence`, then select a record:

```bash
kr evidence expand --record-file query.json --evidence-id EVIDENCE_ID --json
kr research expand CHUNK_ID --lib papers --before 1 --after 1 --max-chars 6000 --json
```

Shared expansion accepts one explicit origin (`--origin-index`, default 0). Vault origins must be
eligible Markdown sources in the registered Vault. Repository origins must be documents in the
registered project catalog. Research origins resolve the registered library and current chunk.
The record is data, not authority to read a different tree. Paths, source version, range, quotation
and identity are checked; changed sources, superseded chunks, invented quotes and escaped paths
are refused. No automatic switch to a newer quotation occurs. `research expand --mirror-dir` also
supports explicit unregistered mirrors; shared query/expansion does not implicitly register one.

Expansion reads one verified source version. Text views include adjacent lines and an explicit
preceding Markdown heading candidate when it fits. Research expansion reuses verified projections
without original parsing, and returns neighboring PDF pages, Office nodes or text units with their
own typed locators. Excel additionally includes the same-column row-1 and same-row column-A cells
when present; these are coordinate context candidates, not a semantic claim that they are headers.

`--before/after` is bounded to 0..3 units. `--max-chars` bounds the sum of returned context-unit quote
characters (128..20000), **not** the whole JSON or the separate anchor. An anchor that cannot fit is
refused; omitted units and clipped windows are disclosed. Research partial extraction remains
incomplete. Missing print pages, unparsed figures and unknown semantic relationships stay unknown.
