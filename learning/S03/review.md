# S03 · Review — выводы по ревью и статус обучения

- **Инженерный статус S03:** `verified`: 205 тестов (90.34 с), 15/15 локальных проверок приёмки, 9/9 контейнерных проверок на изолированном проекте `scout_s03_acceptance_<suffix>` с API и worker; дизайн-контракт `reviews/S03/design-recheck-03-review.md` (ship, critical 0/high 0; среднее замечание про формулировки API синхронизировано в плане §7/§6); implementation review `reviews/S03/implementation-review.md` — fix-first (0 critical, 1 HIGH, 3 MEDIUM, 1 LOW), исправления D-059; финальный маркер — `.local/opencode/review-<sha12>.md` (см. `docs/progress.md`).
- **Статус обучения:** `pending` → `walkthrough` → `practice` → `understood`. Сейчас `pending`. Последний статус ставит только Егор после разбора и самостоятельной практики; инженерные исправления не меняют статус обучения автоматически.
- **Ревизия кода:** коммит S03 в `docs/progress.md` и `git log` (база `13ec4c9`, S02).
- **Основной учебный файл:** `learning/S03/index.md`.

## 1. Что показали независимые ревью

Все ревью выполнены Codex CLI `gpt-6.3-astra` в read-only режиме с пустым контекстом; запросы/отчёты сохранены в `reviews/S03/` и `.local/opencode/`.

| Этап | Отчёт | Вердикт и суть | Что исправлено |
|---|---|---|---|
| Дизайн-ревью S03 | `reviews/S03/design-review.md` | FAIL: 4 HIGH + 7 MEDIUM + 2 LOW | План rev 2: `base_version_id`-конфликт; изолированный child-парсер + pypdf Configuration/timeout/output caps; heartbeat lease/конечные попытки; durable `storage_cleanup` + advisory-lock сверка сирот/tmp; обработка неопределённого COMMIT; контракт checkpoint/оригинала; полуоткрытые интервалы и page_map; обязательный title без filename; `result_version_id`; CHECK lease/attempt; снимок title под lock (D-044…D-051) |
| Дизайн-recheck-01 | `reviews/S03/design-recheck-review.md` | FAIL: 3 HIGH + 3 MEDIUM (8/13 закрыто) | План rev 3: `clock_timestamp()` и lock+fresh-проверки lease; advisory lock по `object_key` для создания/сверки/cleanup; перехват pypdf warnings/XForm; workspace-lock синхронизация проверки COMMIT; терминальная очистка последней попытки; очистка `tmp/*.part` |
| Дизайн-recheck-02 | `reviews/S03/design-recheck-02-review.md` | FAIL: 1 HIGH + 2 MEDIUM (F21/F28/F31 закрыты) | План rev 4: heartbeat/checkpoint/failure/publication — `FOR UPDATE` + отдельный свежий `clock_timestamp()`-запрос; поиск задания при неопределённом COMMIT по `dedup_key`, отдельная проверка принадлежности файла; приоритет ошибок retry (доступ → deleted → job_not_retryable → source_archived → 202) |
| Дизайн-recheck-03 | `reviews/S03/design-recheck-03-review.md` | **ship**: critical 0, high 0; medium 1 (формулировки retry в §7) | Строка API retry синхронизирована с §6; добавлено требование откатывать публикацию при 0 строк финального guarded UPDATE |
| Implementation S03 | `reviews/S03/implementation-review.md`; `.local/opencode/` | fix-first: 0 critical, 1 HIGH + 3 MEDIUM + 1 LOW (F1–F5) | D-059: F1 сверка сирот ограниченными батчами в отдельных транзакциях; F2 итоговая длина PDF с разделителями страниц; F3 пропуск исчезнувших файлов при сканировании; F4 `DISTINCT ON` для последнего задания источника; F5 `RecursionError`/`ValueError` → `422 validation_error` для глубокого JSON/multipart metadata; на каждое замечание регрессионный тест; свежий `codex-review.mjs` на финальном коммите (маркер `.local/opencode/review-<sha12>.md`) |

## 2. Ключевые инженерные выводы (что важно понимать, а не заучивать)

1. **Долгий импорт — это задание с состоянием, а не код в HTTP-запросе.** `ingestion_jobs` с `stage/attempt/lease/checkpoint`, отдельный worker и атомарная публикация после проверок дают ответ `202` сразу, переигровку после обрыва и сохранность прошлой готовой версии.
2. **Lease — это время БД и fencing-токен.** `now()` фиксирован на начало транзакции, поэтому после ожидания блокировки он врёт; нужен `clock_timestamp()` после `FOR UPDATE` строки задания. `attempt` увеличивается на каждом захвате; старая попытка не может публиковать, менять checkpoint/ошибку или трогать `source_archived`. Heartbeat продлевает только ещё действующую аренду; `max_attempts`/reaper не дают очереди застрять.
3. **Устаревший импорт не перезаписывает новую версию.** `base_version_id` фиксируется на момент постановки (включая NULL первого импорта); публикация требует равенства текущему `current_version_id`, иначе `version_conflict`. Это защищает от гонки с синхронным S02 append и параллельными заданиями.
4. **Checkpoint ускоряет replay, но не заменяет проверку оригинала.** Перед публикацией всегда проверяются размер и SHA-256 оригинала; иначе `original_corrupt`/`original_missing`, прошлая версия цела. Checkpoint валиден только при совпадении `parser_rev`, `original_sha256`, `content_hash`, page_map; на последней попытке повторяемая ошибка становится терминальной с очисткой.
5. **PDF-парсер — изолированный процесс со строгим отказом.** `pypdf==7.4.2`, `strict=True`, тугой `Configuration` по распаковке/потокам/памяти, POSIX `RLIMIT_AS`, parent timeout/output cap и env без `SCOUT_*`; stderr не логируется. Любое предупреждение/лог pypdf (например, повреждённый XForm на второй странице) — `invalid_pdf`, а не молчаливая потеря части текста. Скан без текста — `needs_ocr` с `page_count`; таблицы PDF не «распознаются» как структура. Лимит 300 000 символов проверяется на итоговой склеенной строке с разделителями `\n\n` до сборки page_map/checkpoint, иначе две страницы по 150 000 дают 300 002 и падают CHECK БД вместо `content_too_long`.
6. **Точные границы цитат — нормализованный текст и code points.** Смещения — полуоткрытые `[start,end)` индексы Python-строки в NFC/LF-тексте; `page_map` непрерывно покрывает текст физическими страницами, пустые страницы нулевые, разделитель `\n\n` принадлежит предыдущей странице, цитата через страницы имеет страницу по `char_start`; сырые смещения не обещаются. Карта хранится на версии, потому что тот же текст в TXT и PDF имеет разную разметку, а `contents` общий.
7. **Очистка — durable, а не best-effort после commit.** Удаление источника/терминальная ошибка в той же транзакции кладут ключи в `storage_cleanup` и чистят ссылки; worker удаляет идемпотентно с backoff, переживает падение после commit и ошибку unlink. Advisory-lock по `object_key` не даёт сверке сирот удалить файл активного импорта до commit; grace-периоды — второй барьер; tmp-файлы чистятся по своим grace/lock. Сверка идёт ограниченными пакетами (`batch_size=20`) с отдельной транзакцией на пакет, чтобы не удерживать advisory lock на весь корпус и не исчерпать таблицу блокировок PostgreSQL; сканеры хранилища пропускают `FileNotFoundError`, если файл исчез между `is_file()` и `stat()`.
8. **Неопределённый COMMIT нельзя «починить» удалением файла.** Новая сессия сначала берёт workspace `FOR UPDATE` (дожидается исхода исходной транзакции), затем ищет задание по уникальному `dedup_key` и сверяет `request_hash`; `original_key` проверяется отдельно, потому что worker мог уже терминально очистить его. Не удалось проверить — файл остаётся для сверки сирот.
9. **Идемпотентность — это ключ+хеш запроса под блокировкой.** `Idempotency-Key` валидируется без эха, `dedup_key` скоупится owner/workspace/operation и хешируется, `request_hash` включает поля/хеш файла (и `source_id` для версии); одинаковый запрос возвращает исходное задание без дубля файла/строки, изменённый — `409`. Уникальность `(owner,workspace,operation,dedup_key)` — защита БД.
10. **Границы S03 честные.** Нет OCR/таблиц/сырой карты байтов; нет чанков/эмбеддингов (S04), поиска/RAG (S05/S06), статистического N (S07), оценки/UI/экспорта/удаления workspace. S02-совместимость сохраняет синхронный `/import-text` и JSON append; multipart-версии идут через задания. Windows без `RLIMIT_AS` компенсируется timeout/output cap/лимитами pypdf/изоляцией процесса и Linux-контейнером.
11. **Защита — на границах ввода и чтения, а не только в happy path.** Глубоко вложенный JSON в теле запроса или в multipart-поле `metadata` должен давать `422 validation_error` (перехват `RecursionError`/`ValueError`), а не 500; `latest_job` для списка источников выбирается одним SQL-запросом `DISTINCT ON (source_id)` (SQLAlchemy 2.1 `distinct_on`), а не загрузкой всей истории заданий в память.

## 3. Что было непроверенным и как это закрыто

- S01/S02 runtime-пути перепроверены адаптированными тестами (205 всего) и локальной приёмкой (15 проверок) с временной БД/хранилищем, реальным Uvicorn и `python -m scout.worker --once`; контейнерная приёмка (9 проверок) — на Docker Desktop 29.7.2 Linux engine, Compose v5.5.0, закреплённых образах Python 3.13/PostgreSQL 17+pgvector, изолированный проект `scout_s03_acceptance_<suffix>`, API+worker, тома `scout-db-data`/`scout-files`, очистка только своего проекта. Доказательства в `reviews/S03/evidence/`.
- В S03 по-прежнему нет OCR, распознавания таблиц PDF, чанков/эмбеддингов/pgvector, поиска/RAG, извлечения требований/статистического N, оценки, UI/экспорта и удаления workspace/бэкапов — это S04–S10. Кнопки отмены задания отдельно от удаления источника нет; сырая карта байтов не хранится.

## 4. Статус обучения и самостоятельная практика Егора

| Этап | Статус | Дата | Комментарий |
|---|---|---|---|
| walkthrough с Codex | pending | — | Стартовый путь: `D:\projwcts\OpenScout\learning\S03\index.md` |
| practice (проследить цитату после нормализации и объяснить точные границы) | pending | — | Условие и критерии — раздел 8 `learning/S03/index.md`; готового решения нет |
| understood | pending | — | Ставит только Егор после разбора и практики |

Поля для заметок Егора после walkthrough/practice (заполняются по итогам, не воркером): понятные темы, вопросы на повторение, ревизия кода, результат упражнения (прогноз длин/границ, замеры/срезы, найденные страницы, поведение при удалении одного из двух источников с общим содержимым).

## 5. Доказательства

- `reviews/S03/design-review.md` (FAIL 4H+7M+2L), `design-recheck-review.md` (FAIL 3H+3M), `design-recheck-02-review.md` (FAIL 1H+2M), `design-recheck-03-review.md` (ship, 0 critical/high), логи `design-*.log`.
- `reviews/S03/implementation-review.md` (fix-first: 0 critical, 1 HIGH, 3 MEDIUM, 1 LOW; F1–F5), `.local/opencode/review-<sha12>.md` — независимое implementation-ревью и финальный маркер (см. `docs/progress.md`).
- `reviews/S03/evidence/pytest.txt`, `pytest.xml` — 205 тестов, 0 ошибок/пропусков.
- `reviews/S03/evidence/quality-gates.txt` — `ruff check .`, `ruff format --check .` (117 файлов), `mypy` (31 файл) exit 0.
- `reviews/S03/evidence/summary.json`, `s03-jobs.json` — 15/15 локальных проверок, включая S03 worker/page map, scan/corrupt, interrupted replay, cleanup, логи без контента; secret scan чистый.
- `reviews/S03/evidence/container-acceptance.json` — 9/9 контейнерных проверок с worker и общим томом `scout-files`.
- `docs/decisions.md` (D-044…D-059), `docs/progress.md`, `reviews/S03/plan.md`, `REVIEW.md`, `learning/S03/index.md` — решения, журнал, план, памятка ревьюеру и учебный пакет.
