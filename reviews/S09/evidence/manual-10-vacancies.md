# Manual ten-vacancy trial

Module S09 acceptance, D-140 step 7. The dedicated synthetic fixture is `manual-10-vacancies.fixture.json` (revision `s09-manual-10-v1`): 10 allowed synthetic vacancies plus one resume, one course document and one note. The hand-computed expectations are recorded in `manual-10-vacancies.expected.json`; the Playwright test loads both files and asserts the visible matrix, alternative group, conflict, profile classifications and Markdown export against them.

## Fixture roles

The fixture keys `v1` through `v10` are the ten vacancy documents; `resume`, `course` and `note` are the profile, course and note documents. Every expected skill row and share is listed in `manual-10-vacancies.expected.json`.

| Vacancy | Key requirement | Profile material |
|---|---|---|
| `v1` RAG Engineer, Vector Grove Labs | Python required, RAG required, PostgreSQL preferred | Resume with course-only RAG |
| `v2` Applied AI Engineer, Northwind Analytics | Python required, RAG preferred | Course and resume |
| `v3` ML Engineer, Quiet Current AI | Python required, SQL preferred | Resume |
| `v4` Retrieval Engineer, Summit Meridian Search | Python and SQL required, RAG preferred | Resume and course |
| `v5` Senior Data Engineer, Cedar Peak Retail | Python, PostgreSQL and Docker required, SQL preferred | Resume |
| `v6` Product Analyst, Harborlight Fintech | SQL and Python required, React preferred | Resume |
| `v7` Frontend Platform Engineer, Juniper Grid | TypeScript and React required, Docker preferred | Resume |
| `v8` Platform Engineer, Alt Co | Java or Kotlin alternative group required, Java preferred | Resume |
| `v9` Backend Engineer, Duplicate Python Co | Python required with a required/preferred conflict | Resume |
| `v10` Platform Engineer, Scope Co | Python and Docker required, SQL preferred | Resume |

## Hand-computed matrix

Denominator: live N = 10 validated unique vacancies, so each share is count / 10; duplicates removed 0, unrecognized 0, lost 0.

| Skill | Required count | Required share | Preferred count | Preferred share | Ambiguous | Alternative | Conflicts | Review required | Profile |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Python | 8 | 80.0% | 0 | 0.0% | 0 | 0 | 1 | 0 | confirmed |
| SQL | 2 | 20.0% | 3 | 30.0% | 0 | 0 | 0 | 0 | confirmed |
| Docker | 2 | 20.0% | 1 | 10.0% | 0 | 0 | 0 | 0 | not confirmed |
| RAG | 1 | 10.0% | 2 | 20.0% | 0 | 0 | 0 | 0 | not confirmed; 2 course-only (learning-only) evidence items |
| PostgreSQL | 1 | 10.0% | 1 | 10.0% | 0 | 0 | 0 | 0 | not confirmed |
| React | 1 | 10.0% | 1 | 10.0% | 0 | 0 | 0 | 0 | confirmed |
| TypeScript | 1 | 10.0% | 0 | 0.0% | 0 | 0 | 0 | 0 | not confirmed |
| Java | 0 | 0.0% | 1 | 10.0% | 0 | 0 | 0 | 0 | not confirmed |
| Kotlin | 0 | 0.0% | 0 | 0.0% | 0 | 1 | 0 | 0 | not confirmed |

Alternative group: one group from `v8` (Java / Kotlin, priority required, quote "Java or Kotlin for backend services."). Conflict: Python on `v9` with effective priority required and conflict priorities Required / Preferred. Profile: RAG is not_confirmed with two learning-only course evidence items; Python, SQL and React are confirmed. The note document is excluded from profile evidence and from vacancy counts.

## Assertion target

Playwright seeds the fixture in a separate workspace, opens the saved report and asserts every visible matrix cell against the expected file: skill name, required/preferred/ambiguous counts and shares, conflicts, review-required mentions, profile status and course-only counts. It also opens the Alternative groups and Conflicts panels, opens the RAG skill detail to verify Course only and Not claimed evidence, checks the Vector Grove Labs exact requirement quote, verifies the Markdown export rows (for example `| Python | 8 | 0 | 0 | 0 | 0 | 1 | 80.0% | 0.0% | 0.0% | confirmed |` and `- RAG: required 1/10, preferred 2, ambiguous 0, profile not_confirmed, learning-only 2, conflicts 0`), and confirms there is no small-sample warning at N = 10.
