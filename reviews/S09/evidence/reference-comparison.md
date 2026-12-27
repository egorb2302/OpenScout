# Reference state comparison, 1586 x 992 DPR 1

## Final lead pass after 624469d

Current capture: [final-compact.png](final-compact.png). Measured in Edge against the served Vite build at DPR 1. Sidebar and list are 219 and 342 wide, toolbar 53 high, selected row (229,99) 323 × 60, role title (665,82), requirements x619 width 684. The actual RAG quote spans two lines. Additional quotes expand on demand. Resume classification remains visible. Copy view link, refresh and X are working controls. Dates show actual update times. Open the first required skill with unconfirmed learning evidence regardless of employer. Historical comparisons below describe the preceding worker version.

## Worker baseline

Approved comp: `.impeccable/mocks/s09-v3/decision/a-inbox-compact.png` (1586 x 992).
Final capture: `.impeccable/review/hero-repro.png` and `reviews/S09/evidence/after-reference-materials-1586.png`, captured from the production `web/dist` served by the final FastAPI build against a clean seeded workspace (`Job search`, ten corpus vacancies, English profile/course/note documents and a saved report; Vector Grove Labs RAG Engineer selected on Evidence with RAG expanded).
Before capture: `reviews/S09/evidence/before-reference-materials-1586.png` (earlier populated state before final density, type and alignment corrections).
Sheets: `reference-side-by-side.png`, `reference-overlay.png`. Round-two single-pane and demo checks: `after-research-single-pane-1440.png`, `after-research-single-pane-375.png`, `after-demo-1440.png`.

## Measured anchors

| Anchor | Comp target | Final build | Delta |
|---|---|---|---|
| Sidebar / list / detail panes | 219 / 342 / remaining 1025 | 219 / 342 / 1025 | 0 px |
| Pane rules | x219 and x561 | x219 and x561 | 0 px |
| Top bar height | 53 px | 53 px | 0 px |
| Brand mark / wordmark | folded compass 20 at x28, wordmark x58 about 95 wide | folded compass at x28, wordmark x58 95.6 x 18 | aligned |
| First list row inset and geometry | x229, y99, 323 x 60, radius 5 | x229, y99, 323 x 60, radius 5 | 0 px |
| List row pitch | 60 px, 10 items | 60 px, 10 items | 0 px |
| List date alignment | top-aligned with row title | top-aligned (x461 y109 line box) | aligned |
| Detail title | x665, y82, role 23-24/28 | x665, y82, 24/28 | 0 px |
| Detail meta | about 14 px under title | x665, y114, 14/20 | 0 px |
| Tabs row and underline | y170 baseline, 2 px blue underline y192, x692-778 about 86 px wide | tabs box x600 y156, active underline x692-779 width 87.2, 15 px type, first tab label at x600 | 0-1 px |
| Requirements heading | x619, y227-228, about 20/26 | x619 text y227 (box y223), 133.9 x 26 (20/26) | 0-1 px |
| Requirement row height | 41 px | 41 px, first row y261 | aligned |
| Expanded RAG panel | x619 through x1303 | x619 width 684, quote text starts x672 in a 452 px box (438 px content at 15/22) | aligned |
| Selected row surface | flat neutral inset radius 5 | flat #323232 inset radius 5 | aligned |
| Sidebar owner strip | anchored 63 px | anchored 63 px | aligned |
| Reader footer Previous K / Next J | anchored near y922 | anchored above bottom pane rule | aligned |

## Salient elements

- Three flush panes, 53 px shared top bar, independent scrolling and anchored footers: match.
- Neutral matte palette and hairline separators (`#161616`, `#1d1d1d`, `#323232`, `#272727`, `#343434`, `#87bfff` accent, amber caution ring): match.
- Inter Variable body and JetBrains Mono metadata with compact density, 14/21 prose and 12-13 px metadata: match.
- Solid folded compass mark and 18 px wordmark: match.
- Vacancies list with deterministic local marks, role/employer labels, right-aligned top-aligned updated dates and a single active inset on the Materials route (Collections no longer repeats the inset/bar): match.
- Detail breadcrumb, role title and meta (Vector Grove Labs, Remote, Nov 5), Overview/Evidence/Source tabs with a single blue underline on the active tab in both motion and reduced-motion captures: match.
- Requirements accordion with Python closed, RAG expanded with vertical quote rule, exact stored requirement quote at 15/22 in the comp's narrow prose column, version link, exact profile excerpts, amber Course only ring and Review link: match in geometry and semantics; profile rows come from the real S07 classification (two Course v1 `learning_only` rows with exact quotes plus Resume `Not claimed`) instead of the comp's condensed single excerpt.
- Single-pane routes show one top-bar title with tools right and no leftover 561 px seam; Demo is titled Demo corpus and carries one status line under the heading instead of an eyebrow chip stack.

## Recorded deviations

1. The list shows the real updated date (Dec 27 here, sorted descending by `updated_at`) while the detail meta shows the vacancy's real `posted_at` metadata (Nov 5). The mock shows inconsistent dates; real data and the "Updated" sort are truthful now.
2. RAG profile evidence shows all stored classifier evidence rows (two Course v1 rows, then Resume Not claimed) rather than the mock's shortened Resume quote. This is longer than the mock below the quote but uses exact stored quotes and offsets and keeps the Course only and Review affordances. The requirement quote also keeps the real stored `RAG: ` prefix, so it wraps to three lines inside the comp-width 438 px column instead of the mock's two; line ends stay near x1090-1135 with the comp's unused right space preserved.
3. Top-right tools are the app's real actions (Refresh, X link) rather than the mock's bookmark/clipboard/ellipsis decoration; the sidebar owner is labelled "Local owner" rather than a personal name.
4. The reference workspace is the clean seeded "Job search" workspace with real corpus employer names; the gate matrix uses this clean reference workspace for Materials, Compare and Research/Runs routes, so no synthetic fixture company names appear in production captures.

All primary pane edges, row pitch, title/tabs/requirements anchors, controls, palette and type are within 0-1 px of the approved comp.
