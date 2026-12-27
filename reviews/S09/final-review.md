# S09 local review | Compact Inbox

Worker baseline 624469d on top of published 7909e69. No push. S09 personal learning remains open.

## Resolved findings

- High, web/src/pages/MaterialsPage.tsx, EvidencePanel. Historical profile quotes could use the latest revision and open unrelated text. Bind the link to matching version IDs only, label historical excerpts and signal older vacancy evidence.
- Medium, EvidencePanel. Search beyond the first 100 vacancies in each skill and avoid claiming unmatched vacancies were recognized. An intercepted second-page result and a mismatched profile revision were verified in Chromium.
- Medium, EvidencePanel. Removed the special case for one employer. Open the first required skill with learning-only evidence lacking confirmed practice. Make collapsed requirements inert. Cover disclosure and focus isolation in the ten-vacancy browser flow.
- Visual, web/src/components/Icon.tsx and web/src/styles/index.css. Restore the compass silhouette, distinct navigation icons, title alignment and reading width. Secondary quotes expand on demand. Provide a real copy-link action.
- Visual, web/src/styles/index.css. The first C16 check detected an instant disclosure. Animate height and opacity in both directions except for reduced motion. Tighten the toolbar and balance vacancy metadata on narrow screens.

## Reproduction

Follow-up after 19c741a: exclude deleted evidence before choosing the primary quote and computing disclosure counts. Show only a deletion count for lost items. Resolve referenced sources missing from the first list page by ID in the active workspace and compare version IDs before linking. Keep sort direction and excluded-item visibility in search parameters. Browser coverage simulates deleted quotes and a partial source list, then reloads the URL.

Compare [desktop](evidence/final-compact.png) and [mobile](evidence/final-mobile.png) against [the approved comp](../../.impeccable/mocks/s09-v3/decision/a-inbox-compact.png). The [measurement log](evidence/reference-comparison.md) distinguishes the worker baseline. Original worker overlay files are historical.

The seeded job-search corpus and simulated answers are local test data. No provider payment, external delivery or live deployment was tested. The owner walkthrough should trace a question through React, FastAPI and SQL and inspect how a slow prior response is discarded.
