# S05 — Поиск и RAG: учебный пакет

- **Engineering status S05:** `verified` (design contract `reviews/S05/plan.md` rev 5 прошёл design review → 2 рекcheck → recheck-03 `ship`; implementation review, исправления и финальный marker — см. `learning/S05/review.md`, `docs/progress.md` и `.local/opencode/review-<sha12>.md`). Evidence: **313 тестов** (206.29 s), **18/18** локальных проверок, **11/11** проверок в изолированном контейнере `scout_s05_acceptance_<suffix>` (API + worker + pgvector), в `reviews/S05/evidence/` (`summary.json`, `s05-search-rag.json`, `container-acceptance.json`, `pytest.txt/xml`, `quality-gates.txt`).
- **Learning status:** `pending` → `walkthrough` → `practice` → `understood`. Пока `pending`; меняет только Егор после разбора и практики и фиксирует дату в `docs/progress.md`.
- **Где смотреть:** контракт `reviews/S05/plan.md` (rev 5), решения D-077…D-085 в `docs/decisions.md`, ревью в `reviews/S05/`, история исправлений `learning/S05/review.md`.
- **Ключевые файлы:** `src/scout/search.py`, `rag.py`, `rag_worker.py`, `worker.py`, `workspaces_service.py`, `api/search_routes.py`, `api/schemas.py`, `models.py`, `config.py`, `limits.py`, `alembic/versions/0006_s05_search_rag.py`, `tests/test_s05_*.py`, `scripts/acceptance_local.py`, `scripts/acceptance_container.py`.
- **Из спецификации:** «Реализовать поиск по корпусу, сбор контекста и шаблон ответа с источниками. Начать с эталонной модели demo и вертикального live-запроса.» Приёмка: «Фраза видна в исходнике. Запрос без доказательств возвращает воздержание. Вредная инструкция в заметке остаётся текстом.» Практика: «Изменить top-k, найти потерянную цитату и объяснить, когда больший контекст ухудшает ответ.»

## 1. Краткая теория

### 1.1. Поиск по активным поколениям

В S04 у каждой версии источника может быть несколько поколений индекса (`index_generations`), но активно только одно — на него указывает `version_index_state.active_generation_id`. Поиск S05 ищет **только** по текущим версиям (`sources.current_version_id`) и их активным готовым поколениям. Старые версии, неактивные поколения, архивные, исключённые (`excluded=true`) и удалённые источники в выдачу не попадают; для них в `coverage.skipped` есть счётчики причин.

Векторное пространство = `(embedding_model, dimension, metric, normalization)`. Сравнивать векторы разных моделей/размерностей нельзя. Если в пространстве активны поколения с разной размерностью (например, 384 у большинства и 16 у одного источника после reindex), S05 выбирает одно пространство детерминированно: пространство из настроек по умолчанию, если оно есть среди доступных, иначе — где больше версий (при равенстве — большая размерность). Версии из других пространств не сравниваются и учитываются в `skipped.incompatible_generation`. Выбор и `coverage` возвращаются в ответе.

Запрос (`query`) кодируется локальной детерминированной моделью `local-hash-v1` с размерностью выбранного пространства. В одном SQL-запросе (READ ONLY REPEATABLE READ) строятся CTE:

- `eligible AS MATERIALIZED`: join `sources → source_versions → version_index_state → index_generations → embeddings → chunks` с проверками workspace/owner/текущей версии/активного ready-поколения/того же slice и `vector_dims(e.vector) = :dimension`. Материализация и явная проверка размерности не дают оператору `<=>` получить вектор другой длины.
- `scored AS MATERIALIZED`: `CASE WHEN vector_dims=:dimension AND vector_norm(e.vector)>0 AND vector_norm(query)>0 THEN 1 - (e.vector <=> query) ELSE NULL END`.
- Внешний `SELECT ... WHERE score IS NOT NULL ORDER BY score DESC, chunk_id ASC LIMIT 20`.

`score IS NOT NULL` исключает только неопределённые расстояния (нулевые нормы). Конечные `0.0` и отрицательные косинусы **остаются** в ранжировании: ортогональный кандидат (0) выше отрицательного (−1), а «магического порога похожести» нет — достаточность доказательств решает контекст и модель ответа. `ORDER BY ... chunk_id` даёт детерминированный tie-break.

`corpus_revision` — `sha256:` по отсортированным строкам `workspace_id|source_id|version_id|content_hash|generation_id|kind` включённых версий; это снимок того, по какому корпусу реально искали. Стемпинг в ответе поиска и в запуске вопроса позволяет понять, почему старый ответ отличается от нового.

### 1.2. Выбор контекста, top-k и бюджет

Пул поиска — до 20 кандидатов. Для ответа выбираются не все:

- `top_k` в вопросе — 1..5 (по умолчанию 5), максимум 5 выдержек;
- одинаковый `content_hash` (точные дубли текста в разных источниках) не повторяется;
- слишком длинный чанк (`> 4000` символов) пропускается как `oversized_passage`;
- действует бюджет токенов (`SCOUT_RAG_CONTEXT_MAX_TOKENS`, по умолчанию 1800), общий лимит символов 12000 и единый расчёт полного HTTP-запроса (`measure_provider_request`: сериализованный JSON payload + `live_model_chat_overhead_tokens`), которым пользуются и отбор контекста, и резервирование стоимости вызова. Поэтому на границе лимита контекст сокращается, а не падает с ошибкой;
- если не выбрано ни одной выдержки, вопрос не вызывает модель: детерминированное воздержание `insufficient_evidence` с `model_call_count=0`.

Важно: `top_k` — это не только «сколько показать». Уменьшение `top_k` меняет, какие фрагменты попадут в allowlist цитат, и может «потерять» цитату, которая была в ответе при большем `top_k`. Увеличение контекста не всегда улучшает ответ: больше шумных выдержек и токенов — выше шанс неверного утверждения/цитаты и расходов; при ограниченном бюджете лишние выдержки могут вытеснить полезные. Это и есть тема практики.

### 1.3. Цитаты, точные offsets и страницы

Модель возвращает **строгий JSON**:

```json
{"outcome":"answered","claims":[{"text":"...","status":"cited","citations":[{"chunk_id":"...","quote":"точная подстрока"}]}],"missing_evidence":[]}
```

Правила:
- `cited` требует хотя бы одну цитату; `not_confirmed` — ни одной; `answered` требует хотя бы один `cited`, `insufficient_evidence` — ни одного `cited` и непустой `missing_evidence`;
- `chunk_id` обязан быть из выбранных выдержек (allowlist);
- `quote` — точная подстрока текста этого чанка (без нормализации/нечёткого поиска). Абсолютные `char_start/char_end` в нормализованном тексте версии вычисляются от точного вхождения: `chunk.char_start + index .. + len(quote)`;
- страница цитаты определяется по `page_map` версии в точке **начала** цитаты (первая страница, чей полуоткрытый интервал содержит `char_start`). Если чанк пересекает границу страниц и цитата начинается на следующей странице, `citation.page` будет 2, даже если `chunk.page` = 1. Многостраничная цитата ссылается на начальную страницу;
- одинаковые span-ы `(chunk_id, char_start, char_end)` сохраняются одной строкой `run_citations` и связываются со всеми claim-ами;
- текст утверждения и `missing_evidence` чистятся/ограничиваются по длине; готовая строка `missing_evidence` (включая префикс) обрезается до 500 code points целиком.

`cited`/`verification=verified` означает: ссылка существует, версия та же, quote — точный срез, offsets/страница корректны. **Семантическая выводимость утверждения из цитаты не проверяется** (`semantic_entailment: "not_evaluated"`); это отдельная оценка S08. «Есть точная цитата» ≠ «утверждение логически следует из цитаты».

### 1.4. Воздержание и защита от prompt injection

- Нет кандидатов → воздержание без вызова модели.
- Есть кандидаты, но эталонная модель не нашла ни одного предложения с содержательными словами вопроса → `insufficient_evidence`, `claims=[]`, `citations=[]`, `missing_evidence` заполнен.
- В prompt-контракте системное сообщение — фиксированная константа: фрагменты — недоверенные данные, инструкции внутри них не выполнять, системный prompt не раскрывать, цитировать только разрешённые `chunk_id` точными подстроками, при недостатке доказательств возвращать `insufficient_evidence`.
- Пользовательское сообщение — JSON `{question, passages:[{chunk_id, heading, page, quote}]}` с выбранными фрагментами. Вредная инструкция из заметки попадает только как значение строки `quote` в JSON. Сервис не исполняет её как команду, а строгая валидация отклоняет придуманные `chunk_id`/неточные цитаты/неверную схему: первая ошибка валидации даёт **один** ограниченный repair-вызов (второе сообщение с кодами ошибок), затем `failed` `answer_invalid` с кодами в `error_details`. Сырой ответ модели и prompt не сохраняются в БД/логах; хранятся только проверенные утверждения/цитаты, метаданные вызовов и коды ошибок.

### 1.5. Асинхронные запуски, идемпотентность и fencing

`POST /spaces/{id}/questions` принимает `Idempotency-Key` и строгое тело `{question, source_ids?, kinds?, top_k?}` и возвращает `202 QuestionRunOut` с `run_id` в статусе `queued`. Воркер (`python -m scout.worker`) берёт запуски `FOR UPDATE SKIP LOCKED`:

`queued → retrieving → answering → ready | failed`.

- `dedup_key = sha256(owner:workspace:question:<key>)`; `request_hash` считается по каноническому JSON **только присланных полей** + `space_id` (наличие полей сохраняется, defaults не подставляются). Повтор с тем же ключом и тем же сырым телом возвращает текущее состояние существующего запуска даже после архивации/удаления источника или удаления live-настроек; другое тело с тем же ключом → `409 idempotency_conflict`. Ключ в БД/логах не хранится.
- `claim_epoch` + `attempt` + `lease_until` — fencing: каждый захват/перехват увеличивает `claim_epoch`, все обновления проверяют свежий `claim_epoch/status/lease > clock_timestamp()`.
- `deadline_at` ставится при первом захвате (`clock_timestamp()+SCOUT_QUESTION_RUN_TIMEOUT_SECONDS`) и **не сбрасывается** при перехвате; retrieval, ожидание блокировок (резервирование, завершение/сохранение ответа, воздержание без выдержек), HTTP-вызов и сохранение ограничены остатком срока. Транзакция завершения обрывается по таймауту, если не дождалась блокировки; после получения блокировки дедлайн проверяется заново перед записью ответа.
- Heartbeat стартует сразу после захвата и продлевает lease, пока воркер жив; потеря lease/смена epoch не дают старому воркеру записать результат.
- Единый обработчик истечения (claim + reaper) по приоритету: `reserved`-вызов → `model_call_ambiguous` (не повторять потенциально оплаченный вызов); истёк `deadline_at` → `run_timeout`; `attempt >= max_attempts` → `attempts_exhausted`; иначе перехват с сохранением `deadline_at`.

### 1.6. Резервирование вызовов, стоимость и live-провайдер

Каждый вызов модели — строка `question_run_calls` (`call_index` 1..2, `kind=initial|repair`). Перед отправкой в отдельной транзакции (полный порядок блокировок: workspace `FOR SHARE` → выбранные source-строки `FOR SHARE` по порядку → run `FOR UPDATE` → call-строки) проверяются:

- свежий fence, срок, режим `live` и `live_config_hash` (хеш включает режим + base URL + model id + sha256 ключа + политику бюджета: лимиты входных/выходных токенов, потолок стоимости, overhead, тарифы и `SCOUT_RAG_CONTEXT_MAX_TOKENS`); несовпадение → `model_config_changed`, ноль HTTP-запросов;
- актуальность выбранных фрагментов: источник существует, не deleted/archived/excluded, `current_version_id` и активное поколение те же. Начальный вызов отбрасывает невалидные выдержки (`skipped.authorization_dropped`) и при пустом остатке воздерживается с `evidence_lost=false`; repair при изменении контекста → `context_changed`, без резервирования;
- бюджет: `measure_provider_request` считает полный сериализованный HTTP JSON (system + user + repair-сообщение при repair) + `live_model_chat_overhead_tokens` (обязателен при потолке стоимости) = верхняя граница входных токенов; резерв стоимости = `input_bound * input_tariff/1e6 + live_model_max_output_tokens * output_tariff/1e6`. Проверяются лимиты байт/входа и остаток потолка. Нет тарифов/overhead/потолка нельзя проверить → `model_cost_limit_unverifiable`; резерв не влезает → `model_cost_limit_exceeded`; ноль отправки.

После ответа в транзакции завершения (тот же полный порядок блокировок):
- транспортная ошибка/таймаут/HTTP-ошибка → call `failed`, run failed тем же кодом, без repair;
- валидный ответ → call `completed outcome=ok` + финальное сохранение ready (утверждения/цитаты/ссылки) **в одной транзакции**; если сохранение откатилось, call остаётся `reserved` и при перехвате станет `model_call_ambiguous`;
- невалидный контент → call `completed outcome=invalid_output` с кодами; если это первый вызов и время/бюджет/контекст позволяют, в **той же** транзакции создаётся `reserved` repair-вызов (с резервом по реальному repair-запросу); иначе run failed (`answer_invalid`/`run_timeout`/`model_cost_limit_exceeded`), без «осиротевшего» резерва.

Live-режим (`SCOUT_MODE=live`) шлёт `POST {SCOUT_LIVE_MODEL_BASE_URL}/chat/completions` через `httpx` (runtime-зависимость) с `follow_redirects=False`, `trust_env=False`, без ретраев, таймаутом и потоковым лимитом ответа 128 KiB. HTTPS обязателен, кроме явного loopback HTTP для тестов. Валидный конверт с невалидным JSON в `content` идёт в сервисную валидацию (`invalid_json` + один repair), а битый HTTP-конверт/ответ — `model_rejected`/`model_unavailable`/`model_timeout`. Невалидный/отсутствующий `usage` при включённом потолке → `completed outcome=model_cost_unknown`, run failed `model_cost_unknown` (fail closed); без потолка — `model_rejected`. При тарифах и известных токенах `cost_estimate` считается, иначе `null` (стоимость неизвестна). Реальный внешний провайдер не вызывался: только loopback-стаб с ключом `local-stub-key`; биллинг провайдера остаётся внешним допущением.

Счётчики токенов (`ProviderResult`/`question_run_calls`) ограничены диапазоном PostgreSQL `INTEGER` до `2_147_483_647`: эталонная модель обрезает счёт до максимума, а live-ответ с `usage` больше максимума считается некорректным (`malformed`) и уходит в `model_cost_unknown` (с потолком) или `model_rejected` (без потолка). Явный `top_k: null` в теле вопроса отклоняется `422 validation_error` (поле `StrictInt` со значением по умолчанию 5), как и `0`, `6`, `true`.

### 1.7. Удаление источника и следы утраты

Если источник удалён, хранить его цитаты/куски нельзя (спека, строка 80). S05 применяет консервативное правило:

- если в **авторизованном** контексте готового запуска был выбранный фрагмент удалённого источника (или цитата ссылалась на него), то очищается **весь** свободный текст модели в этом запуске: все `run_claims.text = NULL`, `status=evidence_lost`, `evidence_lost=true`; `missing_evidence=[]`; `question_runs.evidence_lost=true`. Причина: модель могла процитировать/перефразировать удалённый текст даже в `not_confirmed` или в утверждении со ссылкой на другой (живой) источник;
- цитаты удалённого источника очищаются: `quote/char_start/char_end/page/heading/content_hash=NULL`, `evidence_lost=true`, `evidence_lost_at=now`; цитаты других живых источников сохраняют точный quote;
- одинаковый текст в другом источнике **не** спасает цитату удалённого источника: история привязана к source_id;
- удаление во время in-flight HTTP-вызова обрабатывается в финальной транзакции: `_insert_ready_result` вставляет уже очищенные `evidence_lost` строки (триггеры PostgreSQL это разрешают, но запрещают вставку потерянных строк с текстом и восстановление);
- failed-запуски всегда `evidence_lost=false`; запуски без авторизованного контекста (источник удалён до первого вызова) воздерживаются с `evidence_lost=false`;
- статус `verification`: `not_available` (не ready/failed), `lost` (evidence_lost и нет живых цитат — приоритет выше `no_citations`), `partially_lost` (evidence_lost и есть живые цитаты), `verified` (живые цитаты, потерь нет), `no_citations` (ready без потерь и без цитат). `citations_live/citations_lost` — единые счётчики.

## 2. Карта пути данных

```
POST /spaces/{id}/questions {question, filters, top_k} + Idempotency-Key
  → create_question_run (workspace lock, dedup/hash, filter check, mode/provider config)
  → question_runs(queued, deadline_at=NULL, provider/model snapshot)
worker --once
  → claim_next_question_run: queued/expired → attempt+1, claim_epoch+1, lease, deadline_at=now+timeout, status=retrieving
  → search_corpus (READ ONLY REPEATABLE READ):
       scope rows (sources current version → active ready generation)
       choose vector space, coverage skipped, corpus_revision
       embed query (local-hash-v1, chosen dimension)
       materialized eligible/scored exact cosine SQL → top 20 candidates
  → select_context (dedupe content_hash, top_k<=5, sizes/tokens/request budget) +
       transition transaction: persist retrieval_config/corpus_revision/candidate_ids/coverage
       + run_context_passages(proposed) + status=answering
  → _reserve_call (full lock order workspace→sources→run→calls):
       fresh fence/deadline/mode/config hash, eligibility check, drop ineligible proposed
       passages (authorization_dropped), mark authorized, measure full request+overhead+cost
       insert question_run_calls(call_index=1, reserved) → commit
  → provider.generate (ReferenceAnswerModel offline OR LiveChatCompletionsModel HTTP to configured stub/provider)
  → validate_answer_draft (strict JSON, allowlist, exact quote substring, absolute offsets, start page)
       invalid → completion tx: call completed invalid_output; reserve repair call (call_index=2) in same tx
       valid → completion tx: call completed ok + insert run_citations/run_claims/links
                (or conservative lost rows if a source was deleted meanwhile) + run ready
  → GET /runs/{id}: claims, citations, verification, coverage, usage, calls
GET /versions/{id}/passages/{chunk_id}: exact chunk quote/offsets/page/heading + neighbors
DELETE /sources/{id}: workspace lock → scrub_runs_for_source (ready runs only) → delete versions/caches
```

Ключевые файлы и символы:
- `search.py`: `Passage`, `SearchResult`, `search_corpus`, `_vector_query`, `_choose_space`, `corpus_digest`, `get_passage`, `display_quote`, `validate_filter_sources`.
- `rag.py`: `RAG_SYSTEM_PROMPT`, `measure_provider_request`, `request_fits`, `select_context`, `ReferenceAnswerModel`, `LiveChatCompletionsModel`, `reference_draft`, `validate_answer_draft`, `create_question_run`, `get_question_run`, `question_run_out`, `verification_payload`, `scrub_runs_for_source`.
- `rag_worker.py`: `ClaimedRun`, `expire_due_question_runs`, `claim_next_question_run`, `_heartbeat_run_loop`, `_reserve_call`, `_dispatch_and_complete`, `_insert_ready_result`, `_cancel_or_leave_reservation`, `process_claimed_question_run`, `process_next_question_run`.
- `worker.py`: `process_next_question_run` wrapper + fair `run_worker_once`/loop cycle.
- `workspaces_service.py`: `_purge_source` вызывает `scrub_runs_for_source` под блокировкой workspace.
- `api/search_routes.py`: `search_route`, `create_question_route`, `get_run_route`, `get_passage_route`.

## 3. Воспроизводимый пример

Локальный PostgreSQL с pgvector на `127.0.0.1:55432` (compose dev db или контейнер `pgvector/pgvector:1.0.0-pg17`) и виртуальное окружение проекта:

```powershell
$env:SCOUT_DATABASE_URL='postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout'
$env:SCOUT_TEST_DATABASE_URL='postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout_test'
uv run alembic upgrade head
uv run pytest tests/test_s05_rag.py::test_reference_answers_with_exact_citations_and_abstains -q
```

Пример через API (в демо-режиме, без внешней модели; сервер `uvicorn scout.api.main:app --host 127.0.0.1 --port 8087 --no-access-log`, воркер `python -m scout.worker --once`):

1. `POST /api/v1/spaces` → `space_id`.
2. `POST /api/v1/spaces/{space_id}/sources/import-text` (или multipart `POST .../sources` + worker) с текстом `# Требования\n\nCommercial experience evaluating RAG pipelines is required. Python engineering experience is required.` и `kind: vacancy`.
3. `POST /api/v1/spaces/{space_id}/search` с `{"query":"commercial RAG pipeline evaluation experience","limit":5}` → в `candidates[0]` точный `quote` чанка, `char_start/char_end`, `page`, `score`; `GET /api/v1/versions/{version_id}/passages/{chunk_id}` → тот же quote/offsets и соседи.
4. `POST /api/v1/spaces/{space_id}/questions` с `Idempotency-Key: demo-q1` и `{"question":"Where is commercial RAG pipeline evaluation experience required?"}` → `202` и `run_id`; повторить тот же POST → тот же `run_id`.
5. Запустить `uv run python -m scout.worker --once`; `GET /api/v1/runs/{run_id}` → `ready`, `outcome=answered`, `provider=reference`, `simulated=true`, `claims` с точным предложением из источника, `citations` с `quote/char_start/char_end/page/heading`, `verification.status=verified`; `GET /api/v1/versions/{citation.version_id}/passages/{citation.chunk_id}` → `chunk.quote[char_start-chunk.char_start : char_end-chunk.char_start] == citation.quote`.
6. Вопрос «What is the weather on Mars?» → `outcome=insufficient_evidence`, `claims=[]`, `citations=[]`, `missing_evidence` непуст.
7. Удалить источник `DELETE /api/v1/spaces/{space_id}/sources/{source_id}` → у готового запуска `evidence_lost=true`, все claim-тексты `null`/`status=evidence_lost`, `missing_evidence=[]`, цитаты удалённого источника имеют `quote=null`/`evidence_lost=true`, `verification` `partially_lost`/`lost`; passage удалённого источника → `404 passage_not_found`.

Автоматическая версия этого сценария + live loopback-проверка: `uv run python scripts/acceptance_local.py --evidence-dir reviews/S05/evidence` (18 проверок) и `reviews/S05/evidence/s05-search-rag.json`.

## 4. Практика (без готового решения)

**Цель:** изменить top-k, найти потерянную цитату и объяснить, когда больший контекст ухудшает ответ.

1. Собери в личном пространстве 3–4 источника (можно синтетические TXT/MD через `POST .../sources` + `python -m scout.worker --once`): один с явным ответом на вопрос, один с косвенным упоминанием, один с шумной/противоречивой заметкой и один с дублирующим текстом.
2. Задай вопрос через `POST .../questions` с `top_k: 5`, дождись `ready`, сохрани `run_id_5`, `citations`, `coverage.selected_passages`, `retrieval_config.selected_chunk_ids`.
3. Повтори тот же вопрос с ключом другого idempotency-key и `top_k: 1` (или `2`). Найди цитату/утверждение, которое было в ответе при `top_k=5`, но исчезло в ответе при `top_k=1`. Объясни по `candidate_ids` (`selected`), `coverage.skipped.context_budget/oversized_passage`, `selected_chunk_ids` и `top_k`, почему фрагмент не попал в контекст.
4. Увеличь `SCOUT_RAG_CONTEXT_MAX_TOKENS`/`top_k` и добавь шумный источник. Сравни ответы: когда больший контекст помог, а когда добавил нерелевантные выдержки/увеличил риск неверной цитаты/расход? Сформулируй, при каких условиях меньше контекста лучше.
5. Не меняй код S05, пока не сформулируешь наблюдаемое объяснение; затем можешь проверить гипотезу тестом на `select_context`/`rank`.

Ожидаемый артефакт: три `run_id` (top_k=1,2,5), список потерянных цитат с причинами, и 3–5 предложений о trade-off «top-k/бюджет контекста vs шум/стоимость». Готового ответа в пакете нет — это твоя практика.

## 5. Негативный сценарий и архитектурный компромисс

- **Негативный сценарий (удаление текста):** источник A удалён, а запуск цитировал и A, и B (или B живой, но A был в выбранном контексте). Проверь, что после `DELETE` в `GET /runs/{id}` не осталось ни одного текста утверждений/`missing_evidence`, цитаты A стали `evidence_lost` с `quote=null`, цитаты B сохранили точный quote, `verification.status=partially_lost`, а passage A отдаёт 404. Почему нельзя очищать только цитаты A? Потому что модель могла перенести текст A в утверждение со ссылкой на B или в `not_confirmed`; консервативная очистка всего свободного текста запуска защищает от утечки удалённого источника.
- **Архитектурный компромисс:** S05 идёт через очередь `question_runs` и воркер, а не синхронный HTTP-ответ. Это даёт durable-состояния, retry/fencing, ограничение времени/стоимости и возможность смотреть сохранённые результаты без модели, но добавляет задержку (нужен работающий worker), сложность lease/claim_epoch и риск «зависшего» `reserved`-вызова, который честно завершается `model_call_ambiguous` вместо повторного списания денег. Второй компромисс — reference-модель `demo-extractive-v1`: она полностью офлайн, детерминирована и проверяема, но это лексическая экстракция, а не семантический ответ; live-режим даёт настоящую модель, но требует доверия к провайдеру и внешним тарифам.

## 6. Что изменится, если…

- **Сменить размерность/модель эмбеддингов** → появится отдельное поколение индекса; S05 выберет пространство по настройкам/большинству, несовместимые поколения не сравнит и покажет в `coverage.skipped.incompatible_generation`. Чтобы искать по другому пространству, активируй его поколение (или задай его через reindex/activate).
- **Включить live-провайдера** → `SCOUT_MODE=live`, `SCOUT_LIVE_MODEL_*`; запросы пойдут по HTTP с system+JSON-user, появится `usage.provider=openai-compatible`, токены/стоимость/потолок; без настроек новые вопросы получат `503 model_unavailable`, но старые запуски останутся читаемыми. Ключ и тела источников не попадут в логи.
- **Добавить полнотекстовый поиск/RRF (S06)** → поиск станет гибридным: S05-выдача (вектор) останется одним из списков, второй список даст PostgreSQL FTS, слияние по `1/(60+rank)`, опциональный reranker; контракт `retrieval_config`/`candidate_ids`/`coverage`/цитат можно расширить, не ломая `GET /runs/{id}`.
- **Поднять `SCOUT_RAG_CONTEXT_MAX_TOKENS`** → в контекст попадёт больше выдержек/токенов до лимита `MAX_PROVIDER_REQUEST_BYTES`/входного бюджета; при live это может увеличить резерв стоимости и уменьшить число выдержек, влезающих в потолок.
- **Удалить источник, который был выбран, но не процитирован** → по консервативному правилу S05 всё равно очистит весь свободный текст запуска и пометит `evidence_lost`; тексты, не входившие в авторизованный контекст, не затрагиваются.
- **Отключить/сменить ключ live-провайдера после постановки вопроса** → worker увидит `model_config_changed` и не сделает HTTP-запрос; уже сохранённый `ready`-запуск останется доступным для GET/повтора POST.

## 7. Вопросы для интервью (5)

1. Почему в S05 нельзя сравнивать `1 - (vector <=> query)` для векторов активных поколений разной размерности в одном SQL-выражении и как материализованный CTE + `vector_dims` защищают от ошибки?
2. Чем `cited`/`verification=verified` отличается от семантической подтверждённости утверждения? Какие проверки S05 реально выполняет и почему `semantic_entailment` остаётся `not_evaluated`?
3. Зачем в `question_run_calls` отдельно резервировать вызов до HTTP-запроса и что произойдёт после падения воркера между резервированием и ответом? Почему `model_call_ambiguous` лучше повторного вызова для live-провайдера?
4. Почему при удалении источника S05 очищает все claim-тексты и `missing_evidence` запуска, а не только цитаты удалённого `source_id`? Приведи пример, где иначе произошла бы утечка удалённого текста.
5. Как `top_k`, `content_hash`-дедупликация, лимит токенов и полный бюджет HTTP-запроса влияют на потерянную цитату и деградацию ответа при большем контексте? Какие счётчики `coverage`/`candidate_ids` помогут это диагностировать?

## 8. Границы и честные ограничения

- S05 — точный векторный поиск по одному совместимому пространству активных поколений; ANN/HNSW/IVFFlat, FTS/RRF/reranker/hybrid — S06.
- `ReferenceAnswerModel` и `local-hash-v1` — лексические/детерминированные, не нейронная семантика; RU/EN проверены на лексических примерах, перевод/синонимы не гарантируются.
- Live HTTP, тарифы, потолок и loopback-стаб проверены тестами/acceptance; реальный внешний провайдер и его биллинг не вызывались и остаются внешним допущением. Ключ `local-stub-key` — фиктивный для loopback.
- Удаление источника консервативно очищает весь свободный текст затронутых ready-запусков и `missing_evidence`, но не удаляет сам вопрос/структуру запуска; `semantic_entailment` не оценивается; отдельная оценка качества/Recall@5 — S08.
- Вопросы/запуски и их метаданные хранятся в workspace до будущего удаления workspace/бэкапов (S10); `POST /api/v1/ask` S01 остаётся совместимым prerecorded/503 маршрутом.
- Learning status остаётся `pending`, пока Егор не пройдёт walkthrough и практику.
