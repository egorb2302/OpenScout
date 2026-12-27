# S09 build plan

Approved comp: `.impeccable/mocks/s09-v3/decision/a-inbox-compact.png`. Product: OpenScout, a local source-grounded career research workspace. This plan covers the full working application carried by the shell: Spaces, Materials, Research, Compare, Runs and Demo. The populated Materials view is the first-screen target.

## P01 hero: populated Materials first screen (compact inbox shell)

Base: [[Компоненты из рефов#Choosing a mechanism]]
Quote: the mechanism is chosen by the user's task on the screen, not by how impressive it is.
Base: [[Компоненты из рефов#One highlighted row leads the details panel]]
Quote: one row is always active, the neighbors are muted;
Ref: D:\Vibecoding\designs\Дизайн-система\_media\arch-kinoria-studio.jpg
Take: The first viewport is the working three-pane Materials screen, not a marketing hero. Eye path: selected vacancy row in the 342px list, role title and tabs in the reader, expanded requirement quote with its resume excerpt, then the Review action into Compare. Three planes: front is the shared 53px top bar and the flat inset selected row; middle is the readable list and evidence column; back is the quiet matte charcoal reader and rails. Animation recipe: on route ready the reader content fades 0 to 1 in 180ms while the selected row's background settles in 160ms; reduced motion keeps only the opacity step and never moves the panes.
World: The inbox is built from Scout's own objects, a bounded list of sources on the left and exact versioned evidence on the right; the folded compass mark stays a small brand anchor and never becomes the composition.

## P02 section: sidebar rail, workspace switch and navigation

Base: [[Компоненты из рефов#Navigation]]
Quote: logo on the left, section links and icons (sound, X, burger) on the right, height 64 px, transparent, after scroll background 92% and a 1 px line.
Base: [[Композиция и архитектура страниц 2026-10#5. Index and list]]
Quote: A page whose main content is a list: tokens, markets, portfolio, companies.
Ref: D:\Vibecoding\designs\Дизайн-система\_media\arch-app-limitless.jpg
Take: A 219px anchored rail holds the brand, workspace switch, five primary routes, Collections kind filters and Pinned views, with the owner strip pinned at the bottom. Eye path: workspace name, selected route, then the collection filter that changes the list. Three planes: front is the brand row in the shared top bar; middle is the single-line navigation list; back is the flat rail with one hairline per group. Animation recipe: row hover shifts background from transparent to #272727 in 160ms and the active 3px inset indicator scales from 0.6 to 1 in 180ms; reduced motion keeps colour only.
World: Navigation behaves like a file shelf inside the same dark tool, using source kinds as collections and real server-backed filters as pinned views rather than invented dashboard shortcuts.

## P03 section: source list pane (Materials)

Base: [[Компоненты из рефов#App screens: forms, tables, states]]
Quote: Batch 2026-10-12, live screens ([[Рефы — экраны приложений 2026-10]]), captured without a wallet.
Ref: D:\Vibecoding\designs\Дизайн-система\_media\arch-app-limitless.jpg
Take: A 342px list shows 60px pitch rows with a deterministic 26px geometric source mark, role or title, muted employer or kind, right-aligned date and a flat neutral inset for the active row. Eye path: pane heading and count, active row's title and employer, then the inline status marker when a job or deletion is present. Three planes: front is the persistent list header with filter and add tools (a Scout layout decision); middle is the rows with title, metadata and status; back is the flat rail with no row separators. Animation recipe: newly loaded rows enter with opacity 0 to 1 and translateY 6px to 0 over 220ms staggered 20ms, capped at ten rows; hover colour 160ms; reduced motion removes the shift.
World: Rows are the archive itself, each one a real source record with deterministic local marks, honest job status and real dates, never a fabricated employer or placeholder logo.

## P04 section: detail reader, tabs and Evidence accordion

Base: [[Компоненты из рефов#Context from list to detail (shared element)]]
Quote: the card's cover or object is also on its page (token feed → token page, collection → NFT); the user must not lose track of what they clicked.
Ref: D:\Vibecoding\designs\Дизайн-система\_media\arch-kinoria-studio.jpg
Take: The reader keeps one stable left edge (x600 breadcrumb, x619 requirements) with Overview, Evidence and Source tabs, 41px accordion rows, a 2px blue underline and a 684px prose column. Eye path: role title and metadata, active tab, requirement rows, expanded exact quote with resume evidence and status, then Review or a source action. Three planes: front is the reader top bar tools and bottom Previous/Next strip; middle is the evidence text and links; back is the reader surface with generous unused dark space. Animation recipe: accordion panels animate grid-template-rows 0fr to 1fr over 220ms with an opacity fade; the tab underline slides 200ms; expanding RAG by default on the target vacancy uses the same recipe only after the row is mounted; reduced motion swaps height instantly and fades opacity.
World: Evidence is shown as a physical source line: a vertical quote rule, exact stored quote text, a version link and a learning-only marker, with Review carrying the user into the matrix instead of duplicating controls.

## P05 section: Research composer, answer and exact source panel

Base: [[Компоненты из рефов#Choosing a mechanism]]
Quote: the mechanism is chosen by the user's task on the screen, not by how impressive it is.
Ref: D:\Vibecoding\designs\Дизайн-система\_media\arch-app-app-pendle-trade-markets.jpg
Take: A two-part workspace pairs the question composer and filters with a status timeline, claims, citation chips and retrieved excerpts; choosing a citation opens the source panel beside the answer. Eye path: question field, submit action, status and claims, citation chip, then the highlighted exact line in the source panel. Three planes: front is the composer and its active filter chips; middle is the answer and citation list; back is the source panel with muted neighbour context. Animation recipe: the answer area fades and rises 4px over 200ms on run completion; the source panel slides in from 12px with opacity over 220ms; reduced motion keeps only opacity.
World: The screen is a reading desk, not a chat bubble wall; retrieval excerpts stay visible even when generation fails, and the source panel is the exact passage object with stored offsets highlighted.

## P06 section: Compare form, dated reports and skill matrix

Base: [[Компоненты из рефов#App screens: forms, tables, states]]
Quote: Batch 2026-10-12, live screens ([[Рефы — экраны приложений 2026-10]]), captured without a wallet.
Ref: D:\Vibecoding\designs\Дизайн-система\_media\arch-app-app-pendle-trade-markets.jpg
Take: A compact filter and report form sits above a saved-report history and a sortable native table with a persistent column-header row, explicit denominators, sample counts and a small-sample warning; a skill row opens a detail drawer with manual override. The sticky table header used on long matrices is Scout's own layout decision. Eye path: report date and filters, sample counts, sortable skill rows, expanded skill evidence, then override or Export. Three planes: front is the sticky table header and active sort; middle is the matrix with count and share columns; back is the report surface with contained horizontal scroll on narrow screens. Animation recipe: sorted rows settle without a jump by fading stale values 120ms before painting the new order; the skill drawer enters from the right 12px over 220ms; reduced motion keeps opacity only.
World: The matrix reads like a ledger of requirements: absolute counts always beside shares, conflict and review columns visible, and the export button states the exact saved report date and revisions.

## P07 section: Runs and quality history

Base: [[Компоненты из рефов#One highlighted row leads the details panel]]
Quote: one row is always active, the neighbors are muted;
Ref: D:\Vibecoding\designs\Дизайн-система\_media\arch-app-limitless.jpg
Take: A compact page summary shows page totals and known cost only, above a paginated run list whose selected row loads the full answer, calls, tokens, latency, cost and verification. Eye path: page summary, run row status and question excerpt, then the detail timeline and citation links back to Research. Three planes: front is the summary strip and pagination; middle is the compact run rows; back is the detail panel. Animation recipe: selecting a row fades its inset 160ms and the detail panel fades 180ms; reduced motion keeps colour and opacity only.
World: Runs read as an audit log of the same citation object, with simulated marker, null tariff shown as a dash with explanation, and no hidden claims about model quality.

## P08 section: Spaces entry, empty workspace and Demo corpus

Base: [[Компоненты из рефов#Choosing a mechanism]]
Quote: the mechanism is chosen by the user's task on the screen, not by how impressive it is.
Ref: D:\Vibecoding\designs\Дизайн-система\_media\arch-app-limitless.jpg
Take: Spaces lists personal workspaces newest first with a create panel and a clearly separated read-only demo entry; an empty workspace keeps the shell and shows exactly three starter sources in the Materials list; Demo keeps its own route and label with corpus counts, browse filters and recorded questions. Eye path: page heading and primary create action, workspace or starter rows, then open. Three planes: front is the top bar and primary action; middle is the truthful empty state or compact list; back is the same flat dark surface. Animation recipe: empty and list blocks fade 0 to 1 over 180ms on load; buttons shift background and inset 160ms; reduced motion keeps opacity and colour.
World: Empty states name what is missing and offer one real next action, never fake rows or seeded personal data; the demo corpus stays labelled simulated and never mixes with personal lists.

## P09 page: Materials product screen and cross-route shell

Base: [[Компоненты из рефов#One highlighted row leads the details panel]]
Quote: one row is always active, the neighbors are muted;
Base: [[Сетки и отступы#App screens: layouts and row heights]]
Quote: Batch takeaway: terminal data 23–36 (book, trade feed, positions), leaderboards and token lists 48–56, card rows 64–90.
Ref: D:\Vibecoding\designs\Дизайн-система\_media\arch-kinoria-studio.jpg
Take: The Materials screen is the reference three-pane app: 219 rail, 342 list and remaining reader, 53px aligned top bar, independent scrolling, anchored sidebar footer and detail Previous/Next footer. Eye path: rail context, active source, detail title, evidence, action. Three planes: front is the shared top bar; middle is the list and detail content; back is the pane surfaces. Animation recipe: pane changes animate opacity only over 180ms and selection uses a 160ms background transition; no zoom, no screenshot background and no CSS transform scaling.
World: One shell and one type system carry every route; widths flex without moving the reader's left edge, and narrow screens stack list and detail with a real Back action.

## P10 button-hover: flat inset selection, tab and action response

Base: [[Дизайн-система/Микроанимации#How to use during a build]]
Quote: One technique per element type across the whole site: all buttons respond the same way, all cards the same way.
Base: [[Компоненты из рефов#One highlighted row leads the details panel]]
Quote: one row is always active, the neighbors are muted;
Ref: D:\Vibecoding\designs\Дизайн-система\_media\arch-kinoria-studio.jpg
Take: Buttons, tabs, rows and links respond with flat surface and rule changes: background in 160-180ms, tab underline slides 200ms, links shift a 2px underline or arrow in 180ms, press scales to 0.97 in 100ms. Eye path: control rest state, hover contrast, visible focus ring, pressed state. Three planes: front is the control, middle is its label or icon, back is the flat surface with a 1px focus ring in #87bfff. Animation recipe: colour and opacity 180ms cubic-bezier(0.22, 1, 0.36, 1), transform only on press, no lift or glow; reduced motion keeps colour and press scale removed.
World: Responses come from ink and paper-like surfaces: the active tab is a blue rule, the selected row is an inset block, and a button darkens or lightens its own flat plane instead of floating or glowing.

## P11 states: loading skeletons, empty, error and retry

Base: [[Интерфейс/Пустые экраны, загрузка, ошибки#State map · skeleton]]
Quote: Loading (first) | no data yet | skeleton of the same size, not an empty window
Base: [[Интерфейс/Пустые экраны, загрузка, ошибки#Three jobs of an empty state · skeleton]]
Quote: First run. What will appear here and how to create it.
Ref: D:\Vibecoding\designs\Дизайн-система\_media\arch-app-app-pendle-trade-markets.jpg
Take: Every async surface draws a fixed-size skeleton at its final height with aria-busy and a status line, an empty state with one concrete action, and a plain-language error block with Retry; long polls stop at three minutes into a still-processing state with manual refresh. Eye path: state heading, reason line, primary action. Three planes: front is the status line and action; middle is the skeleton or message; back is the same pane surface. Animation recipe: skeleton opacity pulses 0.55 to 1 over 1200ms linear; message and action fade 0 to 1 in 180ms; reduced motion stops the pause and keeps static tones.
World: States are drawn from the product's quiet paper language, never fake rows or a spinner; job stages, errors and deleted-source tombstones are honest status objects.

## P12 preloader: branded compass cold start

Base: [[Техники/Прелоадеры#Our defaults]]
Quote: In `index.html` an inline-CSS preloader (brand object, pure CSS) and `html.is-loading`.
Base: [[Техники/Прелоадеры#Our defaults]]
Quote: A spinner and a bare percent are forbidden.
Ref: D:\Vibecoding\designs\Дизайн-система\_media\arch-app-limitless.jpg
Take: The cold load shows the folded compass mark with the OpenScout wordmark and a thin loading rule in the app's palette from the first frame; the app root stays hidden until fonts and the first render are ready, then the veil lifts in under 300ms well inside the 4s budget. Eye path: compass mark, wordmark, thin rule. Three planes: front is the compass mark and rule; middle is the wordmark; back is the solid #161616 cover. Animation recipe: the mark draws a 180-degree needle fold over 900ms cubic-bezier(0.22, 1, 0.36, 1) and the rule fills with opacity; the cover exits via opacity over 220ms; reduced motion shows a static mark and cuts the fill animation.
World: The loader is the product's own folded compass instrument calibrating on the matte rail, not a stock spinner or progress percentage.

## P13 footer: reader Previous/Next strip and sidebar owner strip

Base: [[Компоненты из рефов#Footers]]
Quote: A giant word in the footer is not the default (Egor's decision 2026-10-03): a logo capsule repeated huge
Ref: D:\Vibecoding\designs\Дизайн-система\_media\arch-app-limitless.jpg
Take: The Materials reader footer is a 44px rule with Previous K and Next J and the sidebar footer is a 63px owner strip with settings/help and X icon; both stay anchored, never cover content and carry no status chips or giant word. Eye path: previous label and keycap, next label and keycap. Three planes: front is the keycap chips and hover state; middle is the navigation labels; back is the flat footer surface. Animation recipe: row hover fades background 160ms; keycaps press 80ms; reduced motion keeps colour only.
World: Footers are working navigation and owner controls inside the same flat toolbar material, never marketing banners or decoration.

## P14 scrollbar: custom pane scrollbars

Base: [[Техники/Скроллбары#Our defaults]]
Quote: Color and thickness come from brand tokens: `--sb-thumb`, `--sb-track`, `--sb-w`. By default the thumb is 4px, on hover 8px.
Ref: D:\Vibecoding\designs\Дизайн-система\_media\arch-app-app-pendle-trade-markets.jpg
Take: Every scrolling pane gets a thin webkit scrollbar with a #3a3a3a thumb and transparent track, thickening on hover; `scrollbar-color` on html/body stays auto so Chromium keeps the custom rule; the page itself is a fixed viewport shell on desktop and scrolls normally on narrow screens. Eye path: pane edge thumb. Three planes: front is the thumb; middle is the track; back is the pane surface.
World: The scrollbar is a hairline instrument on the dark rail rather than a browser default or a decorative progress bar.
