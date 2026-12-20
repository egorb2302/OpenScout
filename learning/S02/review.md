# S02 · Review — выводы по ревью и статус обучения

- **Инженерный статус S02:** implementation и доказательства готовы (158 тестов, 12/12 локальных проверок, 8/8 контейнерных проверок); дизайн-контракт — `reviews/S02/design-recheck-02-review.md` (PASS); independent implementation-ревью — `reviews/S02/implementation-review.md` (FAIL, D-040); recheck-01 — `reviews/S02/recheck-01-review.md` (ship, D-041); recheck-02 — `reviews/S02/recheck-02-review.md` (ship, D-042); финальный recheck-03 — `reviews/S02/recheck-03-review.md`; финальный статус и ревизия в `docs/progress.md`.
- **Статус обучения:** `pending` → `walkthrough` → `practice` → `understood`. Сейчас `pending`. Последний статус ставит только Егор; таблица ниже заполняется по мере разбора и практики, инженерные исправления не меняют статус обучения автоматически.
- **Ревизия кода:** коммит S02 в `docs/progress.md` и `git log` (база `8a8fedc`).
- **Основной учебный файл:** `learning/S02/index.md`.

## 1. Что показали независимые ревью

Все ревью выполнены Codex CLI с моделью `gpt-6.3-astra` в read-only режиме; каждое начиналось с пустого контекста, запросы и отчёты сохранены в `reviews/S02/`.

| Этап | Отчёт | Вердикт и суть | Что исправлено |
|---|---|---|---|
| Дизайн-ревью S02 | `reviews/S02/design-review.md` | FAIL: 7 HIGH + 6 MEDIUM | План rev 2: составной FK `current_version_id` на ту же версию/источник/пространство; защита демо-workspace (403 `demo_workspace_read_only`, исключение из личных SQL); протокол блокировок workspace → source → contents и controlled delete-триггеры; dedup только по опубликованным текущим версиям с пагинацией; `ON CONFLICT DO NOTHING` + проверочное чтение; временный `/import-text` и резерв `POST /spaces/{id}/sources` за S03; полный четырёхтабличный аудит демо-состояния; минимизированный tombstone и политика хранения; лимиты тела/полей и безопасная изолированная контейнерная приёмка (D-026…D-036) |
| Дизайн-recheck S02 | `reviews/S02/design-recheck-review.md` | FAIL: 1 HIGH + 2 MEDIUM + 3 LOW рекомендации | Двусторонний CHECK `DEMO_WORKSPACE_ID` ↔ `template='demo'` плюс жёсткое исключение по фиксированному ID в личных SQL; триггеры удаления проверяют tombstoned-источник, `current_version_id IS NULL`, личный не-демо workspace и отсутствие ссылок; `/dedup` ограничен `groups_limit/offset`, preview 50 ID с `source_ids_truncated`, отдельный endpoint групп; `/meta` 200 в обоих режимах; `versions_offset`; выровнены поля tombstone (D-037…D-039) |
| Дизайн-recheck-02 S02 | `reviews/S02/design-recheck-02-review.md` | **PASS**, без блокеров | Три LOW-рекомендации внесены в план/решения (время удаления tombstone, детерминированный порядок групп, негативные тесты триггеров на исторических/неиспользуемых строках); material findings закрыты |
| Implementation S02 | `reviews/S02/implementation-review.md` | FAIL: 1 HIGH + 3 MEDIUM + 2 LOW | Короткий DELETE читает только ключи до блокировки workspace, затем перечитывает Source под `FOR UPDATE` с `populate_existing`; lock источника ограничен workspace/owner, 403/404 без блокировки чужих строк; dedup читает единый READ ONLY REPEATABLE READ снимок; purge блокирует только `content_hash` и удаляет неиспользуемое пакетно через `NOT EXISTS`; demo 403 независимо от `SCOUT_OWNER_ID`; `MAX_QUERY_OFFSET` на все offset (D-040); добавлены детерминированные тесты гонок и снимков |
| Fix recheck-01 | `reviews/S02/recheck-01-review.md` | ship: critical 0, high 0; F1–F6 закрыты; новые F7 MEDIUM (несогласованный снимок списка/карточки при конкурентном DELETE), F8 MEDIUM (`IN`-лимит параметров при purge большой истории), F9 LOW (имя неизвестного поля в `details.loc`) | GET списка/карточки/workspaces переведены на `_consistent_read_transaction` с пауза-тестами; purge использует `= ANY(text[])` и пакетный `NOT EXISTS`, тест на 33 000 версий; `extra_forbidden` скрывает имя ключа, sentinel-тесты (D-041) |
| Fix recheck-02 | `reviews/S02/recheck-02-review.md` | ship: critical 0, high 0; F7–F9 закрыты; новые F10 MEDIUM (нет индекса под trigger reference check, тест 33 000 версий шёл 101 с), F11 MEDIUM (`http.disconnect` мог выполнить мутацию с накопленным валидным JSON), F12 LOW (демо-список и аудит в разных снимках при первом seed) | Индекс `ix_source_versions_workspace_content` в модели и нерелизной `0003`, тест 33 000 версий и набор ускорились до 58.72 с; middleware прекращает обработку при `http.disconnect` (статус 499, без вызова приложения) + ASGI-тест без записи; `consistent_read_transaction` в `scout.db` для `/demo/corpus`, `/meta`, `/ask` + pause-тест с параллельным seed (D-042) |
| Fix recheck-03 | `reviews/S02/recheck-03-review.md` | статус в `docs/progress.md` | — |

## 2. Ключевые инженерные выводы (что важно понимать, а не заучивать)

1. **Изоляция — это серверный владелец плюс ограничения БД.** `owner_id` приходит только из `SCOUT_OWNER_ID`, тело с `owner_id` отклоняется `extra="forbid"`, заголовок владельца игнорируется. Составные FK запрещают источник с чужим владельцем, версию с источником/содержимым из другого пространства и `current_version_id`, указывающий на версию другого источника или пространства. Одного фильтра в коде приложения мало.
2. **Демо-пространство — системное read-only.** Оно исключено из личных списков и недоступно через `/spaces/{demo}` (`403 demo_workspace_read_only` для владельца, `404` для чужого); демо-данные читаются только через `/demo/*` по фиксированному `DEMO_WORKSPACE_ID`. Защита не должна зависеть от изменяемого поля `template`: поэтому есть двусторонний CHECK и дополнительное исключение по ID в SQL, проверяемое тестом с намеренно снятым CHECK.
3. **Естественный ключ содержимого — и дедупликация, и защита от гонок.** `PRIMARY KEY (workspace_id, content_hash)` позволяет разным источникам/версиям (A и A_copy) ссылаться на одну строку `contents`, поэтому повторный импорт не увеличивает уникальное число текстов. `INSERT ... ON CONFLICT DO NOTHING` + чтение и сверка `normalized_text` не трогают строку (в отличие от `DO UPDATE`, который упал бы на триггере неизменяемости) и сходятся при конкурентных импортах.
4. **Неизменяемость и очистка контролируются БД.** UPDATE `contents`/`source_versions` запрещён всегда; DELETE версий возможен только с `SET LOCAL`-флагами и совпадающим `cleanup_source_id` при уже tombstoned личном не-демо источнике; DELETE содержимого — только при отсутствии ссылок в личном не-демо workspace. Флаги, выставленные вручную, не обходят проверку состояния в том же триггере — это проверено негативными тестами.
5. **READ COMMITTED требует явных блокировок и перепроверки.** Порядок workspace → source → отсортированные `contents` фиксирован для всех мутаций. Конкурентные append сериализуются и получают разные ревизии; только нарушение именно `uq_source_versions_source_revision` превращается в `409 revision_conflict`, остальные `IntegrityError` — в `500`. Гонки append/delete, append/archive, delete/delete общих копий и import/delete заканчиваются согласованным состоянием без orphan-содержимого и без публикации в удалённый/архивный источник.
6. **Dedup — только опубликованные текущие версии и полная выборка.** JOIN идёт по `current_version_id`, активные фильтры исключают deleted/archived/excluded, группы строятся по `(kind, content_hash)` с детерминированным порядком и пагинацией, счётчики считаются по всей выборке, preview ограничен 50 ID и отдельным endpoint для остальных. Старые ревизии не учитываются; `unique_allowed_vacancy_contents` — прокси S02, а не статистический N из S07.
7. **Удаление минимизирует данные, а не только скрывает строку.** Tombstone хранит лишь непрозрачные поля (`id`, `workspace_id`, `owner_id`, `kind`, `deleted_at`, `excluded=true`, timestamps); заголовок, URI, slug, указатель и весь текст/версии стёрты сразу; содержимое удаляется после исчезновения последней ссылки. Будущие файлы/векторы/чанки и снимки отчётов S03+ должны иметь свои хуки очистки и инвалидацию цитат.
8. **Границы MVP честные.** `SCOUT_OWNER_ID` и loopback — доверенная локальная модель, не публичная аутентификация; `/import-text` — временный синхронный маршрут S02, а `POST /spaces/{id}/sources` с `job_id` и идемпотентностью остаётся на S03. В логах только шаблон маршрута/метод/статус/длительность/режим и серверный `X-Request-ID`; ошибки валидации не эхом возвращают вход, тело >2 МБ даёт `413` без разбора JSON.

## 3. Что было непроверенным и как это закрыто

- Локальный путь (Windows, Python 3.14.7, PostgreSQL 18.6, реальный однопроцессный Uvicorn) проверен тестами (158) и локальной приёмкой (12/12) с временной БД и очисткой секретов; контейнерный путь (Linux, закреплённые `python:3.13-slim-bookworm` и `pgvector/pgvector:1.0.0-pg17`) проверен изолированным Compose-проектом (8/8), включая миграцию `0003`, два seed-запуска с golden digest, demo/live, задержанный источник 2 с, перезапуск с сохранённым томом и content-free логи.
- В S02 по-прежнему нет live-модели, загрузки файлов/парсинга, очереди задач, чанков/эмбеддингов/поиска, извлечения требований/статистического N, оценки, UI/экспорта и удаления workspace — это S03–S10; `/ask` остаётся временным replay-интерфейсом S01 до S05.

## 4. Статус обучения и самостоятельная практика Егора

| Этап | Статус | Дата | Комментарий |
|---|---|---|---|
| walkthrough с Codex | pending | — | Стартовый путь: `D:\projwcts\OpenScout\learning\S02\index.md` |
| practice (упражнение: два конкурентных импорта и роль уникального ограничения) | pending | — | Условие и критерии готовности — раздел 8 `learning/S02/index.md`; готового решения в пакете нет |
| understood | pending | — | Ставит только Егор после разбора и практики |

Поля для заметок Егора после walkthrough/practice (заполняются по итогам, не воркером): понятные темы, вопросы на повторение, номер/хеш ревизии, которую разбирали, результат упражнения (прогноз / замеры / состояние БД при двух конкурентных импортах / что наблюдалось без уникального ограничения).

## 5. Доказательства

- `reviews/S02/design-review.md` (FAIL: 7 HIGH + 6 MEDIUM), `reviews/S02/design-recheck-review.md` (FAIL: 1 HIGH + 2 MEDIUM + 3 LOW), `reviews/S02/design-recheck-02-review.md` (PASS, без блокеров).
- `reviews/S02/implementation-review.md` — независимое implementation-ревью (FAIL 1 HIGH + 3 MEDIUM + 2 LOW → D-040); `reviews/S02/recheck-01-review.md` — fix recheck (статус в `docs/progress.md`).
- `reviews/S02/evidence/pytest.txt`, `pytest.xml` — 158 тестов, 0 ошибок/пропусков.
- `reviews/S02/evidence/quality-gates.txt` — `ruff check .`, `ruff format --check .`, `mypy` exit 0.
- `reviews/S02/evidence/summary.json` — 12 локальных проверок, secret scan чистый, временная БД удалена.
- `reviews/S02/evidence/container-acceptance.json` — 8/8 контейнерных проверок на изолированном Compose-проекте, очистка только его тома.
- `reviews/S02/evidence/seed-runs.json`, `migration.json`, `compose.json`, `demo-responses.json`, `delayed-source.json`, `live-mode.json`, `log-privacy.json`, логи Uvicorn — фактические прогоны и отсутствие содержимого в логах.
- `docs/decisions.md` (D-026…D-042), `docs/progress.md`, `reviews/S02/plan.md`, `REVIEW.md` — решения, журнал, план и памятка ревьюеру.
