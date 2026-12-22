# S03 · Парсинг и фоновая обработка — учебный пакет

- **Инженерный статус S03:** verified: 217 тестов (93.62 с), 15/15 локальных проверок приёмки, 9/9 контейнерных проверок в изолированном проекте `scout_s03_acceptance_<suffix>` с API и worker. Дизайн-контракт прошёл `reviews/S03/design-recheck-03-review.md` (ship, critical 0/high 0; одно medium-замечание про формулировки API синхронизировано в плане §7/§6). Implementation review `reviews/S03/implementation-review.md` — fix-first (0 critical, 1 HIGH, 3 MEDIUM, 1 LOW: F1–F5), исправления D-059; fix recheck-01 `reviews/S03/recheck-01-review.md` — fix-first (0 critical, 1 HIGH, 4 MEDIUM: F1–F5), исправления D-060; fix recheck-02 `reviews/S03/recheck-02-review.md` — fix-first (0 critical, 1 HIGH, 2 MEDIUM, 1 LOW: F1–F4), исправления D-061; fix recheck-03 `reviews/S03/recheck-03-review.md` — ship (0 critical/high, 3 medium advisory: F1–F3), исправления D-062; все замечания покрыты регрессионными тестами. Финальный маркер `codex-review.mjs` — `.local/opencode/review-<sha12>.md` (см. `docs/progress.md`). Доказательства: `reviews/S03/evidence/` (`summary.json`, `s03-jobs.json`, `container-acceptance.json`, `pytest.txt/xml`, `quality-gates.txt`).
- **Статус обучения:** `pending` → `walkthrough` → `practice` → `understood`. Сейчас `pending`; последний статус ставит только Егор после разбора и самостоятельной практики. Инженерный статус и статус обучения ведутся раздельно (`docs/progress.md`).
- **Ревизия кода:** коммит S03 в `docs/progress.md` и `git log`; база — `13ec4c9` (S02). План: `reviews/S03/plan.md` (rev 4), решения `docs/decisions.md` D-044…D-062. Учебный пакет — этот файл и `learning/S03/review.md`.
- **Главные файлы:** `src/scout/parsing.py`, `parse_child.py`, `storage.py`, `ingestion.py`, `worker.py`, `api/jobs_routes.py`, `alembic/versions/0004_s03_ingestion_jobs.py`, `tests/test_s03_*.py`.
- **S03 после S04:** миграция `0005_s04_chunks_vectors` добавила чанки/векторы/поколения/кэш и новые колонки `ingestion_jobs` (`index_config`, `claim_epoch`, `embedding_input_count`), не меняя семантику парсинга S03, storage и идемпотентности HTTP. Worker S03 теперь после `parsing` проходит `chunking` → `embedding` и публикует `ready` только с активным поколением индекса; старые задания S03 с `index_config={}` получают канонический конфиг при первом claim, прежние версии/демо-данные и golden digest сохранены, а демо/старые версии не индексируются автоматически без `python -m scout.reindex`. См. `learning/S04/index.md`.

## 1. Короткая теория

### 1.1. Задача S03: не парсить в HTTP-запросе

- Импорт файла — долгая операция с lease, повторами и внятной причиной ошибки. Поэтому `POST /api/v1/spaces/{space_id}/sources` только принимает валидированный запрос, сохраняет непрозрачный оригинал и создаёт задание `ingestion_jobs` (`stage='queued'`), возвращая `202 JobOut {job_id, source_id, station...}`. Для нового источника строка `sources` создаётся сразу с `current_version_id=NULL`; для новой версии существующий `current_version_id` остаётся прежним, пока задание не станет `ready`. Пока версия не опубликована, список/карточка/дедупликация видят только прошлую готовую версию.
- `POST /spaces/{id}/sources/{source_id}/versions` умеет и S02 JSON `201` (синхронная совместимость), и multipart `202 JobOut` (новая асинхронная версия). Временный `/sources/import-text` S02 остаётся синхронным швом совместимости; финальный путь — `/sources`.
- `GET /api/v1/jobs/{job_id}` отдаёт стадию, `attempt/max_attempts`, `error_code` и статическую причину `reason`, `retryable`, `page_count`, `result_version_id`, `lease_until`; содержимого, title, имени файла и ключей хранилища в ответе нет. `POST /api/v1/jobs/{job_id}/retry` переводит в `queued` только повторяемые `failed`-задания.

### 1.2. Схема: задания, очередь очистки и поля версии

- `ingestion_jobs`: `id` (`job_id`), `workspace_id/owner_id/source_id`, `operation` (`create_source`/`create_version`), `dedup_key` (SHA-256 от `owner:workspace:operation:client_key` — сырой ключ клиента не хранится и не логируется), `request_hash` (канонический хеш проверенного тела запроса), `input_kind/file_format`, `original_key/sha256/size`, `version_title/metadata` (снимок для публикуемой версии), `base_version_id` (снимок `current_version_id` на момент постановки), `result_version_id` (связь с опубликованной версией), `stage` (`queued/parsing/ready/failed/cancelled`; `chunking/embedding` зарезервированы под S04), `error_code`, `page_count`, `attempt/max_attempts`, `lease_until/lease_renewed_at`, `checkpoint`.
- Ограничения БД: составные FK workspace/owner, source/workspace, base/result version той же source (`ON DELETE RESTRICT`, очищаются перед purge версий), `CHECK (workspace_id <> DEMO_WORKSPACE_ID)`, `(stage='parsing') = (lease_until IS NOT NULL)`, `attempt > 0` при parsing, `attempt <= max_attempts`, уникальность `(owner_id, workspace_id, operation, dedup_key)`. `storage_cleanup` — durable-очередь удаления непрозрачных объектов (`object_key`, reason, attempt/backoff, last_error_type).
- `source_versions` получила `page_map` (JSONB, схема `scout-page-map-v1`), `page_count` и `original_key` (nullable). Существующие 45 демо-версий и S02-версии получают default `page_count=0`, пустую карту и `original_key=NULL`; golden digest и аудит демо не меняются. Карта страниц живёт на версии, а не на `contents`, потому что одинаковый нормализованный текст в TXT и PDF имеет разную разметку страниц.
- Миграция `0004_s03_ingestion_jobs`: upgrade создаёт таблицы/колонки/ограничения без переписывания данных; downgrade под `ACCESS EXCLUSIVE` отказывает, если есть задания, очередь очистки или `original_key`, иначе чисто откатывает схему до `0003`. Head readiness — `0004_s03_ingestion_jobs`.

### 1.3. Идемпотентность и неопределённый COMMIT

- `Idempotency-Key` обязателен для финального `POST /sources` и multipart-версии: 1…128 символов `[A-Za-z0-9._:-]+`; ошибки `422 validation_error` без эха ключа/полей. `dedup_key` включает owner/workspace/operation; `request_hash` — канонический JSON проверенных полей и SHA-256/размер содержимого или файла (для версии включается `source_id`).
- Создание идёт под блокировкой workspace `FOR UPDATE`: найденное задание с тем же `dedup_key` и `request_hash` возвращает исходный `JobOut` без новой строки/файла; при другом `request_hash` — `409 idempotency_conflict`. Уникальное ограничение БД — вторая линия защиты. Оригинал пишется в хранилище внутри транзакции после advisory-блокировки объекта; при подтверждённом rollback удаляется, при `IntegrityError` читается существующее задание.
- Если связь потеряна на COMMIT (исход неизвестен), файл нельзя удалять безусловно: новая сессия сначала берёт workspace `FOR UPDATE` (ждадает завершения исходной транзакции), затем отдельным запросом ищет задание по `dedup_key` (не по `original_key`, который worker мог уже очистить) и сверяет `request_hash`; принадлежность нашего `original_key` проверяется отдельно. При недоступности БД файл остаётся для advisory-locked сверки сирот после grace period.

### 1.4. Хранилище и уборка

- Оригиналы лежат под непрозрачными ключами `originals/<32-hex>` в `SCOUT_STORAGE_DIR` вне web-root; исходное имя файла используется только для определения расширения `.txt/.md/.pdf` и нигде не сохраняется/не логируется (title для upload обязан быть задан явно и никогда не выводится из filename). Запись атомарна: `tmp/<32-hex>.part` → `os.replace`; путь проверяется на выход из корня.
- Создание берёт `pg_advisory_xact_lock(hashtextextended(object_key, 0))` до записи и держит до commit; сверка сирот, очистка tmp и cleanup-worker берут тот же lock и перепроверяют ссылки в `source_versions`/`ingestion_jobs`/`storage_cleanup`. Grace-периоды (`SCOUT_STORAGE_ORPHAN_GRACE_SECONDS`, `SCOUT_STORAGE_TMP_GRACE_SECONDS`) — второй барьер для падений.
- Удаление источника и терминальная ошибка задания в той же транзакции кладут ключи в `storage_cleanup` и очищают ссылки/метаданные; worker идемпотентно удаляет файлы (отсутствие файла = успех), при ошибке ФС увеличивает `attempt_count`, пишет `last_error_type` и откладывает `next_attempt_at`. Падение после commit удаления или ошибка unlink не теряют очистку: очередь переживает рестарт worker.
- Source delete отменяет/очищает все задания источника (`stage='cancelled'`, `error_code='source_deleted'`, lease/checkpoint/base/result/title/metadata/original очищены), кладёт в очередь ключи версий и заданий, затем purge-ит версии/содержимое как S02; tombstone не показывает `latest_job`.

### 1.5. Парсинг, страницы и точные границы цитат

- **TXT/MD:** строгий UTF-8 (BOM снимается), запрет NUL/суррогатов, нормализация существующей `normalize_text`: NFC, CRLF/CR→LF, удаление хвостовых пробелов в строках и пустых краёв; пустой текст → `empty_content`, >300 000 символов → `content_too_long`; `page_count=1`, страница 1 `[0, len)`; parser_rev `txt-v1`/`md-v1`. Заголовки MD в S03 не разбираются (S04).
- **PDF:** парсинг выполняется в отдельном дочернем процессе `python -m scout.parse_child <opaque path> pdf` (env без `SCOUT_*`, stderr отбрасывается, parent ограничивает время `SCOUT_PARSE_TIMEOUT_SECONDS` и размер вывода). Внутри закреплён `pypdf==7.4.2`, `PdfReader(..., strict=True)` и жёсткие `Configuration`-лимиты на распаковку/потоки/память; на POSIX выставляется `RLIMIT_AS`. Извлекаются все физические страницы 1..N; любое предупреждение/лог pypdf или исключение (включая повреждённый XForm, который pypdf иначе проглотил бы с warning) — терминальная `invalid_pdf`, частичная версия не публикуется. Зашифрованный PDF → `pdf_encrypted`; >100 страниц → `too_many_pages`; суммарный нормализованный текст >300 000 → `content_too_long`; все страницы пустые → `failed`, `error_code='needs_ocr'` с физическим `page_count` (OCR нет; таблицы PDF не распознаются как структура — только текст в порядке извлечения).
- **Карта страниц:** нормализованный текст — авторитетный текст цитат. Смещения — индексы Python-строки (Unicode code points), полуоткрытые интервалы `[char_start, char_end)`. `page_map = {"schema":"scout-page-map-v1","page_count":N,"pages":[{"page":p,"char_start":s,"char_end":e},...]}`: страницы 1..N идут по порядку, диапазоны непрерывно покрывают `[0, len)`; пустые страницы имеют нулевую длину на текущем курсоре; непустые тексты PDF склеиваются через `\n\n`, причём разделитель принадлежит предыдущей странице (её `char_end` включает два символа), поэтому каждая позиция текста относится ровно к одной странице. Цитата может пересекать страницы; её страница — страница, содержащая `char_start`. Для TXT/MD одна страница 1. `validate_page_map` проверяет схему, порядок, непрерывность и границы.
- **Ограничение S03:** сопоставление «сырые байты/символы → нормализованные позиции» не хранится; контракт цитат — нормализованный текст версии + физическая страница. Нормализация может менять длину (CRLF→LF, NFC, хвостовые пробелы), поэтому границы считаются только по нормализованному тексту; сырой оригинал остаётся неизменяемым в opaque-хранилище для аудита.
- **Коды ошибок:** `needs_ocr`, `invalid_pdf`, `pdf_encrypted`, `too_many_pages`, `content_too_long`, `empty_content`, `invalid_text_encoding`, `invalid_text`, `resource_limit`, `parse_timeout`, `original_missing`, `original_corrupt`, `version_conflict` — терминальные `failed`; `source_archived` и `internal_error` повторяемые, пока `attempt < max_attempts`; `source_deleted` — `cancelled`; `attempts_exhausted` — исчерпание попыток. `reason` в API — статическая строка из карты кодов.

### 1.6. Lease, heartbeat, fencing и атомарная публикация

- Worker (`python -m scout.worker [--once]`) захватывает задание запросом `FOR UPDATE SKIP LOCKED` (queued или parsing с истёкшим lease и `attempt < max_attempts`), увеличивает `attempt` (fencing token) и ставит `lease_until = clock_timestamp() + make_interval(secs => lease_seconds)`. Все проверки аренды используют `clock_timestamp()` (не `now()`, который фиксирован на начало транзакции): heartbeat, сохранение checkpoint, фиксация ошибки и публикация сначала берут строку задания `FOR UPDATE`, а затем отдельным SQL проверяют `attempt == claimed`, `stage='parsing'`, `lease_until > clock_timestamp()`. Если ожидание блокировки длилось дольше lease, операция считается устаревшей и ничего не меняет.
- Heartbeat-задача продлевает lease каждые `max(0.25, lease/3)` секунд, только пока аренда ещё действительна; при потере/отмене/истечении убивает дочерний парсер и останавливается. Медленный разбор дольше lease успешен благодаря heartbeat; `SCOUT_JOB_MAX_ATTEMPTS` ограничивает число попыток, reaper переводит просроченные parsing с исчерпанными попытками в терминальный `failed/attempts_exhausted` с очисткой, чтобы очередь не встала.
- Checkpoint (`{"schema":"scout-checkpoint-v1","parsed":{parser_rev, original_sha256, content_hash, normalized_text, page_map, page_count}}`) сохраняется после разбора под lock+fresh-проверкой; при повторном захвате/retry он переиспользуется, только если совпадают parser_rev, original_sha256, content_hash и валидна карта. Перед публикацией (даже из checkpoint) размер и SHA-256 оригинала проверяются заново; несовпадение/пропажа → `original_corrupt`/`original_missing` (прошлая версия не меняется). Checkpoint сохраняется при повторяемых ошибках публикации (`source_archived`, `internal_error`) и истечении lease, пока есть попытки; очищается после ready/терминальной ошибки/отмены/удаления/невалидного артефакта; на последней попытке повторяемая ошибка становится терминальной с очисткой.
- **Публикация:** порядок блокировок workspace → source → job → contents (по `content_hash`). После свежей проверки fencing: если источник удалён — отмена; если архивный — `source_archived`; проверка `source.current_version_id == job.base_version_id` (включая оба NULL для первого импорта) — иначе терминальный `version_conflict`, чтобы устаревший импорт A не перезаписал новую версию B и не столкнулся с синхронным S02 append; проверка оригинала; `_upsert_content` (`ON CONFLICT DO NOTHING` + сверка текста); вставка неизменяемой версии с `page_map/page_count/original_key/parser_rev/title/metadata`, `revision=max+1`; обновление `current_version_id` и `result_version_id`, `stage='ready'`, очистка checkpoint. Финальный защищённый UPDATE с проверкой attempt/stage/lease: если он затронул 0 строк, вся транзакция публикации откатывается — не остаётся ни версии, ни изменения указателя.
- **Retry:** порядок ошибок: доступ (чужой/неизвестный → `404 job_not_found`), удалённый источник → `404 source_deleted`, не failed/терминальная/исчерпаны попытки → `409 job_not_retryable` независимо от архива, повторяемая ошибка с оставшимися попытками и архивным источником → `409 source_archived`, иначе `202 queued`. Retry не меняет `attempt` (следующий claim увеличит), сохраняет checkpoint/оригинал для повторяемой ошибки.

### 1.7. API, лимиты, приватность и совместимость

- `POST /spaces/{id}/sources`: JSON-вставка (`kind`, `title`, `content`, `source_uri?`, `metadata?`, `extra="forbid"`, лимиты S02) или `multipart/form-data` (`kind`, **обязательный** `title`, `source_uri?`, `metadata` JSON-строка, ровно один `file`); расширение `.txt/.md/.pdf`, файл ≤10 MiB. `Idempotency-Key` обязателен. `SourceOut` получил аддитивное поле `latest_job` (в списке/карточке, `null` у tombstone), `VersionOut` — `page_count` и `page_map`.
- Лимиты тела: middleware pure ASGI ограничивает JSON и DELETE 2 000 000 байт; только для `POST multipart/form-data` на двух upload-маршрутах разрешено `10 MiB + 128 KiB`. Превышение → `413 payload_too_large` без эха; файл >10 MiB при допустимом теле → `413 file_too_large`. `http.disconnect` во время чтения тела по-прежнему отменяет вызов приложения (мутация не выполняется). Ошибки `422 validation_error` содержат не более 20 деталей и не эхом возвращают значения, имена неизвестных полей или filename; `owner_id` в теле/форме запрещён (`extra="forbid"`/неизвестное поле), заголовок владельца игнорируется.
- `DELETE` источника/короткий delete: владелец/пространство проверяются в SQL с `owner_id`, демо — `403 demo_workspace_read_only`, архив/исключение независимы; удаление возвращает S02 `DeleteOut` и дополнительно отменяет/очищает задания и планирует удаление файлов.
- Логи API и worker — только структурные события (`request_id`, `method`, `route_template`, `status`, `duration_ms`, `mode`; worker: `event`, `job_id`, `attempt`, `stage`, `duration_ms`, `error_code`), без содержимого, title, filename и текста исключений. Дочерний парсер не пишет в stderr/логи содержимое PDF.
- S03 не включает: OCR, распознавание таблиц PDF, чанки/эмбеддинги/pgvector (S04), поиск/RAG (S05/S06), извлечение требований/статистический N (S07), оценку (S08), UI/экспорт (S09), удаление workspace (S10).

## 2. Карта потока данных

```text
POST /api/v1/spaces/{id}/sources (JSON paste | multipart file + Idempotency-Key)
  │  middleware: 2 MB limit (10 MiB+128 KiB only multipart upload routes), request_id, disconnect abort
  │  jobs_routes: validate model/form, explicit title, format extension, size ≤10 MiB, metadata
  │  ingestion._create_job:
  │     lock workspace FOR UPDATE → check dedup_key/request_hash (replay/409)
  │     create/lock source → snapshot base_version_id/title under source lock
  │     pg_advisory_xact_lock(object_key) → write originals/<hex> atomically via tmp/
  │     insert source (current_version_id=NULL) + ingestion_job queued
  │     commit → 202 JobOut; on uncertain COMMIT verify via new session (workspace lock + dedup key)
  ▼
ingestion_jobs (queued) ──► worker claim FOR UPDATE SKIP LOCKED, attempt+1, lease=clock_timestamp()+lease
  │                           │ heartbeat every lease/3 (lock row + fresh clock check)
  │                           ▼
  │                        child python -m scout.parse_child (env без SCOUT_*, timeout/output cap)
  │                           │ TXT/MD normalize; PDF pypdf strict + Configuration caps + warning capture
  │                           │ ParsedDocument {normalized_text, content_hash, page_map, page_count, parser_rev}
  │                           ▼
  │                        checkpoint saved under lock+fresh lease; original size/SHA verified
  ▼
publication tx: lock workspace → source → job (fresh fencing)
  │  deleted → cancel; archived → failed source_archived (retryable/last attempt terminal)
  │  base_version_id != current_version_id → failed version_conflict (current unchanged)
  │  original missing/corrupt → failed original_missing/original_corrupt
  │  upsert contents ON CONFLICT DO NOTHING + verify text
  │  insert immutable source_version (revision=max+1, page_map, page_count, original_key)
  │  update source.current_version_id, job ready/result_version_id (guarded update rowcount=1 else rollback)
  ▼
ready: previous version current → new current atomically; old versions keep own page_map/original_key
failure terminal: storage_cleanup(object_key) in same tx → worker deletes file idempotently (backoff)
source DELETE: jobs cancelled/cleared + base/result nulled + keys enqueued → versions/content purged → tombstone
reconciliation: advisory lock per object → recheck refs → grace period → enqueue/delete orphan original/tmp
```

## 3. Реальные файлы, символы и доказательства

| Область | Файл и символ | Что смотреть |
|---|---|---|
| Схема | `src/scout/models.py`: `IngestionJob`, `StorageCleanup`, `SourceVersion.page_map/page_count/original_key`; `alembic/versions/0004_s03_ingestion_jobs.py` | ограничения stage/lease/attempt, personal-only CHECK, base/result FK, downgrade-отказ и сохранение S02/demo |
| Парсеры | `src/scout/parsing.py`: `_parse_text_bytes` (137), `_configure_pypdf` (162), `_parse_pdf_bytes` (186), `validate_page_map` (98), `parsed_to_checkpoint`/`parsed_from_checkpoint` (286/300) | normalize/page map/ошибки/лимиты/перехват pypdf warning/log; `parse_child.py` — изолированный процесс, stderr/выход |
| Хранилище | `src/scout/storage.py`: `Storage.validate_key`, `write_original`, `original_matches`, `scan_original_keys`, `scan_temp_files` | opaque ключи, атомарная запись, path confinement, hash/size проверка |
| Создание/идемпотентность | `src/scout/ingestion.py`: `compute_dedup_key` (77), `validate_idempotency_key` (62), `_verify_creation_outcome` (279), `_create_job` (328), `get_job` (674), `retry_job` (709), `latest_jobs_for_sources` (783) | workspace lock, advisory lock, request_hash, replay/409, undefined commit, retry precedence, DISTINCT ON last job |
| Worker | `src/scout/worker.py`: `_run_parse_child` (109), `_lock_job_lease` (168), `_guarded_fail` (227), `reap_exhausted_jobs` (360), `claim_next_job` (397), `_heartbeat_loop` (468), `_save_checkpoint` (524), `_publish_parsed` (585), `process_claimed_job` (776), `cleanup_due_files` (971), `_delete_stale_temp` (1036), `reconcile_orphans` (1048), `run_worker_once` (1147) | lock+fresh clock, heartbeat, checkpoint, base conflict, original integrity/read errors, guarded publish rollback, cleanup requeue, tmp delete retry, spawn OSError |
| API | `src/scout/api/jobs_routes.py`: `create_source_job_route` (133), `create_version_route` (179), `get_job_route` (225), `retry_job_route` (234); `middleware.py`, `spaces_routes.py`, `schemas.py` | JSON/multipart dispatch, explicit title, limits, additive latest_job/page_map, DELETE body limit, details cap |
| S02 адаптация | `src/scout/workspaces_service.py`: `_source_detail`/`list_sources` latest_job, `_purge_source` job cancel/enqueue files | совместная блокировка workspace/source/job, очистка base/result FK до purge |
| Тесты | `tests/test_s03_parser.py`, `test_s03_jobs.py`, `test_s03_api.py`, `test_s03_worker.py`, `test_s03_migration.py`, `tests/s03_support.py` | 217 тестов: парсеры/страницы/лимиты/checkpoint, API/идемпотентность/part-лимиты/оборванный multipart/`on_end`, worker lease/resume/fencing/conflicts/cleanup/retry/launch OSError, батчи сверки сирот, недоступные файлы/каталоги, DISTINCT ON latest_job, глубокий JSON, миграция и частичные индексы |
| Приёмка/доказательства | `reviews/S03/evidence/` | `summary.json` (15 проверок), `s03-jobs.json`, `container-acceptance.json` (9 проверок), `pytest.txt/xml`, `quality-gates.txt`, логи без контента |
| Ревью/решения | `reviews/S03/plan.md`, `design-*`, `implementation-review.md`, `recheck-01-review.md`, `recheck-02-review.md`, `recheck-03-review.md`, `docs/decisions.md` D-044…D-062, `docs/progress.md`, `REVIEW.md` | дизайн: 4H+7M+2L → 3H+3M → 1H+2M → ship; implementation: fix-first 1H+3M+1L → D-059; recheck-01: fix-first 1H+4M → D-060; recheck-02: fix-first 1H+2M+1L → D-061; recheck-03: ship 3M → D-062 |

## 4. Воспроизводимый пример и негативный сценарий

### 4.1. Проследить цитату после нормализации переносов и точные границы

Локально подними БД/API/worker (`docker compose` или локальный PostgreSQL + `uvicorn` + `python -m scout.worker`; `SCOUT_STORAGE_DIR=.local/scout-storage`). Пример через PowerShell:

```powershell
$base = "http://127.0.0.1:8087/api/v1"
$space = (curl.exe -s -X POST "$base/spaces" -H "Content-Type: application/json" -d '{"title":"S03 practice","template":"career_intelligence"}' | ConvertFrom-Json)
$job = (curl.exe -s -X POST "$base/spaces/$($space.id)/sources" -H "Content-Type: application/json" -H "Idempotency-Key: practice-1" -d '{"kind":"vacancy","title":"Normalize me","content":"  Cafe\u0301  \r\n\r\nSecond line \ud83d\ude80  "}' | ConvertFrom-Json)
uv run python -m scout.worker --once
$detail = (curl.exe -s "$base/spaces/$($space.id)/sources/$($job.source_id)" | ConvertFrom-Json)
$detail.current_content
$detail.current_version.page_map
```

Ожидаемо: `current_content` = `Café\n\nSecond line 🚀` (NFC: `e`+combining acute → `é`; CRLF→LF; хвостовые пробелы и края срезаны). Возьмём цитату `"Second line 🚀"`: в Python/PowerShell строка индексируется в Unicode code points; `start = content.find("Second line 🚀")`, `end = start + len("Second line 🚀")`, проверка `content[start:end] == "Second line 🚀"`. Для TXT-страницы 1 `page_map` — `{"page":1,"char_start":0,"char_end":len(content)}`, поэтому страница цитаты — 1. Для PDF с `\n\n`-разделителем между страницами: если `char_start` попадает на текст страницы 3, `page_map.pages` даст `page=3`; разделитель после страницы 2 принадлежит странице 2; цитата, пересекающая границу, имеет страницу по `char_start`; пустые страницы имеют `char_start == char_end` и не содержат позиций. Сырые смещения не совпадают с нормализованными: исходная строка с CRLF/combining/пробелами длиннее; контракт S03 — нормализованный текст + `page_map`. Для PDF-оригинала достаточно поменять JSON на multipart:

```powershell
curl.exe -s -X POST "$base/spaces/$($space.id)/sources" -H "Idempotency-Key: practice-pdf" -F "kind=vacancy" -F "title=PDF practice" -F "file=@C:\temp\practice.pdf"
uv run python -m scout.worker --once
```

Python-проверка среза по JSON карточки:

```powershell
uv run python -c "import json,sys; d=json.load(open('detail.json',encoding='utf-8')); q='Second line \U0001f680'; s=d['current_content'].index(q); e=s+len(q); print(s,e,d['current_content'][s:e]==q,[p['page'] for p in d['current_version']['page_map']['pages'] if p['char_start']<=s<p['char_end']])"
```

### 4.2. Скан без текста, повреждённый PDF и прошлая версия

```powershell
uv run pytest tests/test_s03_worker.py -k "scan_and_corrupted_pdf_fail_without_changing_previous_version or corrupt_or_missing_original_after_checkpoint" -q
```

Сценарий: готовый источник с версией 1; загружаем PDF-скан (две пустые страницы) как новую версию → worker: `failed`, `error_code=needs_ocr`, `page_count=2`, `reason="PDF has no extractable text; OCR is required"`, `result_version_id=null`; `source.current_version_id`, `current_content`, `versions_total=1` не изменились. Затем PDF с читаемой страницей 1 и повреждённым XForm на странице 2 → `failed`, `error_code=invalid_pdf` (предупреждение pypdf перехвачено и отклонено), снова прошлая версия и содержимое целы; терминальные оригиналы поставлены в `storage_cleanup` и удалены worker очистки. Через API это `POST /spaces/{id}/sources/{source_id}/versions` multipart с `Idempotency-Key` и последующий `GET /jobs/{job_id}`.

### 4.3. Переиграть оборванный импорт

```powershell
uv run pytest tests/test_s03_worker.py -k "interrupted_import_replays_from_checkpoint_without_reparse or slow_parse_heartbeat or stale_attempt or attempts_reaped" -q
```

Тест воспроизводит обрыв после разбора: worker №1 берёт задание, сохраняет checkpoint и «умирает» (lease истекает); worker №2 захватывает задание с `attempt=2`, видит валидный checkpoint и неповреждённый оригинал, пропускает повторный парсинг (`parse_runner`, который упал бы при вызове) и публикует ровно одну версию `revision=1`. Отдельные тесты проверяют heartbeat на медленном разборе дольше lease, отказ от публикации после ожидания блокировки дольше lease, невозможность старой попытке изменить/опубликовать задание, исчерпание `max_attempts` с очисткой и обработку следующего задания, а также `version_conflict`, если пока задание ждало, появилась новая версия.

### 4.4. Полная приёмка

```powershell
uv run python scripts/acceptance_local.py --evidence-dir reviews/S03/evidence
uv run python scripts/acceptance_container.py --evidence-dir reviews/S03/evidence
```

Локальная приёмка (15 проверок) поднимает временную БД и временное хранилище, реальный Uvicorn и `python -m scout.worker --once`, проверяет S03 paste/upload/scan/corrupt/checkpoint replay/delete cleanup/логи без контента и чистит временные ресурсы. Контейнерная (9 проверок) — изолированный Compose-проект `scout_s03_acceptance_<suffix>` с API и worker, общими томами БД и `scout-files`, порты 8097/55532, `down -v` только своего проекта; проверяет worker publish, scan/corrupt/прошлую версию, persisted volume, live/demo и логи API/worker без содержимого.

## 5. Архитектурный компромисс

**Выбранная модель:** отдельный worker-процесс + durable `ingestion_jobs` с lease/attempt/checkpoint + opaque originals вне web-root + дочерний парсер + атомарная публикация только после проверок; S03 не делает чанки/эмбеддинги.

- **Что выиграли:** HTTP-запрос не блокируется парсингом; оборванный импорт переигрывается без повторного парсинга; повреждённый/скан-PDF не портит прошлую готовую версию; скан без текста честно помечен `needs_ocr`; конкурентные/устаревшие импортёры не перезаписывают новую версию (`base_version_id`/fencing); исходники лежат вне web-root под непрозрачными ключами и удаляются durable-очередью даже после падения/ошибки unlink; точные полуоткрытые интервалы и page_map дают будущим цитатам S05 проверяемые границы.
- **Чем платим:** больше таблиц/состояний/процессов (PostgreSQL-очередь, worker, дочерний парсер, очередь очистки, advisory-локи), S02-совместимость оставляет синхронный `/import-text` и JSON append как отдельные швы; `pypdf` strict + перехват предупреждений может отклонять некоторые нестандартные, но «читаемые» PDF (осознанно в пользу отказа от частичной потери текста); Windows не даёт POSIX `RLIMIT_AS` — защита там опирается на timeout/output cap/лимиты pypdf/изоляцию процесса; HITL-цена: worker надо запускать отдельно (в Compose он уже сервис).
- **Альтернатива:** парсить синхронно в API и сразу писать версию (как S02 `/import-text`). Проще для MVP, но долгий PDF блокирует запрос, обрыв теряет работу/оставляет мусор, нет безопасного replay, а конкурентный импорт может перезаписать более новую версию; пришлось бы всё равно добавлять lease/очередь/очистку на S04. Осознанно выбираем durable-путь уже в S03, оставляя S04 отдельную уникальность этапов индексации `(workspace_id, version_id, stage, index_config_id)`.

## 6. Пять вопросов для интервью

1. Почему `page_map` хранится на `source_versions`, а не на `contents`? Как это связано с одинаковым нормализованным текстом из TXT и PDF и с будущими чанками S04?
2. Что именно проверяют `base_version_id`, `attempt` и `lease_until > clock_timestamp()` при публикации? Какую гонку ловит каждый из этих трёх механизмов и что произойдёт, если убрать любой?
3. Почему для `clock_timestamp()` и блокировки строки `FOR UPDATE` перед проверкой lease недостаточно одного `UPDATE ... WHERE lease_until > now()` после ожидания блокировки? Приведи сценарий, где транзакция ждала дольше lease.
4. Как устроены полуоткрытые интервалы `[char_start, char_end)` и кому принадлежит разделитель `\n\n` между страницами PDF? Где окажется цитата, начинающаяся на разделителе, и цитата через две страницы?
5. Почему `storage_cleanup` — отдельная durable-таблица, а не `unlink` сразу после commit удаления источника? Как advisory-лок по `object_key` защищает файл активного импорта от сверки сирот?

## 7. Вопрос «что изменится, если…»

Что изменится, если в `worker._lock_job_lease` заменить `lease_until > clock_timestamp()` на `lease_until > now()`, а в `_publish_parsed` убрать проверку `source.current_version_id == job.base_version_id`? Какие тесты упадут первыми, какие версии/содержимое окажутся опубликованы или потеряны при ожидании блокировки дольше lease и при импорте A, пока версия B уже опубликована? (Ответ не приводится — разобрать на walkthrough и проверить экспериментом в отдельной временной БД/ветке.)

## 8. Несолёное упражнение для Егора: проследить исходную цитату после нормализации переносов и объяснить точные границы

**Цель.** На собственном скрипте/запросах проследить путь от сырого текста/PDF до точной цитаты в нормализованной версии и карты страниц, объяснить, почему границы считаются в Unicode code points нормализованного текста, а не в сырых байтах/символах.

**Дано.** `POST /api/v1/spaces/{space_id}/sources` (JSON paste или multipart PDF/TXT), `python -m scout.worker --once`, `GET /api/v1/spaces/{space_id}/sources/{source_id}`, `src/scout/parsing.py` (`normalize_text`/`validate_page_map`/`_parse_pdf_bytes`), `tests/s03_support.py` (`build_pdf`). Готового решения в пакете нет.

**Шаги (сделай сам, отдельной веткой/скриптом, не ломая 217 тестов):**

1. До запуска запиши прогноз: как изменится длина и позиции для текста с CRLF, `e`+combining acute, хвостовыми пробелами, эмодзи и двумя пустыми/непустыми страницами PDF; какой будет `page_map` (границы страниц, где окажется `\n\n`, куда попадёт позиция на разделителе).
2. Создай пространство и загрузи свой TXT/MD (JSON paste) и PDF (multipart, явный title, свой `Idempotency-Key`); запусти worker `--once` и дождись `ready` через `GET /jobs/{id}`. Сохрани `current_content`, `page_map`, `parser_rev`, `content_hash`.
3. Для цитаты, включающей спецсимволы (combining/emoji) и пересекающей границу страниц PDF, вычисли `start = content.find(quote)`/`end = start + len(quote)`, проверь точное равенство среза `content[start:end] == quote`, определи страницу по `page_map` (полуоткрытые интервалы; разделитель принадлежит предыдущей странице; пустые страницы нулевые) и объясни, какие сырые смещения отличались бы от нормализованных и почему.
4. Сравни два PDF с одинаковым нормализованным текстом, но разной разбивкой на страницы (и/или TXT vs PDF): убедись, что `contents`/`content_hash` общий (`content` один), а `page_map` у версий разный; удали один источник и проверь, что содержимое/вторая версия/её карта целы, а файл удалённого источника ушёл в `storage_cleanup`.
5. Сформулируй вывод в 5–7 предложениях своими словами: что является авторитетным текстом цитаты, что такое code point и полуоткрытый интервал, почему нельзя использовать сырые байты/индексы без карты и как S05 будет проверять цитату по нормализованному тексту и `page_map`.

**Критерии готовности упражнения (проверяет Егор/Codex вместе с Егором):** есть прогноз до измерений; есть собственный скрипт/запросы с загрузкой TXT и PDF и реальным worker; проверено точное равенство среза для quote с CRLF/NFC/эмодзи и пересечением страниц; корректно определена страница по полуоткрытым интервалам и объяснена принадлежность разделителя/пустых страниц; показаны общий `contents` при разных `page_map` и очистка после удаления; вывод не подменяет нормализованный контракт сырыми смещениями; упражнение не ломает 217 тестов S03.

## 9. Ревью, исправления и доказательства

- Дизайн-ревью S03 (Codex CLI `gpt-6.3-astra`, read-only): `reviews/S03/design-review.md` FAIL (4 HIGH + 7 MEDIUM + 2 LOW) → план rev 2; `reviews/S03/design-recheck-review.md` FAIL (3 HIGH + 3 MEDIUM) → план rev 3; `reviews/S03/design-recheck-02-review.md` FAIL (1 HIGH + 2 MEDIUM) → план rev 4; `reviews/S03/design-recheck-03-review.md` verdict ship (critical 0/high 0; одно medium про формулировки retry-API синхронизировано в §7/§6). Решения D-044…D-058 в `docs/decisions.md`.
- Implementation review: `reviews/S03/implementation-review.md` — fix-first (0 critical, 1 HIGH, 3 MEDIUM, 1 LOW: F1 сверка сирот держала все advisory lock в одной транзакции; F2 лимит PDF не учитывал разделители страниц; F3 гонка `is_file`→`stat` при исчезновении файла; F4 `latest_job` грузил всю историю; F5 глубокий JSON давал 500 `RecursionError`). Исправления D-059: батчи `reconcile_orphans` в отдельных транзакциях, итоговая проверка длины PDF, пропуск `FileNotFoundError` в сканерах, `DISTINCT ON` через `sqlalchemy.dialects.postgresql.distinct_on`, перехват `RecursionError`/`ValueError` → `422`; на каждое замечание добавлен тест.
- Fix recheck-01: `reviews/S03/recheck-01-review.md` — fix-first (0 critical, 1 HIGH, 4 MEDIUM: F1 `PermissionError` на удалении одного `.part` ронял сверку и воркер; F2 `OSError` чтения оригинала роняла воркер вместо контролируемой ошибки попытки; F3 лимиты multipart 3 файла/12 полей давали 400 вместо 422; F4 не хватало частичных индексов по `original_key` и пакетной проверки ссылок; F5 checkpoint принимал >100 страниц PDF или многостраничный TXT). Исправления D-060: повтор удаления tmp с задержкой и изоляция ошибок по файлу; `OSError`/`StorageError` чтения оригинала → `internal_error` через `_fail_claimed_job`; Starlette 400 → `422 validation_error`; частичные индексы `ix_source_versions_original_key`/`ix_ingestion_jobs_original_key` и пакетный `ANY(:keys)` UNION в сверке; проверка лимитов страниц формата в `parsed_from_checkpoint` с повторным парсингом; на каждое замечание регрессионный тест.
- Fix recheck-02: `reviews/S03/recheck-02-review.md` — fix-first (0 critical, 1 HIGH, 2 MEDIUM, 1 LOW: F1 `OSError`/`PermissionError` при обходе originals/tmp ронял сверку и очередь; F2 `parse_child` превращал `OSError` чтения в терминальный `original_missing` вместо повторяемого `internal_error`; F3 multipart без завершающей границы молча терял оборванное поле `metadata`; F4 номер страницы `true`/`1.0` принимался за целый). Исправления D-061: сканеры хранилища изолируют `OSError` по каталогу и записи; `parse_child` возвращает `internal_error` для `OSError` кроме `FileNotFoundError`, worker retry переопубликовывает; `_parse_form` требует завершающую границу multipart до разбора и даёт `422`; `type(page_number) is int`; на каждое замечание регрессионный тест.
- Fix recheck-03: `reviews/S03/recheck-03-review.md` — ship (0 critical/high, 3 medium advisory: F1/F2 наивная проверка границы принимала ложный LF-разделитель внутри файла и копировала хвост тела на каждом ложном разделителе; F3 `OSError` запуска дочернего парсера ронял воркер, оставляя задание в `parsing`). Исправления D-062: `_CompleteMultiPartParser(MultiPartParser)` поверх `request.stream()` с `aclosing` и флагом `on_end` заменяет ручной скан границы (422 на оборванный multipart, закрытие файлов при неполном теле, без копирования хвостов); `_run_parse_child` ловит `OSError` запуска и возвращает повторяемый `internal_error`; тесты на ложный LF-разделитель и на падение запуска с обработкой следующего задания. Финальный маркер `codex-review.mjs` — `.local/opencode/review-<sha12>.md`, сырой отчёт `.local/opencode/codex-report-<sha12>.md`; журнал в `docs/progress.md`.
- Тестовые доказательства: `reviews/S03/evidence/pytest.txt`, `pytest.xml` — **217 тестов**, 0 ошибок/пропусков; `quality-gates.txt` — `ruff check .`, `ruff format --check .` (124 файла), `mypy` (31 файл) exit 0.
- Локальная приёмка: `reviews/S03/evidence/summary.json` — **15/15** проверок (включая `s03_job_worker_publish_and_page_map`, `s03_scan_corrupt_preserve_previous_version`, `s03_interrupted_replay_cleanup_and_logs` и все S01/S02 проверки), secret scan чистый, временная БД/хранилище удалены; `s03-jobs.json` — детали paste/scan/corrupt/replay/cleanup/логов.
- Контейнерная приёмка: `reviews/S03/evidence/container-acceptance.json` — **9/9** проверок на изолированном проекте `scout_s03_acceptance_<suffix>` с API+worker+томом `scout-files`, включая `container_s03_worker_publish_scan_corrupt`, persisted-volume restart, delayed source, live 503/409 и content-free API/worker логи; очистка только своего проекта/томов.
- Прочее: `reviews/S03/evidence/{migration,compose,seed-runs,demo-responses,delayed-source,live-mode,log-privacy}.json`, логи Uvicorn без содержимого; S02 snapshots остаются в `reviews/S02/evidence/`.

## 10. Старт разбора с Codex

Передай Codex путь к этому файлу и попроси провести разбор по правилам учебного пакета: сначала предсказание поведения, затем проход по коду от HTTP-запроса через `ingestion`/`ingestion_jobs`/`worker`/парсер/`storage` до публикации версии и page_map, воспроизведение одного сбоя (скан `needs_ocr`, повреждённый PDF или оборванный импорт с истёкшим lease), разбор архитектурного компромисса, проверка самостоятельного упражнения по границам цитат; без подмены разбора пересказом документации:

**D:\projwcts\OpenScout\learning\S03\index.md**
