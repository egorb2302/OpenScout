# Scout — S01: каркас и демонстрационный корпус

Scout — личное исследовательское пространство для работы с ограниченным набором источников: вакансии, резюме, проекты и заметки. В S01 реализованы только каркас приложения и детерминированный синтетический демо-корпус. Поиск, RAG, карьерная матрица и интерфейс появятся в следующих модулях (S02–S10).

- Спецификация: [`Scout-Spec-v0.1.md`](Scout-Spec-v0.1.md)
- План S01: [`reviews/S01/plan.md`](reviews/S01/plan.md)
- Журнал решений: [`docs/decisions.md`](docs/decisions.md)
- Статусы модулей: [`docs/progress.md`](docs/progress.md)
- Учебный пакет S01: [`learning/S01/index.md`](learning/S01/index.md)

## Что уже работает в S01

- `SCOUT_MODE=demo` (по умолчанию): синтетический корпус из 30 вакансий, 5 материалов профиля и 5 заметок с двумя конфликтующими редакциями (40 источников, 45 версий). Демо работает без модели и без API-ключей.
- `SCOUT_MODE=live`: приложение стартует, health/readiness отвечают, но `POST /api/v1/ask` явно возвращает `503 live_unavailable`, а демо-маршруты `/api/v1/demo/*` — `409 demo_mode_required`. Живой интеграции с моделью в S01 нет.
- `POST /api/v1/ask` в demo-режиме воспроизводит предзаписанный ответ на контрольный вопрос о коммерческом опыте RAG. Ответ явно помечен `simulated: true`, `origin: "prerecorded"`, `model_usage: null`. Перед выдачей проверяются целостность корпуса, ревизия и все цитаты по точным смещениям; при несоответствии возвращается `409 demo_corpus_unavailable` без ответа.
- `POST /api/v1/demo/sources/{source_id}/pull` имитирует задержанный источник: задержка задаётся `SCOUT_DEMO_SOURCE_DELAY_MS` (0–10000 мс), реализована через `asyncio.sleep` и не блокирует остальные запросы. Для каждой заметки берётся последняя редакция (revision 2).
- Liveness и readiness разделены: `/api/v1/health/live` не обращается к БД, `/api/v1/health/ready` проверяет подключение и точное совпадение ревизии Alembic с head (состояния `ok`, `missing`, `behind`, `unknown`, `down`).
- Seed идемпотентен и атомарен: версии неизменяемы (триггер в БД запрещает UPDATE/DELETE), повторный запуск ничего не меняет, любое расхождение с ожидаемым корпусом приводит к откату и коду выхода 2.
- Логи не содержат текста документов, query-параметров, тел запросов и пользовательских заголовков; Uvicorn access log отключён; `X-Request-ID` всегда генерируется сервером.

> Docker на машине, где готовился S01, не запускается: Docker Desktop сообщает «Virtualization support not detected». Поэтому Compose-файлы проверены статически (`docker compose config`), а само приложение, миграции, seed, API и асинхронность проверены на локальном PostgreSQL 18.6 и реальном однопроцессном Uvicorn. Контейнерный запуск остаётся непроверенным до починки Docker (см. `reviews/S01/evidence/`).

## Требования

- Windows PowerShell (проверено на Windows) или Linux/macOS.
- Python 3.12+ (локально проверено на 3.14.7; в контейнере Python 3.13).
- [uv](https://docs.astral.sh/uv/) 0.12.17 (закреплён в `Dockerfile`; локально использовался `uv` 0.12.17).
- PostgreSQL 16+ (локально проверено на PostgreSQL 18.6; в Compose используется `pgvector/pgvector:1.0.0-pg17`).
- Docker Desktop + Compose v2 — опционально, для контейнерного запуска.

## Быстрый старт: Docker Compose

Файл `.env` не коммитится; значения по умолчанию в `compose.yaml` совпадают с `.env.example` (локальные демо-учётные данные `scout/scout`, не секреты).

```powershell
Copy-Item .env.example .env
docker compose -f compose.yaml -f compose.dev.yaml up -d --build
docker compose -f compose.yaml -f compose.dev.yaml ps
```

`migrate` выполняет `alembic upgrade head` и завершается; `api` стартует после успешного завершения миграции. Порт API публикуется только на `127.0.0.1:${SCOUT_API_PORT:-8087}`. Файл `compose.dev.yaml` дополнительно публикует PostgreSQL на `127.0.0.1:${SCOUT_DB_PORT:-55432}` только для локальных тестов и CLI; базовый `compose.yaml` порт БД не публикует.

Заполнить демо-корпус (дважды, чтобы увидеть идемпотентность):

```powershell
docker compose -f compose.yaml -f compose.dev.yaml run --rm api python -m scout.seed
docker compose -f compose.yaml -f compose.dev.yaml run --rm api python -m scout.seed
docker compose -f compose.yaml -f compose.dev.yaml run --rm api python -m scout.seed --check
```

Остановить: `docker compose -f compose.yaml -f compose.dev.yaml down` (том `scout-db-data` сохраняется; `down -v` удаляет его).

## Быстрый старт: локально на Windows (без Docker)

1. Подготовьте PostgreSQL и базы `scout` и `scout_test` (роль `scout` / пароль `scout` или свои URL в `.env`). Если PostgreSQL 18 установлен локально, можно поднять отдельный кластер, например:

```powershell
$bin = "D:\Program Files\PostgreSQL\18\bin"
$base = "$env:TEMP\scout-pg18"
& "$bin\initdb.exe" -D "$base\data" -U scout --auth=trust --encoding=UTF8 --locale=C
& "$bin\pg_ctl.exe" -D "$base\data" -l "$base\postgres.log" -o "-p 55432 -h 127.0.0.1" -w start
& "$bin\psql.exe" -h 127.0.0.1 -p 55432 -U scout -d postgres -c "CREATE DATABASE scout;"
& "$bin\psql.exe" -h 127.0.0.1 -p 55432 -U scout -d postgres -c "CREATE DATABASE scout_test;"
```

2. Установите зависимости, примените миграции, заполните корпус и запустите API:

```powershell
Copy-Item .env.example .env
uv sync --frozen
uv run alembic upgrade head
uv run python -m scout.seed
uv run uvicorn scout.api.main:app --host 127.0.0.1 --port 8087 --no-access-log
```

В `.env` по умолчанию указан `postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout` и тестовая база `scout_test`. Для Alembic тот же URL автоматически переводится на синхронный драйвер `psycopg`.

## Проверка API

Все маршруты — под `/api/v1`. Успешные, пустые и запрещённые случаи:

```powershell
curl.exe -s http://127.0.0.1:8087/api/v1/health/live
curl.exe -s http://127.0.0.1:8087/api/v1/health/ready
curl.exe -s http://127.0.0.1:8087/api/v1/meta
curl.exe -s "http://127.0.0.1:8087/api/v1/demo/corpus?kind=note&limit=100"
```

Вопрос в demo-режиме (предзаписанный ответ, без модели):

```powershell
curl.exe -s -X POST http://127.0.0.1:8087/api/v1/ask -H "Content-Type: application/json" -d '{"question":"Where do they require experience evaluating RAG and what in my work confirms it?","space_id":null}'
```

Русский вариант вопроса тоже поддерживается: `Где от меня требуют опыт оценки RAG и что из моих работ это подтверждает?`

Примеры пустого и ошибочного поведения:

- Пустой корпус (до seed): `GET /api/v1/meta` → `corpus.seeded=false`, `corpus.integrity="empty"`; `GET /api/v1/demo/corpus` → `items: []`, `pagination.total: 0`; `POST /api/v1/ask` с известным вопросом → `409 demo_corpus_unavailable` без ответа.
- Неизвестный вопрос: `POST /api/v1/ask` → `404 demo_fixture_not_found`.
- Некорректный UUID в пути: `GET /api/v1/demo/corpus/not-a-uuid` → `422 validation_error` (значение входа в ответ не попадает).
- Неверный фильтр/границы: `?kind=bad`, `?limit=0`, `?limit=101`, `?offset=-1` → `422 validation_error`.
- Неизвестный маршрут → `404 not_found`; неверный метод → `405 method_not_allowed`.
- Любая ошибка имеет конверт `{code, message, retryable, request_id}`; заголовок `X-Request-ID` содержит тот же серверный идентификатор.

### Live-режим (явно недоступен)

Запустите второй процесс на другом порту (или перезапустите контейнер с `SCOUT_MODE=live`):

```powershell
$env:SCOUT_MODE = "live"
uv run uvicorn scout.api.main:app --host 127.0.0.1 --port 8088 --no-access-log
```

Ожидаемое поведение: `GET /api/v1/health/live` и `/api/v1/health/ready` → `200`; `GET /api/v1/meta` → `demo_available:false`, `live_available:false`, `model_available:false`; `POST /api/v1/ask` с любым валидным вопросом (включая известный контрольный) → `503 live_unavailable`; `GET /api/v1/demo/corpus` → `409 demo_mode_required`. Модель не вызывается и деньги не тратятся.

### Задержанный источник на 2 секунды

Запустите API с `SCOUT_DEMO_SOURCE_DELAY_MS=2000` (в PowerShell: `$env:SCOUT_DEMO_SOURCE_DELAY_MS = "2000"` перед запуском `uvicorn`), затем:

```powershell
uv run python scripts/async_pull_check.py --base-url http://127.0.0.1:8087 --compact
```

Скрипт запускает `POST /api/v1/demo/sources/{source_id}/pull` в отдельном потоке, независимым клиентом измеряет обнаружение активного pull (< 500 мс), непрерывно опрашивает `/api/v1/health/live`, `/api/v1/health/ready` и `/api/v1/demo/corpus` внутри окна задержки, проверяет, что каждый запрос отвечает `200` быстрее 500 мс и до завершения pull, а сам pull длится не меньше 2000 мс. Код возврата 0 — проверка пройдена; JSON с таймлайном печатается в stdout.

## Переменные окружения

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `SCOUT_MODE` | `demo` | `demo` или `live`; другие значения отклоняются при старте |
| `SCOUT_DATABASE_URL` | `postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout` | asyncpg URL для приложения, seed и Alembic |
| `SCOUT_TEST_DATABASE_URL` | нет | отдельная тестовая БД; обязательна для pytest |
| `SCOUT_DEMO_SOURCE_DELAY_MS` | `0` | задержка synthetic pull, целое 0–10000 |
| `SCOUT_LOG_LEVEL` | `INFO` | уровень логов приложения |
| `SCOUT_API_PORT` | `8087` | loopback-порт API в Compose |
| `SCOUT_DB_PORT` | `55432` | loopback-порт PostgreSQL в `compose.dev.yaml` |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | `scout` / `scout` / `scout` | локальные демо-креды Postgres в Compose |

## Тесты и проверки качества

Тесты используют только `SCOUT_TEST_DATABASE_URL` (отдельная БД, имя должно заканчиваться на `_test`, совпадение с основной БД запрещено защитой в `tests/support.py`; защита вызывается перед миграциями, очисткой и TRUNCATE).

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

Локальная приёмка (создаёт одноразовую БД `scout_acceptance_<hex>` на loopback-сервере PostgreSQL, прогоняет миграцию, чистый старт, два seed, demo/live API, задержанный источник на реальном Uvicorn и удаляет временную БД; основную БД не трогает):

```powershell
uv run python scripts/acceptance_local.py --evidence-dir reviews/S01/evidence
```

Для проверки, что секреты не попадают в артефакты, можно задать тестовый пароль в URL подключения и `POSTGRES_PASSWORD` (на локальном кластере с `trust`-аутентификацией пароль не проверяется) и переменную `SCOUT_ACCEPTANCE_SENTINEL` с тем же контрольным значением; скрипт сканирует артефакты и записывает результат в `summary.json` → `secret_leak_check`.

Что покрывают тесты S01: структура корпуса, golden digest, стабильные UUIDv5, контрольные документы A / A_copy / B / C, границы доказательств профиля (курс ≠ коммерческий опыт), конфликтующие редакции заметок, валидация настроек, защита тестовой БД, двойной seed, обнаружение повреждений (метаданные, текст, заголовок, ревизия, лишняя/пропавшая строка), атомарный откат, конкурентный первый seed, неизменяемость триггером, CLI-коды выхода, liveness/readiness при недоступной БД, потеря и восстановление соединения через локальный TCP-прокси, отсутствующая/устаревшая/неизвестная миграция (включая тестовую цепочку из двух ревизий), цикл upgrade/downgrade/upgrade, demo API и все негативные кейсы, повреждённые цитаты (12 видов → `409` без ответа), live-режим (`503` и `409`), реальная асинхронность на однопроцессном Uvicorn (позитивный тест + негативные тесты с полностью и частично блокирующими адаптерами), приватность логов и обобщённая ошибка `500`.

## Архитектура S01

```text
src/scout/
  config.py              настройки SCOUT_* (pydantic-settings)
  db.py                  asyncpg-движок и sessionmaker
  models.py              ORM-таблица demo_documents (только для S01)
  readiness.py           проверка БД + ревизии Alembic (ScriptDirectory)
  seed.py                атомарный идемпотентный seed и --check
  corpus/
    text.py              NFC, переводы строк, SHA-256
    ids.py               UUIDv5 от фиксированного namespace
    generator.py         загрузка data/*.json, канонический digest, аудит
    fixtures.py          модель предзаписанного ответа и проверка цитат
    data/                vacancies.json, profile.json, notes.json, prerecorded_answers.v1.json
  sources/
    adapter.py           протокол адаптера и DemoDelayedAdapter (asyncio.sleep)
    tracker.py           PullTracker (active_demo_pulls, pull_started_count)
  api/
    main.py              create_app, middleware, обработчики ошибок, безопасные 422
    routes.py            /api/v1/health/*, /meta, /demo/*, /ask
    schemas.py           Pydantic-схемы ответов и запросов
alembic/                 миграции 0001_s01_scaffold (таблица + триггер) и 0002_s01_metadata_object (CHECK типа JSONB metadata)
tests/                   pytest + тестовая обвязка (Uvicorn, TCP-прокси, измерение pull)
scripts/async_pull_check.py  воспроизводимая проверка отзывчивости при задержке 2 с
docker/postgres/init/    создание scout_test в контейнере Postgres
compose.yaml             db (pgvector, digest), migrate, api
compose.dev.yaml         loopback-публикация БД для локальных тестов
Dockerfile               python:3.13-slim-bookworm по digest, uv 0.12.17, non-root
```

Корпус (`corpus_revision = "s01-v1"`): 40 источников, 45 версий; `content_hash = SHA-256` нормализованного текста; `corpus_digest` считается по каноническому JSON всех значимых полей (`id`, `source_id`, `slug`, `kind`, `revision`, `title`, `content_hash`, `metadata`, `corpus_revision`, `synthetic`, `origin`), документы отсортированы по `id`, UUID — канонические строки в нижнем регистре. Golden digest: `sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8`.

Таблица `demo_documents` — намеренный шов S01: в S02 появится полноценная схема workspace/source/source_version и отдельная миграция перенесёт демо-корпус с проверкой идентификаторов, версий и происхождения. Аутентификации и рабочих пространств в S01 нет; личных данных нет.

### Границы доказательств и честность демо

- Все документы синтетические, вымышленные; в ответах документов всегда есть `synthetic: true`, `origin: "synthetic"`, `corpus_revision`.
- Ответ `/ask` дополнительно содержит `simulated: true`, `origin: "prerecorded"`, `model_usage: null`, `fixture_revision`. Это записанный ответ, а не результат работы модели или поиска.
- В профиле только учебный курс по RAG (`kind: "course"`, `evidence_type: "coursework"`, `commercial: false`); коммерческий опыт оценки RAG не подтверждён. Проект на TypeScript — личный проект (`evidence_type: "personal_project"`).
- Статистические ожидания контрольной истории из спецификации (N=3, Python 2/3, обязательный RAG 1/3, желательный 1/3, после исключения B — 0/2) в S01 не вычисляются и в продакшн-коде не зашиты; их посчитает S07 из документов. S08 не считает replay успешным запуском модели, а контрольная история исключается из отложенной оценки.

## Известные ограничения и следующий шаг

- Docker-контейнеры на машине подготовки не запускались (нет virtualization support); `docker compose config` проходит, но сборка образа, healthcheck'и контейнеров, запуск с пустым/сохранённым томом и контейнерный live-режим остаются непроверенными. После починки Docker: `docker compose -f compose.yaml -f compose.dev.yaml up -d --build`, затем повторить seed/проверки из README и зафиксировать результаты в `reviews/S01/evidence/`.
- Нет загрузки файлов, парсинга, нарезки, эмбеддингов, поиска, RAG, извлечения требований, интерфейса и экспорта — это S02–S09.
- Нет live-модели: S01 структурно не может потратить деньги на API.
- `/api/v1/ask` — временный интерфейс воспроизведения fixture; в S05 его заменят `POST /spaces/{id}/questions` и `GET /runs/{id}`.

Предлагаемая точка входа S02: миграция `workspace` / `source` / `source_version` поверх `demo_documents` с переносом контрольного корпуса (проверка сохранения ID, версий, происхождения), затем серверная проверка принадлежности пространству и отказ на ссылку на источник из чужого пространства, архивирование/удаление и тест дедупликации точной копии A (N контрольной группы = 3, без вычисления статистики S07).
