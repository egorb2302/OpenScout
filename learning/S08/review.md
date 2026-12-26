# S08 — конспект для быстрого повторения

## Что происходит в S08

S08 отвечает на вопрос «стало ли лучше искать и отвечать, и можем ли мы это доказать воспроизводимо?». Добавлены:

- фиксированный датасет `s08-eval-v1` (40 вопросов: 25 dev + 15 held_out; 10 без ответа; 10 многоисточниковых; 30 отвечаемых) с эталонными спанами на актуальные версии `s01-v1`;
- скрытый evaluation-workspace с детерминированными ID и явной командой `prepare` (идемпотентно, только оценочные данные, demo/user не трогаются);
- CLI `python -m scout.evaluation` (`prepare`, `validate-dataset`, `run`, `apply-manual-review`) и артефакты `evaluation-run.json`, `evaluation-report.md`, `traces.jsonl`;
- единый снимок READ ONLY REPEATABLE READ для `vector`/`lexical`/`hybrid` с проверкой покрытия, конфигурации, vector space и workspace;
- `Recall@5`, `MRR`, задержки nearest-rank, счётчики цитат/отказов/стоимости, цель `>= 8/10` отказов, честный `live_model.status = not_run` без ключа/режима;
- редактированные трассы и опциональный Langfuse OTLP/HTTP экспорт (по умолчанию выключен, без сети).

## Опорные формулы

- `Recall@5` вопроса = найденные в топ-5 уникальные эталонные спаны / всего эталонных спанов вопроса. Итог — макро-среднее по отвечаемым вопросам.
- `MRR` = среднее `1 / rank` первого эталонного спана по отвечаемым вопросам; не найден — 0. `MRR` по поздним позициям (например 6-й) может быть >0, даже если `Recall@5 = 0`.
- Эталонный спан попадает, если кандидат из того же `source_id`/`version_id` и его `[char_start, char_end)` пересекается с эталонным (касание границ не считается).
- Вопросы без ответа исключены из Recall/MRR, но входят в `correct_refusals`; корректный отказ = `insufficient_evidence`, нет cited claims/принятых цитат и нет ошибки.
- `p50`/`p95` считаются как `sorted[ceil(p/100*n)-1]`; при пустом списке — `null`.
- `fabricated_citations_final` — отклонённые цитаты в финальной оценённой попытке; при успешной валидации всегда 0; `citation_validity_rate = принятые/попытки`.

## Быстрая проверка четырёх вопросов

- q1: один спан на rank 1 -> R@5=1.0, RR=1.0.
- q2: два спана, один на rank 1, второй вне топ-5 -> R@5=0.5, RR=1.0, miss второго.
- q3: один спан на rank 6 -> R@5=0.0, RR=1/6≈0.166667, miss в топ-5.
- q4: без ответа -> метрики `null`, учитывается в отказах.
- Итог: R@5 = (1.0+0.5+0.0)/3 = 0.5; MRR = (1.0+1.0+1/6)/3 ≈ 0.722222.

## Негативный сценарий

`run --answer-model live` в demo-режиме: 0 сетевых вызовов, `run_status="incomplete"`, `errors=["demo_mode"]`, `live_model.status="not_run"`, `reason="demo_mode"`, `calls_made=0`, код возврата 2. Для live без ключа/URL/модели — `live_model_unconfigured`; без полного потолка стоимости — `live_cost_policy_unavailable`. Поля `passed` в артефактах нет: успех — это `status="completed"` плюс честные счётчики и `refusal_target.target_status`.

## Приватность и Langfuse

- Трассы и артефакты — только allowlist: id, коды, счётчики, длительности; без текстов вопросов/документов/цитат/claim/промптов/ключей; `basename` датасета без абсолютного пути.
- Langfuse по умолчанию выключен и не делает сетевых вызовов. При включении: один POST на `/api/public/otel/v1/traces`, заголовки `Authorization: Bearer <secret>`, `langfuse-project-id: <project-id>` (ASCII project id из настроек Langfuse), `x-langfuse-ingestion-version: 4`, OTLP JSON-конверт `resourceSpans/scopeSpans/spans`, HTTPS (loopback HTTP только для тестов), таймаут, лимиты размера, без редиректов/повторов/логирования тела и ключей.
- Ручной `manual-review-out` содержит тексты claim/цитат только локально для синтетики и не входит в стандартные артефакты.

## Опорные файлы

- `src/scout/evaluation/data/eval_dataset.v1.json` — датасет.
- `src/scout/evaluation/dataset.py` — загрузка/валидация, эталонные спаны, изоляция терминов, абстенция.
- `src/scout/evaluation/workspace.py` — `prepare_evaluation_workspace`, `verify_evaluation_snapshot`.
- `src/scout/evaluation/runner.py` — `run_evaluation`, `_run_retrieval`, `_evaluate_answers`, `LiveBudget`, `_evaluate_single_answer`.
- `src/scout/evaluation/metrics.py` — `question_retrieval_metrics`, `summarize_retrieval`, `summarize_answer_rows`, `percentile_nearest_rank`, `citation_overlaps_reference`.
- `src/scout/evaluation/traces.py` — `TraceRecorder`, allowlist/redaction, `atomic_write_bytes` (уникальный временный файл + replace с повтором на Windows).
- `src/scout/evaluation/langfuse.py` — `build_otlp_payload`, `export_langfuse`.
- `src/scout/evaluation/manual.py` — `apply_manual_review`.
- `src/scout/evaluation/cli.py`, `__main__.py` — CLI.
- `tests/test_s08_*.py`, `tests/s08_support.py` — тесты S08.
- `reviews/S08/plan.md` (rev 4), `reviews/S08/design-review.md`, `reviews/S08/design-recheck-01-review.md`, `design-recheck-02-review.md`, `reviews/S08/evidence/` — дизайн и доказательства.

## Ответы к вопросам для собеседования

1. `Recall@5` измеряет полноту эталонных фрагментов в топ-5, `MRR` — скорость первого попадания. Два эталонных спана: один на 1-м месте, второй на 8-м -> `Recall@5 = 0.5`, но `RR = 1.0`, поэтому средний MRR может быть высоким при невысоком Recall.
2. `held_out` — отложенная выборка для честной итоговой проверки; настройка параметров по ней переносит ошибку настройки на тест и завышает метрику. В S08 она заморожена в файле, раннер всегда показывает `dev` и `held_out` отдельно; менять датасет можно только новой ревизией.
3. Evaluation-workspace скрыт, чтобы не смешивать оценочные данные с demo/user и не зависеть от запрета поиска по demo workspace. Защита: `prepare` проверяет владельца/конфиг/контент/эмбеддинги и падает при расхождении; `run` работает в одном READ ONLY REPEATABLE READ снимке, сверяет `snapshot_digest`, версии, конфиг, покрытие и отсутствие кандидатов извне снимка.
4. Мало указать ожидаемый исход: референтная модель может ответить, если в passage есть пересекающиеся термины. Поэтому у вопросов без ответа основные токены `query_term_details` не пересекаются с полным словарём `analyze_text(...).expanded` корпуса, а валидатор дополнительно проверяет `reference_draft(question, ()) == insufficient_evidence`.
5. Нужен allowlist полей: id вопросов/чанков/источников/генераций/спанов, стратегия/реранкер/сплит, статусы/коды ошибок, целые счётчики, длительности и ревизии схем; без сырых текстов, URL-ов с ключами, заголовков и тела ответа. Для Langfuse — отдельный `SecretStr`, проверка URL/заголовков, OTLP-конверт только из этих полей, таймаут/лимит ответа/без редиректов, выключено по умолчанию.

## Что проверить перед разбором

- Запусти `uv run pytest tests/test_s08_*.py` и посмотри зелёный прогон.
- Открой `reviews/S08/evidence/evaluation-run.json` и найди `dataset.counts`, `retrieval.<strategy>.full.summary`, `answers.demo_reference.full.summary`, `model_evaluation.live_model`, `trace_export`.
- Найди в `traces.jsonl` события `retrieval_completed`/`answer_completed` и убедись, что там только id/счётчики, а не тексты.
- Объясни своими словами, почему `Recall@5` и `MRR` могут расходиться, и что означает `live_model.status = "not_run"` без ключа.
