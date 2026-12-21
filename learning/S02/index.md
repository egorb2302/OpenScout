# S02 · Изоляция и версии — учебный пакет

- **Инженерный статус S02:** `verified`: 160 тестов (60.84 с), 12/12 локальных проверок приёмки, 8/8 контейнерных проверок на закреплённых образах (Docker Desktop 29.7.2, Linux engine, Compose v5.5.0; изолированный проект `scout_s02_acceptance_<suffix>`, порты 8097/55532, временный том). Дизайн-контракт прошёл финальную проверку `reviews/S02/design-recheck-02-review.md` (PASS, без блокеров). Независимое implementation-ревью: `reviews/S02/implementation-review.md` (FAIL 1 HIGH + 3 MEDIUM + 2 LOW → D-040); recheck-01 `reviews/S02/recheck-01-review.md` (ship, 2 MEDIUM + 1 LOW → D-041); recheck-02 `reviews/S02/recheck-02-review.md` (ship, 2 MEDIUM + 1 LOW → D-042); recheck-03 `reviews/S02/recheck-03-review.md` (ship, 2 MEDIUM + 1 LOW → D-043); финальный коммит дополнительно проверен `codex-review.mjs` на `gpt-6.3-astra` medium — маркер `.local/opencode/review-<sha12>.md` (ship, critical 0/high 0), сырой отчёт `.local/opencode/codex-report-<sha12>.md`.
- **Статус обучения:** `pending` → `walkthrough` → `practice` → `understood`. Сейчас `pending`: последний статус ставит только Егор после разбора и самостоятельной практики. Инженерный статус и статус обучения ведутся раздельно (`docs/progress.md`).
- **Ревизия кода:** коммит S02 в `docs/progress.md` и `git log`; база — `8a8fedc` (проверенный S01). План и контракт: `reviews/S02/plan.md` (rev 3), решения `docs/decisions.md` D-026…D-043. Учебный пакет — этот файл и `learning/S02/review.md` (добавлены после кода отдельным коммитом).
- **Снимок S02 после S03:** миграция `0004_s03_ingestion_jobs` добавляет `ingestion_jobs`, `storage_cleanup` и поля `source_versions.page_map/page_count/original_key`, не меняя семантику S02 (workspace/source/version/archive/delete/dedup, golden digest и S02-контракты сохранены); финальный асинхронный импорт S03 использует `POST /spaces/{id}/sources` с `Idempotency-Key` и `202 job_id`, а `/sources/import-text` и JSON append остаются совместимыми швами. См. `learning/S03/index.md`.
- **Главные файлы:** `src/scout/models.py`, `alembic/versions/0003_s02_workspaces_versions.py`, `src/scout/workspaces_service.py`, `src/scout/demo_state.py`, `src/scout/seed.py`, `src/scout/limits.py`, `src/scout/api/spaces_routes.py`, `src/scout/api/middleware.py`, `tests/test_s02_*.py`.

## 1. Короткая теория

### 1.1. Владелец задаётся сервером, личные ID случайны

- `Settings.owner_id` (`src/scout/config.py`, переменная `SCOUT_OWNER_ID`) — единственный источник владельца новых личных пространств и источников. По умолчанию это фиксированный `LOCAL_OWNER_ID` (`b3f0a1c2-4d5e-4f60-8a7b-9c0d1e2f3a4b`, `src/scout/corpus/ids.py`).
- Клиент не может назначить владельца: во всех входных Pydantic-схемах стоит `extra="forbid"`, поэтому поле `owner_id` в теле запроса даёт `422 validation_error`; заголовок `X-Owner-Id` игнорируется и в SQL не попадает. Тест поднимает два приложения с разными `SCOUT_OWNER_ID` над одной БД и проверяет, что чужой владелец получает `404` на все операции, а списки пусты. Все проверки доступа, включая fallback-ветки для различения `403`/`404`, содержат `owner_id` в SQL-предикатах; только фиксированный системный `DEMO_WORKSPACE_ID` имеет отдельную ветку `403 demo_workspace_read_only`, а короткий `DELETE /sources/{id}` сначала ищет цель с фильтром владельца и лишь при промахе отдельно проверяет фиксированный демо-идентификатор.
- Личные workspace/source/version получают непредсказуемые `uuid4`. Детерминированные `uuid5` остались только у синтетического демо-корпуса (`DEMO_WORKSPACE_ID = 270e6512-9585-5ca6-8403-da3ff8cf5ef9`, ID источников и версий S01). Это важно: предсказуемый ID допустим для публичной синтетики, но не для личных данных.
- Это **локальная MVP-модель доверия**: API слушает loopback, клиентской аутентификации нет, владелец — серверная настройка. Для публичного многопользовательского развёртывания понадобится настоящая аутентификация и привязка сессии к `owner_id`.

### 1.2. Четыре таблицы и естественный ключ содержимого

- `workspaces`: `id`, `owner_id`, `title`, `template`, `created_at`, `updated_at`. Двусторонний CHECK `((id = DEMO_WORKSPACE_ID AND template = 'demo') OR (id <> DEMO_WORKSPACE_ID AND template IN ('career_intelligence', 'custom')))` не даёт ни переназначить шаблон демо-строки, ни создать демо-пространство с другим ID. Личные SQL-запросы дополнительно требуют `id <> DEMO_WORKSPACE_ID` и `template <> 'demo'`: даже если в тестовой БД снять CHECK и испортить шаблон, личный API всё равно откажет по фиксированному ID.
- `contents`: натуральный составной первичный ключ `PRIMARY KEY (workspace_id, content_hash)`, поля `normalized_text` (1…300 000 символов), `created_at`. Одна строка содержимого может обслуживать несколько версий разных источников: точные копии A и A_copy имеют разные `source_id`/`version_id`, но ссылаются на одну строку `contents`. Это и есть основа дедупликации и неизменяемости текста.
- `sources`: `id`, `workspace_id`, `owner_id`, `kind` (`vacancy|resume|project|course|note`), `title` (NULL только у tombstone), `source_uri`, `slug`, `current_version_id`, `excluded`, `archived_at`, `deleted_at`, timestamps. Составной FK `(workspace_id, owner_id) → workspaces(id, owner_id)` запрещает источник с чужим владельцем. Составной FK `(workspace_id, id, current_version_id) → source_versions(workspace_id, source_id, id)` с `ON DELETE RESTRICT` гарантирует, что текущая версия принадлежит тому же источнику и тому же пространству; удаление сначала явно обнуляет `current_version_id`, затем удаляет версии. Частичный уникальный индекс `(workspace_id, slug) WHERE slug IS NOT NULL` и CHECK на непустой `title` у активного источника дополняют инварианты.
- `source_versions`: `id`, `workspace_id`, `source_id`, `content_hash`, `revision`, `title`, `parser_rev`, `metadata` (JSONB-объект), `corpus_revision`, `synthetic`, `origin`, `created_at`. Уникальность `(source_id, revision)` (`uq_source_versions_source_revision`) — серверная защита от дублей ревизий; `(workspace_id, source_id, id)` нужна для составного FK текущей версии. Составные FK версии проверяют, что источник и содержимое лежат в том же пространстве. Демо-строки получают `parser_rev='s01-v1'`, личные — `'plain-v1'`, происхождение сохраняется (`synthetic`/`origin`).
- **Триггеры неизменяемости/удаления:** UPDATE `contents` и `source_versions` всегда запрещён. DELETE `contents` разрешён только при `SET LOCAL scout.allow_content_delete='on'`, личном не-демо workspace и отсутствии ссылающихся версий (триггер сам перепроверяет `NOT EXISTS`). DELETE `source_versions` разрешён только при `scout.allow_version_delete='on'`, совпадении `scout.cleanup_source_id` с `OLD.source_id`, tombstoned-источнике (`deleted_at IS NOT NULL`, `current_version_id IS NULL`) и личном не-демо workspace. Флаги, выставленные вручную в SQL, не помогают: негативные тесты проверяют активные личные версии, демо-версии, связанное содержимое, демо-содержимое и несовпадающий `cleanup_source_id` — всё отклоняется самим триггером. Для проверки ссылок триггера в `source_versions` есть индекс `ix_source_versions_workspace_content (workspace_id, content_hash)`: без него удаление большой истории версий выполнялось квадратично (тест на 33 000 версий шёл 101 с, с индексом весь набор из 160 тестов — 60.84 с).

### 1.3. Миграция `0003`, seed и полный аудит демо-состояния

- `alembic/versions/0003_s02_workspaces_versions.py` (`upgrade` строка 354, `downgrade` строка 519) первой же командой берёт `LOCK TABLE demo_documents IN ACCESS EXCLUSIVE MODE`, поэтому параллельный S01-seed не может закоммитить корпус между чтением и удалением таблицы; затем создаёт таблицы, ограничения, индексы и триггеры, вставляет демо-workspace, валидирует старую таблицу `demo_documents` (нормализация, хэши, метаданные, полный ожидаемый корпус) до копирования, переносит 45 версий/40 источников/44 содержимых с сохранением ID, ревизий, хэшей, указателей и происхождения и только потом удаляет старую таблицу. Повреждённый legacy-корпус или искусственная ошибка в середине переноса откатывают всю транзакцию — старая таблица остаётся, новых таблиц нет. Конкурентный тест держит незакоммиченные 45 legacy-строк в транзакции писателя, убеждается, что миграция ждёт блокировку, коммитит строки и проверяет, что миграция перенесла весь корпус с golden digest.
- Понижение до `0002` под `ACCESS EXCLUSIVE` отказывает при **любом** личном workspace (даже пустом), ничего не меняя; для демо-онли базы восстанавливает точную схему/триггер/функцию `0002` и 45 строк `demo_documents`. Проверяется цикл upgrade → downgrade → upgrade.
- `audit_demo_state` (`src/scout/demo_state.py`, строка 92) сверяет все четыре таблицы в демо-workspace: строку workspace, 44 содержимых, 40 источников, 45 версий, владельца, `current_version_id`, `parser_rev`, `corpus_revision`, `synthetic`/`origin`, метаданные и реконструированный golden digest `sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8`. Его используют `seed_database` (`src/scout/seed.py`, строка 160), `check_database` (строка 223), `/meta` и `/ask`.
- Seed идемпотентен под `pg_advisory_xact_lock`: первый запуск `inserted=45`, второй — `inserted=0, updated=0, unchanged=45`; любое расхождение (лишняя строка содержимого, пустой источник, неверный указатель, чужой владелец, изменённый шаблон) даёт откат и код выхода 2 `corpus_mismatch`. Личные пространства seed не трогает. `check_database` (`python -m scout.seed --check`) выполняет `audit_demo_state` внутри READ ONLY REPEATABLE READ снимка (`_check_database_session`), поэтому параллельный первый seed не даёт ложный `integrity=mismatch`: тест с паузой после запроса `contents` и параллельным seed получает согласованный пустой результат.

### 1.4. Блокировки, READ COMMITTED и конкурентные импорты

- Уровень изоляции — обычный PostgreSQL **READ COMMITTED** (тест проверяет `SHOW transaction_isolation = read committed`). Гарантии мутаций строятся не на снимке транзакции, а на явных блокировках строк и повторной проверке состояния под ними. Читающие маршруты со сборкой из нескольких запросов (`GET /spaces`, список источников, карточка источника, оба dedup-endpoint, а также `/demo/corpus`, `/meta` и `/ask`) выполняются в отдельной READ ONLY REPEATABLE READ транзакции `consistent_read_transaction` (`src/scout/db.py`), чтобы счётчики, карточки, группы, preview-ID, история версий и аудит демо-корпуса были из одного согласованного снимка даже при конкурентном удалении или первом seed. Тест с паузой между загрузкой документов и аудитом и параллельным первым seed доказывает, что список остаётся пустым с `integrity="empty"`, а не отдаёт пустой список вместе с `integrity="ok"`.
- Глобальный порядок блокировок в личных мутациях: **workspace `FOR UPDATE` → source `FOR UPDATE` → строки `contents` в отсортированном по `content_hash` порядке**. Сначала `_require_personal_workspace` (строка 141) проверяет владельца/демо и берёт блокировку workspace; затем `_lock_source_in_workspace` (строка 170) блокирует источник и перепроверяет `deleted_at`/`archived_at`.
- **Импорт текста** (`import_text_source`, строка 311; маршрут `POST /api/v1/spaces/{space_id}/sources/import-text`) нормализует текст (NFC/LF, SHA-256), вставляет содержимое через `INSERT ... ON CONFLICT (workspace_id, content_hash) DO NOTHING`, затем читает существующую строку и сверяет `normalized_text` с нормализованным входом (`_upsert_content`, строка 190). `DO UPDATE` запрещён намеренно: он бы сработал на триггере неизменяемости. После этого создаются случайные `source_id`/`version_id`, версия revision 1 и указатель `current_version_id`.
- Два конкурентных импорта одного текста: workspace-блокировка сериализует операции в рамках одного пространства, натуральный PK гарантирует одну строку `contents`, а `ON CONFLICT DO NOTHING` + проверенное чтение превращает гонку в корректное разделение ссылок. Итог — один `contents` (уникальный хэш), несколько разных источников/версий, `unique_allowed_vacancy_contents` не растёт.
- **Добавление версии** (`append_source_version`, строка 364): под блокировками workspace и source перепроверяются deleted/archived, содержимое проходит тот же протокол, `next_revision = max(revision) + 1`, вставка версии и обновление `current_version_id` — в одной транзакции. Конкурентные append сериализуются и получают разные ревизии. Если `IntegrityError` называет ровно `uq_source_versions_source_revision`, транзакция откатывается и API возвращает `409 revision_conflict` (`retryable: true`); любое другое нарушение целостности — generic `500 internal_error` (`_postgres_constraint_name`, строка 224). Тест с тестовым триггером, поднимающим `unique_violation` с точным и с чужим именем ограничения, доказывает, что маппинг не «ловит всё подряд».
- **Удаление** (`_purge_source`, строка 556): под workspace/source lock tombstone обновляется (`deleted_at`, `excluded=true`, `current_version_id=NULL`, `archived_at=NULL`, `title/source_uri/slug=NULL`, `updated_at` = время удаления); затем `SET LOCAL` флаги и удаление версий; затем блокируются только ключи `contents.content_hash` в отсортированном порядке (`= ANY(:array)` без ограничения числа параметров драйвера), а неиспользуемые строки удаляются одним пакетным коррелированным `NOT EXISTS` (триггер сам перепроверяет отсутствие ссылок и запрет demo). Конкурентные delete/delete общих копий, append/delete, append/archive и import/delete проверяются гонками с проверкой итоговых инвариантов БД (нет версий/содержимого у удалённого источника, нет orphan-содержимого, нет публикации в архивный/удалённый источник).

### 1.5. Архив, исключение, удаление, tombstone и хранение

- `PATCH /spaces/{space_id}/sources/{source_id}` меняет подмножество `title`, `source_uri`, `excluded`, `archived`; пустое тело и `owner_id` отклоняются `422`. Архив и исключение независимы и обратимы: `archived: false` снимает `archived_at`, сохраняя `excluded`; `excluded` не меняет архив.
- `DELETE /spaces/{space_id}/sources/{source_id}` и короткий `DELETE /api/v1/sources/{source_id}` сразу помечают источник удалённым, обнуляют текущую версию, удаляют его версии и неиспользуемое содержимое. Общий текст остаётся, пока на него ссылается другая версия; исчезает после удаления последней ссылки. Повторный DELETE идемпотентен: `200 {source_id, deleted_at, already_deleted: true, purged_versions: 0, purged_contents: 0}`.
- Tombstone намеренно минимален: `id`, `workspace_id`, `owner_id`, `kind`, `deleted_at`, `excluded=true`, `created_at`, `updated_at` (время удаления). Title, URI, slug, `current_version_id`, `archived_at`, метаданные и весь текст/версии стёрты. История с меткой потери доступна только через `GET /spaces/{space_id}/sources?include_deleted=true`; обычный список и dedup tombstone не показывают, а detail/patch/append по удалённому источнику дают `404 source_deleted`.
- Политика хранения: содержимое живёт, пока на него есть ссылки (без soft delete), и purge-ится при исчезновении последней; версии неизменяемы, пока источник активен, и удаляются при удалении источника; будущие файлы/чанки/векторы/кэши/снимки отчётов (S03+) должны регистрировать свои хуки очистки; S07–S09 при удалении источника обязаны инвалидировать/помечать цитаты в сохранённых отчётах, даже если другая копия текста осталась (не подменять её молча); в логах нет содержимого и пользовательских значений; автоматических бэкапов в S02 нет.

### 1.6. Дедупликация только по опубликованным текущим версиям

- `GET /api/v1/spaces/{space_id}/dedup` (`get_dedup`, строка 711) считает только **текущие опубликованные версии** разрешённых активных источников: JOIN `sources.current_version_id = source_versions.id` с совпадением source/workspace, фильтр `deleted_at IS NULL AND archived_at IS NULL AND excluded = false`, владелец и workspace в SQL, исключение `DEMO_WORKSPACE_ID`. Старые/неисторические ревизии не учитываются.
- Группы дублей строятся по `(kind, content_hash)`; одинаковый текст в разных видах или пространствах — разные группы. Счётчики `active_sources`, `active_versions`, `unique_allowed_content_hashes`, `unique_allowed_vacancy_contents`, `duplicate_groups_total` всегда считаются по всей разрешённой выборке, а не по странице. `unique_allowed_vacancy_contents` — S02-прокси дедупликации, а не статистический знаменатель N из S07.
- Группы отдаются детерминированно (`ORDER BY kind, content_hash`) с пагинацией `groups_limit` (1…100, по умолчанию 50) и `groups_offset`; в каждой группе до 50 отсортированных preview-`source_ids` и флаг `source_ids_truncated`, полный `source_count`. Остальные ID отдаёт отдельный `GET /spaces/{space_id}/dedup/groups/{content_hash}/sources?kind=&limit=&offset=`, отсутствующая/чужая группа — `404 dedup_group_not_found`.
- Контрольная история: A (Python required, RAG preferred), B (Python required + RAG required), C (TypeScript), точная копия A_copy → `unique_allowed_vacancy_contents = 3`, одна группа дублей `(vacancy, hash(A))` с A и A_copy. Повторный импорт A добавляет ссылку, но счётчик остаётся 3. Если A получает новую редакцию с другим текстом, A уходит из старой группы (там остаются A_copy), появляется новая группа; возврат A к старому тексту возвращает его в старую группу. Исключение/архив/удаление копии убирают её из счётчиков и групп; восстановление возвращает.

### 1.7. API, лимиты, ошибки и приватность

- Маршруты S02: `POST/GET /spaces`, `GET /spaces/{space_id}`, `POST /spaces/{space_id}/sources/import-text` (временный синхронный S02-маршрут; `POST /spaces/{space_id}/sources` зарезервирован за S03 `202 {job_id}` с идемпотентностью), `GET /spaces/{space_id}/sources`, `GET/PATCH /spaces/{space_id}/sources/{source_id}`, `POST /spaces/{space_id}/sources/{source_id}/versions`, два DELETE, два dedup-маршрута.
- Middleware `ScoutRequestMiddleware` (`src/scout/api/middleware.py`, строка 20) ограничивает тело 2 000 000 байт до разбора JSON и возвращает `413 payload_too_large` без эха тела. Если во время чтения тела приходит `http.disconnect`, middleware прекращает чтение, не вызывает приложение и не выполняет операцию записи (в лог пишется статус 499): даже валидный JSON в уже полученном куске не должен создавать пространство/источник после обрыва. Лимиты полей (`src/scout/limits.py`): raw `content` 1…600 000 символов, нормализованный 1…300 000, `title` после trim 1…500 (workspace title 1…200), `source_uri` ≤2048 или null, `metadata` — JSON-объект ≤16 384 байт, глубина ≤5, без float/NaN/Infinity, NUL и одиночных суррогатов; content/title/source_uri также отвергают NUL/суррогаты. Нарушения → `422 validation_error` со статическим `msg` без `input`/`ctx`/сырых значений.
- Ошибки — конверт `{code, message, retryable, request_id}`; `X-Request-ID` всегда генерируется сервером; Uvicorn access log отключён; middleware пишет только шаблон маршрута, метод, статус, длительность и режим. `source_uri` — только метаданные, наружу ничего не запрашивается. В `details` ошибок `422` не возвращаются значения или имена неизвестных полей тела: для `extra_forbidden` последний элемент `loc` (пришедшее от клиента имя ключа) отбрасывается.
- Защита демо: демо-workspace исключён из личных списков; любой `/spaces/{DEMO_ID}/...` для владельца даёт `403 demo_workspace_read_only` (чужой владелец — `404`), короткий `DELETE /sources/{id}` для демо-источника — тот же `403`; демо-данные доступны только через read-only `/demo/*`, строго по `workspace_id = DEMO_WORKSPACE_ID`. Ссылка на источник B из A (`/spaces/A/sources/{sourceB}`) даёт `403 source_not_in_workspace`; неизвестный/чужой — `404 source_not_found`.

## 2. Карта потока данных

```text
SCOUT_OWNER_ID (settings) ──► owner_id сервером; тело с owner_id → 422, X-Owner-Id игнорируется
                                │
HTTP /api/v1/spaces...          ▼
  middleware: request_id + лимит тела 2 МБ + route-template лог
        │
        ├── POST /spaces ──► workspace (uuid4) + два личных шаблона
        ├── PUT/PATCH/DELETE ──► личный SQL: owner_id + id<>DEMO_ID + template<>'demo'
        │                         demo → 403 demo_workspace_read_only
        │
        ├── POST /spaces/{id}/sources/import-text
        │      │ lock workspace FOR UPDATE
        │      │ normalize NFC/LF → content_hash
        │      │ INSERT contents ... ON CONFLICT (workspace_id, content_hash) DO NOTHING
        │      │ SELECT normalized_text и сверить равенство
        │      │ INSERT source (uuid4) → version revision 1 → set current_version_id
        │      ▼
        │   contents (PK workspace_id, content_hash) ◄── source_versions (immutable)
        │      ▲                                             ▲
        │      │ composite FK same workspace                 │ UNIQUE(source_id, revision)
        │      └────────────── sources (owner=workspace, current_version composite FK)
        │
        ├── POST .../versions ──► lock workspace → source FOR UPDATE
        │      re-check deleted/archived; conflict only on uq_source_versions_source_revision → 409 revision_conflict
        │
        ├── DELETE .../sources/{id} или /sources/{id}
        │      lock workspace → source; tombstone minimal fields + current_version_id=NULL
        │      SET LOCAL flags → delete versions (trigger checks tombstoned personal source)
        │      lock candidate contents sorted → verify NOT EXISTS refs → delete unreferenced
        │
        ├── GET .../dedup ──► sources JOIN source_versions ON current_version_id
        │      active (deleted/archived null, excluded false) + workspace/owner/demo filter
        │      aggregates full selection; groups (kind, content_hash) ordered + paginated
        │      preview 50 IDs + truncated; /dedup/groups/{hash}/sources for the rest
        │
        └── /demo/*, /ask, /meta
               └── audit_demo_state: workspace + 44 contents + 40 sources + 45 versions
                     + pointers + provenance + golden digest sha256:26c8a3…433a8
```

## 3. Реальные файлы, символы и доказательства

| Область | Файл и символ (строка) | Что смотреть |
|---|---|---|
| Схема | `src/scout/models.py`: `Workspace` (30), `Content` (50), `Source` (70), `SourceVersion` (126) | составные FK, натуральный PK `contents`, два CHECK шаблона demo, частичный unique slug, `uq_source_versions_source_revision` |
| Миграция | `alembic/versions/0003_s02_workspaces_versions.py`: `_create_triggers` (210), `upgrade` (354), `downgrade` (519) | валидация legacy, сохранение ID/ревизий/provenance, откат, отказ downgrade при личном workspace, восстановление `0002` |
| Триггеры | `src/scout/models.py`, `0003_s02_workspaces_versions.py` | `contents_immutable`, `source_versions_immutable`, GUC-флаги, проверка tombstone/демо/ссылок |
| Демо-аудит/seed | `src/scout/demo_state.py`: `load_demo_documents` (33), `audit_demo_state` (92); `src/scout/seed.py`: `seed_database` (160), `check_database` (223) | полный аудит четырёх таблиц, golden digest, advisory lock, идемпотентность |
| Сервис | `src/scout/workspaces_service.py`: `_require_personal_workspace` (141), `_lock_source_in_workspace` (170), `_upsert_content` (190), `_postgres_constraint_name` (224), `import_text_source` (311), `append_source_version` (364), `_purge_source` (556), `get_dedup` (711), `get_dedup_group_sources` (817) | доступ/блокировки, `ON CONFLICT DO NOTHING`+сверка, маппинг только точного ограничения, порядок очистки, dedup current-only и пагинация |
| API/лимиты | `src/scout/api/spaces_routes.py`; `src/scout/api/schemas.py`; `src/scout/api/middleware.py`: `ScoutRequestMiddleware` (20); `src/scout/limits.py` | `extra="forbid"`, лимиты, `413` без эха, статические `422`, `403`/`404`/`409`, `Z`-время |
| Тесты S02 | `tests/test_s02_workspaces.py`, `tests/test_s02_sources.py`, `tests/test_s02_concurrency.py`, `tests/s02_support.py` | изоляция, демо-защита, FK, импорт/версии/архив/удаление, dedup, гонки, триггеры с флагами, лимиты |
| Адаптированные S01 | `tests/test_seed_db.py`, `tests/test_readiness.py`, `tests/test_api_demo.py`, `tests/support.py` | коррупция четырёх таблиц, миграция/откат/downgrade, демо-ответы, `/meta` в обоих режимах |
| Приёмка | `scripts/acceptance_local.py`, `scripts/acceptance_container.py` | временная БД, 12 локальных проверок; изолированный Compose-проект и том, 8 контейнерных проверок |
| Доказательства | `reviews/S02/evidence/` | `summary.json`, `pytest.txt/.xml` (160), `quality-gates.txt`, `seed-runs.json`, `migration.json`, `container-acceptance.json`, логи без контента |

## 4. Воспроизводимый пример и негативный сценарий

### 4.1. Ссылка на источник B из A отклоняется

Подними API на локальной БД (`uv run alembic upgrade head`, `uv run python -m scout.seed`, `uv run uvicorn scout.api.main:app --host 127.0.0.1 --port 8087 --no-access-log`) или прогони тест:

```powershell
uv run pytest tests/test_s02_workspaces.py -k "cross_workspace_source_reference_rejected or db_constraints_reject_cross_workspace" -q
```

Вручную через API:

```powershell
$base = "http://127.0.0.1:8087/api/v1"
$a = curl.exe -s -X POST "$base/spaces" -H "Content-Type: application/json" -d '{"title":"Space A","template":"career_intelligence"}' | ConvertFrom-Json
$b = curl.exe -s -X POST "$base/spaces" -H "Content-Type: application/json" -d '{"title":"Space B","template":"custom"}' | ConvertFrom-Json
$srcB = curl.exe -s -X POST "$base/spaces/$($b.id)/sources/import-text" -H "Content-Type: application/json" -d '{"kind":"vacancy","title":"Vacancy B","content":"Synthetic vacancy B."}' | ConvertFrom-Json
curl.exe -s -i "$base/spaces/$($a.id)/sources/$($srcB.id)"
```

Ожидаемо: `HTTP/1.1 403 Forbidden`, JSON `{code: "source_not_in_workspace", ..., retryable: false, request_id: ...}`; источник B в списке/дедупе A не появляется, его версия и содержимое не меняются. Дополнительно: запрос `/spaces/270e6512-9585-5ca6-8403-da3ff8cf5ef9` или `/sources/{демо_id}` с DELETE даёт `403 demo_workspace_read_only`, а тело с `owner_id` — `422 validation_error` без эха значения. На уровне БД те же связи режутся составными FK (`fk_sources_current_version_same_source`, `fk_sources_workspace_owner`, `fk_source_versions_content_same_workspace`, `fk_source_versions_source_same_workspace`).

### 4.2. Повторный импорт точной копии и конкурентные импорты

```powershell
uv run pytest tests/test_s02_concurrency.py -k "concurrent_exact_copy_imports_use_one_content_row or direct_unique_constraint" -q
uv run pytest tests/test_s02_sources.py -k "dedup_current_versions_only" -q
```

Что наблюдать: шесть параллельных `POST .../sources/import-text` с одним и тем же нормализованным текстом возвращают шесть разных `source.id`/`version.id`, но один `content_hash`; в БД `contents` для workspace ровно 1 строка, `sources` — 6; dedup показывает `active_sources=6`, `active_versions=6`, `unique_allowed_vacancy_contents=1`, одну группу дублей с 6 ID и `source_ids_truncated=false`. Прямая попытка вставить вторую строку `contents` с тем же `(workspace_id, content_hash)` падает на `pk_contents`.

В контрольной истории A/B/C/A_copy: `unique_allowed_vacancy_contents=3`, группа `(vacancy, hash(A))` содержит A и A_copy; повторный импорт A не увеличивает счётчик; новая редакция A с другим текстом убирает A из старой группы, оставляя там A_copy. Причина в двух уровнях: `INSERT ... ON CONFLICT (workspace_id, content_hash) DO NOTHING` требует уникального ограничения как цели конфликта, а натуральный PK гарантирует, что даже при гонке двух транзакций в таблице не появится две строки одного текста. Workspace-блокировка сериализует импорты одного пространства, но именно уникальное ограничение остаётся окончательной защитой данных.

### 4.3. Воспроизводимый негатив триггеров

```powershell
uv run pytest tests/test_s02_concurrency.py -k "trigger_delete_guards_with_flags_set or revision_conflict_mapping" -q
```

Тест выставляет `scout.allow_version_delete='on'`/`scout.allow_content_delete='on'` вручную в SQL и пытается удалить историческую версию активного личного источника, демо-версию, связанное личное содержимое и неиспользуемое демо-содержимое: все попытки отклоняются триггерами (тексты ошибок `source_versions can only be deleted by personal source cleanup`, `referenced contents cannot be deleted`, `demo contents cannot be deleted`). Триггер с точным именем `uq_source_versions_source_revision` даёт `409 revision_conflict` с `retryable: true`; чужое имя ограничения — generic `500 internal_error` без утечки текста.

### 4.4. Полная приёмка

```powershell
uv run python scripts/acceptance_local.py --evidence-dir reviews/S02/evidence
uv run python scripts/acceptance_container.py --evidence-dir reviews/S02/evidence
```

Локальная приёмка создаёт временную БД `scout_acceptance_<hex>`, не трогает основную и прогоняет 12 проверок. Контейнерная — отдельный Compose-проект `scout_s02_acceptance_<suffix>` на портах 8097/55532 с временным томом и очисткой `down -v` только своего проекта; 8 проверок включают миграцию до `0003`, seed дважды с golden digest, демо и live режимы, задержанный источник 2 с и перезапуск с сохранённым томом.

## 5. Архитектурный компромисс

**Выбранная модель:** натуральный PK `contents (workspace_id, content_hash)` + общие ссылки из `source_versions`; серверный локальный владелец `SCOUT_OWNER_ID` без клиентской аутентификации; минимальный tombstone вместо хранения истории удалённого источника.

- **Что выиграли:** точные копии не размножают содержимое и не увеличивают дедуп-прокси; уникальность текста гарантирована БД, а не только кодом; неизменяемость версий и контролируемая очистка проверяются триггерами; удаление сразу стирает чувствительные поля и освобождает неиспользуемый текст; личные данные изолированы от синтетического демо-корпуса на уровне SQL и ограничений.
- **Чем платим:** натуральный ключ и общие `contents` означают, что будущие layout/page-map/чанки (S03/S04) должны привязываться к версии, а не к одной строке текста; серверный один владелец — не настоящая многопользовательская авторизация, API обязан оставаться на loopback до появления аутентификации; tombstone не хранит заголовок/URI, поэтому история «что именно было удалено» доступна только как факт потери и ID, а сохранённые отчёты S07–S09 должны сами аннотировать цитаты; составные FK и строгий порядок блокировок усложняют запросы и требуют дисциплины при добавлении новых таблиц и хуков очистки.
- **Альтернатива:** суррогатный `content_id` + обычный уникальный индекс `(workspace_id, content_hash)` и soft-delete содержимого/историй. Проще для будущих ссылок и истории, но больше риск обойти уникальность, оставить чувствительные данные в удалённых строках и получить orphan-содержимое при гонках; пришлось бы вводить отдельный механизм дедупликации и очистки. Осознанно выбираем естественный ключ и минимизацию данных, фиксируя будущие требования к S03+ в решениях D-033 и заметках для S03/S04/S07–S09.

## 6. Пять вопросов для интервью

1. Почему `contents` имеет первичный ключ `(workspace_id, content_hash)`, а не отдельный `content_id` с неуникальным индексом? Что именно ломается в конкурентном импорте, если убрать это ограничение и оставить только `SELECT`, затем `INSERT`?
2. Зачем `sources.current_version_id` защищён составным FK на `(workspace_id, source_id, id)`, и почему при удалении источника указатель обнуляется **до** удаления версий? Какую ошибку поймает тест, если этого не сделать?
3. Чем отличается `403 source_not_in_workspace` от `404 source_not_found` и `403 demo_workspace_read_only`? Почему для владельца демо-workspace важен именно `403`, а для чужого владельца — `404`?
4. Почему dedup считает только `current_version_id`-версии активных неархивных и неисключённых источников? Что произойдёт со счётчиком `unique_allowed_vacancy_contents`, если после новой редакции A старая версия останется в истории?
5. Зачем нужны триггеры с `SET LOCAL`-флагами, если приложение и так удаляет через `_purge_source`? Какие атаки/ошибки они ловят и почему одних составных FK недостаточно?

## 7. Вопрос «что изменится, если…»

Что изменится, если в `_upsert_content` заменить `INSERT ... ON CONFLICT (workspace_id, content_hash) DO NOTHING` на `DO UPDATE SET normalized_text = excluded.normalized_text`, а в `append_source_version` убрать `FOR UPDATE` на workspace/source? Какие из 160 тестов упадут первыми, что произойдёт с триггером неизменяемости содержимого, с конкурентными импортами и с гонкой append/delete? (Ответ не приводится — разобрать на walkthrough и проверить экспериментом в отдельной временной БД/ветке.)

## 8. Несолёное упражнение для Егора: два конкурентных импорта и роль уникального ограничения

**Цель.** Самостоятельно воспроизвести два конкурентных импорта одинакового текста в одно личное пространство, замерить состояние БД и своими словами объяснить, какую роль играет уникальное ограничение `contents` и зачем нужен `ON CONFLICT DO NOTHING`.

**Дано.** Маршрут `POST /api/v1/spaces/{space_id}/sources/import-text`, сервис `import_text_source` / `_upsert_content` в `src/scout/workspaces_service.py`, модель `Content` и `source_versions` в `src/scout/models.py`, тесты `tests/test_s02_concurrency.py`. Готового решения в пакете нет — не копируй существующий тест как ответ, напиши свой сценарий/скрипт и объяснение.

**Шаги (сделай сам, отдельной веткой/скриптом, не ломая 160 тестов):**

1. До запуска запиши прогноз: сколько будет строк в `contents`, `sources`, `source_versions`, какие будут `source_id`/`version_id`/`content_hash`, что вернёт dedup (`unique_allowed_vacancy_contents`, `duplicate_groups`) после двух одновременных импортов одного и того же текста (и чем отличается от двух последовательных импортов).
2. Создай новое пространство и запусти два импорта одного текста одновременно: через `asyncio.gather` с двумя HTTP-запросами к реальному Uvicorn (или отдельными async-сессиями SQLAlchemy к БД), фиксируя оба ответа. Проверь, что оба ответа `201`, ID источников/версий различны, `content_hash` совпадает, а в БД ровно 1 строка `contents` и 2 строки `sources`/`source_versions`. Повтори для 5–6 параллельных импортов и убедись, что счётчик уникального текста не растёт.
3. Посмотри в БД ограничения: `\d contents` (или запрос к `pg_constraint`) — первичный ключ `(workspace_id, content_hash)`; `\d source_versions` — `uq_source_versions_source_revision`. Объясни, почему `INSERT ... ON CONFLICT (workspace_id, content_hash)` без такого уникального ограничения невозможен/не работает как цель конфликта, и почему `SELECT` + отдельный `INSERT` без него допускает дубли при READ COMMITTED.
4. В отдельной временной тестовой БД (не в `scout`/`scout_test` других тестов) или на временной копии таблицы/ветке воспроизведи поломку: убери уникальность `(workspace_id, content_hash)` (например, в изолированной схеме/копии) и повтори два конкурентных импорта или две прямые вставки — зафиксируй, что появились две строки содержимого/дубликат ревизии или что `ON CONFLICT` перестал находить цель. Опиши, как это отразилось бы на `unique_allowed_vacancy_contents` и почему одного кода приложения недостаточно.
5. Дополнительно разбери второй уровень: зачем нужен `uq_source_versions_source_revision` и почему только его нарушение превращается в `409 revision_conflict`, а чужое `IntegrityError` — в `500`. Сформулируй вывод в 5–7 предложениях своими словами: роль блокировки workspace, роль натурального PK/уникального ограничения, роль `ON CONFLICT DO NOTHING` + проверочного чтения.

**Критерии готовности упражнения (проверяет Егор/Codex вместе с Егором):** есть прогноз до измерений; есть собственный скрипт/замеры для двух и более конкурентных импортов и проверка состояния БД (1 `contents`, N `sources`, dedup не растёт); есть объяснение роли уникального ограничения и экспериментальная демонстрация поломки без него; объяснение не подменяет конкурентность блокировкой и не путает PK `contents` с `uq_source_versions_source_revision`; упражнение не ломает 160 тестов S02.

## 9. Ревью, исправления и доказательства

- Дизайн-ревью S02 (Codex CLI `gpt-6.3-astra`, read-only): `reviews/S02/design-review.md` — FAIL, 7 HIGH + 6 MEDIUM → план rev 2 и D-026…D-036; `reviews/S02/design-recheck-review.md` — FAIL, 1 HIGH + 2 MEDIUM + 3 LOW рекомендации → план rev 3 и D-037…D-039; `reviews/S02/design-recheck-02-review.md` — **PASS**, без блокеров; три LOW-рекомендации внесены в план/решения (D-033, D-039).
- Independent implementation-ревью: `reviews/S02/implementation-review.md` — FAIL (1 HIGH + 3 MEDIUM + 2 LOW): короткий DELETE читал Source до блокировки и мог оставить приватный `source_uri`/сменить `deleted_at`; вложенная блокировка источника шла по одному ID до проверки владельца/пространства; dedup читал агрегаты/группы/ID из разных READ COMMITTED снимков; purge грузил полный текст и удалял по одному хешу; demo не всегда давал 403 при нестандартном `SCOUT_OWNER_ID`; offset не был ограничен bigint. Исправления в D-040: ключи-скаляры + `populate_existing` после lock и детерминированные гонки PATCH/DELETE и DELETE/DELETE; lock источника с workspace/owner и проверка 403/404 без блокировки чужой строки; READ ONLY REPEATABLE READ снимок для обоих dedup-endpoint и тест с паузой между запросами; блокировка только `content_hash` и пакетное удаление `NOT EXISTS`; фиксированный demo ID проверяется до владельца; `MAX_QUERY_OFFSET` на все offset.
- Fix recheck-01: `reviews/S02/recheck-01-review.md` — verdict ship (critical 0, high 0), F1–F6 подтверждены исправленными; новые F7 MEDIUM (список/карточка источника читались в разных снимках при конкурентном DELETE), F8 MEDIUM (`IN` с тысячами параметров при purge большой истории), F9 LOW (имя неизвестного поля возвращалось в `details.loc`). Исправления в D-041: `list_workspaces`/`list_sources`/`get_source_detail` в согласованном READ ONLY REPEATABLE READ снимке с pause-тестами; purge через `= ANY(text[])` и один пакетный `NOT EXISTS`, тест на 33 000 версий; `extra_forbidden` отбрасывает последний элемент `loc`, sentinel-тесты на имя приватного ключа.
- Fix recheck-02: `reviews/S02/recheck-02-review.md` — verdict ship (critical 0, high 0), F7–F9 подтверждены исправленными; новые F10 MEDIUM (нет индекса `(workspace_id, content_hash)` для проверки ссылок триггером, тест 33 000 версий шёл 101 с), F11 MEDIUM (`http.disconnect` во время чтения тела мог передать накопленный валидный JSON в приложение и выполнить мутацию), F12 LOW (список демо-документов и аудит читались из разных снимков при конкурентном первом seed). Исправления в D-042: индекс `ix_source_versions_workspace_content` в модели и нерелизной миграции `0003` (финальный набор 160 тестов — 60.84 с); middleware при `http.disconnect` не вызывает приложение и пишет статус 499, ASGI-тест проверяет отсутствие записи; `consistent_read_transaction` вынесена в `scout.db` и охватывает `/demo/corpus`, `/meta`, `/ask`, тест с паузой и параллельным первым seed.
- Fix recheck-03: `reviews/S02/recheck-03-review.md` — verdict ship (critical 0, high 0), F10–F12 подтверждены исправленными; новые F13 MEDIUM (миграция читала `demo_documents` без блокировки, параллельный S01 seed мог закоммитить корпус после чтения и потерять его при drop), F14 MEDIUM (четыре fallback-запроса доступа не содержали `owner_id` в SQL), F15 LOW (`seed --check` читал таблицы в разных READ COMMITTED снимках и мог дать ложный mismatch при первом параллельном seed). Исправления в D-043: `LOCK TABLE demo_documents IN ACCESS EXCLUSIVE MODE` первым шагом миграции + конкурентный тест с незакоммиченным писателем; `owner_id` в SQL всех проверок доступа с отдельной веткой фиксированного demo ID; `check_database` через `_check_database_session` в `consistent_read_transaction` + pause-тест с параллельным seed. Финальный коммит проверен `codex-review.mjs` — ship, critical 0/high 0, маркер `.local/opencode/review-<sha12>.md`, сырой отчёт `.local/opencode/codex-report-<sha12>.md`.
- Тестовые доказательства: `reviews/S02/evidence/pytest.txt`, `pytest.xml` — **160 тестов**, 0 ошибок/пропусков; `reviews/S02/evidence/quality-gates.txt` — `ruff check .`, `ruff format --check .`, `mypy` exit 0.
- Локальная приёмка: `reviews/S02/evidence/summary.json` — 12/12 проверок (`migration_upgrade_head_exit_zero`, `clean_start_ready_and_empty_corpus`, `two_seed_runs_same_corpus`, `demo_offline_without_keys`, `recorded_fixture_marked_and_citations_verified`, `live_mode_explicitly_unavailable`, `delayed_source_keeps_api_responsive`, `logs_content_free`, `negative_requests_have_envelopes_and_no_echo`, `compose_static_config_valid`, `compose_no_db_port_in_base_and_loopback_in_dev`, `processes_stopped_cleanly`), secret scan чистый, временная БД удалена.
- Контейнерная приёмка: `reviews/S02/evidence/container-acceptance.json` — 8/8 проверок на изолированном Compose-проекте (build/up, migrate completion, healthchecks, clean start, seed дважды с golden digest, demo fixture, задержанный источник 2 с, persisted-volume restart, live `503`/`409`, content-free логи), очистка только своего проекта/тома.
- Прочие артефакты: `migration.json`, `compose.json`, `seed-runs.json`, `demo-responses.json`, `delayed-source.json`, `live-mode.json`, `log-privacy.json`, логи Uvicorn без содержимого документов; контракт — `reviews/S02/plan.md`, решения — `docs/decisions.md` (D-026…D-039), журнал — `docs/progress.md`.

## 10. Старт разбора с Codex

Передай Codex путь к этому файлу и попроси провести разбор по правилам учебного пакета: сначала предсказание поведения, затем проход по коду от входа до результата (запрос → middleware/схема → сервис → блокировки/транзакция → таблицы/триггеры → ответ), воспроизведение одного негативного сценария (ссылка на B из A или триггер с флагом), разбор архитектурного компромисса, проверка самостоятельной практики упражнения тестом/скриптом; без подмены разбора пересказом документации):

**D:\projwcts\OpenScout\learning\S02\index.md**
