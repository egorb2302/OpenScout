# S09 local review | Compact Inbox

Worker baseline 624469d on top of published 7909e69. No push. S09 personal learning remains open.

## Resolved findings

- High, web/src/pages/MaterialsPage.tsx, EvidencePanel. Historical profile quotes could use the latest revision and open unrelated text. Bind the link to matching version IDs only, label historical excerpts and signal older vacancy evidence.
- Medium, EvidencePanel. Search beyond the first 100 vacancies in each skill and avoid claiming unmatched vacancies were recognized. An intercepted second-page result and a mismatched profile revision were verified in Chromium.
- Medium, EvidencePanel. Removed the special case for one employer. Open the first required skill with learning-only evidence lacking confirmed practice. Make collapsed requirements inert. Cover disclosure and focus isolation in the ten-vacancy browser flow.
- Visual, web/src/components/Icon.tsx and web/src/styles/index.css. Restore the compass silhouette, distinct navigation icons, title alignment and reading width. Secondary quotes expand on demand. Provide a real copy-link action.
- Visual, web/src/styles/index.css. The first C16 check detected an instant disclosure. Animate height and opacity in both directions except for reduced motion. Tighten the toolbar and balance vacancy metadata on narrow screens.

## Reproduction

Follow-up after 14f28fa: suppress automatic selection through 900px, render Import outside the hidden reader, reset all query filters, and retain saved quotes on a failed profile lookup with Retry links. Source-list API accepts optional updated_order, archived_only and hide_excluded. SQL applies these before LIMIT/OFFSET and preserves the previous default ordering for existing callers. Covered with a database regression using single-row pages, a narrow-screen Back and reload test, and an intercepted HTTP 500 followed by a successful retry.

Follow-up after 19c741a: exclude deleted evidence before choosing the primary quote and computing disclosure counts. Show only a deletion count for lost items. Resolve referenced sources missing from the first list page by ID in the active workspace and compare version IDs before linking. Keep sort direction and excluded-item visibility in search parameters. Browser coverage simulates deleted quotes and a partial source list, then reloads the URL.

Compare [desktop](evidence/final-compact.png) and [mobile](evidence/final-mobile.png) against [the approved comp](../../.impeccable/mocks/s09-v3/decision/a-inbox-compact.png). The [measurement log](evidence/reference-comparison.md) distinguishes the worker baseline. Original worker overlay files are historical.

The seeded job-search corpus and simulated answers are local test data. No provider payment, external delivery or live deployment was tested. The owner walkthrough should trace a question through React, FastAPI and SQL and inspect how a slow prior response is discarded.

## Verification on December 28

The front-post controller passed at 352e355. Its remaining low finding concerned HTTP 500 console filtering in the mobile regression. The test-only follow-up now captures the exact detail URL, injects a single failure and ignores only that URL's expected browser resource error once. All four Playwright scenarios passed again in 55.9 seconds. Production sources are unchanged since the reviewed build.

The full Python rerun passed all 522 tests without a threshold change. The preceding run missed the S07 long-string timing bound by 0.75 ms under concurrent load. The isolated test also passed. After the list API changes a focused S02/S09 rerun passed 17 including the new ordering regression. The large-history purge already covered by the full run was deselected in this follow-up. No single 523-test run is claimed.

Production bundle index-B4dTfMPT.js passed local acceptance 22/22 and isolated Compose 15/15. Local command output is under .local/final09/last-local and last-container. Ruff, formatting, mypy, strict frontend build and 23 Vitest tests passed. Earlier worker reports in evidence/ describe the original build unless superseded by this log.

Final UI-only corrections after 3fe3df9: mobile Filter sources returns to the list, Back to list remains available on failure or loading, and list results carry a query key to prevent stale automatic selection. Verified a delayed vacancy-to-resume filter change in Chromium. Production build index-XFH3Atk6.js passed all four Playwright scenarios including a failed live source request on mobile followed by a successful return to the list. The captured desktop PNG remained byte-identical.
