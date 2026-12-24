# S08 implementation recheck

Reviewer: fresh-context DeepSeek subagent (read-only; Codex CLI temporarily unavailable).
Scope: current S08 working tree fixes for the six findings in `reviews/S08/implementation-review.md`.
Verdict: **ship** — 0 findings; all six findings fixed, no regressions, no production comments, migrations, API changes or dependencies introduced.

## Confirmed fixes

- Medium workspace audit: `prepare` compares stored chunk fields (text, offsets, token count, heading/page, hash, parser revision) and `lexical_text`/`lexical_spans` plus embedding rows/vectors/generation ownership against freshly expected data; `verify_evaluation_snapshot` checks active generation chunk/embedding counts per version; tamper tests cover corrupted lexical payload, missing chunk, missing embedding and mixed profile.
- Medium Langfuse failed runs: export now executes whenever requested+configured regardless of `run_status`, keeping `enabled=true`; loopback integration tests through `run_evaluation` cover completed (162 spans) and failed (2 spans) runs.
- Medium trace id allowlist: UUID regex for chunk/source/version/generation ids and dataset span-id regex for `span_ids`; key-like sentinel rejection and bounds tests.
- Medium live timeout mapping: `ModelCallError("model_timeout")` maps to `live_time_limit_exceeded` when run budget remaining time is exhausted; delayed run-deadline and per-call timeout tests exercise real asyncio timeout paths.
- Low coverage gaps: corrupted-lexical, missing-chunk/missing-embedding, mixed-profile, delayed-timeout and configured Langfuse `run_evaluation` integration tests added.
- Low workspace-mix propagation: count is returned/carried into raw rows and failed retrieval/run trace counts instead of being dropped; nonzero value tested.

Final full pytest, local/container acceptance and evidence are regenerated after these fixes; final Codex review of the whole S08 range remains deferred.
