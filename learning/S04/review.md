# S04 — Review: история и статус обучения

- **Engineering status S04:** `verified` (локальные и контейнерные проверки пройдены; независимый implementation review отслеживается в `docs/progress.md` и `reviews/S04/`).
- **Learning status:** `pending` → `walkthrough` → `practice` → `understood`. Пока `pending`; последнее слово только за Егором после разбора с Codex и самостоятельной практики. Статус фиксируется в `docs/progress.md`.
- **Reviews:** `reviews/S04/` — design-review/recheck логи и отчёты, implementation-review/recheck отчёты; финальный marker `codex-review.mjs` — `.local/opencode/review-<sha12>.md`. История также в `docs/progress.md` (S04 journal).
- **Основной учебный файл:** `learning/S04/index.md`.
- **Артефакты проверки:** `reviews/S04/evidence/` (`pytest.txt`, `pytest.xml`, `quality-gates.txt`, `summary.json`, `s04-vectors.json`, `container-acceptance.json` и логи/JSON локального прогона).

## 1. Что проверялось в S04

| Область | Результат в текущей базе | Где смотреть |
|---|---|---|
| Дизайн S04 | Первый `design-review.md` — fix first (0 critical, 5 HIGH + 11 MEDIUM + 1 LOW), ревью решений → plan rev 2; `design-recheck-review.md` — fix first (0 critical, 3 HIGH + 8 MEDIUM + 1 LOW), plan rev 3; `design-recheck-02-review.md` — **ship** (0 critical/high, 4 MEDIUM + 2 LOW advisories), plan rev 4 + implementation note 5 | `reviews/S04/design-*.md`, `reviews/S04/plan.md`, `docs/decisions.md` D-063…D-072 |
| Схема/миграция `0005` | Пустой цикл up/down, таблицы/индексы/триггеры/extension, populated S03+demo golden digest, отказ downgrade при S04 rows и active job stages, сохранение `vector` extension, readiness HEAD `0005` | `tests/test_s04_migration.py`, `tests/test_readiness.py`, `test_s03_migration.py` |
| Чанкер и модель | RU/EN заголовки/абзацы/страницы, точные offsets/page/hash, 250/450/800 токенов, overlap 0..60, строгий прогресс, page-boundary context, caps `index_limit_exceeded`; `local-hash-v1` детерминизм/норма/размерности/fallback/cosine zero | `tests/test_s04_chunking.py`, `tests/test_s04_embedding.py` |
| API/идемпотентность/активация | Upload→worker→ready generation, reindex same-config replay без новых model inputs, dimension 16 generation + activate/rollback, ABA late-build guard, validation/422 без echo, archived/deleted/no-version/demo/foreign, pagination, идемпотентность source delete cleanup | `tests/test_s04_api.py`, `tests/test_s04_worker.py` |
| Worker/cache/fencing | `claim_epoch` fencing, heartbeat/reaper/stale publish, fenced cache batch + refs, duplicate upload cache hit 0 model inputs, retryable/terminal cleanup, sequential consumers, shared-source delete, delete during embedding/generation, legacy `{}` config, fair job+generation cycle, concurrent miss coordination (1 model call) | `tests/test_s04_worker.py` |
| CLI и БД-инварианты | `run_reindex` dry-run/queue/reuse/demo/error, direct SQL trigger negatives (immutability, incomplete ready, dimension/zero/cross-slice, non-ready pointer), SQL cosine order/zero | `tests/test_s04_cli.py`, `tests/test_s04_migration.py`, `tests/test_s04_api.py` |
| Локальный acceptance | **16/16** checks, включая `s04_chunks_vectors_m966`; реальный Uvicorn + `python -m scout.worker --once`, временная БД/хранилище, `secret_leak_check` без утечек | `reviews/S04/evidence/summary.json`, `s04-vectors.json` |
| Контейнерный acceptance | **10/10** checks в изолированном `scout_s04_acceptance_<suffix>` (API+worker+pgvector, порты 8098/55533, временные тома, `down -v` только проекта), включая `container_s04_chunks_vectors` | `reviews/S04/evidence/container-acceptance.json` |
| Тесты и quality gates | **254 теста** (138.71 s, 0 failures/errors/skipped); `ruff check .` / `ruff format --check .` (150 файлов) / `mypy` (37 файлов) exit 0 | `reviews/S04/evidence/pytest.txt/xml`, `quality-gates.txt` |

## 2. Что это значит для Егора

1. **Чанк — это версионированный срез текста, а не просто строка.** Offsets, page, heading и content_hash привязаны к `source_version`, поэтому та же цитата потом проверяется точным срезом в S05; смена конфига нарезки создаёт отдельный slice/generation, не ломая активный.
2. **Косинус — это геометрия, а не «процент похожести».** Для нормированных векторов важен угол; нулевой вектор — особая точка, где сходство не определено (`None`/`NULL`), и SQL-выражение должно явно это обрабатывать, а не делить на ноль и не путать с `0.0`.
3. **Повтор не зовёт модель.** Кэш ключуется по полному конфигу и хэшу текста, а транзакционная координация + счётчики/лог `embedding_model_call` это доказывают; при этом обещание честное — только для записей, дошедших до commit кэша.
4. **Поколение и активация разделяют «построить» и «переключить».** Смена размерности/конфига строит отдельное поколение; явная активация всегда двигает монотонную ревизию, поэтому поздний старый билд с `activate_on_ready` не перетирает ручной откат (ABA).
5. **Схема сама защищает инварианты.** Триггеры не дают вставить неполное `ready`-поколение, смешать размерности/срезы, изменить готовое или удалить активные строки в обход purge; миграция не делает auto-backfill, демо индексируется явным CLI.

## 3. Что не входит в S04 и что осталось проверить

- Нет ANN/HNSW/IVFFlat, поискового/RAG API и passages read API (S05/S06), извлечения требований/статистики (S07), оценки (S08), UI (S09), удаления workspace/бэкапов (S10).
- `local-hash-v1` — лексическая hash-модель, не нейронная семантика; межъязыковой смысл не гарантируется, живых вызовов модели нет.
- Нет авто-бэкфилла старых/demo версий: нужен `python -m scout.reindex` (демо — только явно через CLI).
- Кэш гарантирует отсутствие повторного вызова модели для persisted-результатов; падение между вычислением и commit может пересчитать батч. Параллельные sync-писатели S02 могут продублировать вычисление до commit первого (задокументировано).
- Learning check: после walkthrough и практики §5 (`learning/S04/index.md`) обновить статус в `docs/progress.md` и дату/наблюдения здесь; `understood` ставит только Егор.

## 4. История review (обновляется по мере этапов)

- Дизайн: `reviews/S04/design-review.md` (fix first: 0 critical, 5 HIGH, 11 MEDIUM, 1 LOW) → `design-recheck-review.md` (fix first: 0 critical, 3 HIGH, 8 MEDIUM, 1 LOW) → `design-recheck-02-review.md` (**ship**: 0 critical/high, 4 MEDIUM, 2 LOW advisories). Решения и исправления — `docs/decisions.md` D-063…D-072, plan rev 4 + implementation note 5 (transaction-scoped `pg_advisory_xact_lock` per cache batch).
- 2026-12-22: независимый implementation review коммита `69ba7fc` (`codex-review.mjs --base bbbf341`, отчёт `reviews/S04/implementation-review.md`, raw `.local/opencode/codex-report-69ba7fc03fb8.md`) вернул **fix-first** (0 critical, 2 HIGH, 3 MEDIUM, 0 LOW): F1 HIGH квадратичный поиск границ абзацев/окна в `chunking.py` на 300k коротких абзацев; F2 HIGH удаление поколения во время вызова модели ломало cache insert по FK до проверки fencing; F3 MEDIUM чтение cache-попадания без блокировки могло разойтись с очисткой до вставки refs; F4 MEDIUM CLI проверял archived/current version до блокировок на устаревшем объекте identity map; F5 MEDIUM подсчёт полноты ready-перехода в триггере мог разойтись с конкурентным INSERT чанка в тот же slice. Исправлено одним батчем (D-073): `bisect_left`/`bisect_right` для границ и окна + тест 300k коротких абзацев; `FOR UPDATE` строки владельца и свежий fence до любых записей кэша/refs с возвратом stale + тест удаления во время блокирующего вызова модели; отсортированные advisory-локи на все ключи батча, повторное чтение cache-строк `FOR UPDATE`, пересчёт исчезнувших попаданий, `last_used_at` и refs + тест исчезнувшего попадания (2 модельных входа); CLI блокирует workspace→source с `populate_existing` и повторяет проверки после блокировки + тесты stale archive/version; `chunks_guard` INSERT и ready-триггер `index_generations_guard` блокируют строку `chunk_slices` + двухтранзакционный тест гонки. Перепроверено: **254 теста** (138.71 s), ruff/format (150 файлов)/mypy (37 файлов) exit 0, локальный acceptance 16/16, контейнерный 10/10; evidence обновлено в `reviews/S04/evidence/`. Финальный маркер свежего review — `.local/opencode/review-<sha12>.md` (см. `docs/progress.md`).
