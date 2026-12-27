# OpenScout S09 | Compact Inbox

Egor approved [this single PNG](mocks/s09-v3/decision/a-inbox-compact.png). Open it at 100% before work. See egor-edits.md. Reject earlier mockups including the larger purple Inbox. Build a full viewport working application. The populated Materials view is the first-screen design target. Empty and demo workspaces retain its chrome. No separate marketing route, oversized typography, decorative backgrounds, glass, nested card grid or invented KPIs.

## THESIS

A private job-research workspace behaves like a compact triage inbox: pick a source on the left, read its exact evidence and versioned requirement on the right, and move through Research, Compare and Runs with the same quiet density. The exact source line is the product's material; no card grid, no marketing surface and no invented dashboard exists between the user and the evidence.

## OWN-WORLD

Neutral matte charcoal app surfaces with hairline rules, collapsed into three flush panes and a 53px top bar. The world is built from the product's own objects: source rows with deterministic local geometric marks, version labels, exact highlighted quotes, requirement accordions, citation rails, sortable matrix rows and compact run history. The folded violet compass mark and wordmark are the only brand furniture; the world is not built on them. The material is flat ink and fine lines, not glass, gradients or floating cards.

## STORY

Enter on Spaces, create a personal space or open the read-only demo corpus. In a fresh space Materials offers exactly three synthetic starter sources (resume, vacancy, project). Imported or starter sources become versioned rows with jobs, status and failures drawn in place. The populated Materials view is the target: select Vector Grove Labs RAG Engineer on Evidence, read the exact requirement quote, follow Resume v1 to the course-only excerpt and Review into Compare. Every other route carries the same shell: Research pairs a question and answer with the exact source panel; Compare opens the matrix, skill detail and manual override with a dated report; Runs shows the history and page-level cost/time; Demo stays clearly labelled and isolated.

## FIRST VIEWPORT

At 1586 × 992 the first view is the populated Materials screen at the approved comp's scale: edge-to-edge panes 219 | 342 | remaining, vertical rules at x219 and x561, 53px top bar, first selected row 60px high at 60px pitch, detail title at x665 y82, tabs with a 2px blue underline at y192, Requirements starting at y228 with expanded RAG prose, and a bottom rule near y922 with Previous K and Next J. Generous unused dark space remains in the reader pane. Empty and demo workspaces keep the same shell and top bar but draw sparse states instead of fake rows.

## FORM

- Layout: three flush panes with independent scrolling; sidebar profile and navigation footer anchored; flexible center and detail columns at wider widths; at <= 900px the sidebar collapses into a fixed burger panel and Materials stacks list/detail with Back.
- Surfaces: rails `#161616`, reader `#1d1d1d`, selected `#323232` flat inset radius 5, hover `#272727`, separators `#343434`. No purple selection tint.
- Type: Inter Variable (local Fontsource) for UI and prose; JetBrains Mono Variable for versions, hashes, counts, costs and timestamps. Body 14/21, metadata 12-13/18, item title 14/20 semibold, pane heading 20/26, role 23/28.
- Accent: `#87bfff` links and active tab underline, `#efb843` caution markers; semantic red only with text for errors. Tiny original multicolor marks identify sources deterministically.
- Motion: flat and quick. Rows answer hover in 160-180ms via background and opacity; tabs move a 2px underline 200ms; accordions animate `grid-template-rows` 0fr to 1fr over 220ms with an opacity fade; panels and dialogs enter in 180ms and exit shorter; buttons press to 0.97. Reduced motion keeps colour and opacity and removes movement.
- Icons: original outline SVG shapes, 16-18px, 1.5px stroke, consistent square caps; no icon font or third-party library.
- States: fixed-size skeletons, plain-language error blocks with one Retry, empty states with a concrete next action, bounded polling with a still-processing state; no spinner-only dead ends.

## Desktop geometry, measured in CSS pixels at 1586 × 992, DPR 1

- Edge-to-edge three flush panes 219 | 342 | remaining 1025. Vertical rules x219 and x561. Aligned 53 high top bar across all panes. Independent pane scrolling below. Keep sidebar profile and right navigation footer anchored, never covering content. Preserve generous unused dark space.
- Sidebar brand folded violet compass 20 at x28 and wordmark x58. Workspace switch then Search, Materials, Research, Compare, Runs. One hairline then Collections, Pinned views. Rows 34 high on 38 pitch, icon x30, text x62. Selected neutral inset x16. Bottom user/settings strip 63 high.
- Vacancies header x236, filter and add at right. Count and sort line 46 high. First selected row x229 y99 w323 h60 radius 5. Subsequent pitch 60. Muted geometric company glyphs 26 at x244, title x298, company 22 below, date right aligned x540. No row separators. Ten items end near y699. Use deterministic local geometric marks and actual data. No fabricated employer identities.
- Detail breadcrumb x600. Small icon tools right. Company mark x600 y95, title x665 y82, metadata below. Tabs Overview, Evidence, Source at y170 with 2px blue active underline y192. Requirements column x619 through x1303, y228. Limit prose width. Thin 41px accordion rows, chevron then label, status flush right. Expanded RAG has vertical quote rule x658, text x670, Resume version link, exact excerpt, amber partial circle Course only, Review right. Bottom rule y922, Previous K and Next J. Preserve alignment at other widths with flexible center and detail constraints.

## Starting tokens to calibrate against the image

Flat neutral #161616 rails, #1d1d1d reader, #323232 selected, #272727 hover, muted 1px #343434 separators. Off-white #ededed text, #c4c4c4 secondary, #aaa metadata, #87bfff links and active tab, #efb843 caution. No purple selection tint. Tiny original multicolor marks only. Local Inter or closest measured sans, regular body 14/21, metadata 12-13/18, item title 14/20 semibold, pane heading 20/26, role 23/28. Match glyph widths and wraps with a real font proof. Outline icons 16-18 with consistent fine strokes. Keep focus visibly distinct. No screenshot background, CSS zoom, baked labels or artificial blur.

## Continuity

Carry the shell, typography, density, tab and selection language through all routes. Research pairs results with exact source. Compare gives the matrix width and opens evidence on demand. Runs uses compact history and detail. Collapse navigation then stack list/detail via Back at narrower widths. Preserve selection, scroll and focus. Allow contained horizontal scrolling for the matrix. Keyboard and touch alternatives for every action. Quiet short state transitions, reduced motion support, branded cold start with actual readiness handoff and custom scrollbar per Vault.

## App equivalents for page sections and footer

- Hero equivalent: there is no marketing hero; the first viewport is the working populated Materials screen (P01), with the shell and empty/demo chrome shared across routes.
- Sections: Spaces entry and create flow; Materials three-pane populated/empty/import/versions; Research composer, filters, answer and source panel; Compare form, history, matrix, skill detail, overrides, export; Runs summary/history/detail; Demo corpus browse, recorded questions and cited highlight.
- Footer equivalent: the detail footer carries Previous K and Next J inside the reader pane, and the sidebar footer holds the local owner, settings/help and X link. No giant wordmark, no status chips and no Astra banner.
- Cloud/live state: `meta.live_available` and `meta.model_available` stay explicit; no fake live model. Simulated/reference runs are labelled wherever answers appear. Cost null is a dash with "Tariff not configured"; zero cost is `$0.00` with the simulated marker.
