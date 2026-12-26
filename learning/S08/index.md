# S08 — оценка качества и наблюдаемость

Статус обучения: `pending` (Egor ещё не проходил разбор и практическое задание; инженерная часть проверена тестами и локальной/контейнерной приёмкой).

## Что добавлено в продукт

- Зафиксированный синтетический датасет `s08-eval-v1` на корпусе `s01-v1`: 40 вопросов (25 `dev`, 15 `held_out`), из них 10 без ответа (6/4), 10 многоисточниковых (6/4), 30 отвечаемых (19/11). У каждого отвечаемого вопроса есть точные ссылки на актуальные версии документов — `reference_spans` с `source_slug`, `revision`, `quote`, `char_start`/`char_end`. Список вопросов и эталонных фрагментов заморожен; `held_out` не используется для настройки. Вопросы без ответа изолированы по терминам: их основные токены не встречаются в словаре корпуса, и офлайн-референтная модель гарантированно отказывается отвечать (`insufficient_evidence`).
- Отдельное скрытое pre-indexed рабочее пространство оценки (`EVALUATION_WORKSPACE_ID`, `EVALUATION_OWNER_ID`) с детерминированными UUIDv5 для источников/версий. Команда `python -m scout.evaluation prepare` создаёт/проверяет его идемпотентно: контент, источники, версии, чанки, лексические спаны, локальные эмбеддинги и активные ready-generation. Рабочее пространство не видно в `/spaces` пользователя и не смешивается с demo/user данными. Команда `run` работает только на чтение в одном снимке `READ ONLY REPEATABLE READ` и падает закрыто, если workspace не подготовлен или снимок не совпадает с датасетом.
- Воспроизводимый CLI-раннер `python -m scout.evaluation`: `prepare`, `validate-dataset`, `run`, `apply-manual-review`. Для стратегий `vector`, `lexical`, `hybrid` на одних и тех же версиях и одном снимке считаются `Recall@5` и `MRR`, сырые счётчики, промахи по `reference_spans`, задержки (`p50`/`p95`), вкладки `full`/`dev`/`held_out`, проверки снимка и счётчики смешивания пространств/workspace.
- Оценка ответов: офлайн `ReferenceAnswerModel` через production `select_context`/`validate_answer_draft` с точными цитатами, подсчётом попыток/принятых/отклонённых цитат, финальных «сфабрикованных» цитат, корректных отказов и отдельным целевым порогом `>= 8/10` для полного сплита. Live-модель включается только явным `--answer-model live` и требует `SCOUT_MODE=live`, ключа/базового URL/модели и настроенного потолка стоимости; без этого артефакт честно пишет `live_model.status = "not_run"` и причину, а при явном запросе live-режима возвращает код 2 и `run_status = "incomplete"`. Ключа `passed` нигде нет.
- Ручная проверка claim support: по умолчанию в артефактах только обезличенные `claims_count`; опциональный локальный `--manual-review-out` пишет JSONL с текстами claim/цитат только для синтетического корпуса, а `apply-manual-review` проверяет индексы и вердикты `supported|unsupported|unclear`, пересчитывая `reviewed_claims`/`support_rate`. Модель не судит поддержку claim автоматически.
- Наблюдаемость: всегда пишутся редактированные `traces.jsonl` по строгому allowlist (id, коды, счётчики, длительности; без текстов вопросов/документов/цитат/ключей). Опциональный экспорт в Langfuse выключен по умолчанию и идёт одним POST на OTLP/HTTP JSON эндпоинт `/api/public/otel/v1/traces` с заголовками `Authorization: Bearer <secret>`, `langfuse-project-id: <project-id>`, `x-langfuse-ingestion-version: 4`, полным OTLP-конвертом, таймаутом, лимитом ответа и без редиректов/повторов. При выключенном экспорте сетевых вызовов нет.

## Теория: Recall@5, MRR и честные отказы

- `reference_spans` — это эталонные фрагменты документа, которые должны быть найдены. Для каждого вопроса считаем, какие эталонные спаны попали в топ-5 возвращённых кандидатов (пересечение по позиции в источнике: та же версия и пересечение полуоткрытых интервалов `[char_start, char_end)`; касание границ не считается попаданием).
- `Recall@5` вопроса = число уникальных эталонных спанов, найденных в топ-5 / общее число эталонных спанов вопроса. Это доля эталонных фрагментов, до которых дотянулся поиск. Если у вопроса один эталонный спан и он в топ-5, Recall@5 = 1; если два и найден один — 0.5. Итог по стратегии — макро-среднее по отвечаемым вопросам (каждый вопрос весит одинаково, независимо от числа спанов).
- `MRR` (Mean Reciprocal Rank) = среднее по отвечаемым вопросам от `1 / rank` первого найденного эталонного спана. Нашёлся на 1-м месте — 1.0; на 2-м — 0.5; на 6-м — 1/6; не найден — 0. MRR чувствителен к тому, насколько высоко стоит первый релевантный результат, а Recall@5 — к полноте покрытия эталонных фрагментов в топ-5.
- Вопросы без ответа не входят в Recall@5/MRR (для них эти метрики `null`), но входят в отчёт по отказам. Корректный отказ: финальный исход `insufficient_evidence`, нет cited claims, нет принятых цитат, нет ошибки запуска. Для `full`-сплита проверяется цель `>= 8/10` и пишется `target_status: met|not_met`; для `dev`/`held_out` — только сырые счётчики.
- Точность цитат: цитата принимается только если она проходит production-валидацию (chunk из выбранного контекста, точная подстрока, корректные смещения, страница). `citation_validity_rate = принятые / попытки`; `citation_reference_overlap_rate` — доля cited claims, у которых принятая цитата пересекается с эталонным спаном датасета (это автоматическая проверка ссылки, а не ручная поддержка claim).
- Задержки: для каждого запроса пишется `latency_ms`, агрегаты считаются методом nearest-rank (`sorted[ceil(p/100 * n) - 1]`), поэтому `p50`/`p95` всегда совпадают с одним из реальных замеров; при пустом списке — `null`.
- Снимок: три стратегии должны работать на одном и том же наборе версий/генераций. В каждом сыром ответе сохраняются наблюдаемые `corpus_revision`, `vector_space`, стабильная часть `retrieval_config`, `index_config_id`; любое расхождение, ненулевой пропуск покрытия или кандидат вне снимка останавливают запуск с ошибкой (`evaluation_snapshot_mismatch`, `evaluation_coverage_incomplete`, `evaluation_workspace_mismatch`).

## Поток данных и файлы

1. `src/scout/evaluation/data/eval_dataset.v1.json` — фиксированный датасет (`scout-eval-dataset-v1`, `s08-eval-v1`), 40 вопросов и эталонные спаны.
2. `src/scout/evaluation/dataset.py` — строгая Pydantic-валидация (`extra="forbid"`), проверка `corpus_revision == s01-v1`, точного `corpus_digest`, актуальных ревизий/цитат/смещений, распределения сплитов, изоляции терминов и абстенции `reference_draft`. Результат `LoadedDataset` содержит SHA-256 файла и `basename` (без абсолютного пути).
3. `src/scout/evaluation/workspace.py` — `prepare_evaluation_workspace` (одна блокирующая транзакция, идемпотентная проверка/создание скрытого workspace, `publish_generation_rows(activate=True)`), `verify_evaluation_snapshot` (проверка owner/template, активных ready-generation, профиля индекса, всех версий и эталонных ссылок, расчёт `snapshot_digest`).
4. `src/scout/evaluation/runner.py` — основной раннер: `_run_retrieval` в одном `consistent_read_transaction` (READ ONLY REPEATABLE READ) для трёх стратегий; проверка покрытия/снимка/кандидатов; оценка ответов через `select_context`/`ReferenceAnswerModel`/`validate_answer_draft`, бюджет live-режима (`LiveBudget`), запись трасс и артефактов.
5. `src/scout/evaluation/metrics.py` — формулы `Recall@5`, `MRR`, nearest-rank перцентили, подсчёт цитат/отказов/стоимости, проверка пересечения цитаты с эталонным спаном.
6. `src/scout/evaluation/traces.py` — `TraceRecorder`, строгий allowlist событий/атрибутов, редакция, `atomic_write_bytes` (временный файл в каталоге + `replace`).
7. `src/scout/evaluation/langfuse.py` — сборка OTLP/HTTP JSON, валидация конфигурации, один POST с таймаутом/лимитом ответа/без редиректов.
8. `src/scout/evaluation/manual.py` — `apply_manual_review` (валидация `run_id`, SHA датасета, `question_id`, `claim_index`, вердиктов и дублей; `partial/reviewed/not_reviewed`).
9. `src/scout/evaluation/cli.py`, `__main__.py` — CLI-команды и статические коды ошибок; `src/scout/config.py` (`SCOUT_LANGFUSE_*`, `langfuse_configured`), `src/scout/limits.py` (лимиты S08).
10. Артефакты запуска: `evaluation-run.json` (схема `s08-evaluation-v1`), `evaluation-report.md`, `traces.jsonl`; опционально `manual-review.jsonl` и отдельный `reviewed-run.json`. В `evaluation-run.json` есть `dataset`, `corpus`, `config`, `retrieval`, `answers`, `model_evaluation`, `manual_claim_support`, `trace_export`, `errors`; ключа `passed` нет.

## Воспроизводимый офлайн-прогон

```powershell
# Локальный pgvector dev-container (один раз)
docker compose -f compose.yaml -f compose.dev.yaml up -d db
$env:SCOUT_DATABASE_URL = "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout"
$env:SCOUT_TEST_DATABASE_URL = "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout_test"

# Применить миграции и подготовить скрытый evaluation-workspace
uv run alembic upgrade head
uv run python -m scout.evaluation validate-dataset
uv run python -m scout.evaluation prepare
uv run python -m scout.evaluation prepare   # второй раз: action=unchanged

# Полный офлайн-прогон demo-референтной модели (без сети и ключей)
uv run python -m scout.evaluation run --output-dir reviews/S08/evidence `
  --run-id aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee `
  --answer-model demo --answer-strategy hybrid --reranker none --limit 10 --context-top-k 5
```

После запуска в `reviews/S08/evidence/` лежат `evaluation-run.json`, `evaluation-report.md`, `traces.jsonl`; агрегаты и проверки сохранены в `s08-evaluation.json`, а `summary.json` фиксирует локальную приёмку. В `evaluation-run.json` смотри:
- `dataset.counts` = 40/30/10/10/25/15; `dataset.sha256` = хэш файла датасета;
- `corpus.snapshot_digest` одинаков в `retrieval` всех трёх стратегий и в `observed_corpus_revision` каждого вопроса;
- `retrieval.<strategy>.full.summary`: `recall_at_5`, `mrr`, `p50_ms`, `p95_ms`, `errors=0`, `workspace_mix_violations=0`, `space_mix_violations=0`; `retrieval.<strategy>.full.misses` — id вопросов и пропущенных спанов;
- `answers.demo_reference.full.summary`: `correct_refusals` (цель >= 8), `refusal_target`, `fabricated_citations_final = 0`, `citation_validity_rate = 1.0`;
- `model_evaluation.live_model.status = "not_run"`, `reason = "live_model_not_requested"`, `calls_made = 0`;
- `trace_export = {enabled: false, status: "disabled", reason: "langfuse_disabled"}`;
- `traces.jsonl`: 162 события (`run_started`, 120 `retrieval_completed`, 40 `answer_completed`, `run_completed`), только id/коды/счётчики/длительности.

Проверка на своих тестовых данных: `uv run pytest tests/test_s08_*.py`.

## Практика: четыре вопроса и расхождение метрик

Дано 4 вопроса, стратегия вернула топ-5 (для краткости показаны только релевантные позиции и один поздний результат):

1. `q1`: один эталонный спан, найден на позиции 1. `Recall@5 = 1/1 = 1.0`, `RR = 1/1 = 1.0`.
2. `q2`: два эталонных спана; первый найден на позиции 1, второй не попал в топ-5 (на позиции 8). `Recall@5 = 1/2 = 0.5`, `RR = 1/1 = 1.0` (первый релевантный — на 1-м месте), один промах `span_b`.
3. `q3`: один эталонный спан; в топ-5 его нет, но в возвращённом топ-10 он на позиции 6. `Recall@5 = 0/1 = 0.0`, `MRR` учитывает позицию 6: `RR = 1/6 ≈ 0.166667`, промах в топ-5 `span3`.
4. `q4`: вопроса без ответа, эталонных спанов нет. В Recall/MRR не входит (`null`), но учитывается в отказах.

Посчитай вручную:
- `Recall@5` = `(1.0 + 0.5 + 0.0) / 3 = 0.5`;
- `MRR` = `(1.0 + 1.0 + 1/6) / 3 ≈ 0.722222`.

Почему метрики расходятся: `q3` не нашёл ничего в топ-5, поэтому не влияет на `Recall@5`, но всё ещё даёт ненулевой `MRR` за 6-е место; `q2` нашёл только половину эталонных фрагментов, поэтому его `Recall@5` = 0.5, а `MRR` = 1.0, потому что первый эталонный фрагмент стоял на первом месте. Если в отчёте высокая `MRR`, но низкая `Recall@5`, ищите вопросы с несколькими эталонными фрагментами и поздние попадания; если наоборот — проверьте, не слишком ли часто релевантный фрагмент оказывается ниже первого места.

Дополнительное упражнение: что изменится в `Recall@5` и `MRR`, если для `q3` поднять `limit` с 5 до 10? `Recall@5` останется 0 (мы считаем только топ-5), `MRR` также останется 1/6 (позиция не изменилась). А если переставить `q3` на 2-е место? `Recall@5 = 1.0`, `MRR = 1/2`, и общий `Recall@5` станет `(1.0+0.5+1.0)/3 ≈ 0.833333`, `MRR = (1.0+1.0+0.5)/3 ≈ 0.833333`.

## Негативный сценарий: нет live-ключа/режима

Запусти `uv run python -m scout.evaluation run --output-dir <папка> --answer-model live` в demo-режиме. Раннер не делает ни одного сетевого вызова: артефакт получает `run_status = "incomplete"`, `errors = ["demo_mode"]`, `model_evaluation.live_model.status = "not_run"`, `reason = "demo_mode"`, `calls_made = 0`; команда возвращает код 2. Если `SCOUT_MODE=live`, но не заданы URL/ключ/модель — причина `live_model_unconfigured`; если ключ/URL/модель есть, но нет полного потолка стоимости (цена input/output, overhead, max cost) — `live_cost_policy_unavailable`; всё это тоже `run_status="incomplete"` и код 2, без запросов к провайдеру. В обычном demo-прогоне `--answer-model demo` (или без флага) `run_status="completed"`, `live_model.status="not_run"`, `reason="live_model_not_requested"`, код 0. Важно: статус `not_run` не равен «модель проверена и прошла»; в артефактах вообще нет поля `passed`, есть только `status`, `reason`, сырые счётчики и `target_status` для отказа.

## Приватность, трассы и Langfuse

- Локальные трассы пишутся всегда, но только по allowlist: `event`, `question_id` (id вроде `q-001`), `strategy`, `reranker`, `split`, `status`, `error_code`, `counts` (ограниченные целые), `ids` (UUID chunk/source/version/generation/span), `duration_ms`, `ts`, `validation_error_codes`. Тексты вопросов, документов, заголовков, цитат, claim, промптов, ответов модели, email/телефонов и секретов не сериализуются; неизвестные ключи отбрасываются.
- `evaluation-run.json` и `evaluation-report.md` тоже не содержат сырых текстов: только id, счётчики, конфигурационные ревизии и агрегаты. Абсолютный путь к файлу датасета не пишется — только `basename` и SHA-256.
- Langfuse выключен по умолчанию (`SCOUT_LANGFUSE_ENABLED=false`): `export_langfuse` не вызывается, сетевых запросов нет, `trace_export.status="disabled"`.
- Включённый экспорт требует полной конфигурации (`base_url`, ASCII `SCOUT_LANGFUSE_PROJECT_ID` из настроек проекта Langfuse и секретный ключ `SCOUT_LANGFUSE_SECRET_KEY` как `SecretStr`), иначе статический `langfuse_config_invalid` без сети. URL обязан быть HTTPS (HTTP разрешён только для loopback в тестах), без логина/пароля/query/fragment; project id и секрет проверяются на ASCII/control-символы. Отправляется один POST на `<base>/api/public/otel/v1/traces` с OTLP-конвертом `resourceSpans → scopeSpans → spans`; заголовки: `Authorization: Bearer <secret>`, `langfuse-project-id: <project-id>`, `Content-Type: application/json`, `x-langfuse-ingestion-version: 4`. Таймаут, лимит размера запроса/ответа, без редиректов и повторов; тело ответа и ключи никогда не попадают в артефакты. Локальные файлы остаются источником истины; ошибка экспорта отражается в `trace_export`, но не переписывает локальные метрики.
- Ручной `--manual-review-out` — единственное исключение, где локально появляются тексты claim/цитат; он разрешён только для синтетического корпуса и не попадает в стандартные артефакты/приёмку. `apply-manual-review` проверяет только индексы/вердикты и не вызывает модель-судью.

## Компромиссы и ограничения

- Это диагностический офлайн-харнесс на синтетическом корпусе `s01-v1`, а не измерение рынка труда или «качества интеллекта» модели. 40 вопросов дают ограниченную статистику; `held_out` заморожен, поэтому изменения датасета требуют новой ревизии и повторной валидации, а не подгонки под метрику.
- Demo-референтная модель извлекающая и детерминированная; она проверяет пайплайн цитат/отказов/контекста, но не заменяет нейросемантическую оценку поддержки claim. Ручная поддержка claim вынесена в отдельный опциональный файл и не автоматизируется моделью.
- Сравнение vector/lexical/hybrid честно только при одном снимке и одинаковых лимитах/конфиге; раннер специально падает при расхождении снимка/покрытия, поэтому «красивые» метрики нельзя получить на неполном индексе.
- Live-режим требует явного включения и полного бюджета; реальные внешние вызовы и оплата не выполняются в тестах/приёмке (проверка только через loopback-заглушку). Ошибки live-бюджета/стоимости/времени останавливают прогон и дают `incomplete`, а не частичные «успешные» метрики.
- Langfuse — опциональная внешняя наблюдаемость; без явного включения и валидной конфигурации сеть не используется. Реальные ключи/сервис не проверялись; контракт OTLP/заголовки зафиксированы по официальной документации и loopback-тесту.

## Пять вопросов для собеседования

1. Чем `Recall@5` отличается от `MRR` и почему возможна ситуация «высокий MRR, низкий Recall@5»? Приведите пример с двумя эталонными спанами.
2. Почему `held_out` нельзя использовать для настройки параметров поиска и как это связано с переобучением на датасете?
3. Зачем evaluation-workspace скрыт и отделён от demo/user workspace? Какие проверки снимка/покрытия защищают от ложных метрик?
4. Почему для вопросов без ответа в датасете недостаточно просто написать `insufficient_evidence`, и как проверяется детерминированная абстенция референтной модели?
5. Как построить редактированную трассу и OTLP-экспорт в Langfuse так, чтобы туда не попали тексты документов, вопросы и ключи? Какие поля вы бы включили в allowlist?
