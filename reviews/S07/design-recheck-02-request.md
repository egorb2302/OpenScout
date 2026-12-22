# Review request for Codex - S07 design recheck 02

Project / module / specification revision: Scout / S07 (Career matrix) / specification 0.1 (`Scout-Spec-v0.1.md`, SHA-256 `B4D7CDE709A45BDE9EC466CF3B1A62070FAB692F3B3FACBAE866775406C868DD`).

Review type: design contract recheck of revision 3 after `reviews/S07/design-recheck-01-review.md` (fix first: 0 critical / 2 high / 4 medium / 0 low, F1 still open + F9-F13).

Revision 3 changes:
- F1: D-102 classification requires a practice/action cue in the **same semantic clause** as the skill mention; clauses are tokenized with skill spans atomic, split on clause punctuation and coordinating conjunctions. Sentence-level learning/negation/intention still disqualify. Negative tests `Built Python services; RAG skills` and `Built Python services and RAG skills`: RAG unclassified, Python positive.
- F9: D-100/D-104/§3.2 add per-attribute provenance (`text|title|metadata|missing|none`); representative promotion reloads surviving version text/title/metadata and re-extracts attributes/provenance; deleted metadata/title-derived values cannot remain. Trigger allows only promotion fields + attribute/provenance refresh.
- F10: D-103/§6 expose `latest_override_version`, `latest_reviewer_value`, `override_outdated`; PATCH checks only target snapshot `expected_version` (not global version), computes new global version `max(global.version or 1, expected_version) + 1`, updates target snapshot + global template; old report/export remains immutable under later PATCHes elsewhere, and a divergent snapshot can be reconciled explicitly.
- F11: D-104 on surviving duplicate promotion migrates/merges global overrides for deleted source+content_hash to surviving representative source/version (highest `(version, updated_at, source_id)`), deletes deleted-source rows; requirement snapshot keeps applied version; new reports/PATCH work against transferred version.
- F12: D-099/D-100/§3.3/§4.3 move `review_required` to per-mention `requirement_evidence`; requirement aggregates valid non-review mentions independently, so a valid Python mention counts even when another line's malformed expression also mentions Python; malformed-only skill row is review_required/unresolved until manual override.
- F13: D-103/§5.3 escape every untrusted text field with `redact_contacts` -> `html.escape(quote=True)` -> full Markdown punctuation escaping (including links/images/HTML/autolinks); line breaks collapsed; citation references only validated UUID/numeric IDs in plain code spans; no hyperlinks from untrusted values.

Repository/base: `D:\projwcts\OpenScout`, `main`, base `7539354b4b9c5455ba85339d9c97e001c55ca804`; design-only files `reviews/S07/plan.md` revision 3 and requests; no S07 code/migration/tests yet.

Please recheck closure of F1 and F9-F13 and return `Verdict: ship` or `Verdict: fix first` with counts. Read-only; no edits, no external providers.
