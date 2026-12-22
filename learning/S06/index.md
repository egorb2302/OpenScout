# S06 — Гибридный поиск (учебный пакет)

Статус обучения: `pending` (отметку «понял» ставит только Егор после разбора и практики).

## Что нового в модуле

- PostgreSQL полнотекстовый поиск по `chunks.lexical_text` с индексами GIN и btree.
- Детерминированный токенизатор `scout-lexical-v1`: обычные слова `w...`, защищённые ИТ-имена `t...` (`C#`, `C++`, `F#`, `.NET`, `ASP.NET`, `VB.NET`, `ADO.NET`), общие пунктуационные токены `p<hash>`.
- Три стратегии: `vector` (как в S05), `lexical` (FTS без эмбеддинга запроса), `hybrid` (RRF, ≤10 кандидатов).
- Необязательный локальный reranker `local-coverage-v1` (покрытие терминов + фраза по исходным spans + покрытие заголовка).
- `/search/compare` — честное сравнение трёх стратегий на одном снимке БД.
- Диагностика кандидатов: ранги/скоринги в каждом списке, RRF, reranker, финальный ранг; `query_terms` только в ответе API владельцу, не в БД/логах/логах воркера.
- Политика вопроса (`retrieval_strategy`, `reranker`) сохраняется в `question_runs`; старые строки по умолчанию `vector`/`none`.
- Миграция `0007_s06_hybrid_search`, чанкер `paragraph-heading-v2`, backfill без ложных срабатываний для разрезанных старых токенов.

## Теория коротко

**Зачем FTS, если есть векторы.** `local-hash-v1` — триграммный хеш-эмбеддинг, он ловит лексическое сходство, но не понимает точное имя `C#` или `.NET` как отдельную сущность и может путать `C` с `C#` при обычной токенизации. PostgreSQL FTS (`to_tsvector('simple', ...)`, `to_tsquery('simple', ...)`) даёт точный лексический поиск по заранее нормализованным токенам. `simple` не делает стемминг и синонимы — это осознанное ограничение: предсказуемость важнее «магии».

**Почему нельзя просто скормить сырой текст в `to_tsvector`.** PostgreSQL разобьёт `C#`, `C++`, `.NET` по-своему (пунктуация, регистр, локаль), а `to_tsquery` с пользовательским текстом может интерпретировать операторы. Поэтому Python заранее строит канонические токены с пространствами имён: `tcsharp`, `tcplusplus`, `tdotnet`; plain `C` становится `wc`, plain `net` — `wnet`, а литерал `tcsharp` в документе — `wtcsharp`. Коллизий между обычными словами, техниками и пунктуацией нет. Запрос передаётся в SQL только как массив `text[]` и склеивается через ` | `.

**RRF (Reciprocal Rank Fusion).** У нас два ранжированных списка: векторный и лексический, до 20 кандидатов каждый. Для каждого документа:
`rrf_score = sum(1 / (k + rank))`, где `k = 60`, `rank` начинается с 1, веса списков равны 1.0; если документа нет в списке, его вклад 0. Сортировка `(-rrf_score, chunk_id ASC)`, затем обрезаем до 10. RRF не смешивает сырые скоры (косинус и `ts_rank_cd` несравнимы), а использует только позиции.

**Reranker `local-coverage-v1`.** Работает только с теми же ≤10 кандидатами и не поднимает 11–20 места:
`score = 0.60 * term_coverage + 0.25 * phrase_hit + 0.15 * heading_coverage`.
`term_coverage` — доля терминов запроса, найденных в сохранённых `lexical_spans` кандидата; `phrase_hit` — 1, если последовательность spans запроса подряд совпала со spans заголовка или тела одного чанка (с учётом альтернатив вроде `ASP.NET -> {taspdotnet, tdotnet}`); `heading_coverage` — покрытие только по heading spans (heading >500 символов не индексируется и не даёт покрытия). Если терминов запроса нет (только стоп-слова/пунктуация), все получают 0 и порядок сохраняется по pre-rank.

**Защита целостности имён при чанкинге.** `paragraph-heading-v2` не режет границы чанка внутри «кластера» защищённых spans (≤200 байт и ≤`max_tokens`); если окно с перекрытием не вмещает кластер, пробует окно без перекрытия; слишком большой кластер (например, цепочка `Node.js²Node.js...`) не становится атомарным, но лексические spans всё равно включаются только целиком внутри чанка. Старые v1-чанки, где `C#` разрезан, после миграции не получают ложный `wc`/`wnet`; лечится переиндексацией под v2.

## Поток данных

1. Источник индексируется → чанкер `paragraph-heading-v2` режет текст на чанки (`src/scout/chunking.py`).
2. `build_chunk_lexical_metadata` (`src/scout/lexical.py`) считает `lexical_text` и `lexical_spans` для каждого чанка: заголовок (`searchable_heading`, ≤500) + spans тела, полностью лежащие в `[char_start, char_end)`.
3. `ensure_chunk_slice` (`src/scout/indexing.py`) сохраняет чанки с `lexical_text`/`lexical_spans`; миграция `0007_s06_hybrid_search` добавляет колонки/индексы и делает backfill для старых чанков.
4. `/search` или `/search/compare` (`src/scout/api/search_routes.py` → `src/scout/search.py`) в одной READ ONLY REPEATABLE READ транзакции выбирает совместимое векторное пространство и строки источников, затем выполняет:
   - `vector`: SQL точного косинуса (как S05), только для `strategy=vector`/`hybrid`;
   - `lexical`: SQL с `eligible_slices AS MATERIALIZED`, `to_tsquery('simple', ...)`, `ts_rank_cd(..., 32)`, `ORDER BY score DESC, c.id ASC`, `LIMIT 20`; без вызова эмбеддинга запроса;
   - `hybrid`: RRF топ-20 + топ-20 → топ-10 → опционально `local-coverage-v1`.
5. Диагностика собирается в `src/scout/hybrid.py`; API-ответ содержит `diagnostics`; воркер (`src/scout/rag_worker.py`) сохраняет в `question_runs` только `retrieval_config` и `candidate_ids` без `query_terms`.
6. `ReferenceAnswerModel` (`src/scout/rag.py`) использует сохранённые body spans для поиска терминов и аккуратной сегментации предложений по точкам (точки внутри `.NET`/`Node.js` не рвут предложение).

## Файлы и символы

- `src/scout/lexical.py`: `LEXICAL_NORMALIZATION_REV`, `PROTECTED_TERMS`, `LexicalSpan`, `analyze_text`, `query_terms`, `query_spans`, `build_chunk_lexical_metadata`, `searchable_heading`, `stored_spans_from_payload`.
- `src/scout/hybrid.py`: `RRF_K`, `FUSED_CANDIDATE_LIMIT`, `rrf_fuse`, `rerank_candidates`, `candidate_diagnostics`, `FUSION_CONFIG`, `RERANKER_CONFIG`.
- `src/scout/chunking.py`: `CHUNKER_REVISION = "paragraph-heading-v2"`, `LEGACY_CHUNKER_REVISION`, `_protected_clusters`, `_snap_end`, `chunk_text`, `validate_chunk_slice`.
- `src/scout/search.py`: `search_corpus`, `compare_search_corpus`, `_query_lexical`, `_vector_query`, `_strategy_config`, `_single_counts`.
- `src/scout/rag.py`: `initial_retrieval_config`, `mode_for_strategy`, `build_retrieval_config`, `_passage_body_spans`, `_sentence_spans`, `reference_draft`.
- `src/scout/rag_worker.py`: `ClaimedRun.retrieval_strategy/reranker`, `process_claimed_question_run`, `_reserve_call`.
- `alembic/versions/0007_s06_hybrid_search.py`: `validate_fts_contract`, `_backfill_lexical`, upgrade/downgrade с отказами.
- Тесты: `tests/test_s06_lexical.py`, `test_s06_hybrid.py`, `test_s06_chunking.py`, `test_s06_api.py`, `test_s06_worker.py`, `test_s06_migration.py`, `test_s06_legacy.py`.

## Воспроизводимая трасса

```powershell
# 1. Поднять dev-базу (если ещё не запущена)
docker compose -p scout_s05_dev -f compose.yaml -f compose.dev.yaml up -d db

# 2. Прогнать тесты S06
$env:SCOUT_DATABASE_URL = "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout"
$env:SCOUT_TEST_DATABASE_URL = "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout_test"
uv run pytest tests/test_s06_lexical.py tests/test_s06_hybrid.py tests/test_s06_chunking.py tests/test_s06_api.py tests/test_s06_worker.py tests/test_s06_migration.py tests/test_s06_legacy.py -q

# 3. Ручная проверка токенизатора
$env:PYTHONIOENCODING = "utf-8"
uv run python -c "from scout.lexical import query_terms, analyze_text; print(query_terms('Where is .NET and C# experience?')); print([s.as_dict() for s in analyze_text('C#-developer and ASP.NET/Node.js')[0]])"
```

Ожидаемо для `.NET`: `tdotnet`; `C#` → `tcsharp`; `C#-developer` даёт защищённый `tcsharp` + слово `wdeveloper`; `ASP.NET/Node.js` — `taspdotnet`, `tdotnet`, хеш-токен `Node.js` и компоненты `wnode`, `wjs`.

## Практика с Егором

### 1. Посчитать RRF вручную

Два ранжированных списка (k = 60, веса 1):

- Векторный: 1) `A`, 2) `B`, 3) `C`
- Лексический: 1) `B`, 2) `A`, 3) `D`

Посчитай `rrf_score` для `A`, `B`, `C`, `D` и определи итоговый порядок с учётом tie-break по `chunk_id` (считай, что `A < C < D` по строке UUID). Проверь себя: у `A` и `B` одинаковый скор, `1/61 + 1/62 = 0.03252247488101534`, порядок между ними решает `chunk_id`; `C` и `D` получают по `1/63`. Объясни, почему RRF не зависит от масштаба исходных скоров.

### 2. Исследовать ошибку поиска

Запусти `/search/compare` для запроса `documenting retrieve workflow` на корпусе из acceptance (или создай свой: документ «We documented retrieval workflows...» и 15+ отвлекающих заметок). Найди:

1. Почему лексический список пуст, хотя слова «похожи»? (подсказка: `simple` не стеммит `documenting` → `documented`, `retrieve` → `retrieval`, `workflow` → `workflows`).
2. Кто попал в векторный топ-5 и почему гибридный список без reranker/с reranker ведёт себя иначе? Сравни `diagnostics.lexical`, `diagnostics.vector`, `diagnostics.hybrid`.
3. Сформулируй, как бы ты исправил ошибку без внешней модели: изменить запрос, добавить синонимы/стемминг в новый токенизатор с версией, или оставить честное ограничение? Опиши последствия для миграции/переиндексации.

Дополнительно: проверь, что `.NET` не находит обычное слово `net`, но находит `ASP.NET`; `Node.js` не путается с `node` в точном пунктуационном запросе, но `node` находит документ с `Node.js` через компоненты; `C++` не находит `C#`.

## Пять вопросов на собеседовании

1. Чем RRF отличается от взвешенного среднего нормализованных скоров? Почему в RRF важны 1-based ранги и `k=60`?
2. Зачем хранить `lexical_text` и `lexical_spans` в БД, а не считать их на лету в SQL/приложении при каждом поиске?
3. Как защищён `C#` от превращения в `C` при чанкинге и почему недостаточно просто повысить `max_tokens`?
4. Почему `query_terms` нельзя сохранять в `question_runs.candidate_ids` и логах, хотя они полезны для отладки API?
5. Как проверить, что `local-coverage-v1` не подменяет результаты и не поднимает кандидатов с 11–20 места? Какие тесты это доказывают?

## Что изменится, если…

- **Поменять `k` или веса RRF:** изменится порядок гибридных кандидатов; нужно поднять версию конфигурации (`FUSION_CONFIG`/`retrieval_config`) и перепроверить compare на фиксированных вопросах, иначе старые и новые отчёты станут несравнимы.
- **Добавить стемминг/синонимы:** это новая версия нормализации (`scout-lexical-v2`), новая миграция/перестройка `lexical_text` и GIN-индекса; старые чанки без переиндексации будут искаться по старой грамматике.
- **Использовать внешний reranker:** появится сетевой вызов/стоимость/задержка; придётся добавить таймаут, бюджет, флаг отключения и обработку ошибок, сохранив локальный fallback и те же ≤10 кандидатов.
- **Удалить v1-поддержку чанкера:** старые generations станут невалидными для переиспользования; потребуется обязательная переиндексация всех версий.

## Компромиссы и ограничения

- `simple` FTS не лемматизирует и не знает синонимов; парафразы ловятся только векторным списком (`local-hash-v1` — тоже лексический триграммный, не нейросемантический).
- Защищённые ИТ-имена — фиксированный словарь, не NER; новые имена потребуют версии токенизатора.
- RRF честно смешивает ранги, но не калибрует вероятности; порядок при равных рангах детерминирован по `chunk_id`.
- `local-coverage-v1` — детерминированный локальный эвристический reranker; он не гарантирует семантическую релевантность.
- Generic-токены с пунктуацией хранятся как `p<hash>`; их компоненты добавляются только для слов ≤256 байт. Лексический документ одного чанка ограничен 4096 расширенными токенами / 128 КиБ UTF-8, чтобы патологические документы не превышали лимиты `tsvector`/GIN PostgreSQL.
- Legacy v1 чанки с разрезанным защищённым токеном не индексируются частично и требуют переиндексации v2.
- ANN/HNSW/IVFFlat индексов, UI и внешних моделей в S06 нет; learning status остаётся `pending` до практики с Егором.

## Ссылки

- План: `reviews/S06/plan.md` (rev 13).
- Ревью дизайна: `reviews/S06/design-recheck-12-review.md` (ship 0C/0H/0M/0L).
- Доказательства: `reviews/S06/evidence/`.
- Решения: `docs/decisions.md` (D-087–D-093 и далее).
- Журнал: `docs/progress.md` (S06).
