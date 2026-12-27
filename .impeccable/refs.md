# S09 references and directions

Approved target: [Compact Inbox](mocks/s09-v3/decision/a-inbox-compact.png), approved verbatim in `mocks/s09-v3/decision/a-inbox-compact.png` and recorded in `.impeccable/gates.json` and `egor-edits.md`. The build is a dark, dense three-pane desktop application for Scout's populated Materials view. No marketing route. This file is the current lean-v1 reference record; older hero-led exploration is superseded.

## Ref 1 — Kinoria (one highlighted row leads the detail)
Image: D:\Vibecoding\designs\Дизайн-система\_media\arch-kinoria-studio.jpg
Notes: D:\Vibecoding\designs\Дизайн-система\Компоненты из рефов.md
Take: One active row in a dense list owns the reading pane; neighbours stay quiet and the selected item's evidence is shown as a focused block instead of cards. For Scout the row is a source/vacancy, the active state is a flat neutral inset, and the Evidence tab is the focused block with exact quotes.
Reject: The dark cinematic photography, serif display lettering, numbering and decorative captions.

## Ref 2 — Limitless app screen (compact app chrome and leaderboard rows)
Image: D:\Vibecoding\designs\Дизайн-система\_media\arch-app-limitless.jpg
Notes: D:\Vibecoding\designs\Дизайн-система\Рефы — экраны приложений 2026-10.md
Take: A calm, low-contrast toolbar above a dense semantic list with restrained active markers and real numeric summaries. For Scout the toolbar becomes the 53px pane header, and the leaderboard becomes the sortable Compare matrix with tabular numbers and explicit denominators.
Reject: The light trading palette, sport/emoji icons, pill tabs, gradients and marketing footer.

## Ref 3 — Pendle markets (compact table rows and column rhythm)
Image: D:\Vibecoding\designs\Дизайн-система\_media\arch-app-app-pendle-trade-markets.jpg
Notes: D:\Vibecoding\designs\Дизайн-система\Рефы — экраны приложений 2026-10.md
Take: A dense full-width table with consistent row rhythm and sorting affordances in the header; the sticky header used on the Scout matrix is our own layout decision, not claimed from this frame. For Scout the table is the skill matrix; rows open a requirement drawer and the layout scrolls horizontally only inside its pane on narrow screens.
Reject: The neon green accents, glossy cards, token logos and trading chart overlays.

## Last two projects

Scout has no earlier frontend in this repository. The latest two front builds in the local project list are millionsat and zecc. This build takes no palette, corner radius, hover, footer, hero composition or font pair from them. The compact inbox composition comes from the approved s09-v3 comp and the app-screen mechanisms above. No past-site technique is carried over by inertia.

## Anti-slop

- No purple-blue gradients, glass cards with glow, pulsing badges, gradient text, dot-grid backgrounds, SaaS card kits, stock 12-16 px rounding or a giant footer wordmark.
- No outside props (terminal, HUD, labels, stamps, tapes, receipts) and no mascot. The material is the product's own: source excerpts, exact line highlights, citation rails, versions, tabs/files and a requirement matrix.
- Copy is English, compact, no trailing period in headings/buttons/labels/cards/paragraphs, no em/en dashes or double hyphen, no emoji, no kickers, no interaction hints, no empty slogans.
- Source text stays real in the UI: titles, excerpts and counts come from the API; empty/error/loading states are drawn separately and never look like data.
- Surface density: flat neutral rails, one reader surface, hairline rules, one inset selected row; no rounded cards, no shadows, no purple selection tint.

## Tokens

- Palette from the approved Compact Inbox comp (`direction.md`): rails `#161616`, reader `#1d1d1d`, selected `#323232`, hover `#272727`, separators `#343434`, text `#ededed`, secondary `#c4c4c4`, metadata `#aaa`, links and active tab `#87bfff`, caution `#efb843`. Semantic red and green appear only with labels for errors and success. No pure black, no saturated gradients.
- Typography from [[Типографика из рефов]] and the approved comp: Inter Variable for UI and body, self-hosted from Fontsource (regular body 14/21, metadata 12-13/18, item title 14/20 semibold, pane heading 20/26, role 23/28); JetBrains Mono Variable for versions, offsets, counts, costs and timestamps. The proof board with real app lines is `fonts.png`. No display face under 14px, no mono labels under 11px.
- Grid and spacing from [[Сетки и отступы]] and the approved comp: three flush panes 219 | 342 | remaining at the 1586 reference, 53px shared top bar, 60px list pitch, 41px accordion rows, independent pane scrolling, content column aligned on a stable left edge with limited prose width. Mobile stacks from 320px with no horizontal page overflow and only the Compare matrix scrolls inside its container.
- Motion from [[Тайминги и easing]] and [[Микроанимации]]: interface 150ms-250ms, direct colour/opacity hover 180ms, one signature curve `cubic-bezier(0.22, 1, 0.36, 1)`, exits shorter than entrances, transform and opacity only, `prefers-reduced-motion` keeps opacity/colour and removes translation and scale.
- Components from [[Компоненты из рефов]]: compact top bar with a backing, fixed mobile burger panel under the header, flat inset selection, 2px active tab underline, smooth accordion rows, native semantic table with sortable `th` buttons and `aria-sort`, drawers and dialogs with native `<dialog>` focus return and Escape.
- [[Нестандартные решения]] and [[Визуальные рефы — 21st.dev и Dribbble]]: the signature move is the exact source line as a physical object: a highlighted line in a real source excerpt with a citation rail and mono metadata, repeated in Research and Demo. No UV cursor, no decorative globe, no outer-space background.

## Directions

### A — Compact Inbox (approved)
Full-viewport dark triage inbox: 219px rail, 342px source list, remaining reader pane; aligned 53px top bar; neutral inset selection; Evidence accordion with exact source line, resume excerpt and Course only marker. Flat `#161616`/`#1d1d1d` surfaces, #87bfff active accent, Inter Variable plus JetBrains Mono.
Typicality: 2/5 — dense developer-tool inbox composition is specific to a source-grounded research workspace and not a stock dashboard.
Comp: yes

### B — Split Workspace
Light warm paper split view with two equal documents, a slim vertical icon rail and a bottom review strip. Left vacancy requirements and right resume excerpts are connected by a thin thread; pale yellow and mint highlights mark the conflicting pair.
Typicality: 2/5 — side-by-side evidence comparison is a direct reading of vacancy-versus-resume verification.
Comp: yes

### C — Search Workspace
Search-first research notebook with a misty lavender-blue rail, an inset paper surface and one large query field. The answer sits in a narrow reading column with numbered citations and an anchored source preview popover.
Typicality: 2/5 — command-palette research flow is distinctive for a local evidence tool.
Comp: yes
