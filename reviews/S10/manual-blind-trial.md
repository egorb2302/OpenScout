# S10 blind first-report trial

Status: **pending independent human tester**. The automated clean-room path passes (see `s10_delivery` in `reviews/S10/evidence/s10-delivery.json`), but the spec acceptance item "Незнакомый тестировщик получает первый отчёт без помощи" requires a person who has not worked on Scout.

## Protocol

1. Start from a fresh local environment using README "Quick Start: Docker Compose" (or a fresh local database) with the built web bundle. Do not seed personal data.
2. Give the tester only the public URL and the README "S10 delivery, deletion and backup" first-report paragraph. Do not explain the UI or give shortcuts.
3. Ask the tester to produce a first Compare report with an export and show the matching run history.
4. Observe without helping; record the first blocking point, total time and any place where the tester needed help.
5. Then let the tester delete the workspace through the UI and confirm the API returns 404.

## Pass criteria

- The tester reaches a saved Compare report and exports Markdown without help or code edits.
- The run/history entry matches the question/report and the exact citation opens the stored passage.
- The tester can delete the workspace with the exact-title confirmation and sees no remaining workspace row.
- No console errors, no horizontal overflow at 320/375, no secrets in the demo or evidence.

## Result

- Tester: pending (not yet performed)
- Time to first report: pending
- Friction / documentation gaps: pending
- Result: pending
