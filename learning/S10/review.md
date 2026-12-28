# S10 — конспект для проверки

Статус: `pending` до личной практики Егора (воспроизвести слабый retrieval, показать trace и защитить архитектурный выбор).

## Что нужно уметь

- Объяснить путь удаления workspace: блокировка, purge источников, удаление runs/reports, `storage_cleanup`, worker и почему файлы удаляются асинхронно.
- Отличить `404 workspace_not_found` после удаления от `403 demo_workspace_read_only` и от tombstone источника.
- Объяснить состав backup-манифеста, проверку хэшей и почему restore требует пустых БД/storage.
- Назвать измеренные метрики S08/S10 и честные ограничения: synthetic, reference model, semantic entailment `not_evaluated`, live только loopback.
- Воспроизвести `q-036` или другой слабый retrieval через `evaluation run`, найти `retrieval_completed` в `traces.jsonl` и объяснить разницу стратегий.

## Несделанная практика

Практика с Егором: воспроизвести ошибку слабого retrieval, показать trace и защитить архитектурный выбор (монолит + Postgres + worker, кэш, backup/restore, границы live/публичности). После прохождения отметить learning status для S10 как выполненный.

## Вопросы для самопроверки

1. Что произойдёт с файлом оригинала после `DELETE /api/v1/spaces/{id}`, если worker временно остановлен?
2. Почему backup, снятый до удаления, всё ещё содержит данные и что с этим делать оператору?
3. Чем `verify` отличается от `restore` и что проверяется до вызова `pg_restore`?
4. Почему `q-036` может иметь низкий Recall@5 у vector при высоком общем MRR, и что видно в trace?
5. Какие ограничения остаются у локального однопользовательского Scout перед публичным многопользовательским запуском? (semantic entailment, live provider, auth, deployment)

## Файлы для проверки

- `reviews/S10/plan.md`, `docs/data-retention.md`, `docs/metrics.md`, `CASE.md`.
- `reviews/S10/evidence/s10-delivery.json`, `delivery-metrics.json`, `backup-manifest.json`, `delivery-ui/`.
- `learning/S10/index.md`.
