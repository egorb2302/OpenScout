# S05 — Search and RAG: learning review

- **Engineering status:** `verified` (после финального review marker; см. `docs/progress.md`).
- **Learning status:** `pending` (walkthrough/practice → отмечает Егор).
- **Base:** `7e2c8c5` (S04 verified: 264 теста, local 16/16, container 10/10).
- **Packet:** `learning/S05/index.md`.
- **Evidence:** `reviews/S05/evidence/` — **310 тестов** (711.81 s, 0 failures/errors/skipped), `ruff check .` / `ruff format --check .` (175 файлов) / `mypy` (41 файл) exit 0, локальный acceptance **18/18**, изолированный container acceptance **11/11** в `scout_s05_acceptance_<suffix>` (ports 8099/55534, свои temp-тома, `down -v` только своего проекта), secret scan clean (`local-stub-key` отсутствует в evidence/логах).

## Что проверялось и что реально запускалось

- `uv run pytest` (310 тестов) — полный прогон на локальном PostgreSQL 17.12 + pgvector 1.0.0 (dev-контейнер `pgvector/pgvector:1.0.0-pg17` на 127.0.0.1:55432); JUnit/лог в `reviews/S05/evidence/pytest.*`.
- `uv run python scripts/acceptance_local.py --evidence-dir reviews/S05/evidence` — реальные Uvicorn + `python -m scout.worker --once`, временная БД/хранилище; 18/18 проверок, включая `s05_search_rag_reference` и `s05_live_vertical_request` (loopback OpenAI-совместимый стаб, реальный HTTP-запрос, обязательное чтение/повтор сохранённого запуска после удаления live-конфига, новый вопрос → `503 model_unavailable`, счётчик запросов стаба не изменился).
- `uv run python scripts/acceptance_container.py --evidence-dir reviews/S05/evidence` — изолированный Compose-проект `scout_s05_acceptance_<suffix>`, собранный образ `python:3.13-slim-bookworm`, `pgvector/pgvector:1.0.0-pg17`, API + worker; 11/11, включая `container_s05_search_rag`.
- Никаких внешних вызовов моделей, оплат, деплоя или отправки данных внешним получателям не было; live-провайдер проверялся только loopback-стабом с фиктивным ключом `local-stub-key`.
- Миграция `0006_s05_search_rag` проверена upgrade/downgrade, populated demo digest сохранён, downgrade с запусками отклоняется, расширение `vector` не удаляется.

## Design review (контракт)

1. `reviews/S05/design-review.md` (rev 1): **fix first** — 0 critical, 4 high, 10 medium, 2 low. Закрыто в rev 2: `question_run_calls` с резервированием вызовов до dispatch и `model_call_ambiguous` при reserved-строке; полный lock order workspace→sources→run→calls и удаление/отбрасывание невалидных выдержек перед каждым вызовом; `run_context_passages` (proposed/authorized) и консервативная очистка всего свободного текста; `live_model_max_input/output_tokens`, `question_run_timeout`, `live_model_max_cost_usd`, overhead-граница, fail-closed `model_cost_unknown`/`model_cost_limit_unverifiable`; материализованные CTE с `vector_dims`; сохранение конечных 0/отрицательных score; лимиты длины выдержек/заголовков/полного запроса; страница цитаты по `page_map` в начале цитаты; ограниченные span-ы эталонной модели; составные FK `run_claim_citations`; HTTPS/loopback-only URL, no redirects/proxies, config hash (позже + mode); heartbeat с claim; enqueue vs execution deletion coverage; сохранение retrieval-метаданных при failed; DELETE-триггеры; состояния verification.
2. `reviews/S05/design-recheck-review.md` (recheck-01, rev 2): **fix first** — 0C/3H/5M/2L. Закрыто в rev 3: триггеры разрешают INSERT уже очищенных `evidence_lost` строк (и запрещают потерянные строки с текстом/восстановление); резерв стоимости считает полный запрос + repair-сообщение + `live_model_chat_overhead_tokens`, потолок требует тарифы и overhead; в `live_config_hash` входит режим + проверка `settings.mode == "live"` перед каждым live-вызовом; repair резервируется в той же full-order транзакции завершения (без отдельной post-reservation авторизации, отказ без orphan; отмена резерва только при валидном fence); единый обработчик expiry с приоритетом reserved→ambiguous; `deadline_at` сохраняется с первого claim; полная строка `missing_evidence` ≤500; разделение ошибки конверта и `invalid_json` контента; единые `citations_live/citations_lost` и приоритет `evidence_lost` над `no_citations`; proposed/authorized provenance.
3. `reviews/S05/design-recheck-02-review.md` (recheck-02, rev 3): **fix first** — 0C/2H/3M/2L. Закрыто в rev 4: failed `completed_at` выставляется (не очищается) при ambiguous/timeout/attempts; `question_run_calls` допускает completed `model_cost_unknown`/`model_cost_limit_exceeded` при fail-closed запуске; отмена резерва только при живом fence, иначе решение за expiry; malformed usage по-разному при потолке/без; один `measure_provider_request` для отбора и резервов (overhead при отсутствии потолка = настроенный или 0); failed-runs `evidence_lost=false`; код `model_cost_limit_unverifiable`.
4. `reviews/S05/design-recheck-03-review.md` (recheck-03, rev 4): **ship** — 0 critical/high, 2 medium + 1 low advisory. В rev 5 внесены правки формулировок (согласованность usage-веток, исключение для cancel-транзакции при валидном fence, единая сигнатура helper-а). Старт реализации разрешён.

## Implementation / исправления

Реализация: миграция `0006_s05_search_rag`; `search.py`; `rag.py`; `rag_worker.py`; API `search_routes.py`; fair-цикл worker; scrub при source delete; конфиг/лимиты/compose/`.env.example`; `httpx` в runtime-зависимостях; тесты `tests/test_s05_*.py`; acceptance-скрипты; evidence; README/REVIEW/decisions/progress; этот пакет.

Найденные при собственных проверках дефекты до ревью: `JSONB` nullable `usage` требовал `none_as_null=True` (иначе `jsonb_typeof('null')` нарушал CHECK); миграционный CHECK `question_run_calls.outcome` не включал `run_timeout`/`internal_error`; пустые значения Compose для `SCOUT_LIVE_MODEL_*` нормализуются в `None`; `_pick_port(0)` возвращал 0 вместо фактического порта (исправлено в acceptance).

- **Implementation review (Codex):** ожидается после коммита; findings и финальный marker будут записаны в `reviews/S05/implementation-review.md`, `recheck-*.md` и `.local/opencode/review-<sha12>.md`; статус обновится здесь и в `docs/progress.md`.
- **Learning status:** `pending`; Егор проходит walkthrough и практику из `learning/S05/index.md`, затем фиксирует `practice`/`understood` в `docs/progress.md`.
