# S10 — Поставка и кейс. Учебный пакет

Статус обучения: `pending` (ждёт личной практики Егора: воспроизвести ошибку слабого retrieval, показать trace и защитить архитектурный выбор).

## Что входит в S10

S10 не добавляет новую продуктовую механику. Это финальная поставка: запуск с нуля, удаление данных, документация, метрики, демо, известные ограничения и учебный кейс. В коде появились три практических блока:

- `DELETE /api/v1/spaces/{space_id}` — удаление личного пространства целиком (источники, версии, контент, job'ы, chunks/embeddings/generations, question runs со всеми дочерними строками, career reports/evidence/overrides). Оригиналы файлов не удаляются синхронно: ключи попадают в `storage_cleanup`, а worker удаляет непрозрачные `originals/<32-hex>` после коммита. UI на `/` требует ввести название пространства ровно и показывает диалог до подтверждения.
- `python -m scout.backup` — операторский backup/restore/verify: `pg_dump --format=custom`, zip только `originals/*`, манифест `scout-backup-v1` с SHA-256, размерами, счётчиками таблиц и версией Alembic. Restore отказывается писать в непустую БД/папку, восстанавливает в чистую цель и сверяет counts и хэши.
- `s10_delivery` в локальной приёмке и `container_s10_delivery` в контейнерной: свежая пустая БД → первый отчёт через UI → экспорт/история → backup/restore → удаление workspace через UI → очистка файлов worker'ом. Рядом лежат `delivery-metrics.json`, `docs/metrics.md`, `docs/data-retention.md`, `CASE.md`.

## Теория: доставка, удаление и бэкапы

**Идемпотентность против удаления.** Повторный `DELETE /spaces/{id}` возвращает 404, а не 200: ресурса больше нет. Для source delete, наоборот, сохраняется tombstone и повторный вызов возвращает `already_deleted: true`. Разница намеренная: источник — часть истории отчётов/цитат, а пространство — контейнер, который удаляется целиком.

**Транзакция и файлы.** PostgreSQL-строки удаляются в одной транзакции под блокировкой workspace и source-строк. Файлы лежат вне web-root под непрозрачными именами и не участвуют в SQL-транзакции. Поэтому используется очередь `storage_cleanup`: транзакция коммитит только ключи к удалению, а worker удаляет файлы с retry/backoff. Если процесс упал после коммита, файл не станет «вечным сиротой» — запись останется в очереди. Триггеры (`allow_version_delete`, `allow_run_history_delete`, `allow_report_history_delete`, `allow_content_delete`) не дают случайно удалить историю обычным запросом.

**Бэкап — это снимок, а не удаление.** Бэкап, снятый до удаления workspace, по определению содержит старые данные. Политика retention должна это учитывать: удаление в живой БД не переписывает архивные копии; оператор ротирует и уничтожает их отдельно. В манифесте нет URL, паролей, путей и текста документов — только хэши, размеры, счётчики и версия схемы.

**Кэш — отдельный слой.** `embedding_cache` хранит только векторы и hash текста, без исходного текста. При удалении источника/пространства ссылки исчезают, а `cleanup_unreferenced_embedding_cache` убирает неиспользуемые записи. Поэтому кэш нельзя считать «скрытой копией» документа, но учитывать его в retention нужно.

## Карта пути данных и файлов

- `src/scout/workspaces_service.py` — `delete_workspace`, `_purge_source`, `_require_personal_workspace`.
- `src/scout/api/spaces_routes.py` — `DELETE /spaces/{space_id}`; схема ответа `WorkspaceDeleteOut` в `src/scout/api/schemas.py`.
- `src/scout/backup.py` — `create_backup`, `verify_backup`, `restore_backup`, `main`; CLI-команды `backup`, `restore`, `verify`.
- `web/src/pages/SpacesPage.tsx` — `DeleteWorkspaceDialog` и кнопка удаления; `web/src/api/client.ts` — `deleteSpace`.
- `scripts/acceptance_local.py` — `_run_s10_delivery`; `scripts/s10_delivery_trial.mjs` — браузерный путь первого отчёта и удаления; `scripts/acceptance_container.py` — `container_s10_delivery`.
- `docs/data-retention.md`, `docs/metrics.md`, `CASE.md` — политика, метрики и кейс.

## Слабый retrieval: воспроизвести и показать trace

В фиксированном датасете S08 есть held-out вопрос `q-036`: «Для какой вакансии требуется редактирование английских текстов и Markdown, а для какой — TypeScript и Playwright?» (точный текст — в `src/scout/evaluation/data/eval_dataset.v1.json`). У вопроса два эталонных спана; на замере S10:

- vector: Recall@5 = 0.0, MRR = 0.1 (оба спана не попали в топ-5);
- lexical: Recall@5 = 0.5, MRR ≈ 0.333 (найден один спан);
- hybrid: Recall@5 = 0.5, MRR = 0.25 (тот же один спан, но с другой позицией).

Это хороший пример «слабого retrieval»: лексический поиск цепляет точные слова, векторный промахивается по длинному смешанному запросу, а fusion не гарантирует, что оба требования найдутся в топ-5. Воспроизведение:

```powershell
python -m scout.evaluation prepare
python -m scout.evaluation run --output-dir reviews/S10/evidence/eval --answer-model demo
# смотрим q-036 в evaluation-run.json и соответствующие retrieval_completed в traces.jsonl
```

В `traces.jsonl` для `q-036` три события `retrieval_completed` (vector/lexical/hybrid): видны `strategy`, `counts.reference_spans_hit_at_5`, `returned_count`, `duration_ms`, id найденных chunk/source/version, но нет текста вопроса, цитат и ключей. Это компромисс: trace достаточно для диагностики ранжирования, но не утекает приватный текст. Для ручной проверки ui/API можно открыть `/search/compare` на своём workspace с тем же запросом и сравнить `strategies.vector/lexical/hybrid` и `diagnostics` (lexical/fusion/reranking/counts).

## Негативный сценарий

1. Запустить `/api/v1/spaces/{id}/runs` для удалённого пространства → `404 workspace_not_found`; попытка удалить demo → `403 demo_workspace_read_only`.
2. Снять backup, удалить workspace через UI, запустить worker cleanup → записи `workspaces/sources/source_versions/question_runs/career_reports` и `storage_cleanup` равны 0, `originals/*` пуст. При этом старый backup всё ещё содержит данные — это ожидаемое свойство снимка.
3. Испортить один байт в `database.dump` или `storage.zip` → `python -m scout.backup verify` падает с hash mismatch до любой записи в target.
4. Запустить restore в непустую БД или непустую папку storage → отказ до `pg_restore`.

## Архитектурный компромисс

Монолит FastAPI + Postgres + отдельный worker проще для локального продукта: одна БД, точные JOIN'ы доказательств, одна транзакция удаления, никаких внешних очередей и сервисов. Цена — файлы и БД не атомарны, поэтому нужна очередь `storage_cleanup`; а бэкап требует внешнего оператора и дисциплины retention. Альтернатива (объектное хранилище с версионированием и каскадным удалением) усложнила бы локальный запуск и добавила бы сетевую зависимость.

## Что изменится, если…

…вынести файлы в S3/MinIO с lifecycle-политикой: `storage_cleanup` можно заменить/дополнить нативным удалением объектов, но появятся credentials, сеть и отдельный сервис; транзакционная семантика «БД удалилась — файл удалится» всё равно останется асинхронной, а backup придётся согласовывать с версионированием бакета.

## Несложное упражнение (без решения)

Запустите `python -m scout.evaluation run --answer-model demo` на чистой БД, найдите `q-036` в `traces.jsonl` и в `evaluation-run.json`. Объясните, почему vector может иметь более высокий общий MRR (0.947778), но на `q-036` проигрывать lexical/hybrid; затем предложите один безопасный способ поднять Recall@5 на смешанных запросах (без изменения датасета и без подгонки под held-out) и проверьте его на dev-сплите. После этого защитите выбор: почему в Scout пока нет ANN-индекса и при каком размере корпуса он понадобится.

## Пять вопросов для интервью

1. Почему удаление workspace выполняется в одной транзакции БД, а удаление файлов — через очередь?
2. Какие GUC-флаги и триггеры защищают историю запусков/отчётов и почему их нельзя включать в обычном запросе?
3. Чем backup-манифест отличается от дампа БД и почему в нём нет URL/паролей/путей?
4. Как `verify`/`restore` защищаются от path traversal и подмены архива?
5. Как бы вы объяснили разницу между Recall@5, MRR и семантической подтверждённостью claim на примере `q-036`?

## Ссылки

- План S10: `reviews/S10/plan.md` (D-142–D-145).
- Политика: `docs/data-retention.md`; метрики: `docs/metrics.md`; кейс: `CASE.md`.
- Доказательства: `reviews/S10/evidence/` (`s10-delivery.json`, `delivery-metrics.json`, `backup-manifest.json`, `delivery-ui/`).
- Предыдущий модуль: `learning/S09/index.md`.
