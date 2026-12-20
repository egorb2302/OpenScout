Review request for Codex

Project / module / specification revision: Scout / S01 (Scaffold and demo corpus) / specification 0.1 (`Scout-Spec-v0.1.md`)

Review type: design contract recheck (revision 2 after FAIL review)

Goal and user-visible behavior:
S01 scaffold and deterministic synthetic demo corpus: Compose config, separated liveness/readiness, explicit demo/live modes (offline demo works without a model or key and labels pre-recorded output; live is explicitly unavailable), stable synthetic identifiers, immutable atomic idempotent seed verified by two consecutive runs with the same full-field digest, a 2-second non-blocking synthetic source delay used to prove API responsiveness on a real single-process Uvicorn server, and a learning packet. Implementation has not started; this recheck is before implementation.

Repository, branch, base..head, uncommitted changes if any:
Spec/design-only, no Git repository yet; base..head = `spec-only`; files on disk: `Scout-Spec-v0.1.md`, `reviews/S01/plan.md` (revision 2), `reviews/S01/design-request.md`, `reviews/S01/design-review.md` (blocked attempt), `reviews/S01/design-review-02.log` (stuck stdin attempt), `reviews/S01/design-review-03.md` (valid prior review, verdict FAIL) and `reviews/S01/design-review-03.log`, `reviews/S01/design-recheck-request.md`, `docs/decisions.md`.

In-scope paths and interfaces:
- Prior review: `reviews/S01/design-review-03.md` (findings at lines 9–21 S01 blockers, section 2 intermodule notes, section 3 decisions, section 4 missing checks, verdict FAIL).
- Revised plan: `reviews/S01/plan.md` revision 2 (section 5 canonical digest/immutable atomic seed/schema, section 6 API surface and fixture validation, section 7 delayed source tracker and deterministic responsiveness proof, section 8 test DB guard/logging privacy, section 9 oracle separation, section 10 risks, section 11 acceptance checklist).
- Decision log and mapping: `docs/decisions.md` (D-003…D-013 resolve S01 findings; D-014 oracle/fixture; D-016 Docker runtime blocked due to "Virtualization support not detected"; later-module notes recorded).
- Specification unchanged: `Scout-Spec-v0.1.md`.

Questions for this recheck:
1. Are all S01 findings from `reviews/S01/design-review-03.md` (4 HIGH, 7 MEDIUM, 1 LOW) actually resolved by plan revision 2 and `docs/decisions.md`, or does any remain blocking for implementation?
2. Verify the canonical digest contract (D-003) and immutable/atomic seed semantics (D-004): are the field set, serialization rules, audit recomputation from stored content, mismatch handling, and DB immutability trigger sufficient?
3. Verify fixture validation (D-005) and provenance separation (D-008, D-014): does `/ask` refuse before returning an answer whenever the corpus is empty, partial, mismatched or citations fail, and is the fixture/statistics separation consistent?
4. Verify the async responsiveness proof (D-006): does observing `active_demo_pulls == 1` via `/meta` plus real single-process Uvicorn and independent client timing make a blocking implementation fail deterministically?
5. Verify coherence of capabilities in `/meta` (D-007), latest-revision pull (D-009), test DB guard (D-010), logging privacy (D-011), digest-pinned images and uv freeze (D-012), readiness fault/recovery checks (D-013), and the acceptance checklist in plan section 11 against the spec and prior review section 4.
6. State whether implementation may proceed with S01; list any remaining advisory items separately from blockers.

Constraints:
- Specification 0.1 and kickoff constraints: S01 only, synthetic data, offline defaults, spec stack, no live integration, no API charges, no publishing, no deployment, no credentials/private data.
- Docker Desktop is unavailable on this machine ("Virtualization support not detected"); plan records Compose runtime checks as blocked/untested, validates Compose statically, and verifies the same app on local PostgreSQL 18 + real Uvicorn. Confirm whether this limitation is acceptable for starting implementation, with the untested items explicitly recorded.
- Read-only design review; independent reviewer model selected by CLI as `gpt-6.3-astra`.

Acceptance criteria to validate:
- Plan revision 2 resolves all material S01 findings; remaining issues are advisory or assigned to later modules.
- Acceptance checklist covers Compose static validation + recorded runtime blocker, liveness/readiness fault and recovery, migration state, seed twice with full digest and unchanged=45, corruption detection/atomicity, control documents A/A_copy/B/C and note pairs, demo offline + fixture refusal before seed, explicit live 503/409 with coherent `/meta`, deterministic async timeline on one Uvicorn process, test DB isolation guard, log privacy sentinels, reproducibility artifacts, and learning packet requirements including "what changes if…" and unsolved exercise.

Commands run, actual outcomes, evidence locations:
- Design review attempt 1 (`reviews/S01/design-review.md`) blocked: Codex CLI 0.174.0-alpha.17 lacked `codex-code-mode-host.exe`; verdict BLOCKED, no findings.
- Attempt 2 (`design-review-02.log`) stuck on open stdin; process stopped; no review produced.
- Attempt 3 (`design-review-03.md`, log `design-review-03.log`) with Codex CLI 0.179.0-alpha.5.1, `-m gpt-6.3-astra -s read-only --ephemeral --skip-git-repo-check`, stdin closed, exit 0, header confirms `model: gpt-6.3-astra`; complete review read; verdict FAIL.
- Specification copy hash verified; PyPI versions, pgvector tags, Docker Hub image digests, SQLAlchemy async psycopg docs checked on 2026-12-20.
- No implementation, tests, containers or live calls exist yet. Local PostgreSQL 18 cluster prepared for later non-Docker verification only.

Model profile, dataset version, costs, untested paths:
- Demo only; no model provider; no paid calls; planned dataset `corpus_revision = s01-v1`. Untested: all implementation until built; Docker container runtime on this machine is blocked.

Open questions and previous findings:
- Previous findings: `reviews/S01/design-review-03.md` lines 9–21 (S01) and 23–42 (intermodule, recorded in `docs/decisions.md` under "Recorded for later modules").
- Open question for reviewer: accept Docker runtime blocker mitigation and proceed to implementation?

Read-only review. Do not edit, deploy or contact external recipients.
Return severity, file:line, concrete failure and fix per finding.
List remaining risks and missing evidence separately.
