# Iskra AI — implementation queue

This queue tracks executable work in the existing repository. It is not a declaration that any item is complete. Keep work on isolated branches and require focused regression tests plus CI before merge.

## P0 — Make the tenant chat pilot reliable

1. **Consolidate the browser-session CSRF fix**
   - Reconcile PR #122 and PR #123; do not merge both independently because their SQLite digest-only changes overlap.
   - Acceptance: stable CSRF across refreshes and tabs; no plaintext CSRF persistence; legacy SQLite migration is fail-closed and tested outside an open transaction; Python 3.11/3.12 regression and dependency audit pass.
2. **Finish bounded tenant conversation context**
   - Review PR #121 and PR #124 as a stack; merge only after the base relationship and final diff are reviewed together.
   - Acceptance: malformed/oversized context is rejected server-side; browser payload obeys 6-turn, 1,000-character-per-turn and 3,000-character-total bounds; prior turns affect retrieval only; tenant scope comes only from the authenticated Principal; citations come only from current tenant-scoped documents.
3. **Complete PostgreSQL pilot persistence**
   - Continue from PR #100 and issue #96; do not introduce a competing persistence layer.
   - Acceptance: credentials and browser sessions survive process restart and are shared across instances; tenant isolation, CSRF rotation, rollback and concurrent access have PostgreSQL integration coverage.
4. **Render staging durability**
   - Resolve issue #97 only after the persistence contract and deployment configuration are verified.
   - Acceptance: staging uses an explicitly configured durable PostgreSQL store; startup fails closed when required configuration is missing; a restart smoke test confirms persistence. No production deployment.

## P1 — Improve answer reliability

5. **PostgreSQL SQL adapter**
   - Review PRs #118 and #120 together with their base chain.
   - Acceptance: qmark conversion ignores quoted literals, identifiers, line/block comments and dollar-quoted bodies; focused lexer tests pass.
6. **Provider response resilience**
   - Review PRs #113–#115 as a dependency stack.
   - Acceptance: malformed, empty and non-text provider envelopes retry only within configured bounds; fallback order is deterministic and deduplicated; mocked tests make no live provider calls.
7. **Tenant provider policy**
   - Review PR #116.
   - Acceptance: malformed deployment allowlists fail closed without widening provider access.

## P2 — Controlled learning and monetization

8. **Knowledge quarantine and evaluation**
   - Define candidate/approved/rejected states, provenance, source licence, evaluation score and reviewer decision before any write to active knowledge.
   - Acceptance: ingestion cannot modify protected identity, owner profile, Dekalog or active memory; only explicitly approved candidates can be promoted; all evaluations are auditable.
9. **Commercial readiness**
   - Add usage metering and plan limits only after tenant identity, persistence and audit boundaries are stable.
   - Acceptance: tenant-scoped accounting, deterministic limits and tests; no paid external resources enabled by default.

## Session and safety rules

- Prefer one small, reversible change per branch; never overwrite another open branch.
- Do not merge, deploy to production, change active models, run fine-tuning, or mutate protected memory without explicit owner approval.
- Local v54 checks are separate from cloud CI. If the device is unavailable, continue with repository work; do not claim local validation.
- A task is complete only with a commit, relevant passing regression evidence, and any required staging proof.