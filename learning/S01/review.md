# S01 · Review — выводы по ревью и статус обучения

- **Инженерный статус S01:** `verified` (implementation review + recheck-06 PASS; 117 тестов, 12 локальных проверок; после включения гипервизора Windows Docker Desktop заработал, контейнерная приёмка на образах Python 3.13 / PostgreSQL 17 + pgvector — 8/8 проверок, `reviews/S01/evidence/container-acceptance.json`; непроверенных runtime-путей S01 не осталось).
- **Статус обучения:** `pending` → `walkthrough` → `practice` → `understood`. Сейчас `pending`. Последний статус ставит только Егор; таблица ниже заполняется по мере разбора и практики, инженерные исправления не меняют статус обучения автоматически.
- **Ревизия кода:** `1c62ec014c694a914cd8a7efa76823e6cfd20544`. Учебный пакет и этот файл добавлены следующим коммитом. Это снимок S01: в S02 миграция `0003_s02_workspaces_versions` переносит `demo_documents` в новые таблицы (`workspaces`/`contents`/`sources`/`source_versions`) с сохранением ID, версий, provenance и golden digest, сохраняя `/demo/*`, `/ask`, `/meta` и seed-контракт; см. `learning/S02/index.md`.
- **Основной учебный файл:** `learning/S01/index.md`.

## 1. Что показали независимые ревью

Все ревью выполнены Codex CLI с моделью `gpt-6.3-astra` в read-only режиме; каждое начиналось с пустого контекста, запросы и отчёты сохранены в `reviews/S01/`.

| Этап | Отчёт | Вердикт и суть | Что исправлено |
|---|---|---|---|
| Дизайн-ревью | `reviews/S01/design-review-03.md` | FAIL: 4 HIGH, 7 MEDIUM, 1 LOW по S01 + межмодульные замечания | План rev 2: полный digest по всем полям, неизменяемость версий и атомарный seed, проверка fixture и цитат, строгий тест асинхронности, согласованный `/meta`, guard тестовой БД, приватность логов, digest-пины образов, тесты readiness, учебный чек-лист (D-003…D-017) |
| Дизайн-recheck | `reviews/S01/design-recheck-review.md` | FAIL: 2 HIGH, 3 MEDIUM, 1 LOW; архитектура одобрена | Строгие проверки `source_id/revision/границ/среза` цитаты; непрерывное измерение отзывчивости с порогом обнаружения и негативными адаптерами; только серверный `X-Request-ID`; тестовая цепочка из двух ревизий для `behind`; негативная матрица API (D-005, D-006, D-011, D-013) |
| Implementation | `reviews/S01/implementation-review.md` | FAIL: 3 HIGH, 4 MEDIUM, 1 LOW | Метаданные JSONB: запрет не-объекта и CHECK `jsonb_typeof(metadata)='object'`; измерение проверяет `/meta` и интервалы completion-to-completion; временная БД в acceptance вместо сброса `scout`; float в метаданных → `mismatch`/409 без падения; `fixture_revision` проверяется; точные ревизии Alembic; `ack.source_id` (D-019) |
| Recheck-01 | `reviews/S01/recheck-01-review.md` | FAIL: 1 HIGH, 3 MEDIUM | URL временной БД строится из разрешённых полей без query-переопределений (`dbname` и т.п.), проверяется `current_database()`; маскировка секретов по YAML-ключу; загрузчик fixture не падает на неверной ревизии (health 200, `/ask` 409); CHECK вынесен в новую миграцию `0002_s01_metadata_object` с идемпотентным обновлением старых баз (D-020) |
| Recheck-02 | `reviews/S01/recheck-02-review.md` | FAIL: 1 MEDIUM, 1 LOW | Маскировка Compose-конфига по YAML-ключу (пробелы/кавычки в пароле); гарантированное удаление временной БД при ошибке проверочного подключения; фактический Docker-зонд в `compose.json` вместо захардкоженного сообщения (D-021) |
| Recheck-03 | `reviews/S01/recheck-03-review.md` | FAIL: 1 MEDIUM, 2 LOW | Compose config берётся в `--format json` и маскируется рекурсивно по ключам до сериализации (длинные пароли не оставляют фрагментов); удаление временной БД охватывает `dispose()` и построение URL; `compose_runtime` выводится из Docker-пробы, наблюдение пользователя — отдельно (D-022) |
| Recheck-04 | `reviews/S01/recheck-04-review.md` | FAIL: 1 MEDIUM, 1 LOW | Проверка публикации БД требует ровно одну разрешённую loopback-привязку и отклоняет дополнительные; остановка процессов независима, удаление БД гарантировано во внешнем `finally`; добавлена проверка `processes_stopped_cleanly` (D-023) |
| Recheck-05 | `reviews/S01/recheck-05-review.md` | FAIL: 2 LOW | Проверка Compose-экспозиции идёт по исходному JSON до маскировки (маскируются только сохраняемые данные и диагностика); диагностика единственной привязки использует общий предикат допустимой привязки (D-024) |
| Recheck-06 | `reviews/S01/recheck-06-review.md` | **PASS** | Новых замечаний нет; оба LOW recheck-05 закрыты; независимо 21/21 тестов вспомогательных функций и артефакты 117 тестов / 12 локальных проверок подтверждены |

## 2. Ключевые инженерные выводы (что важно понимать, а не заучивать)

1. **Целостность корпуса — это не только `content_hash`.** Изменение `title`, `metadata`, `corpus_revision` или происхождения должно ломать аудит; поэтому дайджест считается по каноническому JSON всех значимых полей, а аудит пересчитывает нормализацию и хеш из сохранённого текста. JSONB-метаданные могут быть не объектом или содержать float — это должно давать `mismatch`/409/откат seed, а не исключение или ложный `ok`.
2. **Версии неизменяемы, seed атомарен.** Повторный seed ничего не перезаписывает; расхождение обнаруживается до записи и откатывает транзакцию; триггер БД запрещает UPDATE/DELETE. Иначе старые ссылки и отчёты перестают быть воспроизводимыми.
3. **Проверка цитаты — это не «строка нашлась».** Нужны `version_id`, совпадение `source_id`/`revision`/`corpus_revision`/`content_hash`, непустая цитата, явные границы до среза и точное равенство среза; Python-срез сам «чинит» отрицательные индексы, поэтому границы проверяются отдельно.
4. **Health ≠ readiness.** Liveness не зависит от БД; readiness проверяет БД и точную ревизию Alembic с ограниченным ожиданием. Сокращённые идентификаторы ревизий (`0002`) — `unknown`, а не `behind`; новая миграция обязательна для существующих баз, иначе CHECK не появится, а readiness скажет `ok`.
5. **Честность демо и live.** Предзаписанный ответ помечен `simulated/origin: prerecorded/model_usage: null`; в live-режиме `/ask` всегда 503 без fallback, демо-маршруты — 409. Ревизия fixture проверяется на replay, а не падением приложения на старте: health остаётся доступным, `/ask` возвращает 409 без ответа.
6. **Async — это кооперативная конкурентность в одном потоке.** `asyncio.sleep` отдаёт управление event loop, `time.sleep` блокирует все запросы; доказательство должно быть строгим (обнаружение активного окна, длительность каждого запроса включая `/meta`, интервалы между завершениями, покрытие окна), иначе блокирующая реализация может пройти проверку.
7. **Приватность логов и артефактов.** Серверный `X-Request-ID`, шаблон маршрута вместо пути, статические сообщения валидации без `input`, отключённый access log; в acceptance-скрипте временная БД вместо сброса основной, маскировка JSON по ключам до сериализации, проверка секретов по всем артефактам и гарантированное удаление временной БД.

## 3. Что было непроверенным и как закрыт Docker-хвост

- Изначально Docker Desktop на машине не стартовал («Virtualization support not detected»), поэтому `compose.json` того прогона фиксировал таймаут Docker-пробы, а приложение проверялось только на локальном PostgreSQL 18.6 + Uvicorn. После включения WSL2/VirtualMachinePlatform и перезагрузки (`HypervisorPresent=True`, WSL default version 2) Docker Desktop 29.7.2 (Linux engine, Compose v5.5.0) заработал.
- Контейнерная приёмка на закреплённых образах `python:3.13-slim-bookworm` и `pgvector/pgvector:1.0.0-pg17` прошла **8/8** проверок (`reviews/S01/evidence/container-acceptance.json`): сборка и `up -d --build`; `migrate` завершается до готовности `api`; healthchecks контейнеров; чистый старт с пустым томом (`seeded=false`, `integrity=empty`, `/ask` → `409` до seed); два seed в контейнере с тем же golden digest (`inserted=45`, затем `inserted=0, updated=0, unchanged=45`, 40 источников, 45 версий); demo-ответ с 45 версиями и двумя проверенными цитатами; задержанный источник 2000 мс (обнаружение 39.968 мс, активное окно 31.384–2023.888 мс, pull завершён на 2024.365 мс, длительность pull 2012.011 мс, максимальный активный не-`/meta` запрос 14.466 мс); перезапуск с сохранённым томом без повторного seed (45 версий на месте); live-режим в контейнере (`503 live_unavailable` на `/ask`, `409 demo_mode_required` на `/demo/*`, согласованный `/meta`); логи контейнера без содержимого документов и access-лога. Очистка `docker compose down -v` удалила контейнеры и демо-том.
- Непроверенных runtime-путей S01 не осталось: локальный путь (Windows / Python 3.14.7 / PostgreSQL 18.6) и контейнерный путь (Linux / Python 3.13 / PostgreSQL 17) проверены отдельно. В S01 по-прежнему нет live-модели, загрузки файлов, парсинга, нарезки, эмбеддингов, поиска, RAG, карьерной матрицы, интерфейса и экспорта — это S02–S09; `/ask` — временный replay-интерфейс, в S05 его заменят основной API вопросов и запусков.

## 4. Статус обучения и самостоятельная практика Егора

| Этап | Статус | Дата | Комментарий |
|---|---|---|---|
| walkthrough с Codex | pending | — | Стартовый путь: `D:\projwcts\OpenScout\learning\S01\index.md` |
| practice (упражнение async I/O vs parallel) | pending | — | Условие и критерии готовности — раздел 8 `learning/S01/index.md`; готового решения в пакете нет |
| understood | pending | — | Ставит только Егор после разбора и практики |

Поля для заметок Егора после walkthrough/practice (заполняются по итогам, не воркером): понятные темы, вопросы на повторение, номер/хеш ревизии, которую разбирали, результат упражнения (прогноз / замеры / что упало при блокирующем `time.sleep`).

## 5. Доказательства

- `reviews/S01/evidence/container-acceptance.json` — 8/8 контейнерных проверок на Docker Desktop Linux engine (Docker 29.7.2, Compose v5.5.0): build/up, healthchecks, seed дважды, demo, delayed source 2 с, persisted volume restart, live 503/409, content-free логи; очистка `down -v`.
- `reviews/S01/evidence/summary.json` — 12 локальных проверок, `all_local_checks_passed: true`, `secret_leak_check` чистый, `compose_runtime: daemon_check_did_not_succeed_containers_not_started`, наблюдение пользователя вынесено в `docker_user_observation`.
- `reviews/S01/evidence/pytest.txt`, `pytest.xml` — 117 тестов, 0 ошибок и пропусков.
- `reviews/S01/evidence/quality-gates.txt` — `ruff check .`, `ruff format --check .`, `mypy` — exit 0.
- `reviews/S01/evidence/seed-runs.json` — два запуска seed с одинаковым digest, `unchanged=45`, `--check` ok.
- `reviews/S01/evidence/delayed-source.json` — таймлайн реального Uvicorn с задержкой 2 с.
- `reviews/S01/evidence/live-mode.json` — 503 для `/ask`, 409 для `/demo/*`, согласованный `/meta`.
- `reviews/S01/evidence/compose.json` — маскированные JSON-конфиги Compose и фактический Docker-зонд.
- `reviews/S01/evidence/log-privacy.json`, `demo-uvicorn.log`, `delay-uvicorn.log`, `live-uvicorn.log` — логи без содержимого документов и sentinels.
- `docs/decisions.md` (D-001…D-024), `docs/progress.md`, `reviews/S01/plan.md` — решения, журнал и план.
