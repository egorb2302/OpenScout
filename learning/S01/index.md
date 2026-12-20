# S01 · Каркас и демонстрационный корпус — учебный пакет

- **Инженерный статус S01:** verified. Независимое ревью `gpt-6.3-astra` завершено с вердиктом PASS в `reviews/S01/recheck-06-review.md`; 117 тестов и 12 локальных проверок приёмки прошли на локальном PostgreSQL 18.6 и реальном однопроцессном Uvicorn. После включения гипервизора Windows Docker Desktop 29.7.2 (Linux engine, Compose v5.5.0) заработал, и контейнерная приёмка на закреплённых образах Python 3.13 и PostgreSQL 17 + pgvector прошла **8/8** проверок (`reviews/S01/evidence/container-acceptance.json`): сборка образов и `up -d --build`, миграция до готовности API, healthchecks, чистый старт, два seed в контейнере, demo и live режимы, задержанный источник 2 с, перезапуск с сохранённым томом, логи без содержимого документов. Непроверенных runtime-путей S01 не осталось.
- **Статус обучения:** `pending` → `walkthrough` → `practice` → `understood`. Сейчас `pending`: последний статус ставит только Егор после разбора и самостоятельной практики. Инженерный статус и статус обучения ведутся отдельно (см. `docs/progress.md`).
- **Ревизия кода:** `1c62ec014c694a914cd8a7efa76823e6cfd20544` (последний коммит с кодом и доказательствами; этот учебный пакет добавлен следующим коммитом). Полная история: `5c196c6` (спецификация, план, дизайн-ревью) → `6077fd4` (реализация S01) → `4a5c13c`, `d918b50`, `712170d`, `cd1a1a2`, `de1bf89`, `1c62ec0` (исправления по ревью и recheck).
- **Важно после S02:** этот пакет — снимок S01 на ревизии `1c62ec0`. В S02 миграция `0003_s02_workspaces_versions` переносит демо-корпус из таблицы `demo_documents` в `workspaces`/`contents`/`sources`/`source_versions` с сохранением ID, ревизий, хешей, provenance и golden digest, после чего удаляет `demo_documents`; маршруты `/demo/*`, `/ask`, `/meta`, seed CLI и контракт ответов S01 сохранены. Подробности схемы, изоляции и версий — в `learning/S02/index.md`.

## 1. Короткая теория

### 1.1. Модульный монолит и два режима

- `src/scout/config.py` (`Settings`) читает переменные `SCOUT_*` через pydantic-settings. `SCOUT_MODE` принимает только `demo` или `live`; `SCOUT_DEMO_SOURCE_DELAY_MS` ограничен 0–10000. Неверные значения отклоняются при старте, а не «исправляются молча».
- `src/scout/api/main.py` (`create_app`, строка 70) собирает FastAPI-приложение: движок SQLAlchemy, sessionmaker, адаптер источника, fixture-бандл, ожидаемый корпус, трекер pull и путь к миграциям Alembic кладутся в `app.state`. Это позволяет тестам подменять адаптер и fixture, не трогая глобальное состояние.
- **Demo** — синтетика и предзаписанные ответы без ключей и внешних вызовов. **Live** в S01 намеренно не реализован: `/api/v1/ask` возвращает `503 live_unavailable`, демо-маршруты — `409 demo_mode_required`, `/api/v1/meta` честно показывает `demo_available: false`, `live_available: false`, `model_available: false`. Секретов и провайдера в коде нет.

### 1.2. Детерминированный корпус и происхождение данных

- Корпус лежит в `src/scout/corpus/data/{vacancies,profile,notes}.json` и `prerecorded_answers.v1.json`. Это синтетика: вымышленные компании, курс и заметки; персональных данных нет.
- `normalize_text` (`src/scout/corpus/text.py`) приводит Unicode к NFC, CRLF/CR к LF, убирает хвостовые пробелы и пустые края. `content_hash` — SHA-256 нормализованного UTF-8 текста.
- `uuid5` от фиксированного namespace (`src/scout/corpus/ids.py`) даёт стабильные `source_id` (от slug) и `version_id` (от slug + revision). Это исключение только для синтетического демо-корпуса; личные объекты в будущих модулях должны получать непредсказуемые идентификаторы.
- `load_corpus()` (`src/scout/corpus/generator.py`, строка 93) собирает 45 версий из 40 источников: 30 вакансий (включая A, точную копию A, B, C), 5 материалов профиля (резюме, 3 личных проекта, учебный курс по RAG) и 10 версий заметок (5 тем × 2 конфликтующие редакции). У A и A_copy одинаковый `content_hash`, но разные `source_id`/`version_id`.
- `corpus_digest()` (строка 160) считает SHA-256 по каноническому UTF-8 JSON (`sort_keys=True`, компактные разделители, без float) всех значимых полей документа: `id`, `source_id`, `slug`, `kind`, `revision`, `title`, `content_hash`, `metadata`, `corpus_revision`, `synthetic`, `origin`. Эталон: `sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8`.
- `audit_corpus()` (строка 181) — главный детектор повреждений: пересчитывает нормализацию и хеш из сохранённого текста, проверяет полное множество ID, сравнивает все поля, ловит не-объектные и несериализуемые (например, с float) метаданные и возвращает `integrity: ok | empty | mismatch`.
- `src/scout/models.py` (`DemoDocument`, `document_from_row`, строка 65) хранит строки в PostgreSQL. Миграция `alembic/versions/0001_s01_scaffold.py` создаёт таблицу и триггер, запрещающий UPDATE/DELETE (неизменяемость версий на уровне БД). Миграция `alembic/versions/0002_s01_metadata_object.py` идемпотентно добавляет CHECK `jsonb_typeof(metadata) = 'object'`, чтобы старые базы обновлялись корректно.

### 1.3. Seed: атомарность, идемпотентность, неизменяемость

- `seed_database()` (`src/scout/seed.py`, строка 58) выполняет всё в одной транзакции под `pg_advisory_xact_lock`, поэтому два одновременных первых запуска сериализуются: один вставляет 45 строк, второй видит точный корпус и сообщает `unchanged=45`.
- Если таблица пуста, вставляются все 45 строк. Если строки уже есть, полный набор сверяется через `audit_corpus`: при совпадении — ноль записей (`inserted=0`, `updated=0`, `unchanged=45`), при любом расхождении — откат и код выхода 2 (`corpus_mismatch`). Перезапись существующих версий запрещена; изменённый контент требует новой версии/ревизии.
- `check_database()` (строка 122) и `python -m scout.seed --check` — только чтение и аудит.

### 1.4. Liveness, readiness и миграции

- `/api/v1/health/live` отвечает 200, пока жив процесс; к БД он не обращается.
- `/api/v1/health/ready` (`check_readiness` в `src/scout/readiness.py`, строка 80) с ограниченным ожиданием проверяет `SELECT 1` и точное совпадение строки в `alembic_version` с head-ревизией. Состояния: `missing` (нет таблицы/строки), `behind` (сохранённая ревизия — точный зарегистрированный предок head), `unknown` (ревизия не найдена в истории, включая сокращения вроде `0002`), `down` (БД недоступна). `_classify_migration_version` (строка 26) сравнивает только точные строки ревизий из `iterate_revisions(head, "base")`.

### 1.5. Честность демо и проверка цитат

- Документы в API всегда несут `synthetic: true`, `origin: "synthetic"`, `corpus_revision: "s01-v1"`. Ответ `/api/v1/ask` дополнительно несёт `simulated: true`, `origin: "prerecorded"`, `model_usage: null`, `fixture_revision` и `outcome: "insufficient_evidence"`. Это записанный ответ, а не вывод модели и не результат поиска.
- `validate_fixture()` (`src/scout/corpus/fixtures.py`, строка 72) перед выдачей ответа требует: полный аудит корпуса `ok`, совпадение `fixture_revision` и `corpus_revision`, существование каждого `version_id`, совпадение `source_id`, `revision`, `corpus_revision`, `content_hash`, непустую цитату, явные целочисленные границы `0 <= char_start < char_end <= len(content)` и точное равенство среза `content[char_start:char_end] == quote`. Любое нарушение → `409 demo_corpus_unavailable` без полей ответа.
- `parse_fixture_bundle()`/`load_fixture_bundle()` (строка 46) не проверяют ревизию файла на старте: приложение с несовместимым файлом всё равно поднимается, health отвечает 200, а `/ask` возвращает 409 — отказ происходит на replay, а не падением процесса.
- Записанный ответ — про коммерческий опыт оценки RAG: в профиле есть только учебный курс (`kind: "course"`, `evidence_type: "coursework"`, `commercial: false`) и личные проекты; коммерческий RAG не подтверждён. Статистические ожидания контрольной истории (N=3 и доли) в S01 не вычисляются и в коде не зашиты — это работа S07, а replay не считается запуском модели в S08.

### 1.6. Асинхронность и один event loop

- `DemoDelayedAdapter.pull()` (`src/scout/sources/adapter.py`, строка 18) делает `await asyncio.sleep(delay_ms / 1000)`. Пока корутина спит, однопоточный event loop Uvicorn обрабатывает другие запросы.
- `PullTracker` (`src/scout/sources/tracker.py`, строка 10) считает `active_demo_pulls` и `pull_started_count`; они видны в `GET /api/v1/meta` → `runtime`. Это не метрика для продакшена, а учебный и тестовый сигнал: по нему независимый клиент понимает, что pull действительно находится в окне задержки.
- `measure_pull_responsiveness()` (`tests/support.py`, строка 335) в реальном однопроцессном Uvicorn запускает pull в фоновом потоке, ловит активное окно через `/meta`, непрерывно шлёт `/health/live`, `/health/ready`, `/demo/corpus` и `/meta`, требует: обнаружение активного pull < 500 мс от старта, каждый ответ 200 и < 500 мс (включая `/meta`), интервалы между завершениями последовательных ответов строго < 500 мс, покрытие окна минимум до 1500 мс, завершение активных проверок до ответа pull, длительность pull ≥ 2000 мс. Негативные тесты подставляют полностью блокирующий (`time.sleep(2)`), частично блокирующий (`time.sleep(1.5)` + `await asyncio.sleep(0.5)`) и блокирующий посередине (`await asyncio.sleep(0.6)`, `time.sleep(0.7)`, `await asyncio.sleep(0.7)`) адаптеры и убеждаются, что измеритель их отклоняет.

### 1.7. Ошибки, логи и приватность

- Любая ошибка имеет конверт `{code, message, retryable, request_id}`. `request_id` всегда генерируется сервером (`secrets.token_hex(16)`, 32 hex-символа); входящий `X-Request-ID` игнорируется и не попадает ни в ответ, ни в логи.
- Uvicorn access log отключён (`--no-access-log`). Middleware (`request_context_middleware` в `src/scout/api/main.py`, строка 106) пишет только `event`, `request_id`, метод из белого списка, шаблон маршрута (`/api/v1/demo/corpus/{version_id}` или `<unmatched>`), статус, длительность и режим — без путей с параметрами, query-строк, заголовков, тел и текста документов.
- Обработчик `RequestValidationError` возвращает только `loc`, `type` и статический `msg` (без `input`/`ctx`/сырых значений). Непредвиденное исключение превращается в generic `500 internal_error` без текста исключения; в лог попадает только тип ошибки.

## 2. Карта потока данных

```text
src/scout/corpus/data/*.json
        │  load_corpus() → normalize_text() → content_hash() → uuid5 IDs
        ▼
CorpusDocument[] (45 версий, 40 источников, 44 уникальных хеша)
        │
        ├──► seed_database() ── pg_advisory_xact_lock + одна транзакция
        │         │                  │
        │         │ пусто → INSERT 45 строк
        │         │ совпало → 0 записей (unchanged=45)
        │         │ расхождение → ROLLBACK + exit 2
        │         ▼
        │    PostgreSQL: demo_documents (триггер запрещает UPDATE/DELETE;
        │                               CHECK jsonb_typeof(metadata)='object')
        │
        ├──► corpus_digest() → sha256:26c8a3…433a8 (эталон)
        │
        └──► validate_fixture() ◄── prerecorded_answers.v1.json
                  │  аудит корпуса + проверка каждой цитаты по сдвигам
                  ▼
HTTP: middleware (server request_id) → /api/v1/*
   /health/live   → без БД
   /health/ready  → БД + точная ревизия Alembic (ScriptDirectory)
   /meta          → режим, corpus integrity, runtime PullTracker
   /demo/corpus   → список/фильтры/пагинация, synthetic/origin/corpus_revision
   /demo/corpus/{version_id} → документ или 404
   /demo/sources/{source_id}/pull → последняя revision → DemoDelayedAdapter(asyncio.sleep)
   /ask           → demo: проверенный fixture (409/404/422) | live: 503 live_unavailable
        │
        ▼
структурный JSON-лог (route_template, request_id, status, duration_ms, mode)
```

## 3. Реальные файлы, символы и доказательства

| Область | Файл и символ | Что смотреть |
|---|---|---|
| Корпус и digest | `src/scout/corpus/generator.py`: `load_corpus` (93), `corpus_digest` (160), `audit_corpus` (181) | канонический JSON, сверка всех полей, обработка не-объектных/float метаданных |
| Fixture | `src/scout/corpus/fixtures.py`: `parse_fixture_bundle` (46), `validate_fixture` (72) | отложенная проверка ревизии, строгие границы и срез цитаты |
| Seed | `src/scout/seed.py`: `seed_database` (58), `check_database` (122) | advisory lock, одна транзакция, откат и коды выхода |
| БД и миграции | `src/scout/models.py`: `DemoDocument`, `document_from_row` (65); `alembic/versions/0001_s01_scaffold.py`, `0002_s01_metadata_object.py` | неизменяемость, CHECK типа JSONB, обновление старой схемы |
| Readiness | `src/scout/readiness.py`: `check_readiness` (80), `_classify_migration_version` (26) | состояния `ok/missing/behind/unknown/down`, точные ревизии |
| Задержанный источник | `src/scout/sources/adapter.py`: `DemoDelayedAdapter` (18); `src/scout/sources/tracker.py`: `PullTracker` (10) | `asyncio.sleep`, счётчики активного окна |
| HTTP | `src/scout/api/main.py`: `create_app` (70), `request_context_middleware` (106); `src/scout/api/routes.py`: `pull_demo_source` (202), `ask` (252) | конверты ошибок, приватность логов, 409/503, `ack.source_id` |
| Измеритель | `tests/support.py`: `measure_pull_responsiveness` (335); `tests/test_async_responsiveness.py` | строгие пороги, три блокирующих негативных адаптера |
| Приёмка | `scripts/acceptance_local.py`, `scripts/async_pull_check.py` | временная БД `scout_acceptance_<hex>`, маскировка JSON по ключам, 12 проверок |
| Доказательства | `reviews/S01/evidence/summary.json`, `seed-runs.json`, `delayed-source.json`, `live-mode.json`, `compose.json`, `log-privacy.json`, `pytest.xml`, `pytest.txt`, `quality-gates.txt` | фактические прогоны и результаты |

## 4. Воспроизводимый пример и негативный сценарий

### 4.1. Позитивный пример: два seed-запуска и `--check`

```powershell
Copy-Item .env.example .env
uv sync --frozen
uv run alembic upgrade head
uv run python -m scout.seed
uv run python -m scout.seed
uv run python -m scout.seed --check
```

Ожидаемо: первый запуск — `ok: true`, `inserted: 45`, `unchanged: 0`, `corpus_digest: sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8`, `counts: {total: 45, sources: 40, content_hashes: 44, by_kind: {vacancy: 30, resume: 1, project: 3, course: 1, note: 10}}`; второй — `inserted: 0`, `updated: 0`, `unchanged: 45` и тот же digest; `--check` — `ok: true`, `integrity: "ok"`, `missing/unexpected/problems: []`.

### 4.2. Воспроизводимый сбой: испорченная цитата и отказ без ответа

Запуск теста, который подменяет поле цитаты (неверный `source_id`, отрицательный `char_start`, выход за границы, пустая цитата, неверный срез и т.д.) при неизменном корпусе:

```powershell
uv run pytest tests/test_api_demo.py -k "corrupted_fixture or wrong_fixture_revision" -q
```

Каждый из 13 вариантов повреждения возвращает `409 demo_corpus_unavailable` без `answer`/`citations`/`claims`. Наглядный живой негативный сценарий — live-режим:

```powershell
$env:SCOUT_MODE = "live"
uv run uvicorn scout.api.main:app --host 127.0.0.1 --port 8088 --no-access-log
curl.exe -s -i -X POST http://127.0.0.1:8088/api/v1/ask -H "Content-Type: application/json" -d '{"question":"Unknown question"}'
```

Ожидаемо: `HTTP/1.1 503 Service Unavailable`, JSON `{code: "live_unavailable", message: "Live model integration is not available in Scout S01.", retryable: false, request_id: ...}`; модель не вызывается, fallback на записанный ответ отсутствует.

### 4.3. Воспроизводимый асинхронный замер

```powershell
$env:SCOUT_DEMO_SOURCE_DELAY_MS = "2000"
uv run uvicorn scout.api.main:app --host 127.0.0.1 --port 8087 --no-access-log
uv run python scripts/async_pull_check.py --base-url http://127.0.0.1:8087 --compact
```

Скрипт печатает таймлайн: обнаружение активного pull, длительности каждого запроса, интервалы между завершениями и длительность pull. Сохранённый прогон (`reviews/S01/evidence/delayed-source.json`): 111 активных замеров, обнаружение 177.778 мс, активное окно 31.537–2037.043 мс, максимальная длительность активного не-`/meta` запроса 12.114 мс, pull завершён на 2046.762 мс, длительность pull ≥ 2000 мс.

## 5. Архитектурный компромисс

В S01 намеренно нет полноценной схемы `workspace/source/source_version`, авторизации и фоновых очередей. Весь демо-корпус лежит в одной таблице `demo_documents`, а `/api/v1/demo/*` и `/api/v1/ask` — временные контракты S01.

- **Что выиграли:** каркас, миграции, seed, readiness, честный demo/live-контракт и асинхронный замер можно проверить и понять за один модуль; нет преждевременной сложности и ложного ощущения, что изоляция пространств уже готова.
- **Чем платим:** в S02 понадобится отдельная миграция, переносящая демо-корпус в `workspace/source/source_version` с проверкой сохранения ID, версий и происхождения; `/ask` в S05 заменится на `POST /spaces/{id}/questions` → `run_id` и `GET /runs/{id}`; ограничения S01 (одна таблица, отсутствие RLS/авторизации) нельзя считать решёнными для личных данных.
- **Альтернатива:** сразу ввести полную модель пространств и версий в S01 — быстрее для S02, но тогда S01 перестаёт быть проверяемым «каркасом + корпусом» и тянет за собой дизайн доступа, архивов и очередей без готовых требований. Осознанный выбор — оставить шов явным и проверить его отдельной миграцией в S02.

## 6. Пять вопросов для интервью

1. Почему у вакансии A и её точной копии A_copy одинаковый `content_hash`, но разные `source_id` и `version_id`? Как это связано с будущим знаменателем N в карьерном отчёте?
2. Зачем readiness проверяет точную строку ревизии Alembic, а не только `SELECT 1`? Почему сокращённый идентификатор `0002` должен считаться `unknown`, а не `behind`?
3. Почему `X-Request-ID` всегда генерируется сервером? Какие чувствительные данные могли бы попасть в лог или ответ через путь, query-строку, заголовок или ошибку валидации?
4. Чем отличаются поля `synthetic`, `simulated`, `origin` и `model_usage` в ответах `/demo/corpus` и `/ask`? Почему предзаписанный ответ нельзя вернуть без повторной проверки корпуса и всех цитат?
5. Почему `asyncio.sleep` в одном процессе Uvicorn не блокирует `/health/live`, а `time.sleep` блокирует? Когда `asyncio.gather` даёт реальное ускорение по времени, а когда только переключает ожидание?

## 7. Вопрос «что изменится, если…»

Что изменится, если в `DemoDelayedAdapter.pull` заменить `await asyncio.sleep(delay_ms / 1000)` на блокирующий `time.sleep(delay_ms / 1000)`? Как поведут себя `/health/live` и `/health/ready` во время двухсекундного pull, какие именно проверки `measure_pull_responsiveness` упадут и почему? Что изменится во времени ответа, если три pull запустить одновременно через `asyncio.gather` в первом и во втором варианте? (Ответ не приводится — разобрать на walkthrough и проверить экспериментом.)

## 8. Несолёное упражнение для Егора: async I/O и параллельное выполнение

**Цель.** На собственном коде измерить разницу между последовательным и конкурентным выполнением запросов к задержанному источнику и воспроизвести поломку от блокирующего вызова.

**Дано.** В S01 есть `POST /api/v1/demo/sources/{source_id}/pull` с настраиваемой задержкой `SCOUT_DEMO_SOURCE_DELAY_MS` (например, `2000` мс), пять источников заметок (у каждого revision 2) и `src/scout/sources/adapter.py`. В учебном пакете решение не приводится.

**Шаги (сделай сам, отдельной веткой/скриптом, не ломая тесты S01):**

1. До запуска запиши прогноз общего времени для трёх разных источников заметок: (а) три последовательных pull с задержкой 2 с; (б) три pull, запущенных конкурентно через `asyncio.gather`; (в) три задачи, каждая из которых делает тяжёлое CPU-вычисление без `await`.
2. Напиши небольшой скрипт (или отдельную функцию), который получает `source_id` трёх заметок из `/api/v1/demo/corpus?kind=note`, выполняет три pull последовательно, замеряет общее время, затем выполняет три pull конкурентно через `asyncio.gather` и снова замеряет время. Проверь, что каждый ответ — revision 2 и `unchanged: true`.
3. Сравни фактические числа с прогнозом и объясни, почему конкурентный вариант близок к 2 с, а не к 6 с; почему это не означает ускорения CPU-задач; где здесь кооперативная конкурентность, а где настоящее параллельное выполнение (процессы/потоки/несколько воркеров).
4. Воспроизведи поломку: во временной копии (или отдельном тестовом адаптере) замени `await asyncio.sleep(...)` на блокирующий `time.sleep(...)`. Запусти API с задержкой 2000 мс, прогони `scripts/async_pull_check.py --base-url ... --compact` и `uv run pytest tests/test_async_responsiveness.py -q`. Зафиксируй, какие именно проверки падают (обнаружение активного окна, длительность `/meta`, интервалы между ответами, длительность health/readiness) и объясни механизм: event loop — один поток, блокирующий вызов не отдаёт управление, поэтому ждут все запросы.
5. Сформулируй вывод в 5–7 предложениях своими словами и покажи преподавателю/Codex код, прогноз, замеры и объяснение. Только после этого Егор отмечает `understood`.

**Критерии готовности упражнения (проверяет Егор/Codex вместе с Егором):** есть прогноз до измерений; есть замеры для последовательного и конкурентного вариантов и проверка revision 2; есть воспроизведённый падающий тест/замер с блокирующим адаптером и объяснение без подмены понятий; код упражнения не ломает существующие 117 тестов S01.

## 9. Ревью, исправления и доказательства

- План и контракты S01: `reviews/S01/plan.md` (ревизия 3), журнал решений: `docs/decisions.md` (D-001…D-024), журнал прогресса: `docs/progress.md`.
- Дизайн-ревью: `reviews/S01/design-review-03.md` (FAIL: 4 HIGH, 7 MEDIUM, 1 LOW; `design-review.md` — заблокированная попытка, `design-review-02.log` — зависшая попытка), `reviews/S01/design-recheck-review.md` (FAIL: 2 HIGH, 3 MEDIUM, 1 LOW; архитектура одобрена). Все замечания закрыты в плане rev 3 и D-003…D-018.
- Implementation-ревью: `reviews/S01/implementation-review.md` (FAIL: 3 HIGH, 4 MEDIUM, 1 LOW) → исправления в `4a5c13c` (D-019) → recheck-01.
- Recheck-01: `reviews/S01/recheck-01-review.md` (FAIL: 1 HIGH, 3 MEDIUM) → `d918b50` (D-020) → recheck-02.
- Recheck-02: `reviews/S01/recheck-02-review.md` (FAIL: 1 MEDIUM, 1 LOW) → `712170d` (D-021) → recheck-03.
- Recheck-03: `reviews/S01/recheck-03-review.md` (FAIL: 1 MEDIUM, 2 LOW) → `cd1a1a2` (D-022) → recheck-04.
- Recheck-04: `reviews/S01/recheck-04-review.md` (FAIL: 1 MEDIUM, 1 LOW) → `de1bf89` (D-023) → recheck-05.
- Recheck-05: `reviews/S01/recheck-05-review.md` (FAIL: 2 LOW) → `1c62ec0` (D-024) → recheck-06.
- **Recheck-06: `reviews/S01/recheck-06-review.md` — PASS**, новых замечаний нет; независимо 21/21 тестов вспомогательных функций, артефакты подтверждают 117 тестов и 12 локальных проверок.
- Тестовые доказательства: `reviews/S01/evidence/pytest.txt`, `reviews/S01/evidence/pytest.xml` (117 тестов, 0 ошибок/пропусков), `reviews/S01/evidence/quality-gates.txt` (ruff check, ruff format --check, mypy — exit 0), `reviews/S01/evidence/summary.json` (12 локальных проверок приёмки, `secret_leak_check` чистый), `reviews/S01/evidence/container-acceptance.json` (8/8 контейнерных проверок на Docker Desktop Linux engine, Python 3.13 / PostgreSQL 17), `reviews/S01/evidence/seed-runs.json`, `delayed-source.json`, `live-mode.json`, `compose.json`, `log-privacy.json`.
- **Контейнерная приёмка (Docker-хвост закрыт):** после включения WSL2/VirtualMachinePlatform и перезагрузки Docker Desktop 29.7.2 (Linux engine, Compose v5.5.0) запустился; на закреплённых образах `python:3.13-slim-bookworm` и `pgvector/pgvector:1.0.0-pg17` прошли 8/8 проверок (`reviews/S01/evidence/container-acceptance.json`): сборка и `up -d --build`, `migrate` завершается до готовности API, healthchecks контейнеров, чистый старт с пустым томом и `409` до seed, два seed в контейнере с тем же golden digest (`inserted=45`, затем `inserted=0, updated=0, unchanged=45`), demo-ответ с 45 версиями и двумя проверенными цитатами, задержанный источник 2000 мс (обнаружение 39.968 мс, активное окно 31.384–2023.888 мс, pull завершён на 2024.365 мс, длительность pull 2012.011 мс, максимальный активный не-`/meta` запрос 14.466 мс), перезапуск с сохранённым томом без повторного seed (45 версий на месте), live-режим в контейнере (`503 live_unavailable`, `409 demo_mode_required`, согласованный `/meta`), логи без содержимого документов. Очистка `docker compose down -v` удалила контейнеры и демо-том. Непроверенных путей runtime для S01 не осталось; локальный путь (Windows / Python 3.14.7 / PostgreSQL 18.6) и контейнерный путь (Linux / Python 3.13 / PostgreSQL 17) проверены отдельно.

## 10. Старт разбора с Codex

Передай Codex путь к этому файлу (и попроси провести разбор по правилам учебного пакета: сначала предсказание поведения, затем проход по коду от входа до результата, воспроизведение одного сбоя, разбор архитектурного компромисса, проверка самостоятельной правки тестом; без подмены разбора пересказом документации):

**D:\projwcts\OpenScout\learning\S01\index.md**
