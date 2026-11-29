# Findings

- Installed Router diverged from repository: local inbox bypasses broker/index refresh; repository has memory_service/mutation_service.
- Preserve installed todo_time.py semantics: capture time is not scheduled time.
- Biography: 10 cards all verified without review receipts; template defaults verified; dashboard counts all; iCal links to unrelated ITT.
- Investment already owns ledger validation and must retain it; a capture is a pending input, never a booked transaction.
- Existing Context store has reviewed definitions: merge rather than replace.
- Repository has pre-existing uncommitted hardlink-read fixes; preserve and verify them.

Runtime evidence: full index sync 15.12 seconds for 2,370 readable Markdown files, no skipped source. Five Context briefs in a three-worker smoke run took 12.44–14.21 seconds each. This is a concurrent machine-local sample, not a latency SLA. Prefer scoped/incremental verified snapshots next; do not add a database to solve repeated scans. Local CLI deliberately delegates to canonical working-tree code; future changes must run regression before use.

Performance profile: 18.98s under cProfile; discovery 12.07s, scan 6.80s, 342,044 extract_tags calls for 2,370 notes. Timings are instrumented, not the prior unprofiled latency sample. Backup: C:\Users\ZOZN109\.codex\backups\router-performance-20261025-105442

Verified process-level comparison: Biography median 10511.050 ms -> 979.634 ms (90.68% lower; 10.73x). Three samples each; all five Context evidence/source-count/state results identical. Explicit module-path assertions protect the baseline.

Index baseline on real 2,370-note corpus: first full scan 8.627s, new SQLite build 10.802s, second full scan 7.635s; source generations equal. Derived database built only under a temporary directory. Backup: ~/.codex/backups/incremental-index-20261025-111011/.

## 2026-11-02 batch A

Baseline: 525 passing tests from the preceding review. Existing dirty worktree includes research absorption/registry changes and must be preserved. Research mirror/index has no shared writer lock; knowledge-page publishing records publication-time hashes without draft basis; benchmark timing omits vault_root. Installed CLI delegates to canonical source using references/local_source.json, preserving legacy state. Runtime integration must keep source_root and state_root separate from active release selection.

Batch A implementation: shared research writer lock now covers mirror and explicit reindex through pointer activation; draft basis includes Context identity/scope plus scoped and cited source hashes, and is rechecked before publication. Legacy publications remain available with basis_unverified status. Runtime source copies are content-addressed, byte-verified before execution, and reject unmanaged files/bytecode; rollback must remain possible even if the active release is corrupt.

Runtime release design: active descriptor pins a complete content fingerprint; unmanaged files and bytecode are rejected. Bootstrap execution sets no-bytecode mode. Packaged calls dispatch before application imports; direct repo execution is explicit development. Re-activation repairs a stale descriptor pin. Corrupt active releases do not prevent verified rollback. Python/optional parser binaries remain external environment dependencies.

Batch B: legacy EvidenceRecord supports only Vault/repository, while Research returns separate dict cards. Canonical source identity will be absolute normalized path identity (not DOI/business identity); hashes stay byte versions. Existing legacy calls do not retain check timestamps: keep that field unknown rather than fabricate one. Context parity tests compare complete evidence objects; origins must not encode changing view/rank/time into evidence identity. Research native units permit bounded neighboring context and XLSX header/row-label lookup without re-parsing originals.

B1/B2: common SourceRef/NativeLocator/EvidenceEnvelope now sits below adapters; old fields and rankings remain. Index-only reads are unverified; live-source hash checks also detect projection text that does not match current source bytes. Research caller assessments rebuild canonical provenance rather than accepting supplied nested envelopes. B3 implements explicit query selections and reciprocal-rank fusion, plus version-bound native/text expansion within registered scopes. Budgeted queries count the whole JSON including metadata/newline. Excel coordinate context is labelled as candidate context.

B3 boundary follow-through: expansion validates eligible Markdown membership or exact project-catalog document membership before reading; reference JSON cannot authorize arbitrary files in a registered root. Current text projections are checked against actual decoded source bytes before claiming current source evidence. Context scan basis is separate from returned-source freshness; evidence counts and distinct source/version counts are separate. Native OfficeCLI Excel and physical PDF-page expansion passed in targeted tests.

Deployment acceptance discovered an existing Windows forwarding defect from batch A: os.execv in the installed/bootstrap and packaged-console path could let the waiting caller observe exit 0 while the actual application printed a safety failure. Changed both forwarders to wait for the child and return its exit code. Added real application-error probes across installed CLI, module, console executable, Ductor bridge and PowerShell. This supersedes the initial byte-parity statement for the two release/launcher modules; the mutation kernel and original state bindings remain unchanged.
