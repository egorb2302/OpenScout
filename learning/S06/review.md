# S06 — карточка повторения

## Суть в одном абзаце

Гибридный поиск = два независимых списка кандидатов (точный векторный косинус и PostgreSQL FTS по каноническим токенам), объединённые RRF `1/(60+rank)` и обрезанные до 10, с опциональным локальным reranker по покрытию терминов и фразе. `scout-lexical-v1` хранит `C++`/`C#`/`.NET` как отдельные защищённые токены `t...`, обычные слова как `w...`, пунктуацию как `p<hash>`, поэтому `C`, `C#`, `C++`, `net`, `.NET`, `ASP.NET`, `Node.js`, `node` не смешиваются случайно.

## Ключевые формулы и правила

- RRF: `sum(1 / (60 + rank))`, rank с 1, веса `{vector:1, lexical:1}`, сортировка `(-score, chunk_id)`, затем top-10.
- Reranker: `0.60*term_coverage + 0.25*phrase_hit + 0.15*heading_coverage`; пустые термины → score 0 и pre-rank порядок; кандидаты только из top-10 гибрида.
- FTS: `to_tsquery('simple', array_to_string(terms, ' | '))`, `ts_rank_cd(..., 32)`, `ORDER BY score DESC, chunk_id ASC LIMIT 20`.
- Heading: `searchable_heading` пропускает только `len <= 500`; тело — spans, полностью внутри `[char_start, char_end)`.
- `/search` по умолчанию `strategy=hybrid`, `reranker=none`; `hybrid` возвращает ≤10, явные `vector`/`lexical` — до 20.
- `/search/compare` limit 1..10, три независимые стратегии на одном снимке; без политики/reranker.

## Быстрый чек ошибок

1. `C#` не находится: проверь `lexical_text` чанка (`tcsharp`), не разрезан ли токен v1-чанкером; для старого — переиндексация v2.
2. `.NET` находит `net` или не находит `ASP.NET`: смотри `PROTECTED_TERMS` (`tdotnet`, `taspdotnet` expanded включает `tdotnet`).
3. Paraphrase пуст в lexical: ожидаемо, `simple` без стемминга; смотри `vector`/`hybrid` и diagnostics.
4. Reranker якобы поднял кандидата с 11–20 места: проверь `diagnostics.vector/lexical/hybrid` и `rrf_fuse` — набор кандидатов не должен меняться.
5. `query_terms` утекли в БД/логи: проверь `retrieval_config.lexical_config` (там только counts/truncated) и `candidate_ids` (там diagnostics без terms).

## Практика (решить до встречи)

- Вручную посчитай RRF для списков `A,B,C` и `B,A,D` при k=60; объясни tie-break.
- Найди в `/search/compare` запрос, где lexical пуст, а vector находит парафраз; объясни, что изменится при добавлении стемминга (новая версия токенизатора + миграция/переиндексация).

## Файлы для чтения

- `src/scout/lexical.py` — токенизатор и spans.
- `src/scout/hybrid.py` — RRF и reranker.
- `src/scout/search.py` — стратегии, SQL, compare, диагностика.
- `src/scout/chunking.py` — v2 и защита границ.
- `alembic/versions/0007_s06_hybrid_search.py` — схема, backfill, downgrade.
- `tests/test_s06_*.py` — доказательства поведения.
